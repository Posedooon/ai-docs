"""H: 雑音だけのモデル(情報は市場の雑音版だけ)の順位を印にした「今の買い方の形」(単勝◎○・複勝◎・馬連 ◎○→◎○▲△☆ 7 点)の回収率。
roi_issues の roi2.py と同じ形・同じ払戻。人気で置いた 78.9% と比べる。"""
import json, math
from collections import defaultdict
import numpy as np
from scipy.optimize import minimize_scalar
from common import load, BASE

rs = load()
n_r = len(rs)
sizes = np.array([len(r["q"]) for r in rs]); starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]); race_of = np.repeat(np.arange(n_r), sizes)
q = np.concatenate([r["q"] for r in rs]); logq = np.log(q)


def softmax_by_race(s):
    mx = np.maximum.reduceat(s, starts); e = np.exp(s - mx[race_of]); return e / np.add.reduceat(e, starts)[race_of]


def k2(a, b):
    return "-".join(str(x) for x in sorted((int(a), int(b))))


def shape_roi(rank_lists):
    tot = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for r, m in zip(rs, rank_lists):
        hn = r["hn"]; d = r["date"]
        W = {int(h): w for h, w in zip(hn, r["winpay"])}; Fp = {int(h): f for h, f in zip(hn, r["plcpay"])}
        mk = [int(hn[i]) for i in m[:5]]
        win = W[mk[0]] + W[mk[1]]
        plc = Fp[mk[0]]
        qs = set(k2(a, b) for a in mk[:2] for b in mk[:5] if a != b)
        quin = sum(r["Q"].get(k, 0) or 0 for k in qs)
        for name, s_, p_ in [("total", 300 + 100 * len(qs), win + plc + quin), ("win2", 200, win), ("plc1", 100, plc), ("quin7", 100 * len(qs), quin)]:
            c = tot[name][d]; c[0] += s_; c[1] += p_
    out = {}
    for name, cl in tot.items():
        S = sum(v[0] for v in cl.values()); P = sum(v[1] for v in cl.values()); rr = P / S; nd = len(cl)
        se = math.sqrt(sum((v[1] - rr * v[0]) ** 2 for v in cl.values()) * nd / (nd - 1)) / S
        out[name] = [round(rr * 100, 1), round((rr - 1.96 * se) * 100, 1), round((rr + 1.96 * se) * 100, 1)]
    return out


res = {}
# 人気の印(再現の確認: roi_out2 の 78.9%)
pop_ranks = [list(range(len(r["q"]))) for r in rs]
res["marks_by_popularity"] = shape_roi(pop_ranks)
print(res, flush=True)
for sig in (1.0, 1.7):
    acc = defaultdict(list)
    for seed in (0, 1, 2):
        rng = np.random.default_rng(100 + seed)
        s = logq + sig * rng.standard_normal(len(q))
        beta = float(minimize_scalar(lambda b: -(q * np.log(softmax_by_race(b * s))).sum(), bounds=(0.01, 5), method="bounded").x)
        p = softmax_by_race(beta * s)
        ranks = [list(np.argsort(-p[st:st + n], kind="stable")) for st, n in zip(starts, sizes)]
        o = shape_roi(ranks)
        for k, v in o.items():
            acc[k].append(v[0])
    res[f"marks_by_noise_model_sigma{sig}"] = {k: [round(float(np.mean(v)), 1), round(float(np.min(v)), 1), round(float(np.max(v)), 1)] for k, v in acc.items()}
    print(sig, res[f"marks_by_noise_model_sigma{sig}"], flush=True)
json.dump(res, open(BASE + "sim2_out.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
