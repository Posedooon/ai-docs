"""F: stage_weights の同時当てはめが市場の係数を平らにする量(τ>1 の出どころ)、L2 の縮み。
G: 2・3着の強さを log p の制限つきスプラインにした変換(λ の代わり)の人気別の校正。
学習 2020-01〜2022-12、評価 2023-01〜09(keiba_hist、確定オッズ、平地)。"""
import json, math
from collections import defaultdict
import numpy as np
from scipy.optimize import minimize, minimize_scalar
from common import load, pop_band, POP_BANDS, BASE

rs = load()
for r in rs:
    r["ord"] = np.lexsort((r["hn"], r["fp"]))[:3]
tr = [r for r in rs if r["date"] <= "2022-12-31"]
ev = [r for r in rs if r["date"] >= "2023-01-01"]
res = {}


def stack(races):
    sizes = np.array([len(r["q"]) for r in races]); starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    lq = np.concatenate([np.log(r["q"]) for r in races])
    top = np.array([[s + int(r["ord"][j]) for j in range(3)] for s, r in zip(starts, races)])
    return sizes, starts, np.repeat(np.arange(len(races)), sizes), lq, top


def pl_nll(score, sizes, starts, race_of, top, weights):
    """Plackett-Luce の上位 3 着の重み付き負の対数尤度(fit_conditional_logit と同じ形、重みの合計で割る)。"""
    mx = np.maximum.reduceat(score, starts)
    e = np.exp(score - mx[race_of])
    den = np.add.reduceat(e, starts)
    removed = np.zeros(len(sizes)); tot = 0.0; norm = 0.0
    for j, w in enumerate(weights):
        if j > 0:
            removed += e[top[:, j - 1]]
        if w <= 0:
            continue
        d = np.clip(den - removed, 1e-300, None)
        tot += w * (np.log(d) + mx - score[top[:, j]]).sum(); norm += w * len(sizes)
    return tot / norm


S_tr = stack(tr); S_ev = stack(ev)
F = {}
for name, wts in [("win_only(1,0,0)", (1, 0, 0)), ("v2/v4(1,0.5,0.25)", (1, 0.5, 0.25)), ("top3_direct(0,1,1)", (0, 1, 1)), ("stage2_only(0,1,0)", (0, 1, 0)), ("stage3_only(0,0,1)", (0, 0, 1))]:
    sizes, starts, race_of, lq, top = S_tr
    b = float(minimize_scalar(lambda b: pl_nll(b * lq, sizes, starts, race_of, top, wts), bounds=(0.2, 2.0), method="bounded").x)
    F[name] = round(b, 4)
F["implied_tau(v2/v4)= b_win / b_(1,.5,.25)"] = round(F["win_only(1,0,0)"] / F["v2/v4(1,0.5,0.25)"], 4)
F["implied_tau(top3_direct)"] = round(F["win_only(1,0,0)"] / F["top3_direct(0,1,1)"], 4)
res["F_market_coef_by_stage_weights(train)"] = F
print(F, flush=True)

# L2 の縮み(標準化した log q、勝ちだけ、fit_conditional_logit と同じ正規化)
sizes, starts, race_of, lq, top = S_tr
mu, sd = lq.mean(), lq.std()
z = (lq - mu) / sd
L2 = {}
for l2 in [0.0, 0.001, 0.003, 0.01, 0.03, 0.1]:
    w = float(minimize_scalar(lambda w: pl_nll(w * z, sizes, starts, race_of, top, (1, 0, 0)) + l2 * w * w, bounds=(0.0, 5.0), method="bounded").x)
    b_eff = w / sd
    s2, st2, ro2, lq2, top2 = S_ev
    ll = pl_nll(b_eff * lq2, s2, st2, ro2, top2, (1, 0, 0))
    L2[str(l2)] = {"b_eff": round(b_eff, 4), "eval_win_logloss": round(ll, 5)}
res["F_L2_shrink_market_only(train→eval)"] = L2
res["F_sd_logq_pooled"] = round(float(sd), 4)
print(L2, flush=True)


# ---- G: 2・3着の強さのスプライン ----
def rcs(x, knots):
    t = knots; k = len(t)
    def pos(u):
        return np.clip(u, 0, None) ** 3
    cols = [x]
    for j in range(k - 2):
        h = pos(x - t[j]) - pos(x - t[k - 2]) * (t[k - 1] - t[j]) / (t[k - 1] - t[k - 2]) + pos(x - t[k - 1]) * (t[k - 2] - t[j]) / (t[k - 1] - t[k - 2])
        cols.append(h / (t[k - 1] - t[0]) ** 2)
    return np.vstack(cols).T


b_win = F["win_only(1,0,0)"]


def lp_of(races):
    out = []
    for r in races:
        p = np.power(r["q"], b_win); p /= p.sum(); out.append(np.log(p))
    return out


lp_tr = np.concatenate(lp_of(tr)); lp_ev_list = lp_of(ev)
knots = np.quantile(lp_tr, [0.05, 0.35, 0.65, 0.95])
B_tr = rcs(lp_tr, knots)


def stage_nll(c, stage):
    g = B_tr @ c
    mx = np.maximum.reduceat(g, starts)
    e = np.exp(g - mx[race_of])
    den = np.add.reduceat(e, starts)
    for j in range(stage):
        den = den - e[top[:, j]]
    den = np.clip(den, 1e-300, None)
    return (np.log(den) + mx - g[top[:, stage]]).sum() / len(sizes)


coef = {}
for stage in (1, 2):
    x0 = np.array([0.8, 0.0, 0.0])
    r_ = minimize(lambda c: stage_nll(c, stage), x0, method="Nelder-Mead", options={"xatol": 1e-5, "fatol": 1e-8, "maxiter": 4000})
    coef[stage] = r_.x
    lam_nll = minimize_scalar(lambda l: stage_nll(np.array([l, 0.0, 0.0]), stage), bounds=(0.2, 1.5), method="bounded")
    res[f"G_stage{stage+1}_spline_coef"] = [round(float(v), 4) for v in r_.x]
    res[f"G_stage{stage+1}_train_nll_spline_vs_lambda"] = [round(float(r_.fun), 6), round(float(lam_nll.fun), 6), round(float(lam_nll.x), 4)]
lam = {1: res["G_stage2_train_nll_spline_vs_lambda"][2], 2: res["G_stage3_train_nll_spline_vs_lambda"][2]}
print(res, flush=True)


def top3_custom(p, w2, w3):
    n = len(p)
    pair = p[:, None] * w2[None, :] / np.clip(1.0 - w2[:, None], 1e-12, None)
    np.fill_diagonal(pair, 0.0)
    top2 = p + pair.sum(axis=0)
    denom = np.clip(1.0 - w3[:, None] - w3[None, :], 1e-12, None)
    tri = pair[:, :, None] * w3[None, None, :] / denom[:, :, None]
    idx = np.arange(n)
    tri[idx, :, idx] = 0.0; tri[:, idx, idx] = 0.0; tri[idx, idx, :] = 0.0
    return top2, top2 + tri.sum(axis=(0, 1)), pair


cal = {v: {"top3": defaultdict(lambda: [0.0, 0]), "dec": defaultdict(lambda: [0.0, 0, 0]), "pair": defaultdict(lambda: [0.0, 0])} for v in ("lambda", "spline")}
ll3 = {"lambda": 0.0, "spline": 0.0}; n3 = 0


def pair_cat(i, j):
    a, b = i + 1, j + 1
    if a == 1 and b == 2: return "1-2"
    if a == 1 and b <= 5: return "1-(3..5)"
    if a == 1: return "1-(6+)"
    if b <= 5: return "(2..5)-(2..5)"
    if a <= 5: return "(2..5)-(6+)"
    return "(6+)-(6+)"


for r, lp in zip(ev, lp_ev_list):
    n = len(lp)
    if n < 8:
        continue
    p = np.exp(lp)
    B = rcs(lp, knots)
    ws = {}
    for v in ("lambda", "spline"):
        if v == "lambda":
            g2 = lam[1] * lp; g3 = lam[2] * lp
        else:
            g2 = B @ coef[1]; g3 = B @ coef[2]
        w2 = np.exp(g2 - g2.max()); w2 /= w2.sum(); w3 = np.exp(g3 - g3.max()); w3 /= w3.sum()
        t2, t3, pair = top3_custom(p, w2, w3)
        first2 = set(r["ord"][:2].tolist())
        for i in range(n):
            y = int(r["fp"][i] <= 3)
            c = cal[v]["top3"][pop_band(i + 1)]; c[0] += t3[i]; c[1] += y
            d = min(int(t3[i] * 10), 9); c = cal[v]["dec"][d]; c[0] += t3[i]; c[1] += y; c[2] += 1
            tt = min(max(t3[i], 1e-9), 1 - 1e-9)
            ll3[v] -= y * math.log(tt) + (1 - y) * math.log(1 - tt)
        qn = pair + pair.T
        for i in range(n):
            for j in range(i + 1, n):
                c = cal[v]["pair"][pair_cat(i, j)]; c[0] += qn[i, j]; c[1] += int({i, j} == first2)
    n3 += n
G = {}
for v in cal:
    G[v] = {"top3_by_pop": {pb: round(cal[v]["top3"][pb][1] / cal[v]["top3"][pb][0], 3) for pb in POP_BANDS},
            "top3_by_decile": {f"{d/10:.1f}": [cal[v]["dec"][d][2], round(cal[v]["dec"][d][1] / cal[v]["dec"][d][0], 3)] for d in sorted(cal[v]["dec"])},
            "quinella_by_pair": {k: round(c[1] / c[0], 3) for k, c in sorted(cal[v]["pair"].items())},
            "top3_binary_logloss_per_horse": round(ll3[v] / n3, 5)}
res["G_eval_2023"] = G
res["G_knots_logp"] = [round(float(k), 3) for k in knots]
json.dump(res, open(BASE + "harv2_out.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(G, ensure_ascii=False, indent=1))
