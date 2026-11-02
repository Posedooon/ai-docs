import sqlite3, math, json
from collections import defaultdict
p = r"C:\Users\kudou\競馬AI\keiba_hist.db"
con = sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro", uri=True)
cur = con.cursor()
out = open(r"C:\Users\kudou\AppData\Local\Temp\claude\C--Users-kudou---AI\049e3592-e553-4c22-915a-b11069ef6861\scratchpad\roi_out.txt", "w", encoding="utf-8")
def P(*a): print(*a, file=out)
races = {r[0]: r[1] for r in cur.execute("select race_id, date from races where date <= '2024-12-31'")}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races: ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen, pr in cur.execute("select race_id, bet_type, combination, payout_yen, popularity_rank from payouts"):
    if rid in races: pay[rid][bt][comb] = (yen, pr)
P("races", len(races), "with entries", len(ent), "with payouts", len(pay))
def band_pop(k):
    if k == 1: return "1"
    if k == 2: return "2"
    if k == 3: return "3"
    if k <= 5: return "4-5"
    if k <= 9: return "6-9"
    return "10+"
def band_odds(o):
    for lo, hi, lab in [(0,2,"<2"),(2,5,"2-5"),(5,10,"5-10"),(10,20,"10-20"),(20,50,"20-50"),(50,100,"50-100"),(100,1e9,"100+")]:
        if lo <= o < hi: return lab
# cluster by date for SE
def agg():
    return defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))  # band -> date -> [stake, pay, hits]
win_pop = agg(); plc_pop = agg(); win_odd = agg(); plc_odd = agg()
skipped = 0; used = 0; overround = []
for rid, rows in ent.items():
    starters = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] is not None and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(starters) < 5: skipped += 1; continue
    s = sum(1.0/r[2] for r in starters)
    if s < 1.05: skipped += 1; continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr: skipped += 1; continue
    used += 1; overround.append(s)
    d = races[rid]
    for hn, fp, wo, pop in starters:
        key = str(hn)
        w = pr["単勝"].get(key, (0, None))[0] or 0
        pl = pr["複勝"].get(key, (0, None))[0] or 0
        for tab, b, val in [(win_pop, band_pop(pop), w), (plc_pop, band_pop(pop), pl), (win_odd, band_odds(wo), w), (plc_odd, band_odds(wo), pl)]:
            c = tab[b][d]; c[0] += 100; c[1] += val; c[2] += 1 if val > 0 else 0
P("used races", used, "skipped", skipped, "mean overround", round(sum(overround)/len(overround), 4))
def report(name, tab, order):
    P("==", name)
    tot_s = tot_p = 0
    for b in order:
        if b not in tab: continue
        cl = tab[b]
        S = sum(v[0] for v in cl.values()); Pp = sum(v[1] for v in cl.values()); H = sum(v[2] for v in cl.values())
        r = Pp / S
        # cluster delta-method SE
        n = len(cl)
        var = sum((v[1] - r*v[0])**2 for v in cl.values()) * n/(n-1) / S**2
        se = math.sqrt(var)
        tot_s += S; tot_p += Pp
        P(f"{b}\tn={int(S/100)}\thit={H/(S/100)*100:.1f}%\tROI={r*100:.1f}%\t95%[{(r-1.96*se)*100:.1f},{(r+1.96*se)*100:.1f}]")
    P(f"ALL\tROI={tot_p/tot_s*100:.1f}%")
po = ["1","2","3","4-5","6-9","10+"]; oo = ["<2","2-5","5-10","10-20","20-50","50-100","100+"]
report("単勝 by 確定人気", win_pop, po); report("複勝 by 確定人気", plc_pop, po)
report("単勝 by 確定単勝オッズ", win_odd, oo); report("複勝 by 確定単勝オッズ", plc_odd, oo)
# 券種ごと: 全組を均等に買う回収率 と 組の人気順位の帯ごと
def ncomb(bt, n):
    if bt in ("単勝","複勝"): return n
    if bt in ("馬連","ワイド"): return n*(n-1)//2
    if bt == "馬単": return n*(n-1)
    if bt == "3連複": return n*(n-1)*(n-2)//6
    if bt == "3連単": return n*(n-1)*(n-2)
    return None
bands = [(1,1),(2,3),(4,10),(11,30),(31,100),(101,300),(301,1000),(1001,10**7)]
P("== 券種ごと: 全組を均等に買う回収率 / 組の確定人気の帯ごと(各レースで帯の中の組を1点ずつ)")
for bt in ["単勝","複勝","馬連","ワイド","馬単","3連複","3連単"]:
    stake = 0; payo = 0; bs = defaultdict(lambda: [0,0,0]); nr = 0
    for rid, rows in ent.items():
        starters = [r for r in rows if r[1] is not None and r[1] > 0]
        n = len(starters)
        pr = pay.get(rid)
        if n < 5 or not pr or bt not in pr: continue
        if bt == "複勝" and n <= 7: pass
        N = ncomb(bt, n); nr += 1
        stake += N*100
        pp = sum(v[0] or 0 for v in pr[bt].values()); payo += pp
        for lo, hi in bands:
            k = max(0, min(hi, N) - lo + 1)
            bs[(lo,hi)][0] += k*100
        for comb, (yen, rank) in pr[bt].items():
            if rank is None: continue
            for lo, hi in bands:
                if lo <= rank <= hi:
                    bs[(lo,hi)][1] += yen or 0; bs[(lo,hi)][2] += 1
    line = f"{bt}\traces={nr}\t全組均等 ROI={payo/stake*100:.1f}%\t"
    line += "  ".join(f"[{lo}-{hi if hi<10**7 else ''}] {(v[1]/v[0]*100 if v[0] else float('nan')):.1f}%(n={v[0]//100})" for (lo,hi), v in bs.items() if v[0])
    P(line)
out.close()
