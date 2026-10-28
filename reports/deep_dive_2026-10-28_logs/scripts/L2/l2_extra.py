# L2 追加: σ・週の勝ち負けの確率・規則の構成・帯の加重(中央 keiba_hist 2020-01〜2023-09、読み取り専用)
import sqlite3, math, unicodedata
from collections import defaultdict, Counter
from itertools import combinations, permutations
import numpy as np

OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L2/l2_extra_out.txt"
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
cur = con.cursor()
races = {rid: d for rid, d in cur.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'")}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races: ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in cur.execute("select race_id, bet_type, combination, payout_yen from payouts"):
    if rid in races: pay[rid][bt][comb] = yen or 0
con.close()
out = open(OUT, "w", encoding="utf-8")
def P(*a): print(*a, file=out)
def k2(a, b): return "-".join(str(x) for x in sorted((a, b)))
def k3(a, b, c): return "-".join(str(x) for x in sorted((a, b, c)))

def harville(q):
    n = len(q)
    pair = np.outer(q, q) / (1 - q)[:, None]
    np.fill_diagonal(pair, 0.0)
    denom = 1 - q[:, None] - q[None, :]
    denom = np.where(denom <= 1e-12, np.nan, denom)
    tri = pair[:, :, None] * q[None, None, :] / denom[:, :, None]
    idx = np.arange(n)
    tri[idx, :, idx] = 0; tri[:, idx, idx] = 0; tri[idx, idx, :] = 0
    return pair, np.nan_to_num(tri)

rows = []
for rid, es in ent.items():
    st = [r for r in es if r[1] is not None and r[1] > 0 and r[2] and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1 / r[2] for r in st) < 1.05: continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr: continue
    st.sort(key=lambda r: (r[3], r[0]))
    n = len(st); hn = [r[0] for r in st]
    odds = np.array([r[2] for r in st], float); q = (1 / odds) / (1 / odds).sum()
    pair, tri = harville(q)
    place = q + pair.sum(axis=0) if n <= 7 else tri.sum(axis=(1, 2)) + tri.sum(axis=(0, 2)) + tri.sum(axis=(0, 1))
    W = pr.get("単勝", {}); F = pr.get("複勝", {}); Q = pr.get("馬連", {}); WD = pr.get("ワイド", {}); EX = pr.get("馬単", {}); T = pr.get("3連複", {})
    m = hn[:5]
    qs = sorted(set((min(a, b), max(a, b)) for a in (0, 1) for b in range(5) if a != b))
    comp = (1000, W.get(str(m[0]), 0) + W.get(str(m[1]), 0) + F.get(str(m[0]), 0) + sum(Q.get(k2(m[a], m[b]), 0) for a, b in qs))
    fav_plc = (100, F.get(str(m[0]), 0))
    w12 = (100, WD.get(k2(m[0], m[1]), 0))
    exf = (200, EX.get(f"{m[0]}-{m[1]}", 0) + Q.get(k2(m[0], m[1]), 0))
    s = sorted(range(n), key=lambda i: (place[i], q[i]), reverse=True)
    pex = pair[0, 1]; pqn = pex + pair[1, 0]
    trio_tot = 0.0; trio_b = []
    for a, b in combinations(s[1:5], 2):
        trio_tot += sum(tri[x, y, z] for x, y, z in permutations((s[0], a, b))); trio_b.append((s[0], a, b))
    if pex >= 0.15: rule = "exacta"; pa = exf
    elif pqn >= 0.20: rule = "quinella"; pa = (200, Q.get(k2(m[0], m[1]), 0) + WD.get(k2(m[0], m[1]), 0))
    elif place[s[0]] >= 0.60: rule = "place_wide"; pa = (300, F.get(str(hn[s[0]]), 0) + WD.get(k2(hn[s[0]], hn[s[1]]), 0) + WD.get(k2(hn[s[0]], hn[s[2]]), 0))
    elif trio_tot >= 0.25: rule = "trio"; pa = (600, sum(T.get(k3(*(hn[i] for i in tb)), 0) for tb in trio_b))
    else: rule = "default"; pa = (200, WD.get(k2(hn[s[0]], hn[s[1]]), 0) + WD.get(k2(hn[s[0]], hn[s[2]]), 0))
    rows.append(dict(d=races[rid], score=place.max(), rule=rule, comp=comp, fav_plc=fav_plc, w12=w12, exf=exf, planA=pa, fav_odds=odds[0]))

scores = np.array([r["score"] for r in rows])
gc = [np.quantile(scores, x) for x in (0.8, 0.6, 0.4, 0.2)]
def grade(sv):
    for g, c in zip("SABC", gc):
        if sv >= c: return g
    return "D"
P("== 市場版の買い目A: 判定(市場の自信スコアの5分位)ごとの規則の構成(件数)")
tab = defaultdict(Counter); fo = defaultdict(list)
for r in rows:
    g = grade(r["score"]); tab[g][r["rule"]] += 1; fo[g].append(r["fav_odds"])
for g in "SABCD":
    tot = sum(tab[g].values())
    P(g, tot, {k: f"{v} ({v/tot*100:.0f}%)" for k, v in tab[g].most_common()}, f"1番人気の確定単勝オッズ 中央値={np.median(fo[g]):.1f}")

P("== 1 レースあたりの戻りの σ と、件数ごとの標準誤差")
rng = np.random.default_rng(20261028)
for key, lab in [("fav_plc", "複勝1番人気 1点"), ("w12", "ワイド1-2 1点"), ("comp", "5.4中央の形 10点"), ("planA", "市場版の買い目A"), ("exf", "馬単1→2+馬連1-2 2点(全レース)")]:
    r = np.array([x[key][1] / x[key][0] for x in rows]); sd = r.std(ddof=1)
    P(f"{lab}\tR={len(r)}\tmean={r.mean()*100:.1f}%\tσ={sd:.3f}\tSE@43R={sd/math.sqrt(43)*100:.1f}pt\tSE@98R={sd/math.sqrt(98)*100:.1f}pt\tSE@299R={sd/math.sqrt(299)*100:.1f}pt")
# exacta 規則のレースだけの exf
r = np.array([x["exf"][1] / 200 for x in rows if x["rule"] == "exacta"]); sd = r.std(ddof=1)
P(f"exacta規則のR 馬単+馬連\tR={len(r)}\tmean={r.mean()*100:.1f}%\tσ={sd:.3f}\tSE@98R={sd/math.sqrt(98)*100:.1f}pt\t95%幅@98R=±{1.96*sd/math.sqrt(98)*100:.1f}pt")

P("== 市場の平均どおりに買っても、k レースの合計で黒字になる確率(各レースを独立に復元抽出、20000 回)")
for key, lab in [("fav_plc", "複勝1番人気"), ("w12", "ワイド1-2"), ("comp", "5.4中央の形"), ("planA", "市場版の買い目A")]:
    st = np.array([x[key][0] for x in rows], float); py = np.array([x[key][1] for x in rows], float)
    res = []
    for k in (10, 40, 200):
        idx = rng.integers(0, len(rows), size=(20000, k))
        roi = py[idx].sum(1) / st[idx].sum(1)
        res.append(f"k={k}: 黒字 {np.mean(roi > 1)*100:.1f}% / 回収率の5〜95% [{np.quantile(roi,0.05)*100:.0f}, {np.quantile(roi,0.95)*100:.0f}]")
    P(lab + "\t" + "\t".join(res))
out.close()

# 帯の加重(phase145 diag の◎の人気の分布 × roi_out の人気帯の回収率)
share = {"1": 0.3931, "2": 0.2023, "3": 0.1272, "4-5": 0.1445, "6-9": 0.0983, "10+": 0.0347}
plc = {"1": 84.2, "2": 84.0, "3": 80.0, "4-5": 77.3, "6-9": 76.1, "10+": 64.5}
win = {"1": 79.8, "2": 79.6, "3": 78.0, "4-5": 79.3, "6-9": 76.7, "10+": 63.9}
with open(OUT, "a", encoding="utf-8") as f:
    f.write("== ◎の人気の分布(phase145 diag、発売中オッズ、173R)× 人気帯の市場の回収率(roi_out.txt)\n")
    f.write(f"複勝◎ 加重={sum(share[b]*plc[b] for b in share):.1f}%  (1番人気 84.2)\n")
    f.write(f"単勝◎ 加重={sum(share[b]*win[b] for b in share):.1f}%  (1番人気 79.8)\n")
    f.write(f"馬連の点(1・2番人気を含む組で、相手 20 倍以上 23.3%): 0.767*81.0+0.233*70.8 = {0.767*81.0+0.233*70.8:.1f}%\n")
print("done")
