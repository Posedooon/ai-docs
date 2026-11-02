import sqlite3, math
from collections import defaultdict
from itertools import combinations, permutations
p = r"C:\Users\kudou\競馬AI\keiba_hist.db"
con = sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro", uri=True)
cur = con.cursor()
out = open(r"C:\Users\kudou\AppData\Local\Temp\claude\C--Users-kudou---AI\049e3592-e553-4c22-915a-b11069ef6861\scratchpad\roi_out2.txt", "w", encoding="utf-8")
def P(*a): print(*a, file=out)
races = {r[0]: r[1] for r in cur.execute("select race_id, date from races where date <= '2024-12-31'")}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races: ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen, pr in cur.execute("select race_id, bet_type, combination, payout_yen, popularity_rank from payouts"):
    if rid in races: pay[rid][bt][comb] = yen or 0
acc = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))  # name -> date -> [stake, pay, hit_races]
win20 = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))
def add(name, d, stake, pays):
    c = acc[name][d]; c[0] += stake; c[1] += pays; c[2] += 1 if pays > 0 else 0
nr = 0
for rid, rows in ent.items():
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5: continue
    if sum(1/r[2] for r in st) < 1.05: continue
    pr = pay.get(rid)
    if not pr: continue
    nr += 1
    d = races[rid]
    st.sort(key=lambda r: (r[3], r[0]))
    m = [r[0] for r in st[:5]]  # ◎○▲△☆ = 1..5 番人気
    W = pr.get("単勝", {}); F = pr.get("複勝", {}); Q = pr.get("馬連", {}); WD = pr.get("ワイド", {}); T = pr.get("3連複", {}); TT = pr.get("3連単", {}); EX = pr.get("馬単", {})
    k2 = lambda a, b: "-".join(str(x) for x in sorted((a, b)))
    k3 = lambda a, b, c: "-".join(str(x) for x in sorted((a, b, c)))
    win = sum(W.get(str(h), 0) for h in m[:2]); add("単勝 1・2番人気 2点", d, 200, win)
    add("単勝 1番人気", d, 100, W.get(str(m[0]), 0))
    add("複勝 1番人気", d, 100, F.get(str(m[0]), 0))
    qs = set()
    for a in m[:2]:
        for b in m[:5]:
            if a != b: qs.add(k2(a, b))
    add("馬連 1・2番人気→1〜5番人気 7点(5.4 中央)", d, 100*len(qs), sum(Q.get(k, 0) for k in qs))
    q3 = [k2(m[0], b) for b in m[1:4]]
    add("馬連 1番人気→2〜4番人気 3点(5.4 地方)", d, 300, sum(Q.get(k, 0) for k in q3))
    add("馬連 1-2番人気 1点", d, 100, Q.get(k2(m[0], m[1]), 0))
    add("ワイド 1-2番人気 1点", d, 100, WD.get(k2(m[0], m[1]), 0))
    t6 = [k3(m[0], a, b) for a, b in combinations(m[1:5], 2)]
    add("3連複 1番人気軸 2〜5番人気 6点(5.4)", d, 600, sum(T.get(k, 0) for k in t6))
    t12 = set()
    for third in (m[2], m[3]):
        for perm in permutations((m[0], m[1], third)):
            t12.add("-".join(str(x) for x in perm))
    add("3連単 1・2番人気2頭軸マルチ ▲△ 12点(5.4)", d, 1200, sum(TT.get(k, 0) for k in t12))
    tot_s = 200 + 100 + 100*len(qs); tot_p = win + F.get(str(m[0]), 0) + sum(Q.get(k, 0) for k in qs)
    add("総合 5.4 中央の形(単2+複1+馬連7)", d, tot_s, tot_p)
    tot_s2 = 200 + 100 + 300; tot_p2 = win + F.get(str(m[0]), 0) + sum(Q.get(k, 0) for k in q3)
    add("総合 5.4 地方の形(単2+複1+馬連3)", d, tot_s2, tot_p2)
    for r in st:
        b = "<20" if r[2] < 20 else ">=20"
        c = win20["単勝 " + b][d]; c[0] += 100; c[1] += W.get(str(r[0]), 0); c[2] += 1
        c = win20["複勝 " + b][d]; c[0] += 100; c[1] += F.get(str(r[0]), 0); c[2] += 1
P("races used", nr, "(JRA 2020-01-05〜2023-09-30, 確定オッズの人気を印に置き換え)")
def rep(tab):
    for name, cl in tab.items():
        S = sum(v[0] for v in cl.values()); Pp = sum(v[1] for v in cl.values()); H = sum(v[2] for v in cl.values())
        r = Pp/S; n = len(cl)
        se = math.sqrt(sum((v[1]-r*v[0])**2 for v in cl.values())*n/(n-1))/S
        P(f"{name}\tROI={r*100:.1f}%\t95%[{(r-1.96*se)*100:.1f},{(r+1.96*se)*100:.1f}]\t的中(レースまたは頭)={H}")
rep(acc); rep(win20)
out.close()
