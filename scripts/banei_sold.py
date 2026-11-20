"""phase245 ばんえいの大きく売れた馬・ずっと 1 倍台の馬の前向きの記録(記述、設計 reports/phase245_banei_sold_design.md)。

  uv run python scripts/banei_sold.py counts   件数だけ(着順・払戻は読まない)
  uv run python scripts/banei_sold.py report   大きく売れた馬(結果つき)が 50・100 頭に届いたときだけ表を作る

読むのは phase208 の記録 data/banei_odds/banei_odds.db(mode=ro ですぐメモリへ写す)と keiba_nar.db(mode=ro)だけ。
書くのは report の data/banei_sold/report_runs.jsonl と reports/phase245_logs/report_<look>.json だけ。
版の守り(phase316、設計 reports/phase316_banei_sold_guard_design.md): 数えに効く 6 つのファイルを台帳の登録の行と照らす。
合わなければ counts は guard に出し、report は結果を開く前に止まる(logs/banei_sold/guard_misses.jsonl に跡)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from keiba_ai import results_rules as rr  # noqa: E402

CONFIG = ROOT / "config" / "banei_sold.json"
ODDS_DB = ROOT / "data" / "banei_odds" / "banei_odds.db"
NAR_DB = ROOT / "keiba_nar.db"
BASE = ROOT / "data" / "banei_sold"
LOGS = ROOT / "reports" / "phase245_logs"
JST = timezone(timedelta(hours=9))

# phase316 版の守り。照らす相手は生のバイトの sha256、登録は台帳 6 章の印の付いた最後の行。
GUARDED = ("config/banei_sold.json", "scripts/banei_sold.py", "scripts/banei_odds.py",
           "src/keiba_ai/nar.py", "src/keiba_ai/nar_shutuba_extra.py", "src/keiba_ai/results_rules.py")
LEDGER = ROOT / "reports" / "oos_ledger.md"
GUARD_MARK = "phase316 ばんえいの記録の版の行"
GUARD_MISSES = ROOT / "logs" / "banei_sold" / "guard_misses.jsonl"


def _guard_row(ledger: Path) -> tuple[str, dict[str, str]] | None:
    """台帳の登録の行の最後の 1 つ(日付, {パス: sha})。印があっても 6 つの sha がそろわない行は数えない。"""
    found = None
    for line in Path(ledger).read_text(encoding="utf-8").splitlines():
        if GUARD_MARK not in line:
            continue
        shas = {}
        for p in GUARDED:
            m = re.search(r"(?<![\w/.])" + re.escape(p) + r"`?\s+([0-9a-f]{64})(?![0-9a-f])", line)
            if m:
                shas[p] = m.group(1)
        if len(shas) == len(GUARDED):
            found = (line.strip().strip("|").split("|")[0].strip(), shas)
    return found


def check_guard(ledger: Path | None = None, root: Path = ROOT) -> dict:
    """今の 6 つと登録の行を照らす。{"ok", "row_date", "diff": [{"path", "now", "registered"}], "why"}。例外は出さない。"""
    try:
        row = _guard_row(ledger or LEDGER)
    except (OSError, UnicodeDecodeError) as e:
        return {"ok": False, "row_date": None, "diff": [], "why": f"台帳が読めない: {type(e).__name__}"}
    if row is None:
        return {"ok": False, "row_date": None, "diff": [], "why": "台帳に登録の行が無い"}
    diff = []
    for p in GUARDED:
        try:
            now = hashlib.sha256((Path(root) / p).read_bytes()).hexdigest()
        except OSError:
            now = None
        if now != row[1][p]:
            diff.append({"path": p, "now": now, "registered": row[1][p]})
    return {"ok": not diff, "row_date": row[0], "diff": diff, "why": None if not diff else "登録の行と違うファイルがある"}


def guard_misses(misses: Path | None = None) -> int:
    """合わなかった日の跡の行数。読めないときは 1(あるものとして止める)。"""
    p = Path(misses or GUARD_MISSES)
    if not p.exists():
        return 0
    try:
        return sum(1 for x in p.read_text(encoding="utf-8").splitlines() if x.strip())
    except (OSError, UnicodeDecodeError):
        return 1


def guard_status(ledger: Path | None = None, misses: Path | None = None) -> dict:
    """版の守りの結果と跡の行数。設定と DB を読む前に呼ぶ(読みが落ちた日も、呼び元が跡を残せるように)。"""
    return {**check_guard(ledger), "misses": guard_misses(misses)}


def note_guard_miss(guard: dict, misses: Path | None = None, now=lambda: datetime.now(JST)) -> None:
    """合わなかった観測を 1 行残す(時刻・違うファイルと sha)。直して戻しても report が気づけるようにする。"""
    p = Path(misses or GUARD_MISSES)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fp:
        fp.write(json.dumps({"at": now().isoformat(timespec="seconds"), "why": guard.get("why"),
                             "row_date": guard.get("row_date"), "diff": guard.get("diff", [])}, ensure_ascii=False) + "\n")


def load_config(path: Path = CONFIG) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def open_snapshot(path: Path) -> sqlite3.Connection:
    """記録の DB を mode=ro で開き、すぐメモリへ写して閉じる(launcher の書き込みとぶつかる時間を短くする)。"""
    src = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        mem = sqlite3.connect(":memory:")
        src.backup(mem)
    finally:
        src.close()
    return mem


def rid_date(rid: str) -> str:
    return f"{rid[:4]}-{rid[6:8]}-{rid[8:10]}"


def minutes_before(rid: str, post_hhmm: str, fetched_at: str) -> float | None:
    """発走(race_id の日付 + ページの発走時刻、JST)の何分前に取ったか。読めなければ None。"""
    try:
        h, m = str(post_hhmm).split(":")
        post = datetime.fromisoformat(rid_date(rid)).replace(hour=int(h), minute=int(m), tzinfo=JST)
        f = datetime.fromisoformat(fetched_at)
    except (ValueError, TypeError):
        return None
    if f.tzinfo is None:
        f = f.replace(tzinfo=JST)
    return (post - f).total_seconds() / 60


def market_top3(odds: dict[int, float]) -> dict[int, float]:
    """単勝オッズ → 3着内の見込み(1/オッズを合計 1 にそろえ、Harville)。scripts/site_banei.market_top3 と同じ(テストで照合)。"""
    q = {n: 1.0 / o for n, o in odds.items() if o and o > 0}
    s = sum(q.values())
    if not s:
        return {}
    p = {n: v / s for n, v in q.items()}
    out = {n: 0.0 for n in p}
    ns = list(p)
    for i in ns:
        out[i] += p[i]
        ri = 1 - p[i]
        for j in ns:
            if j == i or ri <= 0:
                continue
            pij = p[i] * p[j] / ri
            out[j] += pij
            rij = ri - p[j]
            for k in ns:
                if k in (i, j) or rij <= 0:
                    continue
                out[k] += pij * p[k] / rij
    return out


def band_of(x: float, bands) -> str:
    for lo, hi in bands:
        if x >= lo and (hi is None or x < hi):
            return f"{lo}-{hi if hi is not None else ''}"
    return "?"


def race_views(conn: sqlite3.Connection, cfg: dict) -> dict[str, dict]:
    """{race_id: {"valid", "why", "horses"}}。範囲は帯広・count_from 以降。"""
    by: dict[str, list] = {}
    for sid, rid, label, at, post in conn.execute("SELECT id, race_id, label, fetched_at, page_post_time FROM snap ORDER BY id"):
        if rid[4:6] != cfg["track_code"] or rid_date(rid) < cfg["count_from"]:
            continue
        by.setdefault(rid, []).append({"id": sid, "label": label, "at": at, "post": post})
    out: dict[str, dict] = {}
    for rid, ss in sorted(by.items()):
        def bad(why: str) -> None:
            out[rid] = {"valid": False, "why": why, "horses": []}

        m5s = [s for s in ss if s["label"] == "m5"]
        if not m5s:
            bad("5分前なし")
            continue
        post = m5s[-1]["post"]
        last = {}
        for s in ss:
            if s["post"] == post:
                last[s["label"]] = s  # 同じ発走時刻の中で id の最後
        if "m60" not in last:
            bad("60分前なし(同じ発走時刻)")
            continue
        w60, w5 = cfg["window_min"]["m60"], cfg["window_min"]["m5"]
        mb60 = minutes_before(rid, post, last["m60"]["at"])
        mb5 = minutes_before(rid, post, last["m5"]["at"])
        if mb60 is None or not (w60[0] <= mb60 <= w60[1]):
            bad("60分前の時刻が窓の外")
            continue
        if mb5 is None or not (w5[0] <= mb5 <= w5[1]):
            bad("5分前の時刻が窓の外")
            continue
        odds: dict[str, dict[int, tuple]] = {}
        for lab, s in last.items():
            odds[lab] = {n: (o, sc) for n, o, sc in conn.execute(
                "SELECT horse_number, win_odds, scratched FROM snap_win WHERE snap_id=?", (s["id"],))}
        o5 = {n: o for n, (o, sc) in odds["m5"].items() if not sc and o and o > 0}
        mt = market_top3(o5)
        horses = []
        for n, x5 in sorted(o5.items()):
            x60, sc60 = odds["m60"].get(n, (None, None))
            if not x60 or x60 <= 0:
                continue
            # K: keep_required(60 分前と 5 分前)は必ず要る。途中の時点は記録(snap)が無ければ飛ばし、
            # 記録はあるのにその馬の単勝が無ければ K にしない。朝は予想オッズのことがあるので見ない。
            seq = {lab: odds[lab].get(n, (None, None))[0] for lab in cfg["keep_labels"] if lab in odds}
            keep = (all(lab in seq for lab in cfg["keep_required"])
                    and all(v is not None and v < cfg["keep_odds_below"] for v in seq.values()))
            ratio = x5 / x60
            horses.append({"race_id": rid, "num": n, "o60": x60, "o5": x5, "ratio": ratio,
                           "pop5": 1 + sum(1 for v in o5.values() if v < x5), "band": band_of(x5, cfg["bands"]),
                           "mtop3": mt.get(n, 0.0), "sold": ratio <= cfg["sold_ratio_max"], "keep": keep})
        if not horses:
            bad("馬なし")
            continue
        out[rid] = {"valid": True, "why": None, "horses": horses}
    return out


def _have_results(nar: sqlite3.Connection, rids: list[str]) -> set[str]:
    """正式な結果の有無だけ(payouts の行があるレース)。着順は読まない。"""
    if not rids:
        return set()
    q = ",".join("?" * len(rids))
    return {r[0] for r in nar.execute(f"SELECT DISTINCT race_id FROM payouts WHERE race_id IN ({q})", rids)}


def _open_nar(path: Path) -> sqlite3.Connection | None:
    if not Path(path).exists():
        return None
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=5)


def counts(cfg: dict | None = None, odds_db: Path = ODDS_DB, nar_db: Path = NAR_DB,
           ledger: Path | None = None, misses: Path | None = None, guard: dict | None = None) -> dict:
    """件数だけ(着順・払戻は読まない)。guard は版の守りの結果で、合わなくても数は出す(例外は出さない)。
    guard は設定と DB より先に照らす。呼び元は guard_status() を先に呼んで跡を残し、その結果を渡す。"""
    guard = guard if guard is not None else guard_status(ledger, misses)
    cfg = cfg or load_config()
    conn = open_snapshot(odds_db)
    try:
        views = race_views(conn, cfg)
    finally:
        conn.close()
    why: dict[str, int] = {}
    for v in views.values():
        if not v["valid"]:
            why[v["why"]] = why.get(v["why"], 0) + 1
    hs = [h for v in views.values() for h in v["horses"]]
    nar = _open_nar(nar_db)
    try:
        have = _have_results(nar, sorted({h["race_id"] for h in hs})) if nar else set()
    finally:
        if nar:
            nar.close()
    return {"count_from": cfg["count_from"], "days": sorted({rid_date(r) for r in views}), "races": len(views),
            "valid_races": sum(1 for v in views.values() if v["valid"]), "missing": why,
            "sold": sum(h["sold"] for h in hs), "keep": sum(h["keep"] for h in hs), "compare": sum(not h["sold"] for h in hs),
            "sold_with_results": sum(1 for h in hs if h["sold"] and h["race_id"] in have),
            "keep_with_results": sum(1 for h in hs if h["keep"] and h["race_id"] in have),
            "races_with_results": len({h["race_id"] for h in hs if h["race_id"] in have}), "looks": cfg["looks"],
            "guard": guard}


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def _agg(rows: list[dict]) -> dict:
    n = len(rows)
    t3 = sum(r["top3"] for r in rows)
    return {"n": n, "win": sum(r["finish"] == 1 for r in rows), "top3": t3, "top3_rate": round(t3 / n, 4) if n else None,
            "exp_a": round(sum(r["mtop3"] for r in rows), 2),
            "win_roi": round(sum(r["win_pay"] for r in rows) / n, 1) if n else None,
            "place_roi": round(sum(r["place_pay"] for r in rows) / n, 1) if n else None}


def _exp_b(group: list[dict], compare: list[dict]) -> float | None:
    """比べの馬の 5 分前の帯ごとの 3着内の率を、group の帯の頭数に当てた合計。比べの無い帯があれば None。"""
    rate: dict[str, list[int]] = {}
    for r in compare:
        a = rate.setdefault(r["band"], [0, 0])
        a[0] += r["top3"]
        a[1] += 1
    tot = 0.0
    for r in group:
        a = rate.get(r["band"])
        if not a or not a[1]:
            return None
        tot += a[0] / a[1]
    return round(tot, 2)


def report(cfg: dict | None = None, odds_db: Path = ODDS_DB, nar_db: Path = NAR_DB, base: Path = BASE, logs: Path = LOGS,
           now=lambda: datetime.now(JST), ledger: Path | None = None, misses: Path | None = None) -> dict:
    """結果つきの大きく売れた馬が looks に届いたときだけ表を作り、実行を記録する。届かなければ頭数だけ。"""
    guard = guard_status(ledger, misses)
    if not guard["ok"] or guard["misses"]:  # 結果を開く前に止める(look を使わない)
        return {"ran": False, "stopped": guard["why"] or "合わなかった日の跡がある(guard_misses)", "guard": guard}
    cfg = cfg or load_config()
    conn = open_snapshot(odds_db)
    try:
        views = race_views(conn, cfg)
    finally:
        conn.close()
    hs = [h for v in views.values() for h in v["horses"]]
    runs_p = Path(base) / "report_runs.jsonl"
    runs = [json.loads(x) for x in runs_p.read_text(encoding="utf-8").splitlines() if x.strip()] if runs_p.exists() else []
    done = {r["look"] for r in runs}
    if not hs or not Path(nar_db).exists():
        return {"ran": False, "sold_with_results": 0, "looks_done": sorted(done)}
    nar = _open_nar(nar_db)
    try:
        rids = sorted({h["race_id"] for h in hs})
        have = _have_results(nar, rids)
        n_sold = sum(1 for h in hs if h["sold"] and h["race_id"] in have)
        look = next((k for k in cfg["looks"] if k not in done and n_sold >= k), None)
        if look is None:
            return {"ran": False, "sold_with_results": n_sold, "looks_done": sorted(done)}
        q = ",".join("?" * len(rids))
        fin = {(rid, n): (f, o) for rid, n, f, o in nar.execute(
            f"SELECT race_id, horse_number, finish_position, win_odds FROM entries WHERE race_id IN ({q})", rids)}
        pays: dict = {}
        for rid, bt, c, y in nar.execute(f"SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE race_id IN ({q}) "
                                         "AND bet_type IN ('単勝','複勝')", rids):
            if str(c).strip().isdigit():
                pays[(rid, bt, int(c))] = pays.get((rid, bt, int(c)), 0) + (y or 0)
    finally:
        nar.close()
    rows, scratched = [], 0
    for h in hs:
        if h["race_id"] not in have:
            continue
        f, o = fin.get((h["race_id"], h["num"]), (None, None))
        if rr.is_scratched(f, o):
            scratched += 1
            continue  # 取消・除外は数えない。競走中止(着順なし・確定の単勝あり)は外れ
        top3 = f is not None and f <= 3
        rows.append({**h, "finish": f, "top3": int(top3),
                     "win_pay": pays.get((h["race_id"], "単勝", h["num"]), 0) if f == 1 else 0,
                     "place_pay": pays.get((h["race_id"], "複勝", h["num"]), 0) if top3 else 0})
    prev = max((r for r in runs if r.get("last_race_id")), key=lambda r: r["look"], default=None)
    out = {"look": look, "at": now().isoformat(timespec="seconds"), "sold_with_results": n_sold, "scratched_excluded": scratched,
           "days": sorted({rid_date(r["race_id"]) for r in rows}), "races": len({r["race_id"] for r in rows}),
           **_tables(rows, cfg),
           "note": "回収率は 1 点 100 円あたりの払戻の円(確定の払戻)。主な見込みは exp_b(比べの馬の 5 分前の単勝の帯ごとの 3着内の率)、"
                   "exp_a(5 分前の単勝の Harville)は参考(人気薄の 3着内を低く見る)。検定はしない(記述)。"
                   "50〜100 頭は高配当の数頭で回収率が大きく変わる"}
    if prev:
        after = [r for r in rows if r["race_id"] > prev["last_race_id"]]
        out["after_prev_look"] = {"prev_look": prev["look"], "prev_last_race_id": prev["last_race_id"],
                                  "races": len({r["race_id"] for r in after}), **_tables(after, cfg)}
    last_rid = max(r["race_id"] for r in rows)
    Path(logs).mkdir(parents=True, exist_ok=True)
    (Path(logs) / f"report_{look}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    Path(base).mkdir(parents=True, exist_ok=True)
    with open(runs_p, "a", encoding="utf-8") as fp:
        fp.write(json.dumps({"look": look, "at": out["at"], "sold_with_results": n_sold, "last_race_id": last_rid,
                             "file": f"reports/phase245_logs/report_{look}.json"}, ensure_ascii=False) + "\n")
    return {"ran": True, **out}


def _tables(rows: list[dict], cfg: dict) -> dict:
    """群ごとの表と、5 分前の単勝の帯ごとの S・C の頭数と 3着内。"""
    S = [r for r in rows if r["sold"]]
    C = [r for r in rows if not r["sold"]]
    K = [r for r in rows if r["keep"]]
    KC = [r for r in rows if r["o5"] < cfg["keep_odds_below"] and not r["keep"]]
    groups = {
        "S 大きく売れた馬": S,
        f"S うち 60分前 {cfg['m60_split']:g} 倍以上": [r for r in S if r["o60"] >= cfg["m60_split"]],
        f"S うち 60分前 {cfg['m60_split']:g} 倍未満": [r for r in S if r["o60"] < cfg["m60_split"]],
        f"S うち 5分前 {cfg['pop_split']} 番人気以内": [r for r in S if r["pop5"] <= cfg["pop_split"]],
        f"S うち 5分前 {cfg['pop_split'] + 1} 番人気以下": [r for r in S if r["pop5"] > cfg["pop_split"]],
        "C 比べ(S でない馬)": C,
        "K ずっと 1 倍台": K,
        "K の比べ(5分前 1 倍台で K でない馬)": KC,
    }
    table = {}
    for name, g in groups.items():
        a = _agg(g)
        if name.startswith("S"):
            a["exp_b"] = _exp_b(g, C)
            a["top3_ci95"] = wilson(a["top3"], a["n"])
        elif name.startswith("K ずっと"):
            a["exp_b"] = round(len(K) * sum(r["top3"] for r in KC) / len(KC), 2) if KC else None
            a["top3_ci95"] = wilson(a["top3"], a["n"])
        table[name] = a
    bands = {}
    for r in rows:
        b = bands.setdefault(r["band"], {"S_n": 0, "S_top3": 0, "C_n": 0, "C_top3": 0})
        k = "S" if r["sold"] else "C"
        b[f"{k}_n"] += 1
        b[f"{k}_top3"] += r["top3"]
    return {"table": table, "bands_5min": bands}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase245 ばんえいの大きく売れた馬・ずっと 1 倍台の馬の前向きの記録")
    ap.add_argument("cmd", choices=("counts", "report"))
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    if a.cmd == "counts":
        g = guard_status()
        if not g["ok"]:  # 設定と DB を読む前に跡を残す(読みが落ちた日も、直して戻した後の report が気づける)
            note_guard_miss(g)
        res = counts(guard=g)
    else:
        res = report()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 1 if "stopped" in res else 0


if __name__ == "__main__":
    raise SystemExit(main())
