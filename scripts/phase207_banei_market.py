"""phase207: ばんえいの市場の物差し(記述。仮説の検定ではない)。

ユーザーの問い(2026-11-04): ばんえいの AI は作れないか。段 1 として、取得なしでばんえいの市場のゆがみを先に測る。
- 期間 2023-10-01〜2025-12-31(load_window_nar)。2026-01〜06 は段 2 のモデルの確かめに残す。取り置き・前向きは読まない。
- ばんえい(場コード 65)と、比べる相手の地方の平地(65 以外)を同じ規則で。除外・区間は market_band_roi と同じ。
- 量: 単勝オッズの帯の 実際 ÷ 見込みと回収率、人気の帯の単複の回収率、1 番人気を軸にした 10 の形(phase182 と同じ)、
  1 番人気の勝ち・3着内 対 Harville、馬場水分の四分位ごとの人気馬の 実際 ÷ 見込みと回収率(ばんえいだけ。保存済みの結果ページから)。
出力 reports/phase207_logs/market.json(あれば止まる)。設計 reports/phase207_banei_market_design.md。読み取りだけ。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from itertools import combinations, permutations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import NAR_DB, load_window_nar  # noqa: E402
from market_band_roi import MIN_OVERROUND, MIN_STARTERS, race_contrib, summarize  # noqa: E402

from keiba_ai.nar import BANEI_TRACK_CODE, NAR_RESULT_URL  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402

OUT = ROOT / "reports" / "phase207_logs" / "market.json"
WIN = ("2023-10-01", "2025-12-31")  # 2026-01〜06 は段 2 の確かめに残す(読まない)
ODDS_BANDS = (("1.0-1.9", 0.0, 2.0), ("2.0-2.9", 2.0, 3.0), ("3.0-4.9", 3.0, 5.0), ("5.0-9.9", 5.0, 10.0),
              ("10-19.9", 10.0, 20.0), ("20-49.9", 20.0, 50.0), ("50+", 50.0, 1e9))
POP_GROUPS = (("1-3", 1, 3), ("4+", 4, 99))
# 形の名前 → (券種, 説明)。phase182 と同じ。o = 人気の順
FORMS = {
    "win1": ("単勝", "単勝 1 番人気 1 点"),
    "place1": ("複勝", "複勝 1 番人気 1 点"),
    "wide12": ("ワイド", "ワイド 1-2 1 点"),
    "wide1_234": ("ワイド", "ワイド 1-2・1-3・1-4 3 点"),
    "quin1_234": ("馬連", "馬連 1-2・1-3・1-4 3 点"),
    "exa1_234": ("馬単", "馬単 1 → 2・3・4 3 点"),
    "trio123": ("3連複", "3連複 1-2-3 1 点"),
    "trio1_2345": ("3連複", "3連複 1 軸 - 2・3・4・5 6 点"),
    "tri123": ("3連単", "3連単 1 → 2 → 3 1 点"),
    "tri1_234": ("3連単", "3連単 1 → 2・3・4 → 2・3・4 6 点"),
}
_MOIST = re.compile(r"水分量\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)")


def parse_moisture(html: str | None) -> float | None:
    """結果ページの「水分量:1.6」を読む。無ければ None。"""
    m = _MOIST.search(html or "")
    return float(m.group(1)) if m else None


def odds_band(o: float) -> str:
    return next(lab for lab, lo, hi in ODDS_BANDS if lo <= o < hi)


def pop_group(pop: int) -> str:
    return next(lab for lab, lo, hi in POP_GROUPS if lo <= pop <= hi)


def moisture_band(m: float, cuts: list[float]) -> str:
    """四分位の境 cuts = [c1, c2, c3] で Q1(≤ c1)〜Q4(> c3)。"""
    return f"Q{1 + sum(m > c for c in cuts)}"


def starters(rows: list[tuple]) -> list[tuple] | None:
    """market_band_roi と同じ除外。rows = [(馬番, 着順, 単勝オッズ, 人気)]。返り値は人気の順(同じ人気は馬番の小さい順)。"""
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < MIN_STARTERS or sum(1.0 / r[2] for r in st) < MIN_OVERROUND:
        return None
    return sorted(st, key=lambda r: (r[3], r[0]))


def form_bets(o: list[str]) -> dict[str, list[str]]:
    """形 → 組番の並び(payouts の combination と同じ書き方)。o は 5 頭以上。"""
    k = lambda bt, *hs: combination_key([int(h) for h in hs], bt)  # noqa: E731
    a = o[0]
    return {
        "win1": [a], "place1": [a], "wide12": [k("ワイド", a, o[1])],
        "wide1_234": [k("ワイド", a, x) for x in o[1:4]],
        "quin1_234": [k("馬連", a, x) for x in o[1:4]],
        "exa1_234": [k("馬単", a, x) for x in o[1:4]],
        "trio123": [k("3連複", a, o[1], o[2])],
        "trio1_2345": [k("3連複", a, x, y) for x, y in combinations(o[1:5], 2)],
        "tri123": [k("3連単", a, o[1], o[2])],
        "tri1_234": [k("3連単", a, x, y) for x, y in permutations(o[1:4], 2)],
    }


def price(pay: dict, bt: str, combos: list[str]) -> int | None:
    """券種 bt の組番の払戻の合計。その券種の払戻の行が無ければ None(そのレースは数えない)。"""
    if bt not in pay:
        return None
    return sum(pay[bt].get(c, 0) or 0 for c in combos)


def harville_fav(p: np.ndarray) -> tuple[float, float]:
    """人気の順の勝率 p(和 1)から、先頭の馬の勝ち・3着内の Harville の見込み。"""
    p1, n = float(p[0]), len(p)
    t2 = sum(p[j] * p1 / (1 - p[j]) for j in range(1, n))
    t3 = sum(p[j] * p[k] / (1 - p[j]) * p1 / (1 - p[j] - p[k]) for j in range(1, n) for k in range(1, n) if j != k)
    return p1, float(p1 + t2 + t3)


def cell():
    return defaultdict(lambda: [0.0, 0.0, 0, 0])  # 日付 → [分母, 分子, 点数, 的中]


def add(c, d: str, den: float, num: float, pts: int, hit: int) -> None:
    v = c[d]
    v[0] += den
    v[1] += num
    v[2] += pts
    v[3] += hit


def load_races(conn: sqlite3.Connection) -> list[tuple]:
    """[(race_id, 日付, [(馬番, 着順, 単勝オッズ, 人気)], {券種: {組番: 払戻}})]。"""
    races = dict(conn.execute("SELECT race_id, date FROM races").fetchall())
    ent = defaultdict(list)
    for rid, hn, fp, wo, pop in conn.execute("SELECT race_id, horse_number, finish_position, win_odds, popularity FROM entries"):
        ent[rid].append((hn, fp, wo, pop))
    pay = defaultdict(lambda: defaultdict(dict))
    for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
        pay[rid][bt][comb] = (pay[rid][bt].get(comb, 0) or 0) + (yen or 0)  # 同着は足す
    return [(rid, races[rid], ent.get(rid, []), pay.get(rid, {})) for rid in sorted(races)]


def read_moisture(race_ids: list[str], nar_db: Path = NAR_DB) -> dict[str, float | None]:
    """保存済みの結果ページから水分量を読む(取得しない)。窓の race_id の分だけ。"""
    conn = sqlite3.connect(f"file:{Path(nar_db).as_posix()}?mode=ro", uri=True, timeout=5)
    out: dict[str, float | None] = dict.fromkeys(race_ids)
    try:
        keys = {NAR_RESULT_URL.format(race_id=r): r for r in race_ids}
        ks = list(keys)
        for i in range(0, len(ks), 500):
            chunk = ks[i:i + 500]
            for key, html in conn.execute(f"SELECT cache_key, content FROM page_cache WHERE cache_key IN ({','.join('?' * len(chunk))})", chunk):
                out[keys[key]] = parse_moisture(html)
    finally:
        conn.close()
    return out


def tally(races: list[tuple], moisture: dict[str, float | None] | None = None, cuts: list[float] | None = None) -> dict:
    """1 つの区分(ばんえい・平地)の量。moisture と cuts があれば水分の四分位ごとの量も。"""
    cal, oroi = defaultdict(cell), defaultdict(cell)  # 単勝オッズの帯: 実際 ÷ 見込み、単勝の回収率
    popw, popp = defaultdict(cell), defaultdict(cell)  # 人気の帯: 単勝・複勝の回収率
    forms = {f: cell() for f in FORMS}
    form_excl = dict.fromkeys(FORMS, 0)
    fav = {"win": cell(), "top3": cell()}  # [Harville の見込み, 実際]
    mo = defaultdict(lambda: {"fav_win": cell(), **{f"{g}_{bt}": cell() for g, _a, _b in POP_GROUPS for bt in ("win", "place")}})
    used = skipped = no_moist = 0
    max_date = None
    for rid, d, rows, pay in races:
        st = starters(rows)
        if st is None or "単勝" not in pay or "複勝" not in pay:
            skipped += 1
            continue
        used += 1
        max_date = max(max_date or d, d)
        q = np.array([1.0 / r[2] for r in st])
        p = q / q.sum()
        for (hn, fp, wo, _pop), pi in zip(st, p):
            w = pay["単勝"].get(str(hn), 0) or 0
            b = odds_band(wo)
            add(cal[b], d, float(pi), float(fp == 1), 1, int(fp == 1))
            add(oroi[b], d, 100, w, 1, int(w > 0))
        for b, v in race_contrib(rows, pay)["bands"].items():  # [点数, 単勝の払戻, 単勝の的中, 複勝の払戻, 複勝の的中]
            add(popw[b], d, 100 * v[0], v[1], v[0], v[2])
            add(popp[b], d, 100 * v[0], v[3], v[0], v[4])
        fb = form_bets([str(r[0]) for r in st])
        for f, (bt, _txt) in FORMS.items():
            yen = price(pay, bt, fb[f])
            if yen is None:
                form_excl[f] += 1
            else:
                add(forms[f], d, 100 * len(fb[f]), yen, len(fb[f]), int(yen > 0))
        e_win, e_top3 = harville_fav(p)
        add(fav["win"], d, e_win, float(st[0][1] == 1), 1, int(st[0][1] == 1))
        add(fav["top3"], d, e_top3, float(st[0][1] <= 3), 1, int(st[0][1] <= 3))
        if moisture is None:
            continue
        m = moisture.get(rid)
        if m is None:
            no_moist += 1
            continue
        c = mo[moisture_band(m, cuts)]
        add(c["fav_win"], d, float(p[0]), float(st[0][1] == 1), 1, int(st[0][1] == 1))
        for hn, fp, _wo, pop in st:
            g = pop_group(pop)
            w, pl = pay["単勝"].get(str(hn), 0) or 0, pay["複勝"].get(str(hn), 0) or 0
            add(c[f"{g}_win"], d, 100, w, 1, int(w > 0))
            add(c[f"{g}_place"], d, 100, pl, 1, int(pl > 0))
    ratio = lambda c: {**summarize(c), "expected": round(sum(v[0] for v in c.values()), 2), "actual": int(sum(v[1] for v in c.values()))}  # noqa: E731
    out = {"races_used": used, "races_skipped": skipped, "max_date": max_date,
           "odds_bands": {lab: {"actual_over_market": ratio(cal[lab]), "win_roi": summarize(oroi[lab])} for lab, _lo, _hi in ODDS_BANDS if lab in cal},
           "pop_bands": {b: {"win_roi": summarize(popw[b]), "place_roi": summarize(popp[b])} for b in sorted(popw, key=lambda s: int(s.split("-")[0].rstrip("+")))},
           "forms": {f: {**summarize(forms[f]), "desc": FORMS[f][1], "excluded_no_payout_rows": form_excl[f]} for f in FORMS},
           "fav_vs_harville": {k: ratio(c) for k, c in fav.items()}}
    if moisture is not None:
        out["moisture"] = {"cuts": cuts, "races_without_moisture": no_moist,
                           "bands": {b: {k: (ratio(c) if k == "fav_win" else summarize(c)) for k, c in mo[b].items()} for b in sorted(mo)}}
    return out


def main(argv: list[str] | None = None) -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT} がある(1 回だけ。消さずに止める)")
    t0 = datetime.now().isoformat(timespec="seconds")
    conn = load_window_nar(*WIN)
    try:
        allr = load_races(conn)
    finally:
        conn.close()
    banei = [r for r in allr if r[0][4:6] == BANEI_TRACK_CODE]
    flat = [r for r in allr if r[0][4:6] != BANEI_TRACK_CODE]
    moisture = read_moisture([r[0] for r in banei])
    vals = np.array([m for m in moisture.values() if m is not None])
    cuts = [round(float(x), 2) for x in np.quantile(vals, [0.25, 0.5, 0.75])]  # 境は水分の値だけで先に決める
    res = {"phase": "phase207", "created_at": t0, "window": list(WIN),
           "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "moisture_coverage": {"races": len(banei), "with_value": int(len(vals)),
                                 "min": float(vals.min()), "median": float(np.median(vals)), "max": float(vals.max())},
           "banei": tally(banei, moisture, cuts), "flat": tally(flat)}
    for k in ("banei", "flat"):
        md = res[k]["max_date"]
        if md is None or md > WIN[1]:
            raise SystemExit(f"{k}: 読んだ最大の日付 {md} が窓の外")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("window", "moisture_coverage")}, ensure_ascii=False))
    print("banei", res["banei"]["races_used"], "flat", res["flat"]["races_used"], "->", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
