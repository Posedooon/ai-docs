# L2 分析: 中央 keiba_hist 2020-01〜2023-09 (読み取り専用)。市場とレースの構造だけ。
# 印 = 確定オッズの人気、確率 = 1/オッズ を正規化した q の Harville(λ=1)。
import sqlite3, math, unicodedata, json, sys
from collections import defaultdict
from itertools import combinations, permutations
import numpy as np

OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L2/l2_out.txt"
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
cur = con.cursor()
races = {}
for rid, d, rn, cond, hc in cur.execute("select race_id, date, race_name, conditions, head_count from races where date between '2020-01-01' and '2023-09-30'"):
    races[rid] = (d, unicodedata.normalize("NFKC", (cond or "") + " " + (rn or "")))
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races: ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in cur.execute("select race_id, bet_type, combination, payout_yen from payouts"):
    if rid in races: pay[rid][bt][comb] = yen or 0
con.close()
out = open(OUT, "w", encoding="utf-8")
def P(*a):
    print(*a, file=out)

# acc[name][date] = [stake, pay, hits, n_units, pred_hit_sum]
acc = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0, 0, 0.0]))
def add(name, d, stake, pays, pred=0.0):
    c = acc[name][d]; c[0] += stake; c[1] += pays; c[2] += 1 if pays > 0 else 0; c[3] += 1; c[4] += pred
per_race = defaultdict(list)  # name -> list of (stake, pay) per race (sigma)

def k2(a, b): return "-".join(str(x) for x in sorted((a, b)))
def k3(a, b, c): return "-".join(str(x) for x in sorted((a, b, c)))

def harville(q):
    n = len(q)
    pair = np.outer(q, q) / (1 - q)[:, None]
    np.fill_diagonal(pair, 0.0)
    # triple[i,j,k] = q_i * q_j/(1-q_i) * q_k/(1-q_i-q_j)
    denom = 1 - q[:, None] - q[None, :]
    denom = np.where(denom <= 1e-12, np.nan, denom)
    tri = pair[:, :, None] * q[None, None, :] / denom[:, :, None]
    idx = np.arange(n)
    tri[idx, :, idx] = 0; tri[:, idx, idx] = 0; tri[idx, idx, :] = 0
    tri = np.nan_to_num(tri)
    return pair, tri

recs = []  # per race records for 2nd pass (grades)
for rid, rows in ent.items():
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5: continue
    if sum(1 / r[2] for r in st) < 1.05: continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr: continue
    d, txt = races[rid]
    st.sort(key=lambda r: (r[3], r[0]))
    n = len(st)
    hn = [r[0] for r in st]
    odds = np.array([r[2] for r in st], dtype=float)
    q = (1 / odds) / (1 / odds).sum()
    pair, tri = harville(q)
    if n <= 7:
        place = q + pair.sum(axis=0)
    else:
        place = tri.sum(axis=(1, 2)) + tri.sum(axis=(0, 2)) + tri.sum(axis=(0, 1))
    recs.append((rid, d, txt, n, hn, odds, q, pair, tri, place))

# 自信スコア(市場版)= max place。分位
scores = np.array([r[9].max() for r in recs])
skip_cut = np.quantile(scores, 0.30)
gcuts = [np.quantile(scores, x) for x in (0.8, 0.6, 0.4, 0.2)]
def grade(s):
    for g, c in zip("SABC", gcuts):
        if s >= c: return g
    return "D"
P(f"races {len(recs)}  score quantiles: skip30={skip_cut:.4f} S/A={gcuts[0]:.4f} A/B={gcuts[1]:.4f} B/C={gcuts[2]:.4f} C/D={gcuts[3]:.4f}")

month_cnt = defaultdict(lambda: [0, 0, 0])  # month -> [all, young, debut]
pairgrid = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0, 0, 0.0]))
def oband(o):
    for lo, hi, lab in [(0, 5, "<5"), (5, 10, "5-10"), (10, 20, "10-20"), (20, 50, "20-50"), (50, 1e9, "50+")]:
        if lo <= o < hi: return lab

for (rid, d, txt, n, hn, odds, q, pair, tri, place) in recs:
    pr = pay[rid]
    W = pr.get("単勝", {}); F = pr.get("複勝", {}); Q = pr.get("馬連", {}); WD = pr.get("ワイド", {})
    EX = pr.get("馬単", {}); T = pr.get("3連複", {})
    young = "2歳" in txt; debut = "新馬" in txt; jump = "障害" in txt
    mo = d[5:7]; month_cnt[mo][0] += 1; month_cnt[mo][1] += young; month_cnt[mo][2] += debut
    sc = place.max(); g = grade(sc); skip_conf = sc < skip_cut
    m = hn[:5]
    # --- 人気の型(単独の券種)
    fav_win = W.get(str(m[0]), 0); fav_plc = F.get(str(m[0]), 0)
    q12 = Q.get(k2(m[0], m[1]), 0); w12 = WD.get(k2(m[0], m[1]), 0); w13 = WD.get(k2(m[0], m[2]), 0)
    ex12 = EX.get(f"{m[0]}-{m[1]}", 0)
    t6 = [k3(m[0], a, b) for a, b in combinations(m[1:5], 2)]
    t6p = sum(T.get(k, 0) for k in t6)
    # --- 5.4 中央の形(人気を印に)
    qs = []
    for a in (0, 1):
        for b in range(5):
            if a != b and (min(a, b), max(a, b)) not in [(min(x), max(x)) for x in qs]:
                qs.append((a, b))
    qs = sorted(set((min(a, b), max(a, b)) for a, b in qs))
    win2 = W.get(str(m[0]), 0) + W.get(str(m[1]), 0)
    qpay = {ab: Q.get(k2(m[ab[0]], m[ab[1]]), 0) for ab in qs}
    comp_s = 200 + 100 + 100 * len(qs); comp_p = win2 + fav_plc + sum(qpay.values())
    # 確率比例(払戻をそろえる)配分: 単勝 2 点は q 比例で計 200 円、馬連 7 点は Harville 馬連確率比例で計 700 円
    qa, qb = q[0], q[1]
    win_d = 200 * (qa / (qa + qb)) / 100 * W.get(str(m[0]), 0) + 200 * (qb / (qa + qb)) / 100 * W.get(str(m[1]), 0)
    pq = {ab: pair[ab[0], ab[1]] + pair[ab[1], ab[0]] for ab in qs}
    tot = sum(pq.values())
    q_d = sum(700 * pq[ab] / tot / 100 * qpay[ab] for ab in qs)
    comp_d = win_d + fav_plc + q_d
    cats = ["ALL"]
    cats.append("2歳" if young else "非2歳")
    if debut: cats.append("新馬")
    if jump: cats.append("障害")
    cats.append("自信下位30%(市場)" if skip_conf else "自信上位70%(市場)")
    cats.append("grade_" + g)
    hb = "5-7" if n <= 7 else "8-12" if n <= 12 else "13-16" if n <= 16 else "17-18"
    cats.append("頭数" + hb)
    # 見送り(市場版の規則: 2歳・新馬・自信下位30%)
    sk = young or debut or skip_conf
    cats.append("市場版 見送り" if sk else "市場版 買い")
    for c in cats:
        add(f"[{c}] 単勝1番人気", d, 100, fav_win, q[0])
        add(f"[{c}] 複勝1番人気", d, 100, fav_plc, place[0])
        add(f"[{c}] ワイド1-2", d, 100, w12)
        add(f"[{c}] 馬連1-2", d, 100, q12)
        add(f"[{c}] 馬単1→2", d, 100, ex12)
        add(f"[{c}] 5.4中央の形(均等)", d, comp_s, comp_p)
    if True:
        per_race["5.4中央の形(均等)"].append((comp_s, comp_p))
        per_race["複勝1番人気"].append((100, fav_plc))
        add("5.4中央の形(均等)", d, comp_s, comp_p)
        add("5.4中央の形(単勝・馬連を確率比例)", d, comp_s, comp_d)
        add("単勝◎○ 均等 2点", d, 200, win2)
        add("単勝◎○ q比例 2点", d, 200, win_d)
        add("馬連7点 均等", d, 700, sum(qpay.values()))
        add("馬連7点 Harville比例", d, 700, q_d)
        for ab in qs:
            add(f"馬連7点の位置 {ab[0]+1}-{ab[1]+1}番人気", d, 100, qpay[ab], pq[ab])
    # --- 市場版の買い目A (recommend.build_plan_a と同じ順・閾値、確率は市場の Harville)
    h = list(range(n))  # q 降順 = 人気順(同値は馬番)
    s = sorted(range(n), key=lambda i: (place[i], q[i]), reverse=True)
    pex = pair[h[0], h[1]]; pqn = pex + pair[h[1], h[0]]
    def wprob(i, j):
        return sum(tri[a, b, c] for a, b, c in permutations((i, j)) for _ in [0]) if False else None
    trio_tot = 0.0
    trio_bets = []
    if n >= 5:
        for a, b in combinations(s[1:5], 2):
            pt = sum(tri[x, y, z] for x, y, z in permutations((s[0], a, b)))
            trio_tot += pt; trio_bets.append((s[0], a, b))
    def W1(i): return W.get(str(hn[i]), 0)
    def F1(i): return F.get(str(hn[i]), 0)
    def WD2(i, j): return WD.get(k2(hn[i], hn[j]), 0)
    if pex >= 0.15:
        rule = "exacta"; bets = [("馬単", EX.get(f"{hn[h[0]]}-{hn[h[1]]}", 0)), ("馬連", Q.get(k2(hn[h[0]], hn[h[1]]), 0))]; pred = pqn
    elif pqn >= 0.20:
        rule = "quinella"; bets = [("馬連", Q.get(k2(hn[h[0]], hn[h[1]]), 0)), ("ワイド", WD2(h[0], h[1]))]; pred = None
    elif place[s[0]] >= 0.60:
        rule = "place_wide"; bets = [("複勝", F1(s[0])), ("ワイド", WD2(s[0], s[1])), ("ワイド", WD2(s[0], s[2]))]; pred = None
    elif trio_bets and trio_tot >= 0.25:
        rule = "trio"; bets = [("3連複", T.get(k3(*(hn[i] for i in tb)), 0)) for tb in trio_bets]; pred = trio_tot
    else:
        rule = "default"; bets = [("ワイド", WD2(s[0], s[1])), ("ワイド", WD2(s[0], s[2]))]; pred = None
    ps = 100 * len(bets); pp = sum(b[1] for b in bets)
    for c in ["ALL", "grade_" + g, ("市場版 見送り" if sk else "市場版 買い"), "rule_" + rule, f"grade_{g}_rule_{rule}"]:
        add(f"[{c}] 市場版の買い目A", d, ps, pp)
    per_race["市場版の買い目A"].append((ps, pp))
    for bt, yen in bets:
        add(f"市場版の買い目A 券種 {bt}", d, 100, yen)
    # exacta 規則のレースで、同じレースの別の形
    if rule == "exacta":
        a0, a1 = h[0], h[1]
        add("exacta規則のR 馬単+馬連(今の形)", d, 200, pp, pqn)
        add("exacta規則のR 馬単1点", d, 100, EX.get(f"{hn[a0]}-{hn[a1]}", 0), pex)
        add("exacta規則のR 馬連1点", d, 100, Q.get(k2(hn[a0], hn[a1]), 0), pqn)
        add("exacta規則のR 馬連+ワイド", d, 200, Q.get(k2(hn[a0], hn[a1]), 0) + WD2(a0, a1))
        add("exacta規則のR ワイド1-2", d, 100, WD2(a0, a1))
        add("exacta規則のR 単勝1番人気", d, 100, W1(a0), q[a0])
        add("exacta規則のR 複勝1番人気", d, 100, F1(a0), place[a0])
        add("exacta規則のR 複勝+ワイド2(place_wide形)", d, 300, F1(s[0]) + WD2(s[0], s[1]) + WD2(s[0], s[2]))
    # Harville(市場)の馬単 1→2 の見込みと実際: 帯
    b = "<10" if pex < 0.10 else "10-15" if pex < 0.15 else "15-20" if pex < 0.20 else "20-25" if pex < 0.25 else "25+"
    add(f"市場Harville 馬単1→2 見込み帯 {b}", d, 100, EX.get(f"{hn[0]}-{hn[1]}", 0), pex)
    bq = "<20" if pqn < 0.20 else "20-30" if pqn < 0.30 else "30-40" if pqn < 0.40 else "40+"
    add(f"市場Harville 馬連1-2 見込み帯 {bq}", d, 100, Q.get(k2(hn[0], hn[1]), 0), pqn)
    # 馬連の組の 2 頭のオッズの帯
    for i, j in combinations(range(n), 2):
        lo, hi = sorted((odds[i], odds[j]))
        key = f"{oband(lo)} x {oband(hi)}"
        yen = Q.get(k2(hn[i], hn[j]), 0)
        c = pairgrid[key][d]; c[0] += 100; c[1] += yen; c[2] += 1 if yen > 0 else 0; c[3] += 1
        if min(i, j) <= 1:  # 1・2 番人気を含む組
            k = "1・2番人気を含む 相手" + ("20倍以上" if hi >= 20 else "20倍未満")
            c = pairgrid[k][d]; c[0] += 100; c[1] += yen; c[2] += 1 if yen > 0 else 0; c[3] += 1

def rep(tab, title):
    P("== " + title)
    for name in sorted(tab):
        cl = tab[name]
        S = sum(v[0] for v in cl.values()); Pp = sum(v[1] for v in cl.values()); H = sum(v[2] for v in cl.values()); U = sum(v[3] for v in cl.values()); PR = sum(v[4] for v in cl.values())
        if S == 0: continue
        r = Pp / S; nn = len(cl)
        se = math.sqrt(sum((v[1] - r * v[0]) ** 2 for v in cl.values()) * nn / max(nn - 1, 1)) / S
        ph = f"\t見込み的中={PR/U*100:.1f}%" if PR > 0 else ""
        P(f"{name}\tn={U}\tROI={r*100:.1f}%\t95%[{(r-1.96*se)*100:.1f},{(r+1.96*se)*100:.1f}]\t的中={H/U*100:.1f}%{ph}")
rep(acc, "回収率")
rep(pairgrid, "馬連の組: 2 頭の確定単勝オッズの帯(安い方 x 高い方)")
P("== 月ごとの 2歳・新馬の割合")
for mo in sorted(month_cnt):
    a, y, dd = month_cnt[mo]; P(f"{mo}\tR={a}\t2歳={y/a*100:.1f}%\t新馬={dd/a*100:.1f}%")
P("== 1 レースの戻りの σ(stake で割った払戻 ÷ 1。80% と 100%、65% と 79% を見分ける R 数: 片側5%・検出力80%)")
for name, lst in per_race.items():
    r = np.array([pp / ss for ss, pp in lst]); sd = r.std(ddof=1)
    n20 = (2.487 * sd / 0.20) ** 2; n14 = (2.487 * sd / 0.14) ** 2
    P(f"{name}\tR={len(r)}\tmean={r.mean()*100:.1f}%\tσ={sd:.3f}\tN(20pt)={n20:.0f}\tN(14pt)={n14:.0f}\t43RのSE={sd/math.sqrt(43)*100:.1f}pt\t299RのSE={sd/math.sqrt(299)*100:.1f}pt")
out.close()
print("done")
