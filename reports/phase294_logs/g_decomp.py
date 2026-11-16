"""phase294: 評価の窓の道悪・良の走で、G の中身(5 列それぞれの分)の散らばりの割合。結果(着順)は使わない。"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
import phase294_going_ai as g  # noqa: E402

fit = json.loads((ROOT / "reports" / "phase294_logs" / "fit.json").read_text(encoding="utf-8"))
A = g.prepare(fit)
R, runs = A["R"], A["runs"]
dates = g.run_dates(R, runs)
idx = np.flatnonzero((dates >= g.EVAL[0]) & (dates <= g.EVAL[1]))
grp = g.groups_of(idx, R, runs)
X = g.values_for(idx, R, runs, A["T"], A["own"], A["K"])
w = A["weights"]
mu, sd, W = np.array(w["mu"]), np.array(w["sd"]), np.array(w["W"])
ok = (grp >= 0) & np.isfinite(X).all(axis=1)
Z = (X[ok] - mu) / sd
contrib = Z * W[grp[ok]]
race = runs["race"][idx[ok]]
for name, sel in (("wet", np.isin(grp[ok], [1, 2, 4, 5])), ("good", np.isin(grp[ok], [0, 3]))):
    c = contrib[sel]
    rc = race[sel]
    # レースの中で中心化した分の散らばり
    _, inv = np.unique(rc, return_inverse=True)
    cc = c - (np.vstack([np.bincount(inv, weights=c[:, j]) / np.bincount(inv) for j in range(c.shape[1])]).T)[inv]
    tot = cc.sum(axis=1)
    var_tot = float(np.var(tot))
    shares = {g.COMPS[j]: round(float(np.cov(cc[:, j], tot)[0, 1] / var_tot), 3) for j in range(len(g.COMPS))}
    sds = {g.COMPS[j]: round(float(np.std(cc[:, j])), 4) for j in range(len(g.COMPS))}
    print(name, "rows", int(sel.sum()), "sd(G_c)", round(float(np.sqrt(var_tot)), 4), "share", shares, "sd", sds)
    zsd = {g.COMPS[j]: round(float(np.std(Z[sel][:, j])), 3) for j in range(len(g.COMPS))}
    print(name, "z sd on eval rows", zsd)
