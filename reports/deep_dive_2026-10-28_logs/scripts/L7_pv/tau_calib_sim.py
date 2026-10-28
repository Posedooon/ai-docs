"""L7_pv: v4 の M0(温度なし)を「温度つきの M0 が正しい」と置いたときに、8 群の校正がどう見えるかの試算。
結果(着順)は読まない。keiba_hist の単勝オッズと頭数だけ(2022-10〜2023-09、市場の構造)。
目的: calib_m0.json の 0.79 / 1.12 の形が、発走前オッズのずれが無くても温度の欠けだけで出るかを確かめる。
"""
import json
import sqlite3
from collections import defaultdict

import numpy as np

C = r"C:/Users/kudou/競馬AI/config/"
v4 = json.load(open(C + "nar_v4_model.json", encoding="utf-8"))
m = v4["m0"]["model"]
a = m["coef"][0] / m["std"][0]
b = m["coef"][4] / m["std"][4]
print(f"v4 M0: exponent = {a:.5f} + {b:.6f} * n")

con = sqlite3.connect("file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro", uri=True, timeout=5)
odds = defaultdict(list)
for rid, o in con.execute(
        "select e.race_id, e.win_odds from entries e join races r using(race_id) where r.date between '2022-10-01' and '2023-09-30'"):
    odds[rid].append(o)
con.close()


def run(label, races, tau):
    pu, pt = [], []
    for os_ in races:
        x = np.array(os_, float)
        n = len(x)
        q = (1 / x) / (1 / x).sum()
        e = a + b * n
        u = q ** e; u /= u.sum()
        t = q ** (e * tau); t /= t.sum()
        pu.append(u); pt.append(t)
    pu, pt = np.concatenate(pu), np.concatenate(pt)
    order = np.argsort(pu)
    parts = np.array_split(order, 8)
    rows = [(pu[p].sum(), pt[p].sum()) for p in parts]
    lo_e = sum(r[0] for r in rows[:6]); lo_a = sum(r[1] for r in rows[:6])
    hi_e = sum(r[0] for r in rows[6:]); hi_a = sum(r[1] for r in rows[6:])
    print(f"{label} tau={tau}: races={len(races)} ratios8=" + ",".join(f"{r[1]/r[0]:.2f}" for r in rows)
          + f" | low6 {lo_a/lo_e:.3f} high2 {hi_a/hi_e:.3f}")


ok = [v for v in odds.values() if len(v) >= 5 and all(o is not None and o > 0 for o in v) and sum(1 / o for o in v) >= 1.05]
small = [v for v in ok if len(v) <= 12]
for tau in (1.136, 1.147):
    run("JRA all", ok, tau)
    run("JRA n<=12", small, tau)
print("calib_m0.json (NAR T-30, 369R): low6 104/131.87 = 0.789, high2 265/237.13 = 1.118")
