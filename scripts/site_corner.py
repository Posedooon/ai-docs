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


def _parse_live(html: str, rid: str) -> dict | None:
    """地方の当日の結果ページ → 控えに残す材料(馬・4角の順位)。対象外は {"skip": 理由}。"""
    import corner_gaps as cg
    from keiba_ai import nar

    res = nar.parse_nar_race_result(html, rid)
    race = res["race"]
    surface, track, dist = race.get("surface"), rid[4:6], race.get("distance_m")
    if not _flat_ok(surface, race.get("conditions"), race.get("race_name"), race.get("direction"), track, dist) \
            or surface != "ダート" or track == "65":
        return {"skip": "対象外"}
    rs = _runners([(e.get("horse_id"), e.get("horse_number"), e.get("finish_position"), e.get("win_odds")) for e in res["entries"]])
    if rs is None:
        return {"skip": "5頭未満など"}
    strs = cg.corner_strings(cg.table_rows(html))
    tb = nar.corner_ranks(strs[4]) if 4 in strs else {}
    return {"track": track, "surface": surface, "distance": dist, "runners": [list(x) for x in rs],
            "ranks": {str(num): tb.get(num) for _h, num, _f, _o in rs}}


def day_recs_nar_live(conn, date: str, done: set[str], memo_dir: Path = MEMO_DIR) -> list[dict]:
    """nar_live_results の確定のページ(正式な取り込みが無いレースだけ)。読み取りはページの sha256 ごとに控えに残す。"""
    try:
        rows = conn.execute("SELECT race_id, sha256, html_zlib FROM nar_live_results WHERE date = ? AND status = 'confirmed'",
                            (date,)).fetchall()
    except sqlite3.OperationalError:
        return []
    path = memo_dir / f"nar_{date}.json"
    try:
        memo = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        memo = {}
    changed = False
    out = []
    for rid, sha, blob in rows:
        if rid in done:
            continue
        m = memo.get(rid)
        if m is None or m.get("sha") != sha:
            try:
                m = {"sha": sha, **(_parse_live(zlib.decompress(blob).decode("utf-8"), rid) or {"skip": "読めない"})}
            except Exception as exc:  # noqa: BLE001 - 1 ページが読めなくても他のレースは出す
                m = {"sha": sha, "skip": f"読めない: {type(exc).__name__}"}
            memo[rid], changed = m, True
        if m.get("skip"):
            continue
        out.append(_rec(rid, m["track"], m["surface"], m["distance"], [tuple(x) for x in m["runners"]],
                        {int(k): v for k, v in m["ranks"].items()}))
    if changed:
        try:
            memo_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return out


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
        row["up_arrows"], row["lean"], row["lean_day"] = None, None, None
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
        if reg is None:
            continue
        try:
            recs = day_recs_db(conn, d, region)
            if region == "nar":
                recs += day_recs_nar_live(conn, d, {x["race_id"] for x in recs}, memo_dir)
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
