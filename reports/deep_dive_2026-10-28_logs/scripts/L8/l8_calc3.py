# L8 part 3: same-event two-pool comparison (枠連 vs 馬連) on winning outcomes. keiba_hist 2020-01..2023-09, read-only.
import sqlite3, collections, random
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L8/l8_out3.txt"
out = open(OUT, "w", encoding="utf-8")
def pr(*a): print(*a, file=out)
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
D0, D1 = "2020-01-01", "2023-09-30"
races = {}
for rid, date in con.execute("select race_id, date from races where date between ? and ?", (D0, D1)):
    races[rid] = dict(date=date, ent=[], pay=collections.defaultdict(dict))
for rid, hn, pp, fp in con.execute("select e.race_id, e.horse_number, e.post_position, e.finish_position from entries e join races r on r.race_id=e.race_id where r.date between ? and ?", (D0, D1)):
    if rid in races: races[rid]["ent"].append((hn, pp, fp))
for rid, bt, comb, pay, prk in con.execute("select p.race_id, p.bet_type, p.combination, p.payout_yen, p.popularity_rank from payouts p join races r on r.race_id=p.race_id where r.date between ? and ?", (D0, D1)):
    if rid in races: races[rid]["pay"][bt][comb] = (pay, prk)

def cls(prk):
    if prk is None: return None
    if prk == 1: return "1"
    if prk <= 3: return "2-3"
    if prk <= 10: return "4-10"
    if prk <= 30: return "11-30"
    return "31+"
agg = collections.defaultdict(lambda: [0, 0, 0, 0, []])  # n, sum_waku, sum_umaren, n_waku_higher, list of (date, w, u)
n_eq = n_races = n_scr = n_nowaku = n_dh = 0
for rid, r in races.items():
    n_races += 1
    if any(fp is None for _, _, fp in r["ent"]): n_scr += 1; continue
    wk = r["pay"].get("枠連"); um = r["pay"].get("馬連")
    if not wk or not um: n_nowaku += 1; continue
    if len(wk) != 1 or len(um) != 1: n_dh += 1; continue
    (ucomb, (upay, uprk)), = um.items(); (wcomb, (wpay, wprk)), = wk.items()
    a, b = map(int, ucomb.split("-")); f1, f2 = map(int, wcomb.split("-"))
    frames = collections.defaultdict(set)
    for hn, pp, fp in r["ent"]: frames[pp].add(hn)
    if frames[f1] | frames[f2] != {a, b}: continue
    typ = "zorome" if f1 == f2 else "single"
    n_eq += 1
    for key in (("all", cls(uprk)), (typ, cls(uprk)), ("all", "ALL"), (typ, "ALL")):
        A = agg[key]; A[0] += 1; A[1] += wpay; A[2] += upay; A[3] += wpay > upay; A[4].append((r["date"], wpay, upay))

def boot_ratio(lst, B=2000, seed=2):
    byd = collections.defaultdict(list)
    for d, w, u in lst: byd[d].append((w, u))
    days = list(byd); rnd = random.Random(seed); res = []
    for _ in range(B):
        sw = su = 0
        for _ in range(len(days)):
            for w, u in byd[days[rnd.randrange(len(days))]]: sw += w; su += u
        res.append(sw / su)
    res.sort(); return res[int(0.025*B)], res[int(0.975*B)]

pr("races", n_races, "skipped(scratch)", n_scr, "no 枠連/馬連 payout", n_nowaku, "dead-heat/multi", n_dh, "equivalent events", n_eq)
pr("## C8 same event, 枠連 payout / 馬連 payout (sum ratio = relative ROI of buying 枠連 instead of 馬連 for the same combos), by 馬連 popularity class")
for typ in ["all", "single", "zorome"]:
    for c in ["ALL", "1", "2-3", "4-10", "11-30", "31+"]:
        A = agg.get((typ, c))
        if not A or A[0] < 30: continue
        lo, hi = boot_ratio(A[4])
        ws = sorted(w/u for _, w, u in A[4]); med = ws[len(ws)//2]
        pr(typ, c, "n", A[0], "sum枠/sum馬 %.3f [%.3f, %.3f]" % (A[1]/A[2], lo, hi), "median %.3f" % med, "share 枠>馬 %.1f%%" % (100*A[3]/A[0]))
out.close()
