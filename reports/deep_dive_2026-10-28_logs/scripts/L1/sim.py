"""A: 市場の構造(結果を使わない) / B: 雑音だけのモデルの模擬(真の確率 = 市場 q と置く) / D: 模擬モデルの p/q 帯の回収率(実際の払戻)。
真の確率を q と置くので B は結果を使わない。D だけが確定の払戻を使う。"""
import json, math, sys
import numpy as np
from scipy.optimize import minimize_scalar
from common import load, harville_top, odds_band, ratio_band, RATIO_BANDS, pop_band, POP_BANDS, BASE

rs = load()
print("races (flat)", len(rs))
n_r = len(rs)
sizes = np.array([len(r["q"]) for r in rs])
starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
race_of = np.repeat(np.arange(n_r), sizes)
q = np.concatenate([r["q"] for r in rs]); logq = np.log(q)
odds = np.concatenate([r["odds"] for r in rs])
popk = np.concatenate([np.arange(1, len(r["q"]) + 1) for r in rs])  # 人気順に並べてある
winpay = np.concatenate([r["winpay"] for r in rs]); plcpay = np.concatenate([r["plcpay"] for r in rs])
pband = np.array([pop_band(x) for x in popk])
N = len(q)
res = {"races": n_r, "horses": int(N)}

# ---- A: 市場の構造 ----
lr = np.maximum.reduceat(logq, starts) - np.minimum.reduceat(logq, starts)
res["A_logq_range_median"] = float(np.median(lr))
res["A_logq_range_p10_p90"] = [float(np.percentile(lr, 10)), float(np.percentile(lr, 90))]
mean_r = np.add.reduceat(logq, starts) / sizes
sd = np.sqrt(np.add.reduceat((logq - mean_r[race_of]) ** 2, starts) / sizes)
res["A_logq_sd_median"] = float(np.median(sd))
H = -np.add.reduceat(q * logq, starts)
res["A_market_entropy_mean(=期待の対数損失, 真=q)"] = float(H.mean())
res["A_uniform_logloss"] = float(np.log(sizes).mean())
res["A_mean_field"] = float(sizes.mean())
bands = np.array([odds_band(o) for o in odds])
res["A_band_share"] = {b: float((bands == b).mean()) for b in ["1-5", "5-20", "20+"]}
res["A_band_qmean"] = {b: float(q[bands == b].mean()) for b in ["1-5", "5-20", "20+"]}
# A1 の calibration.json から: 帯の平均勝率の対比(log 比)
res["A_market_log_ratio_band1_vs_20plus"] = float(np.log(q[bands == "1-5"].mean() / q[bands == "20+"].mean()))


def softmax_by_race(s):
    mx = np.maximum.reduceat(s, starts)
    e = np.exp(s - mx[race_of])
    return e / np.add.reduceat(e, starts)[race_of]


def exp_nll(beta, s):
    p = softmax_by_race(beta * s)
    return -(q * np.log(p)).sum() / n_r


def fit_beta(s):
    return float(minimize_scalar(lambda b: exp_nll(b, s), bounds=(0.01, 5.0), method="bounded").x)


def metrics(p):
    m = {}
    m["gap_vs_market"] = float((q * (logq - np.log(p))).sum() / n_r)
    m["band_ratio_pred_over_actual"] = {b: float(p[bands == b].sum() / q[bands == b].sum()) for b in ["1-5", "5-20", "20+"]}
    edges = [0, 0.02, 0.05, 0.1, 0.2, 0.3, 1.01]
    own = {}
    for lo, hi in zip(edges[:-1], edges[1:]):
        k = (p >= lo) & (p < hi)
        if k.sum():
            own[f"{lo}-{hi}"] = round(float(q[k].sum() / p[k].sum()), 3)
    m["own_calib_actual_over_pred(p の帯)"] = own
    lp = np.log(p)
    m["logp_range_median"] = float(np.median(np.maximum.reduceat(lp, starts) - np.minimum.reduceat(lp, starts)))
    # ◎ = p 最大
    pick = np.array([s + int(np.argmax(p[s:s + n])) for s, n in zip(starts, sizes)])
    m["pick_is_fav_share"] = float((popk[pick] == 1).mean())
    m["pick_odds_ge20_share"] = float((odds[pick] >= 20).mean())
    m["pick_win_roi"] = float(winpay[pick].sum() / (100 * n_r))
    m["pick_plc_roi"] = float(plcpay[pick].sum() / (100 * n_r))
    return m, pick


SIG = [0.6, 0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.4]
SEEDS = [0, 1, 2]
res["B_sim"] = {}
store = {}
for sig in SIG:
    acc = []
    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        s = logq + sig * rng.standard_normal(N)
        beta = fit_beta(s)
        p = softmax_by_race(beta * s)
        m, pick = metrics(p)
        m["beta"] = beta
        acc.append(m)
        store[(sig, seed)] = (p, pick)
    # 平均(数値の項だけ)
    def avg(key):
        v = [a[key] for a in acc]
        if isinstance(v[0], dict):
            return {k: round(float(np.mean([x[k] for x in v])), 3) for k in v[0]}
        return round(float(np.mean(v)), 4)
    res["B_sim"][str(sig)] = {k: avg(k) for k in acc[0]}
    print(sig, res["B_sim"][str(sig)]["gap_vs_market"], res["B_sim"][str(sig)]["band_ratio_pred_over_actual"], res["B_sim"][str(sig)]["pick_is_fav_share"], flush=True)

# ---- B2: 確信度(◎の Harville 3着内, λ=1)と自分の校正: 真 = Harville(q, λ=1)。σ は A1 の gap に最も近い物 ----
def closest(target):
    return min(SIG, key=lambda s: abs(res["B_sim"][str(s)]["gap_vs_market"] - target))

sig_a1 = closest(0.395); sig_v2 = closest(0.246)
res["B_sigma_matched"] = {"A1(gap 0.395)": sig_a1, "v2(gap 0.246)": sig_v2}
p, pick = store[(sig_a1, 0)]
conf = np.zeros(n_r); t_true = np.zeros(n_r)
for i, (s, n) in enumerate(zip(starts, sizes)):
    _, t3m, _ = harville_top(p[s:s + n]); _, t3q, _ = harville_top(q[s:s + n])
    j = pick[i] - s
    conf[i] = t3m[j]; t_true[i] = t3q[j]
cut = np.quantile(conf, [0.2, 0.4, 0.6, 0.8])
grade = np.digitize(conf, cut)  # 0=最低 .. 4=最高
res["B2_conf_quintiles(σ=A1)"] = {}
for g in range(5):
    k = grade == g
    res["B2_conf_quintiles(σ=A1)"][["D", "C", "B", "A", "S"][g]] = {
        "races": int(k.sum()), "pred_top3(model)": round(float(conf[k].mean()), 3), "true_top3(q)": round(float(t_true[k].mean()), 3),
        "actual/pred": round(float(t_true[k].mean() / conf[k].mean()), 3),
        "pick_fav_share": round(float((popk[pick[k]] == 1).mean()), 3),
        "pick_plc_roi(実払戻)": round(float(plcpay[pick[k]].sum() / (100 * k.sum())), 3),
        "pick_win_roi(実払戻)": round(float(winpay[pick[k]].sum() / (100 * k.sum())), 3)}
res["B2_overall_actual_over_pred_top3_pick"] = round(float(t_true.mean() / conf.mean()), 3)

# ---- D: 雑音だけのモデルで p/q 帯の回収率(実際の確定払戻)。情報ゼロでも帯が下がるか ----
for lab, sig in [("A1", sig_a1), ("v2", sig_v2)]:
    out = {}
    for seed in SEEDS:
        p, _ = store[(sig, seed)]
        rb = np.array([ratio_band(x) for x in p / q])
        for b in RATIO_BANDS:
            k = rb == b
            o = out.setdefault(b, {"n": [], "win": [], "plc": [], "fav_share": [], "odds_med": []})
            o["n"].append(int(k.sum())); o["win"].append(winpay[k].sum() / (100 * k.sum())); o["plc"].append(plcpay[k].sum() / (100 * k.sum()))
            o["fav_share"].append(float((popk[k] <= 3).mean())); o["odds_med"].append(float(np.median(odds[k])))
        # 人気の帯をそろえた差(r>=1.3 - 同じ人気の帯の全馬)、r>=1.3 の頭数で重み付け
        rr = p / q
        num_w = num_p = den = 0.0
        for pb in POP_BANDS:
            kb = pband == pb
            ks = kb & (rr >= 1.3)
            if ks.sum() == 0:
                continue
            dw = winpay[ks].mean() / 100 - winpay[kb].mean() / 100
            dp = plcpay[ks].mean() / 100 - plcpay[kb].mean() / 100
            num_w += dw * ks.sum(); num_p += dp * ks.sum(); den += ks.sum()
        o2 = out.setdefault("popaligned_r>=1.3_minus_all", {"win": [], "plc": [], "n": []})
        o2["win"].append(num_w / den); o2["plc"].append(num_p / den); o2["n"].append(int(den))
    out = {b: {k: round(float(np.mean(v)), 3) for k, v in o.items()} for b, o in out.items()}
    res[f"D_null_ratio_band_roi(σ={sig}, {lab})"] = out

json.dump(res, open(BASE + "sim_out.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps({k: v for k, v in res.items() if not k.startswith("B_sim")}, ensure_ascii=False, indent=1))
