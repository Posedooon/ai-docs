"""L7: JRA (keiba_hist.db, read-only, 2020-01-01..2023-09-30) market-structure slices used as a reference for NAR.
Only odds / popularity / payouts / head count. Exclusions follow config/market_band_roi.json:
runners < 5, sum(1/odds) < 1.05, missing 単勝 or 複勝 payout.
"""
import math
import sqlite3
import statistics as st
from collections import defaultdict

DB = "file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro"
D0, D1 = "2020-01-01", "2023-09-30"
con = sqlite3.connect(DB, uri=True, timeout=5)
runners = defaultdict(list)  # race -> [(num, odds, pop, fin)]
for rid, num, odds, pop, fin in con.execute(
        """select e.race_id, e.horse_number, e.win_odds, e.popularity, e.finish_position from entries e
        join races r using(race_id) where r.date between ? and ?""", (D0, D1)):
    runners[rid].append((num, odds, pop, fin))
pays = defaultdict(lambda: defaultdict(list))  # race -> bet -> [(comb, yen, rank)]
for rid, bt, comb, yen, rk in con.execute(
        """select p.race_id, p.bet_type, p.combination, p.payout_yen, p.popularity_rank from payouts p
        join races r using(race_id) where r.date between ? and ?""", (D0, D1)):
    pays[rid][bt].append((comb, yen, rk))
con.close()

used = []
skipped = 0
for rid, rs in runners.items():
    act = [x for x in rs if x[1] is not None and x[1] > 0 and x[3] is not None]
    if len(act) < 5:
        skipped += 1; continue
    s = sum(1 / x[1] for x in act)
    if s < 1.05 or not pays[rid].get("単勝") or not pays[rid].get("複勝"):
        skipped += 1; continue
    used.append((rid, act, s))
print(f"races used {len(used)} skipped {skipped}")

# A1 overround
ov = [s for _r, _a, s in used]
print("== A1 overround sum(1/win_odds)")
print(f"all n={len(ov)} mean={st.mean(ov):.4f} median={st.median(ov):.4f} implied_take(1-1/median)={1-1/st.median(ov):.4f}")
byh = defaultdict(list)
def hband(n):
    return "5-7" if n <= 7 else "8-11" if n <= 11 else "12-15" if n <= 15 else "16+"
for _r, a, s in used:
    byh[hband(len(a))].append(s)
for k in ("5-7", "8-11", "12-15", "16+"):
    v = byh[k]
    print(f"  head {k}: n={len(v)} median={st.median(v):.4f} implied_take={1-1/st.median(v):.4f}")

def place_yen(rid, num):
    for comb, yen, _rk in pays[rid]["複勝"]:
        if comb.strip() == str(num):
            return yen
    return 0

def win_yen(rid, num):
    for comb, yen, _rk in pays[rid]["単勝"]:
        if comb.strip() == str(num):
            return yen
    return 0

# A4 place payout floor
allp = [yen for rid, _a, _s in used for _c, yen, _rk in pays[rid]["複勝"] if yen]
print("== A4 複勝 payout distribution (all winning place tickets)")
print(f"  n={len(allp)} min={min(allp)} share==100: {sum(1 for y in allp if y == 100)/len(allp):.4f} share<=110: {sum(1 for y in allp if y <= 110)/len(allp):.4f}")

# favourite records
fav = []  # (odds, head, place_R, win_R, won, placed, rid)
sec = []
for rid, a, s in used:
    a1 = sorted(a, key=lambda x: (x[2] if x[2] is not None else 999, x[1], x[0]))
    f, g = a1[0], a1[1]
    py, wy = place_yen(rid, f[0]), win_yen(rid, f[0])
    fav.append((f[1], len(a), py / 100, wy / 100, wy > 0, py > 0, rid))
    py2 = place_yen(rid, g[0])
    sec.append((f[1], len(a), py2 / 100))

def summ(rows, label):
    n = len(rows)
    if n == 0:
        print(f"  {label}: n=0"); return
    R = [r[2] for r in rows]
    m = sum(R) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in R) / n)
    hit = sum(1 for r in rows if r[5]) / n
    hits = [r[2] for r in rows if r[5]]
    wR = sum(r[3] for r in rows) / n
    whit = sum(1 for r in rows if r[4]) / n
    mp = (sum(hits) / len(hits) * 100) if hits else float('nan')
    sh100 = sum(1 for x in hits if abs(x - 1.0) < 1e-9) / len(hits) if hits else float('nan')
    sh110 = sum(1 for x in hits if x <= 1.1 + 1e-9) / len(hits) if hits else float('nan')
    print(f"  {label}: n={n} fav_win_hit={whit:.3f} win_ROI={wR:.3f} place_hit={hit:.3f} place_ROI={m:.3f} sd={sd:.3f} mean_pay_per_hit={mp:.1f} hits@100={sh100:.3f} hits<=110={sh110:.3f}")

print("== A2 1番人気 by final win odds band")
bands = [(1.0, 1.5), (1.5, 2.0), (2.0, 2.5), (2.5, 3.0), (3.0, 4.0), (4.0, 99)]
summ(fav, "ALL")
for lo, hi in bands:
    summ([r for r in fav if lo <= r[0] < hi], f"odds[{lo},{hi})")
print("== A3 1番人気 by head count")
for k in ("5-7", "8-11", "12-15", "16+"):
    summ([r for r in fav if hband(r[1]) == k], f"head {k}")
print("== A5 cumulative subsets by fav odds threshold (strength matching to NAR fav win 45.1% / place hit 75.7%)")
for thr in (1.6, 1.8, 2.0, 2.2, 2.4, 2.6):
    summ([r for r in fav if r[0] < thr], f"fav_odds<{thr}")
print("== A6 2番人気 複勝 ROI by fav odds band")
for lo, hi in bands:
    rows = [r for r in sec if lo <= r[0] < hi]
    if rows:
        print(f"  odds[{lo},{hi}): n={len(rows)} 2nd_place_ROI={sum(r[2] for r in rows)/len(rows):.3f}")

print("== A7 rank-1 combination: 馬単 vs 馬連 vs ワイド by fav odds band")
favodds = {r[6]: r[0] for r in fav}
for lo, hi in bands + [(1.0, 99)]:
    out = []
    for bt in ("馬単", "馬連", "ワイド"):
        tot = n = 0
        for rid, _a, _s in used:
            if not (lo <= favodds[rid] < hi) or not pays[rid].get(bt):
                continue
            n += 1
            tot += sum(yen for _c, yen, rk in pays[rid][bt] if rk == 1)
        out.append(f"{bt} n={n} ROI={tot/(n*100):.3f}" if n else f"{bt} n=0")
    print(f"  odds[{lo},{hi}): " + " | ".join(out))
