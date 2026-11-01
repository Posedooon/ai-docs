"""phase182: 地方の券種ごとの回収率と 2・3 着の荒れ方(記述。仮説の検定ではない)。

ユーザーの見立て(2026-11-01): 地方は抜けた馬の着内は読めても 2・3 着に人気薄が来て荒れる。連系をやめて単複・ワイドに絞るのはどうか。
- A 市場(確定の人気・オッズ・払戻、1 点 100 円、同じ人気は馬番の小さい順): 地方 2024-01〜2026-06(load_window_nar、ばんえい除く)、
  中央 2020-01〜2023-09(keiba_hist.db、market_band_roi と同じ窓)。1 番人気を軸にした券種ごとの形(FORMS)を、1 番人気の単勝の帯ごとに。
  荒れ方: 1 番人気が勝ったレースの 2・3 着の人気を、単勝オッズからの Harville の見込みと並べる。3連複の払戻 1 万円以上の割合。
- B 買い目A(地方 2026-01〜06 = 地方モデルの valid の期間、表示の補正 g は今の版): そのまま / 3連複の規則を止める /
  馬単・馬連・3連複の規則を止める(複勝・ワイドだけ)を同じレースで。◎(3着内率の順)を軸にした FORMS も。
- 区間は開催日のまとまりの 95%(デルタ法)。同じレースの差(複勝との差・買い目A との差)も同じ方法。読み取りだけ。
出力 reports/phase182_logs/bettype.json。設計 reports/phase182_nar_bettype_design.md。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import datetime
from itertools import combinations, permutations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import NAR_LIMIT, load_window_nar  # noqa: E402
from market_band_roi import MIN_OVERROUND, MIN_STARTERS, REGIONS, check_window, months, summarize  # noqa: E402

from keiba_ai.payouts import combination_key  # noqa: E402

OUT = ROOT / "reports" / "phase182_logs" / "bettype.json"
NAR_WIN = ("2024-01-01", "2026-06-30")
MODEL_WIN = ("2026-01-01", "2026-06-30")
G_DATE = "2026-11-01"  # 表示の補正 g はこの日の版(今の表示と同じ)
BANEI = "65"
FAV_BANDS = (("<1.5", 0.0, 1.5), ("1.5-2.0", 1.5, 2.0), ("2.0-3.0", 2.0, 3.0), ("3.0+", 3.0, 1e9))
# 形の名前 → (券種, 説明)。o = 軸の順(市場は人気の順、B は ◎○▲△☆)
FORMS = {
    "win1": ("単勝", "単勝 1 頭目 1 点"),
    "place1": ("複勝", "複勝 1 頭目 1 点"),
    "wide12": ("ワイド", "ワイド 1-2 1 点"),
    "wide1_234": ("ワイド", "ワイド 1-2・1-3・1-4 3 点"),
    "quin1_234": ("馬連", "馬連 1-2・1-3・1-4 3 点"),
    "exa1_234": ("馬単", "馬単 1 → 2・3・4 3 点"),
    "trio123": ("3連複", "3連複 1-2-3 1 点"),
    "trio1_2345": ("3連複", "3連複 1 軸 - 2・3・4・5 6 点"),
    "tri123": ("3連単", "3連単 1 → 2 → 3 1 点"),
    "tri1_234": ("3連単", "3連単 1 → 2・3・4 → 2・3・4 6 点"),
}
BASE = "place1"  # 同じレースの差の相手
TEN_K = 10_000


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


def price(pay: dict, bets: list[tuple[str, list[str]]]) -> int | None:
    """[(券種, 組番の並び)] の払戻の合計。どれかの券種の払戻の行が無ければ None(そのレースは数えない)。"""
    if any(bt not in pay for bt, _ in bets):
        return None
    return sum(pay[bt].get(c, 0) or 0 for bt, cs in bets for c in cs)


class Acc:
    """形ごとの [購入, 払戻, 点数, 的中] を日ごとに、1 レースの R と的中の払戻も。"""

    def __init__(self):
        self.day = defaultdict(lambda: [0, 0, 0, 0])
        self.r: list[float] = []
        self.hit_yen: list[int] = []
        self.excluded = 0

    def add(self, d: str, pts: int, yen: int | None):
        if yen is None:
            self.excluded += 1
            return
        v = self.day[d]
        v[0] += 100 * pts
        v[1] += yen
        v[2] += pts
        v[3] += int(yen > 0)
        self.r.append(yen / (100.0 * pts))
        if yen > 0:
            self.hit_yen.append(yen)

    def out(self) -> dict:
        s = summarize(self.day)
        races = len(self.r)
        hits = len(self.hit_yen)
        return {"races": races, "race_hit_rate": round(hits / races, 4) if races else None, "roi": s["roi"], "lo": s["lo"], "hi": s["hi"],
                "sd_R_per_race": round(float(np.std(self.r)), 3) if races else None,
                "hit_payout_mean": round(float(np.mean(self.hit_yen))) if hits else None,
                "hit_payout_median": round(float(np.median(self.hit_yen))) if hits else None,
                "excluded_no_payout_rows": self.excluded}


class Diff:
    """同じレースの 2 つの形の回収率の差(a − b)。日ごとの [Sa, Pa, Sb, Pb]。"""

    def __init__(self):
        self.day = defaultdict(lambda: [0, 0, 0, 0])

    def add(self, d: str, sa: int, pa: int, sb: int, pb: int):
        v = self.day[d]
        v[0] += sa
        v[1] += pa
        v[2] += sb
        v[3] += pb

    def out(self) -> dict:
        Sa, Pa, Sb, Pb = (sum(v[i] for v in self.day.values()) for i in range(4))
        k = len(self.day)
        if not (Sa and Sb) or k < 2:
            return {"diff": None}
        ra, rb = Pa / Sa, Pb / Sb
        z = [(v[1] - ra * v[0]) / Sa - (v[3] - rb * v[2]) / Sb for v in self.day.values()]
        se = math.sqrt(sum(x * x for x in z) * k / (k - 1))
        return {"diff": round(ra - rb, 4), "lo": round(ra - rb - 1.96 * se, 4), "hi": round(ra - rb + 1.96 * se, 4), "days": k}


def fav_band(odds: float) -> str:
    return next(lab for lab, lo, hi in FAV_BANDS if lo <= odds < hi)


class Shape:
    """荒れ方。1 番人気が勝ったレースの 2・3 着の人気(実際と Harville の見込み)。"""

    KEYS = ("races", "fav_win", "fav_win_exp", "fav_top3", "fav_top3_exp", "fw_races", "fw_2nd_pop6plus", "fw_2nd_pop6plus_exp",
            "fw_any_pop6plus", "fw_any_pop6plus_exp", "fw_both_pop2to3", "fw_both_pop2to3_exp", "trio_10k", "trio_rows", "starters")

    def __init__(self):
        self.v = dict.fromkeys(self.KEYS, 0.0)

    def add(self, st: list[tuple], pay: dict):
        """st = 人気の順の [(馬番, 着順, 単勝オッズ, 人気)]。"""
        v = self.v
        n = len(st)
        q = np.array([1.0 / r[2] for r in st])
        p = q / q.sum()
        p1 = p[0]
        v["races"] += 1
        v["starters"] += n
        v["fav_win_exp"] += p1
        # Harville の 1 番人気の 3着内: 1 着 + 2 着 + 3 着
        rest = p[1:]
        t2 = float(np.sum(rest * p1 / (1 - rest)))
        t3 = 0.0
        for j in range(1, n):
            for k in range(1, n):
                if j != k:
                    t3 += p[j] * p[k] / (1 - p[j]) * p1 / (1 - p[j] - p[k])
        v["fav_top3_exp"] += p1 + t2 + t3
        fin = {r[1]: i for i, r in enumerate(st)}  # 着順 → 人気の順の位置(同着は後の馬で上書き)
        pos = [r[1] for r in st]
        v["fav_win"] += int(st[0][1] == 1)
        v["fav_top3"] += int(st[0][1] <= 3)
        if "3連複" in pay:
            v["trio_rows"] += 1
            v["trio_10k"] += int(max(pay["3連複"].values() or [0]) >= TEN_K)
        if st[0][1] != 1 or pos.count(1) != 1 or pos.count(2) != 1 or pos.count(3) != 1:
            return  # 1 番人気の単独の 1 着で、2・3 着も同着なし
        i2, i3 = fin[2], fin[3]
        v["fw_races"] += 1
        v["fw_2nd_pop6plus"] += int(i2 >= 5)
        v["fw_any_pop6plus"] += int(i2 >= 5 or i3 >= 5)
        v["fw_both_pop2to3"] += int(i2 <= 2 and i3 <= 2)
        c = p[1:] / (1 - p1)  # 1 番人気が勝ったときの 2 着の条件付き確率(人気の順の 2 頭目から)
        v["fw_2nd_pop6plus_exp"] += float(c[4:].sum())
        both5 = both3 = 0.0
        for j in range(1, min(n, 5)):
            for k in range(1, min(n, 5)):
                if j != k:
                    x = p[j] / (1 - p1) * p[k] / (1 - p1 - p[j])
                    both5 += x
                    both3 += x if j <= 2 and k <= 2 else 0.0
        v["fw_any_pop6plus_exp"] += 1 - both5
        v["fw_both_pop2to3_exp"] += both3

    def out(self) -> dict:
        v = self.v
        r, fw = v["races"] or 1, v["fw_races"] or 1
        return {"races": int(v["races"]), "mean_starters": round(v["starters"] / r, 2),
                "fav_win": round(v["fav_win"] / r, 4), "fav_win_harville": round(v["fav_win_exp"] / r, 4),
                "fav_top3": round(v["fav_top3"] / r, 4), "fav_top3_harville": round(v["fav_top3_exp"] / r, 4),
                "fav_win_races": int(v["fw_races"]),
                "given_fav_win": {
                    "second_pop6plus": round(v["fw_2nd_pop6plus"] / fw, 4), "second_pop6plus_harville": round(v["fw_2nd_pop6plus_exp"] / fw, 4),
                    "second_or_third_pop6plus": round(v["fw_any_pop6plus"] / fw, 4), "second_or_third_pop6plus_harville": round(v["fw_any_pop6plus_exp"] / fw, 4),
                    "second_third_both_pop2or3": round(v["fw_both_pop2to3"] / fw, 4), "second_third_both_pop2or3_harville": round(v["fw_both_pop2to3_exp"] / fw, 4)},
                "trio_payout_10k_plus": round(v["trio_10k"] / v["trio_rows"], 4) if v["trio_rows"] else None}


def starters(rows: list[tuple]) -> list[tuple] | None:
    """market_band_roi と同じ除外。返り値は人気の順(同じ人気は馬番の小さい順)。"""
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < MIN_STARTERS or sum(1.0 / r[2] for r in st) < MIN_OVERROUND:
        return None
    return sorted(st, key=lambda r: (r[3], r[0]))


def month_races(conn, d0: str, d1: str, skip: tuple[str, ...]):
    """[(race_id, 日付, [(馬番, 着順, 単勝オッズ, 人気)], {券種: {組番: 払戻}})] をひと月分。"""
    q = "SELECT race_id, date FROM races WHERE date BETWEEN ? AND ?" + (f" AND track_code NOT IN ({','.join('?' * len(skip))})" if skip else "")
    races = dict(conn.execute(q, (d0, d1, *skip)).fetchall())
    ent = defaultdict(list)
    for rid, hn, fp, wo, pop in conn.execute(
            "SELECT e.race_id, e.horse_number, e.finish_position, e.win_odds, e.popularity FROM entries e"
            " JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?", (d0, d1)):
        if rid in races:
            ent[rid].append((hn, fp, wo, pop))
    pay = defaultdict(lambda: defaultdict(dict))
    for rid, bt, comb, yen in conn.execute(
            "SELECT p.race_id, p.bet_type, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id"
            " WHERE r.date BETWEEN ? AND ?", (d0, d1)):
        if rid in races:
            pay[rid][bt][comb] = (pay[rid][bt].get(comb, 0) or 0) + (yen or 0)  # 同着は足す
    for rid in sorted(races):
        yield rid, races[rid], ent.get(rid, []), pay.get(rid, {})


def market(conn, start: str, end: str, skip: tuple[str, ...], pause: float = 0.0) -> dict:
    accs = defaultdict(lambda: {f: Acc() for f in FORMS})  # 帯 → 形 → Acc(帯 "all" も)
    diffs = defaultdict(lambda: {f: Diff() for f in FORMS if f != BASE})
    shapes = defaultdict(Shape)
    used = skipped = 0
    max_date = None
    for d0, d1 in months(start, end):
        for rid, d, rows, pay in month_races(conn, d0, d1, skip):
            st = starters(rows)
            if st is None or "単勝" not in pay or "複勝" not in pay:
                skipped += 1
                continue
            used += 1
            max_date = max(max_date or d, d)
            o = [str(r[0]) for r in st]
            fb = form_bets(o)
            yen = {f: price(pay, [(FORMS[f][0], fb[f])]) for f in FORMS}
            for band in ("all", fav_band(st[0][2])):
                for f in FORMS:
                    accs[band][f].add(d, len(fb[f]), yen[f])
                    if f != BASE and yen[f] is not None:
                        diffs[band][f].add(d, 100 * len(fb[f]), yen[f], 100, yen[BASE])
                shapes[band].add(st, pay)
        if pause:
            time.sleep(pause)
    return {"period": {"from": start, "to": end, "max_date": max_date}, "races_used": used, "races_skipped": skipped,
            "bands": {b: {"forms": {f: a.out() for f, a in accs[b].items()},
                          "diff_vs_place1": {f: x.out() for f, x in diffs[b].items()},
                          "shape": shapes[b].out()} for b in ("all", *(lab for lab, _lo, _hi in FAV_BANDS)) if b in accs}}


# ---- B 買い目A(地方モデル) -------------------------------------------------------------------------------

PLANS = {"as_is": (), "no_trio": ("trio",), "no_exotic": ("exacta", "quinella", "trio")}


def model_part() -> dict:
    import nar_predict as npd
    from keiba_ai import nar_display as nd
    from keiba_ai import nar_model as nm
    from keiba_ai.recommend import build_plan_a

    art = nm.load_artifact()
    rows = [r for r in nm.build_dataset(end=MODEL_WIN[1], rows_from=MODEL_WIN[0]) if MODEL_WIN[0] <= r.date <= MODEL_WIN[1]]
    if rows and max(r.date for r in rows) > NAR_LIMIT:
        raise SystemExit("地方の上限より後の行がある")
    conn = load_window_nar(*MODEL_WIN)
    info = {}
    by_rid = {}
    for d0, d1 in months(*MODEL_WIN):
        for rid, d, ent, pay in month_races(conn, d0, d1, (BANEI,)):
            by_rid[rid] = (starters(ent), pay)
    conn.close()
    lam2, lam3 = nd.model_lambdas()
    accs = defaultdict(lambda: {**{f"plan_{k}": Acc() for k in PLANS}, **{f: Acc() for f in FORMS}})
    diffs = defaultdict(lambda: {k: Diff() for k in PLANS if k != "as_is"})
    rules = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))  # 規則 → [レース, 点数, 払戻, 的中](そのまま)
    by_type = defaultdict(lambda: [0, 0, 0])  # そのままの買い目A の券種 → [点数, 払戻, 的中の点]
    moved = defaultdict(int)
    n_used = n_skip = 0
    for r in rows:
        st, pay = by_rid.get(r.race_id, (None, {}))
        if st is None or "単勝" not in pay or "複勝" not in pay:
            n_skip += 1
            continue
        win, top2, top3 = npd.race_probs(art, r.X)
        horses = [{"horse_number": r.horse_numbers[k], "win": float(w), "top2": float(a), "top3": float(b), "scratched": False}
                  for k, w, a, b in zip(r.keys, win, top2, top3)]
        horses = nd.display_horses(horses, G_DATE)
        fp = nd.finish_probs(horses, lam2, lam3)
        if fp is None or len(fp.win) < MIN_STARTERS:
            n_skip += 1
            continue
        n_used += 1
        d = r.date
        res = {}
        for k, dis in PLANS.items():
            plan = build_plan_a(fp, dis)
            bets = [(b.bet_type, [combination_key([int(x) for x in b.horses], b.bet_type)]) for b in plan.bets]
            res[k] = (plan, len(plan.bets), price(pay, bets))
        o = [str(h["horse_number"]) for _m, h, _t in nd.marks(horses)] if len(horses) >= 5 else []
        o += [str(h["horse_number"]) for h in sorted(horses, key=lambda h: -h["win"]) if str(h["horse_number"]) not in o]
        fb = form_bets(o)
        for band in ("all", fav_band(st[0][2])):
            for k, (_plan, pts, yen) in res.items():
                accs[band][f"plan_{k}"].add(d, pts, yen)
            for f in FORMS:
                accs[band][f].add(d, len(fb[f]), price(pay, [(FORMS[f][0], fb[f])]))
            a_plan, a_pts, a_yen = res["as_is"]
            for k in PLANS:
                if k != "as_is" and a_yen is not None and res[k][2] is not None:
                    diffs[band][k].add(d, 100 * res[k][1], res[k][2], 100 * a_pts, a_yen)
        plan, pts, yen = res["as_is"]
        if yen is not None:
            v = rules[plan.rule_key]
            v[0] += 1
            v[1] += pts
            v[2] += yen
            v[3] += int(yen > 0)
            for b in plan.bets:
                y = pay.get(b.bet_type, {}).get(combination_key([int(x) for x in b.horses], b.bet_type), 0) or 0
                t = by_type[b.bet_type]
                t[0] += 1
                t[1] += y
                t[2] += int(y > 0)
            moved[f"{plan.rule_key}->{res['no_exotic'][0].rule_key}"] += 1
    info["rows"] = len(rows)
    info["max_row_date"] = max(r.date for r in rows) if rows else None
    return {"window": {"from": MODEL_WIN[0], "to": MODEL_WIN[1], **info}, "g_date": G_DATE, "lambdas": [lam2, lam3],
            "races_used": n_used, "races_skipped": n_skip, "plans": {k: list(v) for k, v in PLANS.items()},
            "bands": {b: {"forms": {f: a.out() for f, a in accs[b].items()}, "diff_vs_plan_as_is": {k: x.out() for k, x in diffs[b].items()}}
                      for b in ("all", *(lab for lab, _lo, _hi in FAV_BANDS)) if b in accs},
            "as_is_by_rule": {k: {"races": v[0], "points": v[1], "roi": round(v[2] / (100 * v[1]), 4) if v[1] else None,
                                  "race_hit_rate": round(v[3] / v[0], 4) if v[0] else None} for k, v in rules.items()},
            "as_is_by_bet_type": {k: {"points": v[0], "roi": round(v[1] / (100 * v[0]), 4) if v[0] else None,
                                      "point_hit_rate": round(v[2] / v[0], 4) if v[0] else None} for k, v in by_type.items()},
            "rule_moves_as_is_to_no_exotic": dict(moved)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase182 地方の券種ごとの回収率と荒れ方(記述)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--skip-model", action="store_true", help="B(買い目A)を回さない")
    args = ap.parse_args(argv)
    if args.out.exists():
        raise SystemExit(f"{args.out} がある(上書きしない)")
    t0 = time.time()
    jra = REGIONS["jra"]
    check_window("jra", jra)
    conn = sqlite3.connect(f"file:{Path(jra['db']).as_posix()}?mode=ro", uri=True, timeout=5)
    a_jra = market(conn, jra["from"], jra["to"], (), pause=0.05)
    conn.close()
    conn = load_window_nar(*NAR_WIN)
    a_nar = market(conn, *NAR_WIN, (BANEI,))
    conn.close()
    out = {"phase": "phase182", "made_at": datetime.now().isoformat(timespec="seconds"),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "forms": {f: v[1] for f, v in FORMS.items()}, "fav_bands": [b[0] for b in FAV_BANDS],
           "market": {"nar": a_nar, "jra": a_jra}}
    if not args.skip_model:
        out["model_plan_a"] = model_part()
    out["seconds"] = round(time.time() - t0, 1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ok", args.out, out["seconds"], "秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
