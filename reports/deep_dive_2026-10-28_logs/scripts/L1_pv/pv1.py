"""反証の確かめ(L1_pv)。L1 の races.pkl(keiba_hist 2020-01〜2023-09、平地、確定オッズ)を読むだけ。
V1: 単勝のオッズ帯ごとの 実際の勝ち ÷ q の見込み と 単勝の回収率(穴の勝率の誤りが回収率の人気差を作っているか)。
V2: 情報ゼロのモデル(σ=1.8)の p/q ≥1.6 の帯の人気の構成(8 番人気以下の割合、100 倍以上の割合)。E1 の実際(8+ が 80.3%)と比べる。
"""
import json, sys
import numpy as np
from scipy.optimize import minimize_scalar
sys.path.insert(0, "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1")
from common import load

OUT = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1_pv/pv1_out.json"
rs = load()
n_r = len(rs)
sizes = np.array([len(r["q"]) for r in rs]); starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]); race_of = np.repeat(np.arange(n_r), sizes)
q = np.concatenate([r["q"] for r in rs]); logq = np.log(q)
odds = np.concatenate([r["odds"] for r in rs])
popk = np.concatenate([np.arange(1, len(r["q"]) + 1) for r in rs])
fp = np.concatenate([r["fp"] for r in rs])
winpay = np.concatenate([r["winpay"] for r in rs])
won = (fp == 1).astype(float)
res = {"races": n_r, "horses": int(len(q))}

# V1
edges = [(1, 5), (5, 20), (20, 50), (50, 100), (100, 1e9)]
v1 = {}
for lo, hi in edges:
    k = (odds >= lo) & (odds < hi)
    v1[f"{lo}-{hi if hi < 1e8 else 'inf'}"] = {
        "horses": int(k.sum()), "wins": int(won[k].sum()),
        "act/q_pred": round(float(won[k].sum() / q[k].sum()), 3),
        "win_roi": round(float(winpay[k].sum() / (100 * k.sum())), 3)}
res["V1_win_by_odds_band"] = v1


# V2
def softmax_by_race(s):
    mx = np.maximum.reduceat(s, starts); e = np.exp(s - mx[race_of]); return e / np.add.reduceat(e, starts)[race_of]


v2 = {}
for seed in (0, 1, 2):
    rng = np.random.default_rng(seed)
    s = logq + 1.8 * rng.standard_normal(len(q))
    beta = float(minimize_scalar(lambda b: -(q * np.log(softmax_by_race(b * s))).sum(), bounds=(0.01, 5), method="bounded").x)
    p = softmax_by_race(beta * s)
    r_ = p / q
    k = r_ >= 1.6
    k0 = r_ < 0.7
    v2[str(seed)] = {"ge1.6_share_pop8plus": round(float((popk[k] >= 8).mean()), 3),
                     "ge1.6_share_pop1to3": round(float((popk[k] <= 3).mean()), 3),
                     "ge1.6_share_odds100plus": round(float((odds[k] >= 100).mean()), 3),
                     "lt0.7_share_pop1to3": round(float((popk[k0] <= 3).mean()), 3)}
res["V2_null_sigma1.8_band_composition"] = v2
json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
