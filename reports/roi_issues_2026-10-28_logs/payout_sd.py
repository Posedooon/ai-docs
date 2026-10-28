"""Per-ticket return SD by bet type (keiba_hist.db, read-only, 2021-01-01..2023-09-30).
R = payout/100 for a 100-yen ticket (0 if miss).
Ticket sets: (A) every combination equally; (B) popularity rank 1; (C) ranks 1-3; (D) ranks 4-10.
Popularity ranks come from payouts.popularity_rank of winning combos, so for (B)-(D)
a ticket 'rank k' pays iff some winning combo has rank k.
"""
import sqlite3, math, sys
from collections import defaultdict

p = r"C:\Users\kudou\競馬AI\keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
cur = con.cursor()
D0, D1 = "2021-01-01", "2023-09-30"

# runners per race (finish_position not null)
runners = dict(cur.execute(
    """select e.race_id, count(*) from entries e join races r on r.race_id=e.race_id
    where r.date between ? and ? and e.finish_position is not null group by e.race_id""", (D0, D1)).fetchall())

TYPES = {"単勝": 1, "複勝": 1, "ワイド": 2, "馬連": 2, "3連複": 3}
pay = defaultdict(lambda: defaultdict(list))  # bet -> race -> [(yen, rank)]
for race_id, bt, yen, rk in cur.execute(
    """select p.race_id, p.bet_type, p.payout_yen, p.popularity_rank from payouts p join races r on r.race_id=p.race_id
    where r.date between ? and ?""", (D0, D1)):
    if bt in TYPES and yen is not None:
        pay[bt][race_id].append((yen, rk))
con.close()

def summarize(vals_sum, vals_sq, n):
    m = vals_sum / n
    var = vals_sq / n - m * m
    return m, math.sqrt(max(var, 0))

z = 1.6449 + 0.8416
print("bet,set,tickets,races,hit_rate,mean_R,sd_R,N_for_80v100,N_top1pct_removed_sd")
for bt, k in TYPES.items():
    races = [r for r in pay[bt] if r in runners and runners[r] >= 5]
    # (A) all combinations
    s = sq = n = hits = 0
    for r in races:
        nr = runners[r]
        nc = math.comb(nr, k)
        for yen, rk in pay[bt][r]:
            x = yen / 100.0
            s += x; sq += x * x; hits += 1
        n += nc
    m, sd = summarize(s, sq, n)
    print(f"{bt},all_combos,{n},{len(races)},{hits/n:.4f},{m:.4f},{sd:.3f},{math.ceil((z*sd/0.2)**2)},")
    for name, lo, hi in (("rank1", 1, 1), ("rank1-3", 1, 3), ("rank4-10", 4, 10)):
        xs = []
        for r in races:
            nr = runners[r]
            nc = math.comb(nr, k)
            won = {rk: yen for yen, rk in pay[bt][r] if rk is not None}
            for kk in range(lo, min(hi, nc) + 1):
                xs.append(won.get(kk, 0) / 100.0)
        n = len(xs)
        m = sum(xs) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in xs) / n)
        hr = sum(1 for x in xs if x > 0) / n
        # sensitivity: drop top 1% of payouts
        xs2 = sorted(xs)[: int(n * 0.99)]
        m2 = sum(xs2) / len(xs2)
        sd2 = math.sqrt(sum((x - m2) ** 2 for x in xs2) / len(xs2))
        print(f"{bt},{name},{n},{len(races)},{hr:.4f},{m:.4f},{sd:.3f},{math.ceil((z*sd/0.2)**2)},{sd2:.3f}")
