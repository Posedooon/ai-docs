# L8: market-structure computations on keiba_hist (JRA) 2020-01..2023-09, read-only.
import sqlite3, math, json, sys, collections
from itertools import permutations, combinations

OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L8/l8_out.txt"
out = open(OUT, "w", encoding="utf-8")
def pr(*a):
    print(*a, file=out)

p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
D0, D1 = "2020-01-01", "2023-09-30"

# ---------- load ----------
races = {}
for rid, date, grade, hc, surf, cond in con.execute(
        "select race_id, date, grade, head_count, surface, conditions from races where date between ? and ?", (D0, D1)):
    races[rid] = dict(date=date, grade=grade, hc=hc, surf=surf, horses=[], pay=collections.defaultdict(dict))
for rid, hn, fp, odds, pop in con.execute(
        "select e.race_id, e.horse_number, e.finish_position, e.win_odds, e.popularity from entries e join races r on r.race_id=e.race_id where r.date between ? and ?", (D0, D1)):
    if rid in races:
        races[rid]["horses"].append((hn, fp, odds, pop))
for rid, bt, comb, pay, prk in con.execute(
        "select p.race_id, p.bet_type, p.combination, p.payout_yen, p.popularity_rank from payouts p join races r on r.race_id=p.race_id where r.date between ? and ?", (D0, D1)):
    if rid in races:
        races[rid]["pay"][bt][comb] = (pay, prk)

pr("races loaded", len(races))

# ---------- C1: plus10 incidence ----------
pr("\n## C1 payout==100 / ==110 by bet type (all payout rows, 2020-01..2023-09)")
cnt = collections.Counter(); c100 = collections.Counter(); c110 = collections.Counter()
for r in races.values():
    for bt, d in r["pay"].items():
        for comb, (pay, prk) in d.items():
            cnt[bt] += 1
            if pay == 100: c100[bt] += 1
            if pay == 110: c110[bt] += 1
for bt in cnt:
    pr(bt, "rows", cnt[bt], "pay100", c100[bt], "pay110", c110[bt], "share110 %.2f%%" % (100*c110[bt]/cnt[bt]))

# 100-yen place payouts: when?
pr("\n## C1b 複勝 payout==100 rows by year-month and grade")
ym = collections.Counter(); gr = collections.Counter(); races100 = set()
for rid, r in races.items():
    for comb, (pay, prk) in r["pay"].get("複勝", {}).items():
        if pay == 100:
            ym[r["date"][:7]] += 1; gr[r["grade"]] += 1; races100.add(rid)
pr("by ym:", sorted(ym.items()))
pr("by grade:", gr.most_common())
pr("n races with a 100 place payout:", len(races100))
# in those races, list the place payouts
ex = sorted(races100)[:8]
for rid in ex:
    pr(rid, races[rid]["date"], races[rid]["grade"], races[rid]["hc"], dict(races[rid]["pay"].get("複勝", {})))

# ---------- C2/C3: favourite place ROI by odds band, head count; plus10 counterfactual ----------
def band_odds(o):
    for lo, hi, lab in [(0, 1.25, "<=1.2"), (1.25, 1.45, "1.3-1.4"), (1.45, 1.95, "1.5-1.9"), (1.95, 2.95, "2.0-2.9"), (2.95, 999, ">=3.0")]:
        if lo < o <= hi: return lab
    return None
agg = collections.defaultdict(lambda: [0, 0, 0, 0, 0])  # n, hits, pay, pay_noplus10, n110
agg_hc = collections.defaultdict(lambda: [0, 0, 0, 0, 0])
win_agg = collections.defaultdict(lambda: [0, 0, 0, 0])
for rid, r in races.items():
    hs = [h for h in r["horses"] if h[2] and h[2] > 0 and h[3] and h[3] < 99]
    if not hs: continue
    fav = [h for h in hs if h[3] == 1]
    if len(fav) != 1: continue
    hn, fp, o, pop = fav[0]
    places = r["pay"].get("複勝", {})
    if not places: continue
    pay = places.get(str(hn), (0, None))[0] or 0
    b = band_odds(o)
    hcb = "<=7" if r["hc"] <= 7 else ("8-12" if r["hc"] <= 12 else "13+")
    for key, A in ((b, agg), (hcb, agg_hc)):
        A[key][0] += 1; A[key][1] += pay > 0; A[key][2] += pay
        A[key][3] += (100 if pay == 110 else pay); A[key][4] += pay == 110
    wpay = r["pay"].get("単勝", {}).get(str(hn), (0, None))[0] or 0
    win_agg[b][0] += 1; win_agg[b][1] += wpay > 0; win_agg[b][2] += wpay; win_agg[b][3] += (100 if wpay == 110 else wpay)
pr("\n## C2 1番人気(確定) 複勝 ROI by its final win-odds band (ROI, ROI with 110->100, hit, share of bets paid 110)")
for k in ["<=1.2", "1.3-1.4", "1.5-1.9", "2.0-2.9", ">=3.0"]:
    n, h, s, s0, n110 = agg[k]
    if n: pr(k, "n", n, "ROI %.1f" % (s/n), "ROI_no+10 %.1f" % (s0/n), "hit %.1f%%" % (100*h/n), "paid110 %.1f%%" % (100*n110/n))
tot = [sum(agg[k][i] for k in agg) for i in range(5)]
pr("all", "n", tot[0], "ROI %.1f" % (tot[2]/tot[0]), "ROI_no+10 %.1f" % (tot[3]/tot[0]), "paid110 %.1f%%" % (100*tot[4]/tot[0]))
pr("\n## C2b 1番人気 単勝 ROI by band (ROI, ROI with 110->100)")
for k in ["<=1.2", "1.3-1.4", "1.5-1.9", "2.0-2.9", ">=3.0"]:
    n, h, s, s0 = win_agg[k]
    if n: pr(k, "n", n, "ROI %.1f" % (s/n), "ROI_no+10 %.1f" % (s0/n), "hit %.1f%%" % (100*h/n))
pr("\n## C3 1番人気 複勝 ROI by head count")
for k in ["<=7", "8-12", "13+"]:
    n, h, s, s0, n110 = agg_hc[k]
    if n: pr(k, "n", n, "ROI %.1f" % (s/n), "ROI_no+10 %.1f" % (s0/n), "hit %.1f%%" % (100*h/n), "paid110 %.1f%%" % (100*n110/n))

# ---------- C4/C5: exotic ROI by raw-Harville band (馬連, 馬単) ----------
def pband(pv):
    edges = [0, 0.002, 0.005, 0.01, 0.02, 0.04, 0.08, 0.15, 1.01]
    for i in range(len(edges)-1):
        if edges[i] <= pv < edges[i+1]: return i, f"[{edges[i]},{edges[i+1]})"
    return None, None
q_agg = {"馬連": collections.defaultdict(lambda: [0, 0.0, 0.0, 0]), "馬単": collections.defaultdict(lambda: [0, 0.0, 0.0, 0])}
ratio = {"馬連": collections.defaultdict(list), "馬単": collections.defaultdict(list)}
TAKE = {"馬連": 0.225, "馬単": 0.25}
nr = 0; skipped = 0
for rid, r in races.items():
    hs = [h for h in r["horses"] if h[1] and h[2] and h[2] > 0]  # finished & has odds
    if len(hs) < 5: skipped += 1; continue
    inv = {h[0]: 1.0/h[2] for h in hs}
    S = sum(inv.values())
    if S < 1.05: skipped += 1; continue
    q = {k: v/S for k, v in inv.items()}
    nr += 1
    ex_pay = r["pay"].get("馬単", {}); qn_pay = r["pay"].get("馬連", {})
    if not ex_pay or not qn_pay: continue
    for i, j in permutations(q.keys(), 2):
        ph = q[i]*q[j]/(1-q[i])
        bi, lab = pband(ph)
        A = q_agg["馬単"][lab]; A[0] += 1; A[1] += ph
        k = f"{i}-{j}"
        if k in ex_pay:
            A[2] += ex_pay[k][0]; A[3] += 1
            fair = 100*(1-TAKE["馬単"])/ph
            ratio["馬単"][lab].append(ex_pay[k][0]/fair)
    for i, j in combinations(sorted(q.keys()), 2):
        ph = q[i]*q[j]/(1-q[i]) + q[j]*q[i]/(1-q[j])
        bi, lab = pband(ph)
        A = q_agg["馬連"][lab]; A[0] += 1; A[1] += ph
        k = f"{i}-{j}"
        if k in qn_pay:
            A[2] += qn_pay[k][0]; A[3] += 1
            fair = 100*(1-TAKE["馬連"])/ph
            ratio["馬連"][lab].append(qn_pay[k][0]/fair)
pr("\n## C4 exotic ROI by raw-Harville(1/odds normalised, final odds) probability band; races used", nr, "skipped", skipped)
for bt in ["馬連", "馬単"]:
    pr("--", bt, "(band, combos, mean p_H, observed hits, expected hits=sum p_H, hits/expected, ROI%)")
    for lab in sorted(q_agg[bt].keys(), key=lambda s: float(s[1:].split(',')[0])):
        n, sp, pay, hits = q_agg[bt][lab]
        pr(lab, n, "%.4f" % (sp/n), hits, "%.0f" % sp, "%.3f" % (hits/sp if sp else float('nan')), "ROI %.1f" % (pay/n))
pr("\n## C5 winning-combo payout / Harville-fair payout (fair = 100*(1-takeout)/p_H), median and geometric mean by band")
for bt in ["馬連", "馬単"]:
    pr("--", bt)
    for lab in sorted(ratio[bt].keys(), key=lambda s: float(s[1:].split(',')[0])):
        xs = sorted(ratio[bt][lab]); n = len(xs)
        if n < 20: continue
        med = xs[n//2]; gm = math.exp(sum(math.log(x) for x in xs)/n)
        pr(lab, "n", n, "median %.3f" % med, "geomean %.3f" % gm)
out.close()
