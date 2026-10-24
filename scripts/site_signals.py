"""馬ごとの「印の重なり」の表示と記録(phase105、reports/phase105_signal_overlap_design.md)。

- 表示と記録だけ。予想の確率・本命・買い目・見送り・今の補正は変えない。固定のファイル(graded_special など)は呼ぶだけ。
- 印の向きは探索の結果の向きで、どれも効果は未確認。量は足さず、「+ の数・− の数」だけを数える。
- 同じ系統(前に行く馬の買いかぶり: H003・H069、地方は H070)は 1 つに数える(量が重なるため)。
- 「予想で前」(H056・H045)は単独では印にしない(D1)。印ごとの成績は出さない(D2)。
- 記録: data/signals/YYYY-MM.jsonl に追記だけ(D3)。発走前に作ったサイトの時点の値だけ、内容が変わったときに 1 行。
  評価(2027-03)はレースごとに発走前の最後の行を使う。結果は書かない。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import zlib
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import pace  # noqa: E402

LOG_DIR = ROOT / "data" / "signals"
START = "2026-10-25"  # この日からのレースだけ印を作る(前の日は作らない・記録しない)
THR = pace.FRONT_THRESHOLD  # 前走で前 = 前走の4角の位置 ≤ 0.25(phase97 と同じ)
MAX_POP = 3
LIVE_WINDOW = timedelta(minutes=60)  # 地方の人気は発走 60 分前より後に取った出馬表(発売中のオッズ)だけ
FRONT = "前の買いかぶり"
NOTE = ("印の重なり(試験・phase105): 探索で向きが見えた印を数えただけ。どれも効果は確認されていない。"
        "予想の確率・本命・買い目・見送りには使っていない。前に行く馬の買いかぶりの系統は 1 つに数える")


@dataclass(frozen=True)
class Signal:
    code: str
    label: str
    sign: str  # "+" / "−"
    family: str | None = None


def count(sigs: list[Signal]) -> tuple[int, int]:
    """(+ の数, − の数)。同じ系統は 1 つに数える(系統の中の向きは同じ)。"""
    seen, plus, minus = set(), 0, 0
    for s in sigs:
        if s.family:
            if s.family in seen:
                continue
            seen.add(s.family)
        plus += s.sign == "+"
        minus += s.sign == "−"
    return plus, minus


def front_prev_hit(grp: str | None, pop: int | None, prev_pos4: float | None) -> bool:
    """H069・H070: 予想で前 かつ 1〜3 番人気 かつ 前走の4角の位置 ≤ THR。どれかが分からなければ当てない。"""
    return grp == "前" and pop is not None and pop <= MAX_POP and prev_pos4 is not None and prev_pos4 <= THR


def pos_group(rank: int, n: int) -> str:
    """表示と同じ前・中・後(build_site.pos_group・phase86 と同じ式)。"""
    k = max(1, round(n / 3))
    return "前" if rank <= k else ("後" if rank > n - k else "中")


def popularity(odds: dict) -> dict:
    """同じオッズは同じ順位(build_site.popularity と同じ)。"""
    return {k: 1 + sum(1 for o in odds.values() if o < v) for k, v in odds.items()}


# ---- 中央 -----------------------------------------------------------------------------------
def central_prev_pos4(gidx, hid: str | None, date: str) -> float | None:
    """前走(前日までの最後の走)の4角の位置。通過順・頭数が無ければ None(2 走前に戻らない)。"""
    if gidx is None or not hid:
        return None
    p = gidx.prev_of(hid, date)
    if not p:
        return None
    pr = gidx.prun.get((hid, p[1]))
    if not pr or not pr[1] or not pr[2]:
        return None
    return pace.corner_positions(pr[1], pr[2])[1]


def central(row: dict, gidx, front: dict, bias: dict) -> dict:
    """{"by_key": {馬キー: [Signal]}, "info": {馬キー: {num, pop, grp, prev4}}, "src", "reason"}。
    front = {馬番: 前・中・後}(graded_special.front_set)、bias = {馬番: (側, delta_pt)}(graded_special.bias_deltas)。"""
    if not row.get("a1"):
        return {"by_key": {}, "info": {}, "src": None, "reason": "A1 の予想がない"}
    p, src = row["a1"]
    probs = json.loads(p["probs_json"]) if p["probs_json"] else {}
    if src in ("pre", "auto"):
        odds = json.loads(p["odds_json"]) if p["odds_json"] else {}
    else:
        odds = {v["name"]: v["odds"] for v in row["res"]["by_name"].values() if v.get("odds")}
    pop = popularity(odds) if odds else {}
    m = row["meta"]
    trial = (row.get("trial") or {}).get("hits") or {}
    cands = getattr(row.get("graded"), "cands", None) or {}
    danger, jump = row.get("danger") or {}, row.get("jump") or set()
    try:
        import graded_candidates
        csign = {c: v[0] for c, v in graded_candidates.CANDIDATES.items()}
        clabel = graded_candidates.LABELS
    except Exception:  # noqa: BLE001
        csign, clabel = {}, {}
    try:
        import site_jockey_trial as sjt
        tlabel = sjt.LABELS
    except Exception:  # noqa: BLE001
        tlabel = {}
    try:
        import graded_special as gs
    except Exception:  # noqa: BLE001
        gs = None
    by_key, info = {}, {}
    for k, v in probs.items():
        name = v.get("name")
        num = (m["horses"].get(name) or {}).get("num") or (row["res"]["by_name"].get(name) or {}).get("num")
        grp = front.get(num)
        prev4 = central_prev_pos4(gidx, k, row["date"])
        hp = pop.get(name)
        sigs = []
        if front_prev_hit(grp, hp, prev4):
            sigs.append(Signal("H069", "前に行く人気馬・前走も前 −", "−", FRONT))
        if gs is not None and gidx is not None and gs.prev_front_win(gidx, k, row["date"]):
            sigs.append(Signal("H003", "前走逃げ勝ち −", "−", FRONT))
        if k in danger:
            sigs.append(Signal("P34", "危険な人気馬", "−"))
        if k in jump:
            sigs.append(Signal("H075", "障害帰り・芝 +", "+"))
        for c in trial.get(k, []):
            lb = tlabel.get(c, c)
            sigs.append(Signal(f"P78:{c}", lb, "−" if "−" in lb else "+"))
        for c in cands.get(k, []):
            s = "+" if csign.get(c) == "+" else "−"
            sigs.append(Signal(f"H066:{c}", f"{clabel.get(c, c)}{s}", s))
        b = bias.get(num)
        if b and b[0] in ("有利", "不利"):
            sigs.append(Signal("H006", f"当日の内外で{b[0]}", "+" if b[0] == "有利" else "−"))
        by_key[k] = sigs
        info[k] = {"num": num, "pop": hp, "grp": grp, "prev4": prev4, "top3": v.get("top3")}
    return {"by_key": by_key, "info": info, "src": src, "reason": None}


# ---- 地方 -----------------------------------------------------------------------------------
def _html(body) -> str:
    if isinstance(body, str):
        return body
    try:
        return zlib.decompress(body).decode("utf-8", "replace")
    except zlib.error:
        return body.decode("utf-8", "replace")


def nar_popularity(conn, rid: str, post_time: str | None) -> tuple[dict, str | None]:
    """({馬番: 人気}, 取得の時刻)。発走の 60 分前〜発走の間に取った最後の出馬表だけ(朝の予想オッズは使わない)。"""
    if conn is None or not post_time:
        return {}, None
    try:
        post = datetime.fromisoformat(post_time)
        lo = (post - LIVE_WINDOW).isoformat()
        row = conn.execute("SELECT fetched_at, body FROM nar_shutuba WHERE race_id=? AND fetched_at >= ? AND fetched_at < ?"
                           " ORDER BY fetched_at DESC LIMIT 1", (rid, lo, post_time)).fetchone()
    except (sqlite3.Error, ValueError):
        return {}, None
    if not row:
        return {}, None
    from keiba_ai import nar_shutuba_extra as ex
    parsed = ex.parse(_html(row[1]))
    odds = {n: v["odds"] for n, v in parsed.items() if v.get("odds")}
    return popularity(odds), row[0]


def nar_prev_pos4(conn, horse_ids: list[str], date: str, jra_runs: dict | None = None) -> dict:
    """{horse_id: 前走の4角の位置 or None}。前走 = 前日までの地方の最後の走(着順のある走)。通過順が無ければ None。
    地方の走が無い転入馬は、中央の通過順のある最後の走(phase97 と同じ)。jra_runs = nar_formation.load_jra の結果(先に 1 回だけ読む)。"""
    out: dict[str, float | None] = {}
    ids = [h for h in horse_ids if h]
    if conn is None or not ids:
        return out
    q = ",".join("?" * len(ids))
    last: dict[str, tuple] = {}
    for hid, d, rid, po in conn.execute(
            f"SELECT e.horse_id, r.date, e.race_id, e.passing_order FROM entries e JOIN races r USING(race_id)"
            f" WHERE e.horse_id IN ({q}) AND r.date < ? AND r.track_code != '65' AND e.finish_position IS NOT NULL"
            f" ORDER BY r.date, e.race_id", (*ids, date)):
        last[hid] = (d, rid, po)
    need_n = {v[1] for v in last.values()}
    n_of = {}
    if need_n:
        q2 = ",".join("?" * len(need_n))
        for rid, po in conn.execute(f"SELECT race_id, passing_order FROM entries WHERE race_id IN ({q2})", tuple(need_n)):
            if po and any(x.isdigit() for x in str(po).split("-")):
                n_of[rid] = n_of.get(rid, 0) + 1
    for hid, (_d, rid, po) in last.items():
        out[hid] = pace.corner_positions(po, n_of.get(rid, 0))[1] if po and n_of.get(rid, 0) > 1 else None
    for hid in (h for h in ids if h not in last):
        prior = [r for r in sorted((jra_runs or {}).get(hid, []), key=lambda r: r.date) if r.date < date]
        if prior:
            out[hid] = prior[-1].pos4
    return out


def load_jra_runs(rows: list[dict]) -> dict:
    """対象のレースの馬の中央の走(転入馬の前走用)。サイトを 1 回作る間に 1 回だけ。"""
    from keiba_ai import nar_formation as nf
    ids = {h.get("horse_id") for r in rows for h in r["horses"] if h.get("horse_id")}
    return nf.load_jra(ids) if ids else {}


def nar(r: dict, conn, jra_runs: dict | None = None) -> dict:
    """{"by_num": {馬番: [Signal]}, "info": {馬番: {...}}, "pop_at"}。"""
    act = [h for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]
    rank = (r.get("formation") or {}).get("rank3") or {}
    rank = {int(k): v for k, v in rank.items()}
    pop, pop_at = nar_popularity(conn, r["race_id"], r.get("post_time"))
    prev = nar_prev_pos4(conn, [h.get("horse_id") for h in act], r["race_date"], jra_runs)
    by_num, info = {}, {}
    for h in act:
        num = int(h["horse_number"])
        grp = pos_group(rank[num], len(rank)) if num in rank else None
        prev4 = prev.get(h.get("horse_id"))
        sigs = []
        if front_prev_hit(grp, pop.get(num), prev4):
            sigs.append(Signal("H070", "前に行く人気馬・前走も前 −", "−", FRONT))
        for a in h.get("lore_adj") or []:
            sigs.append(Signal("H044", f"{a.get('label', '経験則')}(補正済み)", "−" if (a.get("d_top3") or 0) < 0 else "+"))
        by_num[num] = sigs
        info[num] = {"num": num, "pop": pop.get(num), "grp": grp, "prev4": prev4, "top3": h.get("top3")}
    return {"by_num": by_num, "info": info, "pop_at": pop_at}


# ---- 表示 -----------------------------------------------------------------------------------
NEW_CODES = ("H069", "H070", "H003")  # 今までのサイトに無かった印だけタグを足す(ほかは今のタグのまま)


def tag_html(sigs: list[Signal] | None, esc) -> str:
    """新しい印のタグと、+ / − の数のまとめ。印が無ければ空。"""
    if not sigs:
        return ""
    tags = [f"<span class='tag warn' title='{esc(NOTE)}'>{esc(s.label)}(探索)</span>" for s in sigs if s.code in NEW_CODES]
    plus, minus = count(sigs)
    title = NOTE + "。当たった印: " + "、".join(s.label for s in sigs)
    summary = f"<span class='tag' title='{esc(title)}'>印 +{plus} −{minus}</span>"
    return " " + " ".join(tags + [summary])


# ---- 記録 -----------------------------------------------------------------------------------
def record(kind: str, race_id: str, date: str, post_time: str | None, predicted_at: str | None, horses: dict,
           sigs: dict, now: datetime | None = None, log_dir: Path = LOG_DIR, extra: dict | None = None) -> bool:
    """発走前なら 1 行を追記(同じレースで内容が前の行と同じなら書かない)。書いたら True。"""
    now = now or datetime.now().astimezone()
    if not post_time:
        return False
    try:
        post = datetime.fromisoformat(post_time)
    except ValueError:
        return False
    if post.tzinfo is None:
        post = post.replace(tzinfo=now.tzinfo)
    if now >= post:
        return False
    body = {"kind": kind, "race_id": race_id, "date": date, "post_time": post_time, "predicted_at": predicted_at,
            "horses": {str(k): {**v, "signals": [asdict(s) for s in sigs.get(k, [])]} for k, v in horses.items()},
            **(extra or {})}
    h = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    path = log_dir / f"{date[:7]}.jsonl"
    last = _last_hashes(path)
    if last.get((kind, race_id)) == h:
        return False
    log_dir.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**body, "built_at": now.isoformat(timespec="seconds"), "hash": h}, ensure_ascii=False) + "\n")
    last[(kind, race_id)] = h
    return True


_LAST: dict[Path, dict] = {}


def _last_hashes(path: Path) -> dict:
    """{(kind, race_id): 最後の行の hash}。ファイルごとに 1 回だけ読む(サイトを 1 回作る間)。"""
    if path not in _LAST:
        last = {}
        if path.exists():
            with path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        x = json.loads(line)
                    except ValueError:
                        continue
                    last[(x.get("kind"), x.get("race_id"))] = x.get("hash")
        _LAST[path] = last
    return _LAST[path]
