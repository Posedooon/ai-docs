"""L7: phase66 の M0(節 = log q、スプラインが効く)と v4 の M0(節 = q、スプラインが 0)の勝率を、同じオッズの並びで比べる試算。config だけを読む。"""
import json
import sys

import numpy as np

sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from m003_group_compare import rcs_basis  # noqa: E402

C = r"C:/Users/kudou/競馬AI/config/"
m66 = json.load(open(C + "nar_market_model.json", encoding="utf-8"))
v4 = json.load(open(C + "nar_v4_model.json", encoding="utf-8"))


def probs(lq, knots, model, tau):
    n = len(lq)
    X = np.hstack([rcs_basis(lq, np.array(knots)), (lq * n)[:, None]])
    Z = (X - np.array(model["mean"])) / np.array(model["std"])
    s = Z @ np.array(model["coef"])
    p = np.exp(s - s.max()); p /= p.sum()
    if tau != 1.0:
        p = p ** tau; p /= p.sum()
    return p


for odds in ([1.9, 4.0, 6.5, 9.0, 12, 18, 25, 35, 50, 80, 120, 200], [1.3, 5.5, 8.0, 15, 30, 60, 100, 150], [3.2, 4.1, 5.0, 7.5, 9.0, 12, 15, 20, 30, 45, 70]):
    inv = 1 / np.array(odds, float); q = inv / inv.sum(); lq = np.log(q)
    p66 = probs(lq, m66["knots"], m66["versions"]["M0"]["model"], 1.0)
    p66t = probs(lq, m66["knots"], m66["versions"]["M0"]["model"], m66["versions"]["M0"]["tau"])
    pv4 = probs(lq, v4["knots"], v4["m0"]["model"], 1.0)
    pv4t = probs(lq, v4["knots"], v4["m0"]["model"], v4["tau"])
    print(f"== odds {odds}")
    print("  odds    q      M0_66  M0_66(tau)  M0_v4  M0_v4(tau)  v4tau/66tau")
    for i, o in enumerate(odds):
        print(f"  {o:>6} {q[i]:.4f} {p66[i]:.4f} {p66t[i]:.4f}     {pv4[i]:.4f} {pv4t[i]:.4f}     {pv4t[i]/p66t[i]:.2f}")
