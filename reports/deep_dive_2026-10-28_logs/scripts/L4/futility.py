"""Time-to-answer for Stage 3 designs.
Empirical per-ticket payout distributions (keiba_hist 2021-01..2023-09, final popularity, flat 100 yen):
  複勝 1番人気 and 単勝 1番人気 (same slices as power.py S1/S3; no new slice).
Truth θ is imposed by scaling payouts (payout * θ/base) -> keeps the shape/skew.
Design A (one-shot): fixed N, test H0: ROI<=b vs H1.
Design B (futility-first, weekly look): stop with 'ROI>=1.0 excluded' when mean + z*sd/sqrt(n) < 1.0 (n>=40).
   z=1.645 (95% one-sided) or 2.326 (99%).  Report P(stop by 26/52/104 weeks) and median weeks.
   At θ>=1.0 the stop is a false 'exclusion'.
"""
import sqlite3, math, sys, random, collections, statistics
sys.stdout.reconfigure(encoding="utf-8")
p = r"C:\Users\kudou\競馬AI\keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
rows = con.execute("""
select r.race_id, e.horse_number from races r join entries e on e.race_id=r.race_id
where r.date between '2021-01-01' and '2023-09-30' and e.popularity=1 and e.finish_position is not null
and r.race_id in (select race_id from entries group by race_id having count(finish_position) >= 5)
""").fetchall()
pay = collections.defaultdict(dict)
for race_id, bt, comb, yen in con.execute("""
select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r on r.race_id=p.race_id
where r.date between '2021-01-01' and '2023-09-30' and p.bet_type in ('単勝','複勝')"""):
    if yen is not None:
        pay[(race_id, bt)][comb] = yen
con.close()
dist = {}
for bt in ("複勝", "単勝"):
    dist[bt] = [pay[(r, bt)].get(str(h), 0) / 100.0 for r, h in rows]
    m = statistics.fmean(dist[bt]); sd = statistics.pstdev(dist[bt])
    print(f"{bt} 1番人気 n={len(dist[bt])} roi={m:.4f} sd={sd:.3f}")

random.seed(0)
PER_WEEK = 10
SIMS = 3000
for bt in ("複勝", "単勝"):
    base = statistics.fmean(dist[bt])
    xs = dist[bt]
    for z in (1.645, 2.326):
        print(f"\n[{bt} 1番人気, weekly {PER_WEEK} bets, futility bound one-sided z={z}]")
        print("truth,P_stop<=26w,P_stop<=52w,P_stop<=104w,median_weeks_if_stopped")
        for th in (0.80, 0.86, 0.90, 1.00, 1.10):
            k = th / base
            stops = []
            for _ in range(SIMS):
                s = sq = 0.0; n = 0; st = None
                for w in range(1, 105):
                    for _ in range(PER_WEEK):
                        x = xs[random.randrange(len(xs))] * k
                        s += x; sq += x * x; n += 1
                    if n >= 40:
                        m = s / n; v = max(sq / n - m * m, 1e-9)
                        if m + z * math.sqrt(v / n) < 1.0:
                            st = w; break
                stops.append(st)
            def P(W):
                return sum(1 for t in stops if t is not None and t <= W) / SIMS
            done = [t for t in stops if t is not None]
            med = statistics.median(done) if done else None
            print(f"{th:.2f},{P(26):.3f},{P(52):.3f},{P(104):.3f},{med}")

# analytic: one-shot N (80% power, one-sided 5%) for H0 ROI<=b vs truth b+delta
Z = 1.6449 + 0.8416
print("\n[analytic one-shot N, 80% power, one-sided 5%]")
print("bet,sd,delta,N,weeks_at_10,weeks_at_30")
for bt, sd in (("複勝1", statistics.pstdev(dist["複勝"])), ("単勝1", statistics.pstdev(dist["単勝"]))):
    for d in (0.03, 0.05, 0.10, 0.20):
        N = math.ceil((Z * sd / d) ** 2)
        print(f"{bt},{sd:.3f},{d},{N},{N/10:.0f},{N/30:.0f}")
