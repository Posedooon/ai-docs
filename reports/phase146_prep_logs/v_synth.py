"""点検: 合成の払戻の 1 例と境界表の 1 値を、synth_place と独立の実装で再計算する。"""
import itertools, math, os, sys
sys.stdout.reconfigure(encoding="utf-8")
PREP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PREP); sys.path.insert(0, r"C:\Users\kudou\競馬AI")
import numpy as np
import synth_place as sp

def pay(W, hits, R=0.8):
    T = sum(W); S = sum(W[h] for h in hits); D = T - S; P = len(hits)
    out = {}
    for h in hits:
        raw = 100 * R * (W[h] + D / P) / W[h]
        y = math.floor(raw / 10 + 1e-9) * 10
        out[h] = max(y, 100)
    return out

# 1. 8 頭、f=0.9、他 7 頭は等分
W = [0.9] + [0.1 / 7] * 7
for hits in ([1, 2, 3], [0, 1, 2]):
    print("hand", hits, pay(W, hits), " code A", sp.place_payouts(W, hits), " code B", sp.place_payouts(W, hits, burden="B"),
          " A+10", sp.place_payouts(W, hits, plus10=True))
# plus10 の条件(附則5条3項)
hits = [0, 1, 2]; p = pay(W, hits); tot = sum(W[h] * p[h] / 100 for h in hits) + 0.1 * W[0]
print("plus10 判定: 払戻+給付金", round(tot, 4), "> 売得 1.0 ?", tot > 1.0)

# 2. 境界表の 1 値: 12 頭・なだらか・比例する・q=0.90、平均>1.2 の境(表では A .89 / B .93)
N = 12
others = np.exp(np.linspace(0.0, -2.0, N - 1))
def pl_place(s):
    probs = {}
    tot = s.sum()
    for a, b, c in itertools.permutations(range(N), 3):
        pr = s[a] / tot * s[b] / (tot - s[a]) * s[c] / (tot - s[a] - s[b])
        k = tuple(sorted((a, b, c)))
        probs[k] = probs.get(k, 0) + pr
    return probs
lo, hi = -5.0, 20.0
for _ in range(60):
    m = (lo + hi) / 2
    pr = pl_place(np.concatenate([[math.exp(m)], others]))
    qf = sum(v for k, v in pr.items() if 0 in k)
    lo, hi = (m, hi) if qf < 0.90 else (lo, m)
print("q_F =", round(qf, 5))
place_p = np.zeros(N)
for k, v in pr.items():
    for h in k:
        place_p[h] += v
res = {}
for f in np.round(np.arange(0.80, 0.971, 0.01), 2):
    Wv = np.concatenate([[f], (1 - f) * place_p[1:] / place_p[1:].sum()])
    ev = np.zeros(N)
    for k, v in pr.items():
        y = pay(list(Wv), list(k))
        for h in k:
            ev[h] += v * y[h] / 100
    res[f] = ev[1:].mean()
print("A 平均の期待値:", {k: round(v, 3) for k, v in res.items()})
fs = sorted(res); ok = [res[f] > 1.2 for f in fs]
k = len(ok) - 1
while k > 0 and ok[k - 1]:
    k -= 1
print("A 平均>1.2 の境 =", fs[k] if ok[-1] else None, "  q=f=0.90 の平均 =", round(res[0.9], 3))
