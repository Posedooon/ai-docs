# L8_pv: refutation checks on keiba_hist (JRA) 2020-01..2023-09, read-only.
# V1: market pseudo-R2 (replica of L8-C9) overall and by year; mean log n.
# V2: win_odds of horses whose 単勝 payout == 110 (how JRA odds look under plus10).
# V3: per-year pop10+ place/win ROI with day-block bootstrap SE, and Cochran Q across years (noise check for L8-P8).
import sqlite3, math, collections, random
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
D0, D1 = "2020-01-01", "2023-09-30"
races = {}
for rid, date in con.execute("select race_id, date from races where date between ? and ?", (D0, D1)):
    races[rid] = dict(date=date, y=date[:4], h=[], pay=collections.defaultdict(dict))
for rid, hn, fp, odds, pop in con.execute("select e.race_id, e.horse_number, e.finish_position, e.win_odds, e.popularity from entries e join races r on r.race_id=e.race_id where r.date between ? and ?", (D0, D1)):
    if rid in races: races[rid]["h"].append((hn, fp, odds, pop))
for rid, bt, comb, pay in con.execute("select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r on r.race_id=p.race_id where r.date between ? and ?", (D0, D1)):
    if rid in races: races[rid]["pay"][bt][comb] = pay

# V1
acc = collections.defaultdict(lambda: [0.0, 0.0, 0])
for rid, r in races.items():
    st = [h for h in r["h"] if h[1] is not None and h[2] and h[2] > 0]
    if len(st) < 5: continue
    S = sum(1/h[2] for h in st)
    if S < 1.05: continue
    w = [h for h in st if h[1] == 1]
    if len(w) != 1: continue
    q = (1/w[0][2]) / S
    for k in (r["y"], "all"):
        a = acc[k]; a[0] += -math.log(q); a[1] += math.log(len(st)); a[2] += 1
print("## V1 market pseudo-R2 (normalised final win odds)")
for k in ["2020", "2021", "2022", "2023", "all"]:
    ll, ln, n = acc[k]
    print(k, "n", n, "logloss %.4f" % (ll/n), "mean_log_n %.4f" % (ln/n), "R2 %.4f" % (1 - ll/ln))

# V2
print("\n## V2 win_odds of horses with 単勝 payout 110 / 100")
cnt = collections.Counter()
for rid, r in races.items():
    for comb, pay in r["pay"].get("単勝", {}).items():
        if pay in (100, 110):
            for hn, fp, o, pop in r["h"]:
                if str(hn) == comb: cnt[(pay, o)] += 1
print(sorted(cnt.items()))
lo = collections.Counter(o for r in races.values() for (_, _, o, _) in r["h"] if o is not None and o <= 1.1)
print("win_odds<=1.1 distribution:", sorted(lo.items()))

# V3
rows = collections.defaultdict(list)  # (year, kind) -> list of (date, pay)
for rid, r in races.items():
    st = [h for h in r["h"] if h[2] and h[2] > 0 and h[3] and h[3] < 99 and h[1] is not None]
    if len(st) < 5 or not r["pay"].get("複勝") or not r["pay"].get("単勝"): continue
    if sum(1/h[2] for h in st) < 1.05: continue
    for hn, fp, o, pop in st:
        if pop >= 10:
            rows[(r["y"], "place")].append((r["date"], r["pay"]["複勝"].get(str(hn), 0)))
            rows[(r["y"], "win")].append((r["date"], r["pay"]["単勝"].get(str(hn), 0)))
def boot_se(lst, B=1000, seed=3):
    byd = collections.defaultdict(list)
    for d, v in lst: byd[d].append(v)
    days = list(byd); rnd = random.Random(seed); res = []
    for _ in range(B):
        s = n = 0
        for _ in range(len(days)):
            vs = byd[days[rnd.randrange(len(days))]]; s += sum(vs); n += len(vs)
        res.append(s/n)
    m = sum(res)/B
    return math.sqrt(sum((x-m)**2 for x in res)/(B-1))
print("\n## V3 pop10+ ROI by year with day-block bootstrap SE; Cochran Q across years")
for kind in ["place", "win"]:
    est = []
    for y in ["2020", "2021", "2022", "2023"]:
        lst = rows[(y, kind)]; n = len(lst); roi = sum(v for _, v in lst)/n; se = boot_se(lst)
        est.append((roi, se)); print(kind, y, "n", n, "ROI %.1f" % roi, "SE %.2f" % se)
    wts = [1/se**2 for _, se in est]; mu = sum(w*m for w, (m, _) in zip(wts, est))/sum(wts)
    Q = sum(w*(m-mu)**2 for w, (m, _) in zip(wts, est))
    print(kind, "pooled %.1f" % mu, "Q %.2f on df 3 (chi2 0.95 crit 7.81)" % Q)
