"""L7: (1) v4 の市場の項のスプラインが効いているかの確かめ(config だけ読む)。
(2) 地方の確率の積み重ね(勝率 → 組の確率 / 保存の3着内率 / 表示の3着内率)の食い違いを、代表的な勝率のベクトルで示す試算。DB は読まない。"""
import json
import sys

import numpy as np

sys.path.insert(0, r"C:/Users/kudou/競馬AI/src")
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402
from m003_group_compare import rcs_basis  # noqa: E402

ROOT = r"C:/Users/kudou/競馬AI/config/"
v4 = json.load(open(ROOT + "nar_v4_model.json", encoding="utf-8"))
m66 = json.load(open(ROOT + "nar_market_model.json", encoding="utf-8"))
print("== S1 knots")
print("v4 knots       ", np.round(v4["knots"], 6).tolist())
print("exp(phase66 kn)", np.round(np.exp(m66["knots"]), 6).tolist())
q = np.array([1e-4, 1e-3, 0.005, 0.02, 0.05, 0.1, 0.2, 0.4, 0.6, 0.9])
B = rcs_basis(np.log(q), np.array(v4["knots"]))
print("rcs_basis(log q, v4 knots) nonlinear cols max |.| =", float(np.abs(B[:, 1:]).max()))
B66 = rcs_basis(np.log(q), np.array(m66["knots"]))
print("rcs_basis(log q, phase66 knots) nonlinear cols max |.| =", float(np.abs(B66[:, 1:]).max()))
print("v4 m0 coef", v4["m0"]["model"]["coef"], "mean", v4["m0"]["model"]["mean"], "std", v4["m0"]["model"]["std"])
print("phase66 M0 coef", m66["versions"]["M0"]["model"]["coef"])
# exponent of q implied by v4 M0 (linear in log q + log q * n), before tau
c, mu, sd = v4["m0"]["model"]["coef"], v4["m0"]["model"]["mean"], v4["m0"]["model"]["std"]
for n in (8, 10, 12, 14):
    e = c[0] / sd[0] + c[4] / sd[4] * n
    print(f"  v4 M0 implied exponent on q (n={n}): {e:.3f}; x tau {v4['tau']:.3f} -> {e * v4['tau']:.3f}")

print("== S2 chain on representative win vectors (lam2, lam3 from nar_model.json)")
cal = json.load(open(ROOT + "nar_model.json", encoding="utf-8"))["calibration"]
lam2, lam3, a, b = cal["lam2"], cal["lam3"], cal["a"], cal["b"]
iso = max(json.load(open(ROOT + "nar_top3_display.json", encoding="utf-8"))["versions"], key=lambda v: v["from"])["iso"]


def sum_to(p, total=3.0, cap=0.999):
    p = p.copy(); fixed = np.zeros(len(p), bool)
    for _ in range(len(p) + 1):
        free = ~fixed; rest = total - p[fixed].sum(); s = p[free].sum()
        p[free] = p[free] * rest / s
        over = free & (p > cap)
        if not over.any():
            break
        p[over] = cap; fixed |= over
    return p


def chain(win, label):
    win = np.asarray(win, float); win = win / win.sum()
    fp = compute_finish_probabilities({str(i): float(x) for i, x in enumerate(win)}, lam2, lam3)
    t3_h = np.array([fp.top3[str(i)] for i in range(len(win))])
    t2_h = np.array([fp.top2[str(i)] for i in range(len(win))])
    z = np.log(np.clip(t3_h, 1e-6, 1 - 1e-6) / (1 - np.clip(t3_h, 1e-6, 1 - 1e-6)))
    t3_s = sum_to(1 / (1 + np.exp(-(a + b * z))))
    t3_s = np.maximum(t3_s, np.minimum(t2_h, 0.999))
    t3_d = np.minimum(np.maximum(np.interp(t3_s, iso["x"], iso["y"]), win), 0.999)
    ex = float(fp.pair[0, 1])
    # Harville lam=1 for reference
    fp1 = compute_finish_probabilities({str(i): float(x) for i, x in enumerate(win)}, 1.0, 1.0)
    print(f"-- {label} (n={len(win)}): exacta P(1->2) lam={ex:.3f} (lam=1: {float(fp1.pair[0,1]):.3f}); sum t3: harv={t3_h.sum():.3f} stored={t3_s.sum():.3f} display={t3_d.sum():.3f}")
    print("   idx win   t3_harv(triple) t3_stored t3_display  display-harv")
    for i in range(len(win)):
        print(f"   {i+1:>3} {win[i]:.3f}  {t3_h[i]:.3f}           {t3_s[i]:.3f}     {t3_d[i]:.3f}      {t3_d[i]-t3_h[i]:+.3f}")
    return t3_h, t3_d


# (a) NAR-average shape from config/market_band_roi.json (win hit rates by popularity band), 12 runners
nar_win = [0.4507, 0.2062, 0.1213, 0.0665, 0.0665, 0.0223, 0.0223, 0.0223, 0.0223, 0.0053, 0.0053, 0.0053]
chain(nar_win, "NAR-average shape (market_band_roi hit rates)")
chain([0.62, 0.15, 0.08, 0.05, 0.04, 0.03, 0.02, 0.01], "strong favourite, 8 runners")
chain([0.16, 0.14, 0.12, 0.11, 0.10, 0.09, 0.08, 0.07, 0.06, 0.04, 0.03], "flat, 11 runners")

print("== S3 H044 lore adj on a weak and a strong horse (d_top3 = -0.02)")
for t in (0.06, 0.10, 0.30, 0.60):
    k = max(0.001, t - 0.02) / t
    print(f"  top3 {t:.2f} -> {t-0.02:.2f}: win multiplied by {k:.3f} (relative {100*(k-1):+.1f}%)")
