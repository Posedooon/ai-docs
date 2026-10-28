"""C: 市場 q の Harville(λ)の人気別の校正、b(穴バイアスのべき)、組の確率の偏り。
E: 市場だけで作った「自信」(1 番人気の 3着内確率)の 5 分位ごとの回収率。
学習 2020-01〜2022-12、評価 2023-01〜09(keiba_hist、確定オッズ、平地)。"""
import json, math
from collections import defaultdict
import numpy as np
from scipy.optimize import minimize_scalar
from common import load, harville_top, pop_band, POP_BANDS, BASE

rs = load()
for r in rs:
    order = np.lexsort((r["hn"], r["fp"]))  # 着順→馬番
    r["ord"] = order[:3]
tr = [r for r in rs if r["date"] <= "2022-12-31"]
ev = [r for r in rs if r["date"] >= "2023-01-01"]
res = {"n_train": len(tr), "n_eval": len(ev)}


def nll_b(b, races):
    t = 0.0
    for r in races:
        lq = np.log(r["q"]); w = r["ord"][0]
        s = b * lq; m = s.max()
        t -= s[w] - (m + math.log(np.exp(s - m).sum()))
    return t


b_hat = float(minimize_scalar(lambda b: nll_b(b, tr), bounds=(0.5, 1.5), method="bounded").x)
res["C_b_win_power(train)"] = b_hat
res["C_eval_logloss_q"] = nll_b(1.0, ev) / len(ev)
res["C_eval_logloss_qb"] = nll_b(b_hat, ev) / len(ev)


def pw(p, lam):
    x = np.power(p, lam); return x / x.sum()


def nll_stage(lam, races, stage, b):
    t = 0.0
    for r in races:
        p = pw(r["q"], b)
        w = pw(p, lam)
        gone = r["ord"][:stage]; tgt = r["ord"][stage]
        t -= math.log(w[tgt]) - math.log(max(1.0 - w[gone].sum(), 1e-12))
    return t


lam2 = float(minimize_scalar(lambda x: nll_stage(x, tr, 1, b_hat), bounds=(0.2, 1.5), method="bounded").x)
lam3 = float(minimize_scalar(lambda x: nll_stage(x, tr, 2, b_hat), bounds=(0.2, 1.5), method="bounded").x)
lam2_q = float(minimize_scalar(lambda x: nll_stage(x, tr, 1, 1.0), bounds=(0.2, 1.5), method="bounded").x)
lam3_q = float(minimize_scalar(lambda x: nll_stage(x, tr, 2, 1.0), bounds=(0.2, 1.5), method="bounded").x)
res["C_lambda(train, on q^b)"] = [lam2, lam3]
res["C_lambda(train, on raw q)"] = [lam2_q, lam3_q]
print("b", b_hat, "lam", lam2, lam3, lam2_q, lam3_q, flush=True)

# --- 評価: 人気帯ごとの 勝ち・3着内・連対の 実際/見込み ---
variants = {"raw_q_lam1": (1.0, 1.0, 1.0), "raw_q_lamfit": (1.0, lam2_q, lam3_q), "qb_lamfit": (b_hat, lam2, lam3)}
cal = {v: {"win": defaultdict(lambda: [0.0, 0]), "top2": defaultdict(lambda: [0.0, 0]), "top3": defaultdict(lambda: [0.0, 0]),
           "top3_dec": defaultdict(lambda: [0.0, 0, 0])} for v in variants}
pairs = {v: defaultdict(lambda: [0.0, 0]) for v in variants}


def pair_cat(i, j):  # i<j の人気の添字(0 始まり)
    a, b = i + 1, j + 1
    if a == 1 and b == 2: return "1-2"
    if a == 1 and b <= 5: return "1-(3..5)"
    if a == 1: return "1-(6+)"
    if b <= 5: return "(2..5)-(2..5)"
    if a <= 5: return "(2..5)-(6+)"
    return "(6+)-(6+)"


for r in ev:
    n = len(r["q"])
    pos = r["fp"]
    first2 = set(r["ord"][:2].tolist())
    for v, (b, l2, l3) in variants.items():
        p = pw(r["q"], b)
        t2, t3, pair = harville_top(p, l2, l3)
        for i in range(n):
            pb = pop_band(i + 1)
            c = cal[v]["win"][pb]; c[0] += p[i]; c[1] += int(i == r["ord"][0])
            c = cal[v]["top2"][pb]; c[0] += t2[i]; c[1] += int(i in first2)
            if n >= 8:
                c = cal[v]["top3"][pb]; c[0] += t3[i]; c[1] += int(pos[i] <= 3)
                d = min(int(t3[i] * 10), 9)
                c = cal[v]["top3_dec"][d]; c[0] += t3[i]; c[1] += int(pos[i] <= 3); c[2] += 1
        qn = pair + pair.T
        for i in range(n):
            for j in range(i + 1, n):
                c = pairs[v][pair_cat(i, j)]; c[0] += qn[i, j]; c[1] += int({i, j} == first2)
out = {}
for v in variants:
    o = {}
    for k in ("win", "top2", "top3"):
        o[k] = {pb: {"pred": round(cal[v][k][pb][0], 1), "act": cal[v][k][pb][1], "act/pred": round(cal[v][k][pb][1] / cal[v][k][pb][0], 3)} for pb in POP_BANDS}
    o["top3_by_pred_decile"] = {f"{d/10:.1f}": {"n": cal[v]["top3_dec"][d][2], "act/pred": round(cal[v]["top3_dec"][d][1] / cal[v]["top3_dec"][d][0], 3)} for d in sorted(cal[v]["top3_dec"])}
    o["quinella_by_pop_pair"] = {k: {"pred": round(pv[0], 1), "act": pv[1], "act/pred": round(pv[1] / pv[0], 3)} for k, pv in sorted(pairs[v].items())}
    out[v] = o
res["C_eval_calibration"] = out

# --- E: 市場だけの「自信」= 1 番人気の 3着内確率(qb_lamfit)の 5 分位(学習期間の分位点)ごとの回収率(全期間、確定払戻) ---
def fav_conf(r):
    p = pw(r["q"], b_hat)
    _, t3, _ = harville_top(p, lam2, lam3)
    return float(t3[0]) if len(p) >= 8 else float(harville_top(p, lam2, lam3)[0][0])

for r in rs:
    r["conf"] = fav_conf(r)
cuts = np.quantile([r["conf"] for r in tr], [0.2, 0.4, 0.6, 0.8]).tolist()
res["E_conf_cuts(train)"] = cuts
acc = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))  # (grade, bet) -> date -> [stake, pay]
for r in rs:
    g = ["D", "C", "B", "A", "S"][int(np.digitize(r["conf"], cuts))]
    d = r["date"]
    k2 = "-".join(str(x) for x in sorted((int(r["hn"][0]), int(r["hn"][1]))))
    for bet, pay in [("fav_plc", r["plcpay"][0]), ("fav_win", r["winpay"][0]), ("wide_1-2", r["WD"].get(k2, 0)), ("quin_1-2", r["Q"].get(k2, 0)),
                     ("pop2_plc", r["plcpay"][1]), ("pop3_plc", r["plcpay"][2])]:
        c = acc[(g, bet)][d]; c[0] += 100; c[1] += pay or 0
E = {}
for (g, bet), cl in sorted(acc.items()):
    S = sum(v[0] for v in cl.values()); Pp = sum(v[1] for v in cl.values()); rr = Pp / S; nd = len(cl)
    se = math.sqrt(sum((v[1] - rr * v[0]) ** 2 for v in cl.values()) * nd / (nd - 1)) / S
    E.setdefault(bet, {})[g] = f"{rr*100:.1f} [{(rr-1.96*se)*100:.1f},{(rr+1.96*se)*100:.1f}] n={int(S/100)}"
res["E_market_conf_quintile_roi"] = E
json.dump(res, open(BASE + "harv_out.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
