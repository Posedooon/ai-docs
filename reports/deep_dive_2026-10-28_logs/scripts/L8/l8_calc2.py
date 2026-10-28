# L8 part 2: CIs for favourite place ROI bands, wide(pop1-pop2) plus10 contribution. keiba_hist 2020-01..2023-09, read-only.
import sqlite3, random, collections
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L8/l8_out2.txt"
out = open(OUT, "w", encoding="utf-8")
def pr(*a): print(*a, file=out)
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
D0, D1 = "2020-01-01", "2023-09-30"
races = {}
for rid, date, hc in con.execute("select race_id, date, head_count from races where date between ? and ?", (D0, D1)):
    races[rid] = dict(date=date, hc=hc, h={}, pay=collections.defaultdict(dict))
for rid, hn, odds, pop in con.execute("select e.race_id, e.horse_number, e.win_odds, e.popularity from entries e join races r on r.race_id=e.race_id where r.date between ? and ?", (D0, D1)):
    if rid in races and pop and pop < 99 and odds:
        races[rid]["h"][pop] = (hn, odds)
for rid, bt, comb, pay in con.execute("select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r on r.race_id=p.race_id where r.date between ? and ?", (D0, D1)):
    if rid in races: races[rid]["pay"][bt][comb] = pay

def band(o):
    if o <= 1.25: return "<=1.2"
    if o <= 1.45: return "1.3-1.4"
    if o <= 1.95: return "1.5-1.9"
    if o <= 2.95: return "2.0-2.9"
    return ">=3.0"
rows = collections.defaultdict(list)   # band -> list of (date, pay)
wide = collections.defaultdict(list)
for rid, r in races.items():
    if 1 not in r["h"] or 2 not in r["h"]: continue
    if sum(1 for v in r["h"].values()) != len(r["h"]): continue
    hn1, o1 = r["h"][1]; hn2, o2 = r["h"][2]
    if not r["pay"].get("複勝"): continue
    pay = r["pay"]["複勝"].get(str(hn1), 0)
    rows[band(o1)].append((r["date"], pay))
    a, b = sorted([hn1, hn2])
    wpay = r["pay"].get("ワイド", {}).get(f"{a}-{b}", 0)
    if r["pay"].get("ワイド"):
        wide[band(o1)].append((r["date"], wpay))

def boot(lst, f, B=2000, seed=1):
    # block bootstrap by race date (開催日)
    byd = collections.defaultdict(list)
    for d, v in lst: byd[d].append(v)
    days = list(byd); rnd = random.Random(seed); res = []
    for _ in range(B):
        s = n = 0
        for _ in range(len(days)):
            vs = byd[days[rnd.randrange(len(days))]]
            s += sum(f(v) for v in vs); n += len(vs)
        res.append(s / n)
    res.sort(); return res[int(0.025*B)], res[int(0.975*B)]

pr("## C6 1番人気 複勝 ROI by fav final-odds band with 開催日 block bootstrap 95% CI; and same with 110->100")
order = ["<=1.2", "1.3-1.4", "1.5-1.9", "2.0-2.9", ">=3.0"]
merged = []
for k in order + ["<=1.4"]:
    lst = rows[k] if k != "<=1.4" else rows["<=1.2"] + rows["1.3-1.4"]
    n = len(lst); roi = sum(v for _, v in lst)/n; roi0 = sum((100 if v == 110 else v) for _, v in lst)/n
    lo, hi = boot(lst, lambda v: v); lo0, hi0 = boot(lst, lambda v: 100 if v == 110 else v)
    hit = sum(1 for _, v in lst if v > 0)/n
    pr(k, "n", n, "ROI %.1f [%.1f, %.1f]" % (roi, lo, hi), "ROI_no+10 %.1f [%.1f, %.1f]" % (roi0, lo0, hi0), "hit %.1f%% (breakeven at 110 = 90.9%%)" % (100*hit))
pr("\n## C7 ワイド 1-2番人気 ROI by fav band, and with 110->100")
for k in order:
    lst = wide[k]; n = len(lst)
    if not n: continue
    roi = sum(v for _, v in lst)/n; roi0 = sum((100 if v == 110 else v) for _, v in lst)/n
    pr(k, "n", n, "ROI %.1f" % roi, "ROI_no+10 %.1f" % roi0, "paid110 %.1f%%" % (100*sum(1 for _, v in lst if v == 110)/n))
allw = sum(wide.values(), []); n = len(allw)
pr("all", "n", n, "ROI %.1f" % (sum(v for _, v in allw)/n), "ROI_no+10 %.1f" % (sum((100 if v == 110 else v) for _, v in allw)/n))
out.close()
