"""展開図の上がりやすい矢印(›››)と、今日のここまでの前残り・差し(reports/phase256_up_arrows_design.md 6 章)。表示だけ。

- 矢印: 馬ごとに、そのレースの前日までの近走 5 走の「4角の順位 ÷ 頭数 − 着順 ÷ 頭数」の和 ÷(走の数 + 1)。
  正の馬を大きい順に round(頭数/6) 頭ずつ ››› / ›› / ›(phase256_up_arrows.arrows と同じ)。数える走は ha.load_races と同じ
  (芝・ダート、新馬を除く、単勝オッズのある馬 5 頭以上)。
- 今日のここまで: phase254 の r(中央 3角 λ0.75・地方 4角 λ0)から普段の差を引き、同じ日・場・芝ダのこのレースより前の R で
  b = Σ /(数 + 2)。b > 0 = 差し寄り、b < 0 = 前残り。普段の差と境は config/corner_bias_live.json(build-config で 1 回だけ作る)。
- 予想・買い目・記録は変えない。DB は読むだけ(地方の結果ページの読み取りの控えを data/corner_live/ に書くだけ)。
- 使い方: python scripts/site_corner.py build-config(1 回だけ。既にあれば止まる)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import sys
import zlib
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

CONFIG = ROOT / "config" / "corner_bias_live.json"
MEMO_DIR = ROOT / "data" / "corner_live"
VERSION = "phase256-display-v1"
JST = timezone(timedelta(hours=9))
K_RUNS = 5  # 近走の数(phase256)
K_PRIOR = 2.0  # b の分母の足し(phase87・254 と同じ)
MIN_COURSE_N = 30  # 普段の差を使うコースの走の数の下限(今の内外の偏りと同じ)
P_CLIP = (0.05, 0.95)
VARIANT = {"jra": ("c3_0.75", 0.75), "nar": ("c4_0.0", 0.0)}  # phase254 の表示の版
MARK = {"3": "›››", "2": "››", "1": "›"}
ARROW_FILL = "#ffcf4a"
_CHUNK = 400


# ---- 矢印 ------------------------------------------------------------------------------------
def run_value(corner: int | None, finish: int | None, n: int) -> float | None:
    """1 走の「4角から詰めた分」(順位)。4角の順位が無い・0・中止(着順なし)は None。"""
    if corner is None or corner <= 0 or finish is None or n <= 0:
        return None
    return corner / n - finish / n


def score(vals: list[float]) -> float | None:
    v = list(vals)[-K_RUNS:]
    return sum(v) / (len(v) + 1) if v else None


def arrows(scores: dict[int, float | None], n: int) -> dict[int, str]:
    """値が正の馬を大きい順に k 頭ずつ 3・2・1。値が無い馬は none、正でない馬は 0(phase256_up_arrows.arrows と同じ)。"""
    k = max(1, round(n / 6))
    pos = sorted(((s, num) for num, s in scores.items() if s is not None and s > 0), key=lambda t: (-t[0], t[1]))
    out = {num: ("none" if s is None else "0") for num, s in scores.items()}
    for i, (_s, num) in enumerate(pos[:3 * k]):
        out[num] = str(3 - i // k)
    return out


def _last_corner(passing) -> int | None:
    parts = [p for p in str(passing or "").replace(" ", "").split("-") if p.isdigit()]
    return int(parts[-1]) if parts else None


def _third_corner(passing) -> int | None:
    parts = [p for p in str(passing or "").replace(" ", "").split("-") if p.isdigit()]
    return int(parts[-2]) if len(parts) >= 2 else None


def _chunks(xs: list, k: int = _CHUNK):
    for i in range(0, len(xs), k):
        yield xs[i:i + k]


def past_values(conn, horse_ids: list[str], before: str) -> dict[str, list[float]]:
    """馬ごとに、before より前の数える走の値を古い順に(ha.load_races と同じ絞り込み)。"""
    ids = sorted({h for h in horse_ids if h})
    runs = []
    for part in _chunks(ids):
        q = ("SELECT e.horse_id, r.date, e.race_id, e.passing_order, e.finish_position FROM entries e JOIN races r ON r.race_id = e.race_id "
             f"WHERE e.horse_id IN ({','.join('?' * len(part))}) AND r.date IS NOT NULL AND r.date < ? AND r.surface IN ('芝', 'ダート') "
             "AND COALESCE(r.conditions, '') NOT LIKE '%新馬%' AND COALESCE(r.race_name, '') NOT LIKE '%新馬%' "
             "AND e.win_odds > 0 AND e.horse_number IS NOT NULL AND e.horse_number != 0")
        runs += conn.execute(q, (*part, before)).fetchall()
    rids = sorted({x[2] for x in runs})
    size = {}
    for part in _chunks(rids):
        q = ("SELECT race_id, COUNT(*), COUNT(DISTINCT horse_id) FROM entries "
             f"WHERE race_id IN ({','.join('?' * len(part))}) AND win_odds > 0 AND horse_id IS NOT NULL AND horse_id != '' "
             "AND horse_number IS NOT NULL AND horse_number != 0 GROUP BY race_id")
        for rid, n, nd in conn.execute(q, part):
            size[rid] = n if (n >= 5 and n == nd) else 0
    out: dict[str, list[tuple]] = defaultdict(list)
    for hid, d, rid, passing, fin in runs:
        n = size.get(rid, 0)
        if n < 5:
            continue
        v = run_value(_last_corner(passing), int(fin) if fin is not None else None, n)
        if v is not None:
            out[hid].append((d, rid, v))
    return {h: [v for _d, _r, v in sorted(xs)] for h, xs in out.items()}


def race_arrows(horses: list[tuple[int, str | None]], vals: dict[str, list[float]]) -> dict[int, str]:
    """horses = [(馬番, horse_id)](走る馬だけ)→ {馬番: "3"/"2"/"1"/"0"/"none"}。"""
    sc = {int(num): (score(vals.get(hid) or []) if hid else None) for num, hid in horses}
    return arrows(sc, len(horses)) if horses else {}


# ---- 今日のここまでの前残り・差し ------------------------------------------------------------------
def weights(p: np.ndarray, lam: float) -> np.ndarray:
    pc = np.clip(np.asarray(p, float), *P_CLIP)
    return 1.0 / (pc * (1.0 - pc)) ** lam


def centered(values: list) -> np.ndarray | None:
    if not values or any(v is None for v in values):
        return None
    from keiba_ai import pace
    return np.array(pace._rank_norm(values)) - 0.5


def race_r(top3: list[bool], exp3: list[float], ranks: list, lam: float) -> float | None:
    """1 レースの前後の偏り r = Σ w·e·c / Σ w·c²(phase254)。3着内がちょうど 3 頭でない・位置が欠けるときは None。"""
    if sum(1 for t in top3 if t) != 3:
        return None
    c = centered(ranks)
    if c is None:
        return None
    p = np.asarray(exp3, float)
    e = np.asarray(top3, float) - p
    w = weights(p, lam)
    d = float((w * c * c).sum())
    return float((w * e * c).sum() / d) if d > 0 else 0.0


def load_config(path: Path = CONFIG) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def base_of(reg: dict, track, surface, distance) -> float:
    s, n = (reg.get("base") or {}).get(json.dumps([track, surface, distance], ensure_ascii=False), (0.0, 0))
    return s / n if n >= MIN_COURSE_N else 0.0


def b_day(prior_resid: list[float]) -> float | None:
    return sum(prior_resid) / (len(prior_resid) + K_PRIOR) if prior_resid else None


def lean(b: float | None, n: int, reg: dict) -> dict | None:
    """b → {"b", "n", "side"(前残り / 差し寄り / None), "level"(強め / 弱め / はっきりしない)}。前のレースが無ければ None。"""
    if b is None or n <= 0:
        return None
    a = abs(b)
    level = "強め" if a >= reg["cut_strong"] else "弱め" if a >= reg["cut_weak"] else "はっきりしない"
    side = None if level == "はっきりしない" or b == 0 else ("差し寄り" if b > 0 else "前残り")
    return {"b": round(b, 4), "n": n, "side": side, "level": level}


def _rec(rid, track, surface, distance, runners, ranks) -> dict:
    """runners = [(horse_id, 馬番, 着順, 単勝)] → 1 レースの材料(市場は後で)。"""
    return {"race_id": rid, "track": track, "surface": surface, "distance": distance, "R": int(rid[10:12]),
            "runners": runners, "ranks": ranks}


def _flat_ok(surface, conditions, name, direction, track, distance) -> bool:
    if surface not in ("芝", "ダート") or "新馬" in (conditions or "") or "新馬" in (name or ""):
        return False
    return not (direction == "直" or (track == "04" and surface == "芝" and distance == 1000))


def _runners(rows) -> list[tuple] | None:
    """entries の行 (horse_id, 馬番, 着順, 単勝) → 走った馬(ha.load_races と同じ)。5 頭未満・horse_id の重なりは None。"""
    rs = [(h, int(n), (int(f) if f is not None else None), float(o)) for h, n, f, o in rows if o and o > 0 and h and n]
    ids = [x[0] for x in rs]
    return rs if len(rs) >= 5 and len(set(ids)) == len(ids) else None


def day_recs_db(conn, date: str, region: str, pages: dict | None = None) -> list[dict]:
    """DB の結果(中央 keiba.db・地方 keiba_nar.db)からその日のレースの材料。位置は中央 3角・地方 4角の順位。
    中央で通過順が空の馬がいれば pages({race_id: 結果ページの html}、無ければ page_cache)の表から読む。"""
    import corner_gaps as cg
    from keiba_ai import nar

    out = []
    for rid, track, surface, dist, cond, name, direction in conn.execute(
            "SELECT race_id, track_code, surface, distance_m, conditions, race_name, direction FROM races WHERE date = ?", (date,)):
        if not _flat_ok(surface, cond, name, direction, track, dist) or (region == "nar" and (surface != "ダート" or track == "65")):
            continue
        rows = conn.execute("SELECT horse_id, horse_number, finish_position, win_odds, passing_order FROM entries WHERE race_id = ?",
                            (rid,)).fetchall()
        if not any(r[2] is not None for r in rows):
            continue  # 結果がまだ無い
        rs = _runners([r[:4] for r in rows])
        if rs is None:
            continue
        pas = {int(r[1]): r[4] for r in rows if r[1]}
        pick = _third_corner if region == "jra" else _last_corner
        ranks = {num: pick(pas.get(num)) for _h, num, _f, _o in rs}
        if any(v is None for v in ranks.values()):
            html = (pages or {}).get(rid)
            if html is None:
                url = (f"https://race.netkeiba.com/race/result.html?race_id={rid}" if region == "jra"
                       else f"https://nar.netkeiba.com/race/result.html?race_id={rid}")
                row = conn.execute("SELECT content FROM page_cache WHERE cache_key = ?", (url,)).fetchone()
                html = row[0] if row else None
            strs = cg.corner_strings(cg.table_rows(html or ""))
            k = 3 if region == "jra" else 4
            if k in strs:
                tb = nar.corner_ranks(strs[k])
                ranks = {num: tb.get(num) for num in ranks}
        out.append(_rec(rid, track, surface, dist, rs, ranks))
    return out


MEMO_V = 2  # 控えの形の版(変えたら読み直す)


def _parse_live(html: str, rid: str) -> dict:
    """地方の当日の結果ページ → 控えに残す材料(レースの条件・馬・コーナーの表記)。全部のレース(結果の図にも使う)。"""
    import corner_gaps as cg
    from keiba_ai import nar

    res = nar.parse_nar_race_result(html, rid)
    race = res["race"]
    strs = cg.corner_strings(cg.table_rows(html))
    return {"v": MEMO_V, "track": rid[4:6], "surface": race.get("surface"), "distance": race.get("distance_m"),
            "conditions": race.get("conditions"), "race_name": race.get("race_name"), "direction": race.get("direction"),
            "ents": [[e.get("horse_id"), e.get("horse_number"), e.get("finish_position"), e.get("win_odds"), e.get("margin"),
                      e.get("popularity"), e.get("post_position")] for e in res["entries"]],
            "strs": {str(k): v for k, v in strs.items()}}


REFETCH_SUB = "refetch"  # phase262: nar_bias_live が、コーナーの表が無かったレースの取り直したページを置く(<race_id>.html.gz)


def _refetched(rid: str, memo_dir: Path) -> bytes | None:
    """取り直したページ(gzip のまま)。無ければ None。"""
    try:
        return (memo_dir / REFETCH_SUB / f"{rid}.html.gz").read_bytes()
    except OSError:
        return None


def _live_parse(rid: str, blob: bytes, ref: bytes | None) -> dict:
    """取り直したページ(あれば)→ 最初に取ったページの順に読む。1 ページが読めなくても他のレースは出す。"""
    last: Exception | None = None
    for raw, un in ((ref, gzip.decompress), (blob, zlib.decompress)):
        if raw is None:
            continue
        try:
            return _parse_live(un(raw).decode("utf-8"), rid)
        except Exception as exc:  # noqa: BLE001
            last = exc
    return {"skip": f"読めない: {type(last).__name__}"}


def live_memo(conn, date: str, memo_dir: Path = MEMO_DIR) -> dict[str, dict]:
    """nar_live_results の確定のページの読み取り {race_id: 材料}。ページの sha256 ごとに控えに残し、読み直さない。
    取り直したページ(phase262)があるレースはそちらを読む(控えの鍵は取り直したファイルの sha256)。"""
    try:
        rows = conn.execute("SELECT race_id, sha256, html_zlib FROM nar_live_results WHERE date = ? AND status = 'confirmed'",
                            (date,)).fetchall()
    except sqlite3.OperationalError:
        return {}
    path = memo_dir / f"nar_{date}.json"
    try:
        memo = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        memo = {}
    changed = False
    for rid, sha, blob in rows:
        ref = _refetched(rid, memo_dir)
        key = sha if ref is None else "refetch:" + hashlib.sha256(ref).hexdigest()
        m = memo.get(rid)
        if m is None or m.get("sha") != key or (m.get("v") != MEMO_V and not m.get("skip")):
            m = {"sha": key, **_live_parse(rid, blob, ref)}
            memo[rid], changed = m, True
    if changed:
        try:
            memo_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return {rid: memo[rid] for rid, _s, _b in rows}


def _live_rec(rid: str, m: dict) -> dict | None:
    """控えの材料 → 前残り・差しの材料(地方のダート、ばんえい以外、新馬・直線を除く。4角の順位)。対象外は None。"""
    from keiba_ai import nar

    if m.get("skip") or not _flat_ok(m["surface"], m.get("conditions"), m.get("race_name"), m.get("direction"), m["track"],
                                     m["distance"]) or m["surface"] != "ダート" or m["track"] == "65":
        return None
    rs = _runners([tuple(e[:4]) for e in m["ents"]])
    if rs is None:
        return None
    s4 = (m.get("strs") or {}).get("4")
    tb = nar.corner_ranks(s4) if s4 else {}
    return _rec(rid, m["track"], m["surface"], m["distance"], rs, {num: tb.get(num) for _h, num, _f, _o in rs})


def day_recs_nar_live(conn, date: str, done: set[str], memo_dir: Path = MEMO_DIR, memo: dict | None = None) -> list[dict]:
    """nar_live_results の確定のページ(正式な取り込みが無いレースだけ)の前残り・差しの材料。"""
    memo = memo if memo is not None else live_memo(conn, date, memo_dir)
    out = []
    for rid in sorted(memo):
        if rid not in done:
            x = _live_rec(rid, memo[rid])
            if x is not None:
                out.append(x)
    return out


# ---- 結果の後の 3角 → 4角 → ゴール ------------------------------------------------------------------
MARGIN_WORD = {"ハナ": 0.1, "アタマ": 0.2, "クビ": 0.3}  # 馬身の目安
FRAC = {"1/4": 0.25, "1/2": 0.5, "3/4": 0.75}


def margin_len(s) -> float | None:
    """着差の表記 → 馬身の目安。「1.1/4」= 1と1/4、「大」= 12。読めなければ None。"""
    s = str(s or "").strip()
    if s in MARGIN_WORD:
        return MARGIN_WORD[s]
    if s == "同着":
        return 0.0
    if s in ("大", "大差"):
        return 12.0
    try:
        if "." in s and "/" in s:
            whole, frac = s.split(".", 1)
            return int(whole) + FRAC[frac]
        if s in FRAC:
            return FRAC[s]
        return float(s)
    except (ValueError, KeyError):
        return None


def fmt_len(x: float) -> str:
    v = round(x * 2) / 2
    return f"{v:g}"


def result_shape(strs: dict[int, str], ents: list[tuple], ranks_db: dict | None = None) -> dict | None:
    """コーナーの表記と結果 [(馬番, 着順, 着差, 人気, 枠, 単勝)] → 図と表の材料。3着内が 3 頭そろわなければ None。
    4角の表が無ければ ranks_db({3: {馬番: 順位}, 4: {...}}、DB の通過順)で順位だけ(馬身なし、図は描かない)。どちらも無ければ None。"""
    import corner_gaps as cg
    from keiba_ai import nar

    if 4 in strs:
        L = {k: cg.parse_gaps(strs[k])[0] for k in (3, 4) if k in strs}
        R = {k: nar.corner_ranks(strs[k]) for k in (3, 4) if k in strs}
    elif ranks_db and ranks_db.get(4):
        L, R = {}, {k: v for k, v in ranks_db.items() if v}
    else:
        return None
    ran = [e for e in ents if e[5] and e[5] > 0 or e[1] is not None]
    pops = {e[0]: (int(e[3]) if e[3] else None) for e in ran}
    if any(v is None for v in pops.values()):  # 人気が無ければ単勝の順
        odds = [(e[5], e[0]) for e in ran if e[5]]
        pops = {num: 1 + sum(1 for o2, _n in odds if o2 < o) for o, num in odds}
    top = sorted((e for e in ran if e[1] in (1, 2, 3)), key=lambda e: (e[1], e[0]))
    if len(top) < 3:
        return None
    n = max(len(R[4]), 1)
    k = max(1, round(n / 3))
    cum, words, tops = 0.0, [], []
    for e in top:
        num, fin, mg = e[0], e[1], e[2]
        if fin == 1:
            gl, gt = 0.0, "1着"
        else:
            m = margin_len(mg)
            if m is None or cum is None:
                cum, gl, gt = None, None, "—"
            else:
                cum += m
                words.append(str(mg).strip())
                gl = cum
                if str(mg).strip() in ("大", "大差"):
                    gt = "大差"
                elif all(w in MARGIN_WORD or w == "同着" for w in words):
                    gt = "同着" if words == ["同着"] else "+".join(words) + "差"
                else:
                    gt = f"約{fmt_len(cum)}馬身差"
        tops.append({"num": num, "fin": fin, "pop": pops.get(num), "frame": e[4],
                     "r3": R.get(3, {}).get(num), "l3": L.get(3, {}).get(num), "r4": R[4].get(num), "l4": L.get(4, {}).get(num),
                     "goal": gl, "goal_text": gt})
    front = sum(1 for t in tops if t["r4"] is not None and t["r4"] <= k)
    back = sum(1 for t in tops if t["r4"] is not None and t["r4"] > n - k)
    shape = "前残り" if front >= 2 and back == 0 else "差し・追い込み" if back >= 2 else "前と後ろが混ざった"
    fins = {e[0]: e[1] for e in ran}
    fallen = sorted((pops[num], num, fins.get(num)) for num, rk in R[4].items()
                    if rk <= k and pops.get(num) is not None and pops[num] <= 3 and (fins.get(num) is None or fins[num] > 3))
    return {"n": n, "k": k, "L": L, "frames": {e[0]: e[4] for e in ents}, "top": tops, "shape": shape, "front": front, "back": back,
            "fallen": [(num, pop, fin) for pop, num, fin in fallen]}


def result_inputs(conn, region: str, rid: str, memo: dict | None = None) -> tuple[dict[int, str], list[tuple], dict] | None:
    """結果のあるレースのコーナーの表記・馬・DB の通過順の順位。正式な結果(DB と page_cache の結果ページ)、
    無ければ地方の当日のページの控え。"""
    import corner_gaps as cg

    rows = conn.execute("SELECT horse_number, finish_position, margin, popularity, post_position, win_odds, passing_order FROM entries "
                        "WHERE race_id = ?", (rid,)).fetchall()
    m = (memo or {}).get(rid)
    live_strs = {int(k): v for k, v in (m.get("strs") or {}).items()} if (m and not m.get("skip")) else {}
    if any(r[1] is not None for r in rows):
        url = (f"https://race.netkeiba.com/race/result.html?race_id={rid}" if region == "jra"
               else f"https://nar.netkeiba.com/race/result.html?race_id={rid}")
        pg = conn.execute("SELECT content FROM page_cache WHERE cache_key = ?", (url,)).fetchone()
        strs = cg.corner_strings(cg.table_rows(pg[0])) if pg and pg[0] else {}
        rk = {3: {int(r[0]): v for r in rows if r[0] and (v := _third_corner(r[6])) is not None},
              4: {int(r[0]): v for r in rows if r[0] and (v := _last_corner(r[6])) is not None}}
        return (strs or live_strs), [(int(n), f, mg, p, pp, o) for n, f, mg, p, pp, o, _pas in rows if n], rk
    if m and not m.get("skip"):  # 表が空でも結果はある(「表がまだ載っていない」と出すため)
        return live_strs, [(int(e[1]), e[2], e[4], e[5], e[6], e[3]) for e in m["ents"] if e[1]], {}
    return None


def add_r(recs: list[dict], reg: dict) -> list[dict]:
    """材料に市場の見込み(固定の物)と r・普段の差を足す。"""
    import horse_aptitude as ha

    lam = VARIANT[reg["region"]][1]
    races = []
    for x in recs:
        rr = ha.RaceRec(x["race_id"], "", x["track"], x["surface"], x["distance"], None,
                        [ha.Runner(h, num, fin, None, None, None, odds) for h, num, fin, odds in x["runners"]])
        races.append(rr)
    if races:
        ha.market(races, fixed=reg["market"])
    for x, rr in zip(recs, races):
        x["r"] = race_r([y.top3 for y in rr.runners], [y.exp3 for y in rr.runners], [x["ranks"].get(y.number) for y in rr.runners], lam)
        x["base"] = base_of(reg, x["track"], x["surface"], x["distance"])
    return recs


def lean_for(recs: list[dict], track, surface, R: int, reg: dict) -> dict | None:
    prior = sorted((x["R"], x["r"] - x["base"], x["race_id"]) for x in recs
                   if x["track"] == track and x["surface"] == surface and x["R"] < R and x.get("r") is not None)
    out = lean(b_day([p[1] for p in prior]), len(prior), reg)
    if out is not None:
        out["races"] = [p[2] for p in prior]
    return out


WAKU = {1: ("#ffffff", "#222"), 2: ("#222222", "#fff"), 3: ("#e60012", "#fff"), 4: ("#0068b7", "#fff"),
        5: ("#f5d000", "#222"), 6: ("#009944", "#fff"), 7: ("#f39800", "#222"), 8: ("#e5609a", "#fff")}


def _pos_text(r, length) -> str:
    if r is None:
        return "—"
    if r == 1 or (length is not None and length == 0):
        return "先頭"
    return f"{r}番手" + (f" {fmt_len(length)}馬身" if length is not None else "")


def corner4_svg(sh: dict) -> str:
    """4角の位置の 1 段(11/10 ユーザーが見本の案 2 を選んだ。3 段を線でつなぐ図は見づらいのでやめた)。
    3着内の 3 頭は番号の丸と左に「1着」などの札、ほかの馬は小さな点。横は先頭からの馬身、縮尺は 3着内に合わせ後ろの馬は左端。"""
    W, H, LX, RX, y = 290, 86, 50, 274, 52  # 横幅を詰めてスマホで丸と札を大きく見せる
    L4 = sh["L"][4]
    tops = {t["num"]: t for t in sh["top"]}
    mx = max((v for num, v in L4.items() if num in tops), default=0)
    MAXL = min(max(8, int(mx) + 4), 30)
    sc = (RX - LX) / MAXL

    def X(v):
        return RX - min(v, MAXL) * sc
    out = [f"<svg viewBox='0 0 {W} {H}' role='img' aria-label='4角の位置' style='width:100%;max-width:640px;height:auto;"
           f"display:block;margin:0 auto;border-radius:8px;background:#1b2a35'>",
           f"<text x='{RX}' y='14' font-size='10' text-anchor='end' fill='#92a1ad'>先頭 →</text>"
           f"<text x='8' y='14' font-size='10' fill='#92a1ad'>4コーナー ← 先頭から {MAXL} 馬身</text>",
           f"<rect x='{LX - 40}' y='{y - 26}' width='{RX - LX + 52}' height='52' rx='6' fill='#4a3622'/>"]
    for num, v in L4.items():
        if num not in tops:
            out.append(f"<circle cx='{X(v):.1f}' cy='{y + ((num % 3) - 1) * 8:.1f}' r='3.5' fill='#c9d3da' opacity='0.55'/>")
    groups: list[list] = []
    # 近い 3着内の馬は縦に並べる。左の札(幅 22 + 丸)の分まで離れていない馬も並べる(11/10 ユーザー「1着の四角が被ってる」)
    for x, num in sorted(((X(v), num) for num, v in L4.items() if num in tops), reverse=True):
        if groups and groups[-1][-1][0] - x < 50:
            groups[-1].append((x, num))
        else:
            groups.append([(x, num)])
    for g in groups:
        for j, (x, num) in enumerate(g):
            cy = y + (j - (len(g) - 1) / 2) * 21
            t = tops[num]
            bg, fg = WAKU.get(int(t["frame"] or 0), ("#ffffff", "#222"))
            out.append(f"<rect x='{x - 36:.1f}' y='{cy - 8:.1f}' width='22' height='16' rx='3' fill='#ffcf4a'/>"
                       f"<text x='{x - 25:.1f}' y='{cy + 4:.1f}' font-size='10' font-weight='900' text-anchor='middle' fill='#2a2108'>{t['fin']}着</text>"
                       f"<circle cx='{x:.1f}' cy='{cy:.1f}' r='11.5' fill='none' stroke='#ffcf4a' stroke-width='2'/>"
                       f"<circle cx='{x:.1f}' cy='{cy:.1f}' r='9' fill='{bg}' stroke='#ffffff80'/>"
                       f"<text x='{x:.1f}' y='{cy + 3.6:.1f}' font-size='10' font-weight='800' text-anchor='middle' fill='{fg}'>{num}</text>")
    out.append("</svg>")
    return "".join(out)


def result_html(sh: dict | None, chip, esc) -> str:
    """結果の後の欄: 図・3着内の表・このレースの形の 1 行。材料が無ければ空。"""
    if not sh:
        return ""
    if sh.get("missing"):  # 結果はあるがコーナー通過順位の表が無い(何も出さないと不具合に見えるので一言)
        tail = ("地方の当日の結果ページは、確定の直後だと表がまだ載っていないことがある。翌日の正式な取り込みの後に出る。"
                if sh["missing"] == "live" else "")
        return ("<div class='card' style='padding:8px 12px;margin-top:10px'><h4 style='margin:2px 0 4px'>実際の位置</h4>"
                f"<p class='note' style='margin:0'>コーナー通過順位の表がまだ載っていないので出せない。{esc(tail)}</p></div>")
    # スマホの幅に収まるよう表でなく 1 頭 2 行(着・馬・人気 / 3角 → 4角 → ゴール)
    trs = "".join(f"<div style='padding:6px 4px;border-top:1px solid #ffffff12'>"
                  f"<div class='grp' style='margin:0'><b>{t['fin']}着</b>{chip(t['num'], t['frame'])}"
                  f"<span class='note'>{(str(t['pop']) + '番人気') if t['pop'] else '人気 —'}</span></div>"
                  f"<div class='note'>3角 {esc(_pos_text(t['r3'], t['l3']))} → 4角 {esc(_pos_text(t['r4'], t['l4']))}"
                  f" → {esc(t['goal_text'])}</div></div>" for t in sh["top"])
    why = {"前残り": "3着内の 2 頭以上が 4角で前の 1/3", "差し・追い込み": "3着内の 2 頭以上が 4角で後ろの 1/3",
           "前と後ろが混ざった": "3着内の 4角の位置がばらばら"}[sh["shape"]]
    fallen = "、".join(f"{_circ(num)} {pop}番人気 → {(str(fin) + '着') if fin else '着順なし'}" for num, pop, fin in sh["fallen"])
    fig = (corner4_svg(sh) if sh["L"].get(4) else
           "<p class='note' style='margin:0 4px'>このレースはコーナー通過順位の表が取れていないので、順位だけ(図は無し)。</p>")
    return ("<div class='card' style='padding:8px;margin-top:10px'><h4 style='margin:2px 4px 6px'>実際の位置(4角の図と 3着内の動き)</h4>"
            + fig
            + f"<div style='margin-top:6px'>{trs}</div>"
            + f"<p style='margin:6px 4px 0'><b>このレースの形</b>: {esc(sh['shape'])}<span class='note'>({esc(why)})</span></p>"
            + (f"<p style='margin:2px 4px 0'><b>4角で前にいた人気馬が下がった</b>: {esc(fallen)}</p>" if fallen else "")
            + "<p class='note' style='margin:4px 4px 0'>馬身はコーナー通過順位の表の記号と着差からの目安。図の点は 4着以下の馬(図より後ろの馬は左端)。</p></div>")


LONGSHOT_POP = 6  # 人気薄 = 単勝の人気が 6 番人気以下(開催日のページの例の馬)


def longshots(recs: list[dict], track, surface, side: str | None) -> list[tuple[int, int, int, int]]:
    """有利だった側(前残り = 前 1/3、差し寄り = 後ろ 1/3、位置は r と同じコーナー)から 3着内に来た人気薄。[(R, 馬番, 人気, 着順)]。"""
    if side not in ("前残り", "差し寄り"):
        return []
    out = []
    for x in recs:
        if x["track"] != track or x["surface"] != surface or x.get("r") is None:
            continue
        rs = x["runners"]
        n = len(rs)
        k = max(1, round(n / 3))
        for _h, num, fin, odds in rs:
            pop = 1 + sum(1 for y in rs if y[3] < odds)
            rk = x["ranks"].get(num)
            if fin is None or fin > 3 or pop < LONGSHOT_POP or rk is None:
                continue
            if (side == "前残り" and rk <= k) or (side == "差し寄り" and rk > n - k):
                out.append((x["R"], num, pop, fin))
    return sorted(out)


def day_summary(recs: list[dict], reg: dict) -> dict:
    """その日の場・芝ダごとの前残り・差し(その日の確定したレースの全部)と人気薄の例。{(場, 芝ダ): lean + longshots}。"""
    out = {}
    for t, s in sorted({(x["track"], x["surface"]) for x in recs if x.get("r") is not None}):
        ln = lean_for(recs, t, s, 99, reg)
        if ln is not None:
            ln["longshots"] = longshots(recs, t, s, ln["side"])
            out[(t, s)] = ln
    return out


def _circ(num: int) -> str:
    return chr(0x2460 + num - 1) if 1 <= num <= 20 else f"{num}番"


def day_lines_html(summary: dict | None, track, region: str, esc) -> str:
    """開催日のページの場の見出しの下の行(芝ダごと)。例「ダート いつもより 差し寄り・強め · 7 レースから」と人気薄の例。"""
    rows = []
    for s in ("芝", "ダート"):
        ln = (summary or {}).get((track, s))
        if not ln:
            continue
        if ln["side"] is None:
            pill = "<span class='bb none'>はっきりしない</span>"
        else:
            cls = ("back" if ln["side"] == "差し寄り" else "front") + (" strong" if ln["level"] == "強め" else "")
            pill = f"<span class='note'>いつもより</span><span class='bb {cls}'>{esc(ln['side'])}・{esc(ln['level'])}</span>"
        note = ("<span class='note'>地方では後のレースにも続きやすかった</span>"
                if region == "nar" and ln["level"] == "強め" and ln["side"] else "")
        rows.append(f"<div style='display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center'><b>{esc(s)}</b>{pill}"
                    f"<span class='note'>{int(ln['n'])} レースから</span>{note}</div>")
        ls = ln.get("longshots") or []
        if ls:
            how = "後ろから来た" if ln["side"] == "差し寄り" else "前で残った"
            ex = "、".join(f"{R}R {_circ(num)} {pop}番人気 {fin}着" for R, num, pop, fin in ls[:3])
            rows.append(f"<div class='note' style='margin:2px 0 0 0'>人気薄で{how}馬 {len(ls)} 頭({esc(ex)}{' など' if len(ls) > 3 else ''})</div>")
    if not rows:
        return ""
    return f"<div class='card lean-day' style='padding:8px 12px;margin:0 0 8px'>{''.join(rows)}</div>"


# ---- 表示の部品 ----------------------------------------------------------------------------------
def banner_html(ln: dict | None, region: str, today: bool, esc) -> str:
    """図の上の 1 行「今日のここまで 差し寄り・強め · 5 レースから」。前のレースが無ければ空。"""
    if not ln:
        return ""
    when = "今日のここまで" if today else "この日のこのレースの前まで"
    if ln["side"] is None:
        pill = "<span class='bb none'>はっきりしない</span>"
    else:
        cls = ("back" if ln["side"] == "差し寄り" else "front") + (" strong" if ln["level"] == "強め" else "")
        pill = f"<span class='bb {cls}'>{esc(ln['side'])}・{esc(ln['level'])}</span>"
    note = ("<span class='note'>地方では、この傾向がその日の後のレースにも続きやすかった</span>"
            if region == "nar" and ln["level"] == "強め" and ln["side"] else "")
    return (f"<div class='lean' style='display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;margin:0 0 6px'>"
            f"<span class='note'>{when}</span>{pill}<span class='note'>{int(ln['n'])} レースから</span>{note}</div>")


def arrows_line(arr: dict[int, str] | None, frames: dict, chip) -> str:
    """図の下の 1 行「上がりやすい: ⑥››› ④›› …」と注記。矢印の馬がいなければ空。"""
    hs = sorted(((int(lv), num) for num, lv in (arr or {}).items() if lv in MARK), key=lambda t: (-t[0], t[1]))
    if not hs:
        return ""
    items = " ".join(f"<span style='white-space:nowrap'>{chip(num, frames.get(num))}"
                     f"<b style='color:{ARROW_FILL};letter-spacing:-2px;margin-left:1px'>{MARK[str(lv)]}</b></span>" for lv, num in hs)
    return (f"<div style='margin-top:6px'><span class='note'>上がりやすい:</span> {items}"
            "<p class='note' style='margin:4px 0 0'>近走で 4角から着順を上げてきた馬(› が多いほど)。見込みより少し来やすい程度で、"
            "複勝の回収率は他の馬と同じ。</p></div>")


# ---- 日ごとにまとめて計算する ---------------------------------------------------------------------
def attach(rows: list[dict], conn, region: str, today: str, get, *, days: int = 7, cfg: dict | None = None,
           memo_dir: Path = MEMO_DIR) -> None:
    """rows の各レースに row["up_arrows"](馬番 → 段)と row["lean"](今日のここまで)、row["lean_day"](その日の場・芝ダごと、
    同じ日の行は同じ物)を付ける。作れなくてもサイトは作る。
    get(row) → {"date", "track", "surface", "R", "horses": [(馬番, horse_id)]} または None(対象外)。"""
    for row in rows:
        row["up_arrows"], row["lean"], row["lean_day"], row["result_shape"] = None, None, None, None
    if conn is None:
        return
    cfg = cfg if cfg is not None else load_config()
    reg = ((cfg or {}).get("regions") or {}).get(region)
    if reg is not None:
        reg = {**reg, "region": region}
    lo = (datetime.fromisoformat(today) - timedelta(days=days)).date().isoformat()
    by_date: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    for row in rows:
        try:
            g = get(row)
        except Exception:  # noqa: BLE001
            g = None
        if g and g.get("date") and g["date"] != "日付不明" and g["date"] >= lo:
            by_date[g["date"]].append((row, g))
    for d, items in by_date.items():
        try:
            vals = past_values(conn, [h for _r, g in items for _n, h in g["horses"]], d)
            for row, g in items:
                row["up_arrows"] = race_arrows(g["horses"], vals)
        except (sqlite3.Error, ValueError, KeyError, TypeError):
            pass
        memo = None
        try:
            memo = live_memo(conn, d, memo_dir) if region == "nar" else {}
            for row, g in items:
                if g.get("race_id"):
                    inp = result_inputs(conn, region, g["race_id"], memo)
                    sh = result_shape(*inp) if inp else None
                    if sh is None and inp and 4 not in inp[0] and not (inp[2] or {}).get(4) \
                            and sum(1 for e in inp[1] if e[1] in (1, 2, 3)) >= 3:
                        sh = {"missing": "live" if (region == "nar" and not inp[2]) else "table"}  # 結果はあるが表が無い
                    row["result_shape"] = sh
        except (sqlite3.Error, ValueError, KeyError, TypeError, IndexError):
            pass
        if reg is None:
            continue
        try:
            recs = day_recs_db(conn, d, region)
            if region == "nar":
                recs += day_recs_nar_live(conn, d, {x["race_id"] for x in recs}, memo_dir, memo)
            add_r(recs, reg)
            summary = day_summary(recs, reg)
            for row, g in items:
                row["lean_day"] = summary
                if g.get("surface") in ("芝", "ダート") and not (region == "nar" and g["surface"] != "ダート"):
                    row["lean"] = lean_for(recs, g["track"], g["surface"], int(g["R"]), reg)
        except (sqlite3.Error, ValueError, KeyError, TypeError, ImportError):
            pass


# ---- 普段の差と境を 1 回だけ作る -------------------------------------------------------------------
def region_summary(rs: list[dict], variant: str, check: tuple[str, str]) -> dict:
    """phase254 の build の行 → 普段の差(期間の全部)と、確かめる期間の |b|(普段の差は過去だけ)の 50%・75% の点。"""
    sums, ns = defaultdict(float), defaultdict(int)
    by_day = defaultdict(list)
    cur, buf = None, []
    for x in sorted(rs, key=lambda x: (x["date"], x["race_id"])):
        if x["date"] != cur:
            for k, v in buf:
                sums[k] += v
                ns[k] += 1
            buf, cur = [], x["date"]
        r = x["r"].get(variant)
        if r is None:
            continue
        k = (x["track"], x["surface"], x["distance"])
        base = sums[k] / ns[k] if ns[k] >= MIN_COURSE_N else 0.0
        by_day[(x["date"], x["track"], x["surface"])].append((x["R"], r - base))
        buf.append((k, r))
    for k, v in buf:
        sums[k] += v
        ns[k] += 1
    bs = []
    for (d, _t, _s), grp in by_day.items():
        if not (check[0] <= d <= check[1]):
            continue
        for R, _res in grp:
            b = b_day([res for R2, res in grp if R2 < R])
            if b is not None:
                bs.append(abs(b))
    return {"variant": variant, "check": list(check), "n_b": len(bs),
            "cut_weak": float(np.quantile(bs, 0.5)), "cut_strong": float(np.quantile(bs, 0.75)),
            "base": {json.dumps([t, s, dd], ensure_ascii=False): [sums[(t, s, dd)], ns[(t, s, dd)]] for (t, s, dd) in ns}}


def build_config(path: Path = CONFIG) -> dict:
    if path.exists():
        raise RuntimeError(f"{path} が既にあります(固定の値は 1 回だけ作る)")
    import horse_aptitude as ha
    import market_lore_check as ml
    import nar_bias_check as nbc
    import phase254_corner_bias as p254
    import track_bias_check as tb

    out = {"version": VERSION, "made_at": datetime.now(JST).isoformat(timespec="seconds"), "min_course_n": MIN_COURSE_N,
           "k": K_PRIOR, "note": "表示の目安の固定の値(phase256 6 章)。普段の差は期間の全部、境は確かめる期間の |b|(普段の差は過去だけ)",
           "regions": {}}
    jmk = tb._market(tb.P37_MARKET, "market")
    conn, races, _mk = ml.prepare(p254.JRA_PERIOD[1], fixed_market=jmk)
    dirs, _c = tb.load_meta(conn)
    rs, _chk = p254.build(races, p254.JRA_PERIOD, dirs, p254.passing(conn, p254.JRA_PERIOD), {})
    out["regions"]["jra"] = {**region_summary(rs, VARIANT["jra"][0], p254.JRA_CHECK), "period": list(p254.JRA_PERIOD),
                             "market": jmk, "market_src": "reports/phase37_logs/dev.json"}
    nmk = nbc.display_stage().get("market")
    if not nmk:
        raise RuntimeError("地方の市場の固定の値(reports/phase52_logs/dev.json)が無い")
    conn, races, dirs, _c = nbc.load(p254.NAR_PERIOD[1])
    ha.market(races, fixed=nmk)
    rs, _chk = p254.build(races, p254.NAR_PERIOD, dirs, p254.passing(conn, p254.NAR_PERIOD), {})
    out["regions"]["nar"] = {**region_summary(rs, VARIANT["nar"][0], p254.NAR_CHECK), "period": list(p254.NAR_PERIOD),
                             "market": nmk, "market_src": "reports/phase52_logs/dev.json"}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    if argv[:1] == ["build-config"]:
        cfg = build_config()
        print(json.dumps({k: {x: v[x] for x in ("variant", "n_b", "cut_weak", "cut_strong")} | {"courses": len(v["base"])}
                          for k, v in cfg["regions"].items()}, ensure_ascii=False, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
