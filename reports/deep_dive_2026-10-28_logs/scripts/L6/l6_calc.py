"""L6 の計算(読み取り専用。keiba_hist.db 中央 2020-01-01〜2023-09-30、市場とレースの構造だけ)。
C1 消しの換金の上限: 1 番人気の複勝の当たり/外れで分けた、ほかの人気馬の券の回収率。
C2 週ごとの回収率のゆれ: 市場の平均の買い方を週 n 点で買ったときの、週・累積の回収率の分布(無作為の再標本)。
出力は同じフォルダの l6_out.txt。
"""
import math
import sqlite3
from collections import defaultdict
from itertools import combinations, permutations
from pathlib import Path

import numpy as np

OUT = Path(__file__).with_name("l6_out.txt")
DB = "file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro"
D0, D1 = "2020-01-01", "2023-09-30"
lines = []


def P(*a):
    lines.append(" ".join(str(x) for x in a))


con = sqlite3.connect(DB, uri=True, timeout=5)
cur = con.cursor()
races = {r: d for r, d in cur.execute("select race_id, date from races where date between ? and ?", (D0, D1))}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in cur.execute("select race_id, bet_type, combination, payout_yen from payouts"):
    if rid in races:
        pay[rid][bt][comb] = yen or 0
con.close()
assert max(races.values()) <= D1, "期間の外"

k2 = lambda a, b: "-".join(str(x) for x in sorted((a, b)))
k3 = lambda a, b, c: "-".join(str(x) for x in sorted((a, b, c)))

# ---- 1 レースごとの行(除外は roi.py と同じ)
rows = []  # dict per race
skipped = 0
for rid, rs in ent.items():
    st = [r for r in rs if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1 / r[2] for r in st) < 1.05:
        skipped += 1
        continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr:
        skipped += 1
        continue
    st.sort(key=lambda r: (r[3], r[0]))
    m = [r[0] for r in st]
    W, F, Q, WD, T, TT = (pr.get(x, {}) for x in ("単勝", "複勝", "馬連", "ワイド", "3連複", "3連単"))
    fav_in = F.get(str(m[0]), 0) > 0
    d = dict(date=races[rid], n=len(st), fav_in=fav_in)
    d["fav_place"] = F.get(str(m[0]), 0)
    d["fav_win"] = W.get(str(m[0]), 0)
    d["p2_place"] = F.get(str(m[1]), 0)
    d["p3_place"] = F.get(str(m[2]), 0)
    d["p234_place"] = sum(F.get(str(h), 0) for h in m[1:4])  # 3 点
    d["p2_win"] = W.get(str(m[1]), 0)
    d["wide23"] = WD.get(k2(m[1], m[2]), 0) if WD else None
    d["quin23"] = Q.get(k2(m[1], m[2]), 0) if Q else None
    d["trio234"] = T.get(k3(m[1], m[2], m[3]), 0) if T else None
    d["wide12"] = WD.get(k2(m[0], m[1]), 0) if WD else None
    # 参考の買い目の形を人気で置き換えた物(roi2.py の「総合 5.4 中央の形」と同じ: 単勝 1・2 番人気 + 複勝 1 番人気 + 馬連 1・2→1〜5 の 7 点)
    qs = set()
    for a in m[:2]:
        for b in m[:5]:
            if a != b:
                qs.add(k2(a, b))
    d["plan_stake"] = 200 + 100 + 100 * len(qs)
    d["plan_pay"] = W.get(str(m[0]), 0) + W.get(str(m[1]), 0) + F.get(str(m[0]), 0) + sum(Q.get(k, 0) for k in qs)
    t6 = [k3(m[0], a, b) for a, b in combinations(m[1:5], 2)]
    d["trio6"] = sum(T.get(k, 0) for k in t6) if T else None
    d["p8_win"] = W.get(str(m[7]), 0) if len(m) >= 8 else None
    rows.append(d)
P(f"races used {len(rows)} skipped {skipped} period {min(r['date'] for r in rows)}..{max(r['date'] for r in rows)}")


def roi_ci(sel, key, stake):
    """開催日のまとまりで 95%(デルタ法)。sel = 行の一覧。"""
    cl = defaultdict(lambda: [0.0, 0.0])
    for r in sel:
        v = r[key]
        if v is None:
            continue
        cl[r["date"]][0] += stake
        cl[r["date"]][1] += v
    S = sum(a for a, _ in cl.values())
    Pp = sum(b for _, b in cl.values())
    if not S:
        return None, None, None, 0
    q = Pp / S
    n = len(cl)
    se = math.sqrt(sum((b - q * a) ** 2 for a, b in cl.values()) * n / (n - 1)) / S
    return q, q - 1.96 * se, q + 1.96 * se, int(S / stake)


# ---- C1
P("== C1 1 番人気の複勝の当たり/外れ別の、ほかの券の回収率(%)")
fin = [r for r in rows if r["fav_in"]]
fout = [r for r in rows if not r["fav_in"]]
p_in = len(fin) / len(rows)
P(f"P(1 番人気の複勝が当たる) = {p_in*100:.1f}%  (n={len(rows)})")
bets = [("fav_place", 100, "1 番人気 複勝"), ("fav_win", 100, "1 番人気 単勝"), ("p2_place", 100, "2 番人気 複勝"), ("p3_place", 100, "3 番人気 複勝"),
        ("p234_place", 300, "2〜4 番人気 複勝 3 点"), ("p2_win", 100, "2 番人気 単勝"), ("wide23", 100, "ワイド 2-3 番人気"),
        ("quin23", 100, "馬連 2-3 番人気"), ("trio234", 100, "3連複 2-3-4 番人気"), ("wide12", 100, "ワイド 1-2 番人気")]
c1 = {}
for key, stake, lab in bets:
    a = roi_ci(rows, key, stake)
    b = roi_ci(fin, key, stake)
    c = roi_ci(fout, key, stake)
    c1[key] = (a[0], b[0], c[0])
    P(f"{lab}\t全体 {a[0]*100:.1f} [{a[1]*100:.1f},{a[2]*100:.1f}] n={a[3]}\t1番人気 3着内 {b[0]*100:.1f} [{b[1]*100:.1f},{b[2]*100:.1f}]\t"
      f"1番人気 3着外 {c[0]*100:.1f} [{c[1]*100:.1f},{c[2]*100:.1f}]")
P("-- 1 番人気の 3着内が δpt 減ったときの見込み(条件つきの回収率は変わらないと置く。推測の式)")
P("δ\t" + "\t".join(lab for _, _, lab in bets))
for delta in (2.9, 4.3, 5.5, 6.6, 17.5):
    dd = delta / 100
    vals = []
    for key, _, _ in bets:
        allr, rin, rout = c1[key]
        if key in ("fav_place",):
            v = allr * (p_in - dd) / p_in  # 当たりの配当は変わらないと置く
        else:
            v = allr + dd * (rout - rin)
        vals.append(f"{v*100:.1f}")
    P(f"{delta}\t" + "\t".join(vals))

# ---- C2 週のゆれ
P("== C2 市場の平均の買い方を週ごとに買ったときの回収率のゆれ(無作為の再標本 20,000 回)")
rng = np.random.default_rng(20261028)
strategies = [
    ("複勝 1 番人気 週10点", "fav_place", 100, 10),
    ("単勝 1 番人気 週10点", "fav_win", 100, 10),
    ("ワイド 1-2 番人気 週10点", "wide12", 100, 10),
    ("3連複 1 番人気軸 2〜5 6点 × 週2R(12点)", "trio6", 600, 2),
    ("単勝 8 番人気 週10点", "p8_win", 100, 10),
    ("参考の買い目の形(人気で置換、10点/R)× 週1R", "plan", None, 1),
    ("参考の買い目の形 × 週 13R(買い判定の頻度、phase145 diag 43R/約3.3週)", "plan", None, 13),
]
SIMS = 20000
for lab, key, stake, k in strategies:
    if key == "plan":
        sel = [r for r in rows]
        stk = np.array([r["plan_stake"] for r in sel], float)
        pay_ = np.array([r["plan_pay"] for r in sel], float)
    else:
        sel = [r for r in rows if r[key] is not None]
        stk = np.full(len(sel), float(stake))
        pay_ = np.array([r[key] for r in sel], float)
    true = pay_.sum() / stk.sum()
    res = {}
    for weeks in (1, 4, 12, 26, 52):
        idx = rng.integers(0, len(sel), size=(SIMS, k * weeks))
        roi = pay_[idx].sum(1) / stk[idx].sum(1)
        res[weeks] = roi
    w1 = res[1]
    P(f"{lab}\t真の値 {true*100:.1f}%\t週の SD {w1.std()*100:.0f}pt\t"
      + "\t".join(f"{wk}週: P(≥100%)={np.mean(res[wk] >= 1)*100:.1f}% P(≤70%)={np.mean(res[wk] <= 0.70)*100:.1f}% 中央 {np.median(res[wk])*100:.0f}% 5-95% [{np.percentile(res[wk],5)*100:.0f},{np.percentile(res[wk],95)*100:.0f}]"
                   for wk in (1, 4, 12, 26, 52)))

# 参考の買い目の形: 173R・43R を通しで買ったときの分布(phase145 diag の件数)
sel = rows
stk = np.array([r["plan_stake"] for r in sel], float)
pay_ = np.array([r["plan_pay"] for r in sel], float)
for nR in (43, 173, 500):
    idx = rng.integers(0, len(sel), size=(SIMS, nR))
    roi = pay_[idx].sum(1) / stk[idx].sum(1)
    P(f"参考の買い目の形(人気で置換、真の値 {pay_.sum()/stk.sum()*100:.1f}%)を {nR}R: P(≤70%)={np.mean(roi<=0.70)*100:.1f}% P(≤65%)={np.mean(roi<=0.65)*100:.1f}% "
      f"P(≥100%)={np.mean(roi>=1)*100:.1f}% 5-95% [{np.percentile(roi,5)*100:.0f},{np.percentile(roi,95)*100:.0f}]")

OUT.write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines))
