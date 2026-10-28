"""L4 power computations on keiba_hist.db (read-only). JRA 2020-01..2023-09, market/structure only.
Slices (all listed in computations):
 S1 flat-stake per-ticket SD, 単勝 by final popularity band {1, 1-3, 4-10}, 2021-01..2023-09
 S2 same bands, equal-return staking (stake = 1/final win odds), ratio-estimator SD
 S3 複勝 by final win popularity band {1, 1-3}, flat stake, 2021-01..2023-09
 S4 design effect: date-block variance vs iid for S1/S3 bands
 S5 band ROI by year 2020/2021/2022/2023(1-9) for 単勝1, 複勝1, 複勝1-3
"""
import sqlite3, math, sys, collections
sys.stdout.reconfigure(encoding="utf-8")
p = r"C:\Users\kudou\競馬AI\keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
cur = con.cursor()

rows = cur.execute("""
select r.race_id, r.date, e.horse_number, e.win_odds, e.popularity, e.finish_position
from races r join entries e on e.race_id = r.race_id
where r.date between '2020-01-01' and '2023-09-30'
""").fetchall()
pay = collections.defaultdict(dict)
for race_id, bt, comb, yen in cur.execute("""
select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r on r.race_id=p.race_id
where r.date between '2020-01-01' and '2023-09-30' and p.bet_type in ('単勝','複勝')"""):
    if yen is not None:
        pay[(race_id, bt)][comb] = yen
con.close()

runners = collections.Counter()
for race_id, d, hn, o, pop, fin in rows:
    if fin is not None:
        runners[race_id] += 1

Z = 1.6449 + 0.8416  # one-sided 5%, power 80%

def bets(band, bt, d0, d1):
    lo, hi = band
    out = []  # (date, race_id, stake_flat, ret_flat, odds)
    for race_id, d, hn, o, pop, fin in rows:
        if not (d0 <= d <= d1):
            continue
        if runners[race_id] < 5 or o is None or pop is None or fin is None:
            continue
        if lo <= pop <= hi:
            yen = pay[(race_id, bt)].get(str(hn), 0)
            out.append((d, race_id, yen / 100.0, o))
    return out

def flat_stats(xs):
    n = len(xs)
    r = [x[2] for x in xs]
    m = sum(r) / n
    sd = math.sqrt(sum((v - m) ** 2 for v in r) / n)
    return n, m, sd

def eq_stats(xs):
    # stake s=1/odds, return = s*payout  (payout per 1 yen = x[2])
    s = [1.0 / x[3] for x in xs]
    R = [si * x[2] for si, x in zip(s, xs)]
    n = len(xs)
    sb = sum(s) / n
    th = sum(R) / sum(s)
    resid = [(Ri - th * si) / sb for Ri, si in zip(R, s)]
    sd = math.sqrt(sum(v * v for v in resid) / n)
    return n, th, sd

def deff(xs, kind):
    # ratio of variance of mean using date-block (cluster) vs iid
    by = collections.defaultdict(list)
    if kind == "flat":
        n, m, sd = flat_stats(xs)
        for x in xs:
            by[x[0]].append(x[2] - m)
        var_iid = sd * sd / n
        var_cl = sum(sum(v) ** 2 for v in by.values()) / n / n
        return var_cl / var_iid, len(by)
    return None

D0, D1 = "2021-01-01", "2023-09-30"
print("== S1/S2 単勝 flat vs equal-return (2021-01..2023-09) ==")
print("band,n,flat_roi,flat_sd,N80v100_flat,eq_roi,eq_sd,N80v100_eq,mean_odds,deff_date_flat,n_days")
for band in [(1, 1), (1, 3), (4, 10)]:
    xs = bets(band, "単勝", D0, D1)
    n, m, sd = flat_stats(xs)
    n2, th, sd2 = eq_stats(xs)
    mo = sum(x[3] for x in xs) / len(xs)
    de, nd = deff(xs, "flat")
    print(f"{band},{n},{m:.4f},{sd:.3f},{math.ceil((Z*sd/0.2)**2)},{th:.4f},{sd2:.3f},{math.ceil((Z*sd2/0.2)**2)},{mo:.2f},{de:.3f},{nd}")

print("== S3 複勝 flat (2021-01..2023-09), final win popularity ==")
print("band,n,roi,sd,N80v100,deff_date,n_days")
for band in [(1, 1), (1, 3)]:
    xs = bets(band, "複勝", D0, D1)
    n, m, sd = flat_stats(xs)
    de, nd = deff(xs, "flat")
    print(f"{band},{n},{m:.4f},{sd:.3f},{math.ceil((Z*sd/0.2)**2)},{de:.3f},{nd}")

print("== S5 band ROI by year (flat) ==")
print("bet,band,year,n,roi,se")
for bt, band in [("単勝", (1, 1)), ("複勝", (1, 1)), ("複勝", (1, 3))]:
    for y, (a, b) in [("2020", ("2020-01-01", "2020-12-31")), ("2021", ("2021-01-01", "2021-12-31")),
                      ("2022", ("2022-01-01", "2022-12-31")), ("2023-09", ("2023-01-01", "2023-09-30"))]:
        xs = bets(band, bt, a, b)
        n, m, sd = flat_stats(xs)
        print(f"{bt},{band},{y},{n},{m:.4f},{sd/math.sqrt(n):.4f}")
