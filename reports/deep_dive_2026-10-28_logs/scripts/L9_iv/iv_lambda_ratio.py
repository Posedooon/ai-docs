"""L9_iv: L9-I3 の受け入れ試験が既存の λ で通るかの記述(1 設定だけ。結果を見て λ を足さない)。
keiba_hist.db 読み取り専用、中央 2020-01-01〜2023-09-30。除外・1 番人気の定義・区間は L9 の l9_market_structure.py と同じ。
λ2 = 0.838、λ3 = 0.708(phase31 で 2020〜2025 の確定オッズの市場に当てた値、phase31_horse_aptitude_design.md:99)。
win = 1/o の正規化(L9 と同じ。phase31 の「補正」は掛けない)。
切り口: 人気 1-2・1-3・2-3 の 馬連・ワイド、3連複 1-2-3 の 実際 ÷ 見込み(7 比)を λ=1 と λ=(0.838,0.708) で。
"""
import sqlite3, math, json, hashlib
from collections import defaultdict
from itertools import permutations
import numpy as np

ROOT = "C:/Users/kudou/競馬AI"
D0, D1 = "2020-01-01", "2023-09-30"
OUT = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L9_iv/iv_lambda_ratio_out.json"
LAMS = {"lam1": (1.0, 1.0), "phase31": (0.838, 0.708)}

con = sqlite3.connect(f"file:{ROOT}/keiba_hist.db?mode=ro", uri=True, timeout=5)
cur = con.cursor()
races = {r[0]: r[1] for r in cur.execute("select race_id, date from races where date between ? and ?", (D0, D1))}
assert max(races.values()) <= D1
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in cur.execute("select race_id, bet_type, combination, payout_yen from payouts"):
    if rid in races and bt in ("単勝", "複勝", "馬連", "ワイド", "3連複"):
        pay[rid][bt][comb] = yen or 0
con.close()


def npow(p, lam):
    x = np.power(np.clip(p, 1e-12, None), lam)
    return x / x.sum()


def finish(p, l2, l3):
    q = npow(p, l2); r = npow(p, l3)
    pair = p[:, None] * q[None, :] / np.clip(1 - q[:, None], 1e-12, None)
    np.fill_diagonal(pair, 0)
    denom = np.clip(1 - r[:, None] - r[None, :], 1e-12, None)
    tri = pair[:, :, None] * r[None, None, :] / denom[:, :, None]
    n = len(p); idx = np.arange(n)
    tri[idx, :, idx] = 0; tri[:, idx, idx] = 0; tri[idx, idx, :] = 0
    return pair, tri


k2 = lambda a, b: "-".join(str(x) for x in sorted((a, b)))
k3 = lambda a, b, c: "-".join(str(x) for x in sorted((a, b, c)))
cell = lambda: defaultdict(lambda: [0.0, 0.0])
tab = defaultdict(cell)
used = 0
for rid, rows in ent.items():
    d = races[rid]
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] is not None and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1.0 / r[2] for r in st) < 1.05:
        continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr:
        continue
    used += 1
    pool = [r for r in rows if r[2] is not None and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    st.sort(key=lambda r: (r[3], r[0]))
    m = [r[0] for r in st[:3]]
    hn = [r[0] for r in pool]
    ix = {h: i for i, h in enumerate(hn)}
    p = np.array([1.0 / r[2] for r in pool]); p = p / p.sum()
    for lk, (l2, l3) in LAMS.items():
        pair, tri = finish(p, l2, l3)
        for (a, b), lab in (((m[0], m[1]), "1-2"), ((m[0], m[2]), "1-3"), ((m[1], m[2]), "2-3")):
            i, j = ix[a], ix[b]
            hq = pair[i, j] + pair[j, i]
            hw = (tri[i, j, :].sum() + tri[j, i, :].sum() + tri[i, :, j].sum() + tri[j, :, i].sum()
                  + tri[:, i, j].sum() + tri[:, j, i].sum())
            for bt, h in (("馬連", hq), ("ワイド", hw)):
                if bt not in pr:
                    continue
                y = pr[bt].get(k2(a, b), 0)
                c = tab[(lk, bt, lab)][d]; c[0] += h; c[1] += 1 if y > 0 else 0
        if "3連複" in pr:
            i, j, k = (ix[x] for x in m)
            h = sum(tri[a, b, c] for a, b, c in permutations((i, j, k)))
            y = pr["3連複"].get(k3(*m), 0)
            c = tab[(lk, "3連複", "1-2-3")][d]; c[0] += h; c[1] += 1 if y > 0 else 0


def summ(cl):
    S = sum(v[0] for v in cl.values()); P = sum(v[1] for v in cl.values()); n = len(cl)
    r = P / S
    se = math.sqrt(sum((v[1] - r * v[0]) ** 2 for v in cl.values()) * n / (n - 1)) / S
    return {"ratio": round(r, 3), "lo": round(r - 1.96 * se, 3), "hi": round(r + 1.96 * se, 3), "days": n}


res = {"meta": {"period": [D0, D1], "used": used, "lams": LAMS,
                "script_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest()},
       "results": {"|".join(k): summ(v) for k, v in sorted(tab.items())}}
json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
