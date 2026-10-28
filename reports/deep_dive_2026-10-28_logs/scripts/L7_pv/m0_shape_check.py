"""L7_pv: L7-P1 の再現(config だけ読む。DB は読まない)。rcs_basis は m003_group_compare.py:106-117 の写し。
M0 は運用(nar_v4_forward.probs・calib_m0・phase142)と同じく温度なしで比べる。"""
import json

import numpy as np

C = r"C:/Users/kudou/競馬AI/config/"
m66 = json.load(open(C + "nar_market_model.json", encoding="utf-8"))
v4 = json.load(open(C + "nar_v4_model.json", encoding="utf-8"))


def rcs_basis(x, knots):
    t = np.asarray(knots, float); k = len(t); scale = (t[-1] - t[0]) ** 2
    cols = [x]
    for j in range(k - 2):
        c = (np.clip(x - t[j], 0, None) ** 3 - np.clip(x - t[-2], 0, None) ** 3 * (t[-1] - t[j]) / (t[-1] - t[-2])
             + np.clip(x - t[-1], 0, None) ** 3 * (t[-2] - t[j]) / (t[-1] - t[-2]))
        cols.append(c / scale)
    return np.column_stack(cols)


def probs(lq, knots, model, tau=1.0):
    n = len(lq)
    X = np.hstack([rcs_basis(lq, knots), (lq * n)[:, None]])
    s = ((X - np.array(model["mean"])) / np.array(model["std"])) @ np.array(model["coef"])
    p = np.exp(s - s.max()); p /= p.sum()
    p = p ** tau; return p / p.sum()


print("v4 knots", np.round(v4["knots"], 5), " exp(phase66 knots)", np.round(np.exp(m66["knots"]), 5))
for odds in ([1.9, 4.0, 6.5, 9.0, 12, 18, 25, 35, 50, 80, 120, 200], [1.3, 5.5, 8.0, 15, 30, 60, 100, 150]):
    o = np.array(odds, float); q = (1 / o) / (1 / o).sum(); lq = np.log(q)
    nl = rcs_basis(lq, v4["knots"])[:, 1:]
    p66 = probs(lq, m66["knots"], m66["versions"]["M0"]["model"])
    p4 = probs(lq, v4["knots"], v4["m0"]["model"])
    p4t = probs(lq, v4["knots"], v4["m0"]["model"], v4["tau"])
    print(f"odds {odds}: v4 nonlinear max|.|={np.abs(nl).max()}")
    for i, x in enumerate(odds):
        print(f"  {x:>6}: q={q[i]:.4f} M0_66={p66[i]:.4f} M0_v4={p4[i]:.4f} ratio_noTau={p4[i]/p66[i]:.3f} M0_v4/q={p4[i]/q[i]:.3f} M0_66/q={p66[i]/q[i]:.3f} M0_v4(tau1.136)/q={p4t[i]/q[i]:.3f}")
