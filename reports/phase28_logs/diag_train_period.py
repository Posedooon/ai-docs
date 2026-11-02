"""13章 レビュー重大3: 学習期間(2024-01〜2025-12)の中だけで、方法3(32列)の3着内の一番低い群を四半期ごとに見る。
(i) 学習期間全体で当てはめ・τ・λ も学習期間で(当てはめの中)。(ii) 2024 で当てはめ → 2025 の各四半期(学習期間の中の外側)。
(iii) finish_mean5 などの十分位ごとの実際/見込み。01〜06 は使わない。"""
import pickle, sys, json
from pathlib import Path
import numpy as np
ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path.insert(0, str(ROOT / "src")); sys.path.insert(0, str(ROOT / "scripts"))
from keiba_ai import nar_model as nm
import train_nar as t
from keiba_ai.model_v2 import fit_conditional_logit
from keiba_ai.probabilities import fit_temperature

rows = nm.subset(pickle.loads(Path(__file__).with_name("nar_rows_0331.pkl").read_bytes()), nm.FEATURES)
rows = [r for r in rows if "2024-01-01" <= r.date <= "2025-12-31"]
F = {n: i for i, n in enumerate(nm.FEATURES)}


def fit_all(tr, sel):
    m = fit_conditional_logit(tr, 0.001, feature_names=list(nm.FEATURES), stage_weights=t.STAGE_WEIGHTS)
    g = nm.fit_place_model(tr, 0.001)
    tau = fit_temperature([({i: float(x) for i, x in enumerate(pp)}, t.winner_idx(r)) for pp, r in zip(t.probs_of(m, sel), sel)])
    cal = nm.fit_top3_calibration(t.probs_of(m, sel, tau), sel, nm.METHOD_PLACE, place_model=g)
    return m, tau, cal


def low_ratio(m, tau, cal, rs):
    p = t.probs_of(m, rs, tau)
    t3 = np.concatenate([nm.top3_from_win(x, cal, r.X) for x, r in zip(p, rs)])
    a = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rs])
    parts = np.array_split(np.argsort(t3), 8)
    return [round(float(a[g].sum() / t3[g].sum()), 3) for g in parts[:3]], round(float(t3[parts[0]].sum()), 1), t3, a


def q(d):
    return f"{d[:4]}Q{(int(d[5:7]) - 1) // 3 + 1}"


out = {}
m, tau, cal = fit_all(rows, rows)
out["insample_cal"] = {k: v for k, v in cal.items() if k != "place_model"}
out["insample_all"] = low_ratio(m, tau, cal, rows)[:2]
out["insample_by_quarter"] = {}
for qq in sorted({q(r.date) for r in rows}):
    rs = [r for r in rows if q(r.date) == qq]
    out["insample_by_quarter"][qq] = low_ratio(m, tau, cal, rs)[:2]
# (iii) 十分位(当てはめの中)
_, _, t3, a = low_ratio(m, tau, cal, rows)
X = np.vstack([r.X for r in rows])
for name in ("finish_mean5", "finish_last", "time_z_mean3", "odds_log_mean3", "pop_norm_mean3"):
    x = X[:, F[name]]
    miss = {"finish_mean5": "no_history", "finish_last": "no_history", "time_z_mean3": "time_missing",
            "odds_log_mean3": "mkt_missing", "pop_norm_mean3": "mkt_missing"}[name]
    ok = X[:, F[miss]] == 0
    qs = np.quantile(x[ok], np.linspace(0, 1, 11))
    res = []
    for lo, hi in zip(qs[:-1], qs[1:]):
        ix = ok & (x >= lo) & (x <= hi)
        res.append([round(float(lo), 3), round(float(hi), 3), round(float(a[ix].sum() / t3[ix].sum()), 3), round(float(t3[ix].sum()), 0)])
    out["decile_" + name] = res
# (ii) 2024 で当てはめ・2025Q1 で τ・λ → 2025Q2〜Q4
tr = [r for r in rows if r.date <= "2024-12-31"]
sel = [r for r in rows if "2025-01-01" <= r.date <= "2025-03-31"]
m2, tau2, cal2 = fit_all(tr, sel)
out["oos_2024fit"] = {}
for qq in ("2025Q1", "2025Q2", "2025Q3", "2025Q4"):
    rs = [r for r in rows if q(r.date) == qq]
    out["oos_2024fit"][qq] = low_ratio(m2, tau2, cal2, rs)[:2]
print(json.dumps(out, ensure_ascii=False, indent=1))
