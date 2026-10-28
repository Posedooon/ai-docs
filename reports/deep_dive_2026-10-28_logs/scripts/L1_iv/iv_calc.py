"""L1_iv: L1 のアイデアの懐疑の点検(keiba_hist 2020-01〜2023-09、L1 が作った races.pkl を読むだけ。DB は開かない)。
c1: (0,1,1) の係数で作った勝率 ÷ (1,0,0) の係数の勝率 の比を、確定単勝オッズの帯ごと(L1-I2 の「2.65 倍」)。
c4: 情報ゼロのモデル(σ=1.8, A1 規模)で、r=p/q≥1.3 の馬の回収率の差を 3 通りの対照で:
    (a) 人気帯をそろえた差(sim.py と同じ)、(b) 同じレース・同じ人気帯の中で r を入れ替えた対照の同じ量、
    (c) 細かいオッズの帯(log 等間隔 24 帯)の市場の回収率との差(オッズをそろえた対照)。
"""
import sys, json
import numpy as np
from scipy.optimize import minimize_scalar
sys.path.insert(0, r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1")
from common import load, pop_band, POP_BANDS  # noqa: E402

OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1_iv/iv_out.json"
rs = [r for r in load() if len(r["q"]) >= 5]
sizes = np.array([len(r["q"]) for r in rs]); starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
race_of = np.repeat(np.arange(len(rs)), sizes)
q = np.concatenate([r["q"] for r in rs]); logq = np.log(q)
odds = np.concatenate([r["odds"] for r in rs]).astype(float)
popk = np.concatenate([r["pop"] for r in rs]).astype(int)
winpay = np.concatenate([r["winpay"] for r in rs]).astype(float)
plcpay = np.concatenate([r["plcpay"] for r in rs]).astype(float)
pband = np.array([pop_band(k) for k in popk])
res = {"races": int(len(rs)), "horses": int(len(q)), "period": [min(r["date"] for r in rs), max(r["date"] for r in rs)]}


def softmax_by_race(s):
    mx = np.maximum.reduceat(s, starts)
    e = np.exp(s - mx[race_of])
    return e / np.add.reduceat(e, starts)[race_of]


# ---- c1 ----
p1 = softmax_by_race(1.0297 * logq); p2 = softmax_by_race(0.7728 * logq)
rat = p2 / p1
c1 = {}
for lo, hi in [(1, 2), (2, 3), (3, 5), (5, 10), (10, 20), (20, 50), (50, 100), (100, 1e9)]:
    k = (odds >= lo) & (odds < hi)
    c1[f"{lo}-{hi if hi < 1e8 else 'inf'}"] = {"n": int(k.sum()), "median_ratio": round(float(np.median(rat[k])), 3),
                                              "sum_p2/sum_p1": round(float(p2[k].sum() / p1[k].sum()), 3)}
res["c1_ratio_p(0,1,1)_over_p(1,0,0)_by_odds"] = c1
print(json.dumps(c1, ensure_ascii=False), flush=True)

# ---- c4 ----
edges = np.exp(np.linspace(np.log(1.0), np.log(1000.0), 25))
obin = np.clip(np.digitize(odds, edges) - 1, 0, 23)
mk_win = np.array([winpay[obin == b].mean() / 100 if (obin == b).any() else np.nan for b in range(24)])
mk_plc = np.array([plcpay[obin == b].mean() / 100 if (obin == b).any() else np.nan for b in range(24)])


def popaligned(rr, wp, pp):
    num_w = num_p = den = 0.0
    for pb in POP_BANDS:
        kb = pband == pb; ks = kb & (rr >= 1.3)
        if ks.sum() == 0:
            continue
        num_w += (wp[ks].mean() - wp[kb].mean()) / 100 * ks.sum(); num_p += (pp[ks].mean() - pp[kb].mean()) / 100 * ks.sum(); den += ks.sum()
    return num_w / den, num_p / den, int(den)


def oddsmatched(rr):
    ks = rr >= 1.3
    return float((winpay[ks] / 100 - mk_win[obin[ks]]).mean()), float((plcpay[ks] / 100 - mk_plc[obin[ks]]).mean())


# 同じレース・同じ人気帯の中で入れ替え
grp = race_of * 10 + np.array([POP_BANDS.index(b) for b in pband])
order = np.argsort(grp, kind="stable"); gs = grp[order]
bounds = np.flatnonzero(np.diff(gs)) + 1
blocks = np.split(order, bounds)
single = sum(len(b) == 1 for b in blocks)
res["c4_groups"] = {"race_x_popband_groups": len(blocks), "groups_with_1_horse": int(single)}
c4 = {}
for seed in (0, 1, 2):
    rng = np.random.default_rng(seed)
    s = logq + 1.8 * rng.standard_normal(len(q))
    beta = float(minimize_scalar(lambda b: -(q * np.log(softmax_by_race(b * s))).sum() / len(rs), bounds=(0.01, 5), method="bounded").x)
    p = softmax_by_race(beta * s); rr = p / q
    share_top3pop = float(((rr >= 1.3) & (popk <= 3)).sum() / (rr >= 1.3).sum())
    a = popaligned(rr, winpay, plcpay)
    perm = rr.copy()
    for b in blocks:
        if len(b) > 1:
            perm[b] = rr[rng.permutation(b)]
    bperm = popaligned(perm, winpay, plcpay)
    c = oddsmatched(rr)
    cperm = oddsmatched(perm)
    c4[str(seed)] = {"beta": round(beta, 4), "share_r>=1.3_in_pop1-3": round(share_top3pop, 4),
                     "a_popaligned(win,plc,n)": [round(a[0], 4), round(a[1], 4), a[2]],
                     "b_perm_within_race_popband_popaligned(win,plc)": [round(bperm[0], 4), round(bperm[1], 4)],
                     "a_minus_b(win,plc)": [round(a[0] - bperm[0], 4), round(a[1] - bperm[1], 4)],
                     "c_oddsmatched(win,plc)": [round(c[0], 4), round(c[1], 4)],
                     "c_oddsmatched_of_perm(win,plc)": [round(cperm[0], 4), round(cperm[1], 4)]}
    print(seed, c4[str(seed)], flush=True)
res["c4_null_sigma1.8"] = c4
json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
