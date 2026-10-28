"""L4 idea check (read-only keiba_hist.db, JRA 2020-01..2023-09, market structure only).
C1: per-ticket returns for 単勝/複勝 of the 確定 単勝 favourite (entries.popularity=1), 2021-01..2023-09.
C2: per-year ROI of 複勝 favourite 2020..2023-09.
C3: futility (見切り) simulation: scale payouts to target ROI, 10 pts/week, look weekly from n>=40,
    cut when mean + 2.326*sd/sqrt(n) < 1.00. Report cut prob by week 13/17/26/52. iid resampling (no day clustering).
C4: 単勝 equal stake vs payout-equal (stake ∝ 1/確定odds) for pop 1 and pop 4-10: ROI and effective sd.
C5: power / N for realistic effects (2pt, 4pt over b) for 複勝 fav, one-sided alpha 0.025 and 0.05.
"""
import sqlite3, math, random, statistics as st
from collections import defaultdict

con = sqlite3.connect(r"file:C:\Users\kudou\競馬AI\keiba_hist.db?mode=ro", uri=True, timeout=5)
cur = con.cursor()
rows = cur.execute("""
select r.race_id, r.date, e.horse_number, e.popularity, e.win_odds, e.finish_position
from entries e join races r on r.race_id=e.race_id
where r.date between '2020-01-01' and '2023-09-30' and e.popularity is not null and e.finish_position is not null
""").fetchall()
pay = defaultdict(dict)
for race_id, bt, comb, yen in cur.execute("""
select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r on r.race_id=p.race_id
where r.date between '2020-01-01' and '2023-09-30' and p.bet_type in ('単勝','複勝')"""):
    pay[(race_id, bt)][str(comb).strip()] = yen
con.close()

def num(c):
    try:
        return str(int(str(c).strip()))
    except Exception:
        return str(c).strip()

for k in list(pay):
    pay[k] = {num(c): y for c, y in pay[k].items()}

fuku1 = []; tan1 = []; byyear = defaultdict(list)
tan_pe = {"pop1": [], "pop4-10": []}  # (hit, 1/odds, payout/100)
for race_id, date, hn, pop, odds, fp in rows:
    hn = num(hn)
    fk = pay.get((race_id, '複勝'))
    tk = pay.get((race_id, '単勝'))
    if fk is None or tk is None:
        continue
    if pop == 1:
        rf = (fk.get(hn, 0) or 0) / 100.0
        byyear[date[:4]].append(rf)
        if date >= '2021-01-01':
            fuku1.append(rf)
            tan1.append((tk.get(hn, 0) or 0) / 100.0)
    if date >= '2021-01-01' and odds and odds > 0:
        grp = "pop1" if pop == 1 else ("pop4-10" if 4 <= pop <= 10 else None)
        if grp:
            y = (tk.get(hn, 0) or 0) / 100.0
            tan_pe[grp].append((1 if y > 0 else 0, 1.0 / odds, y))

def ms(xs):
    m = sum(xs) / len(xs); return m, math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))

out = []
for name, xs in (("fuku_fav", fuku1), ("tan_fav", tan1)):
    m, s = ms(xs)
    hr = sum(1 for x in xs if x > 0) / len(xs)
    out.append(f"C1 {name}: n={len(xs)} hit={hr:.4f} roi={m:.4f} sd={s:.3f} N80_d10_onesided05={math.ceil(((1.6449+0.8416)*s/0.10)**2)} MDE_N500={(1.6449+0.8416)*s/math.sqrt(500)*100:.1f}pt")
for y in sorted(byyear):
    m, s = ms(byyear[y]); out.append(f"C2 fuku_fav {y}: n={len(byyear[y])} roi={m:.4f} se={s/math.sqrt(len(byyear[y]))*100:.2f}pt")

# C4 payout-equal
for g, lst in tan_pe.items():
    ys = [t[2] for t in lst]; m_eq, s_eq = ms(ys)
    hits = [t[0] for t in lst]; xs = [t[1] for t in lst]
    R = sum(hits) / sum(xs); xbar = sum(xs) / len(xs)
    resid = [h - R * x for h, x in zip(hits, xs)]
    s_eff = math.sqrt(sum(r * r for r in resid) / len(resid)) / xbar
    out.append(f"C4 tan {g}: n={len(lst)} equal_roi={m_eq:.4f} sd={s_eq:.3f} | payout_equal_roi(確定odds)={R:.4f} sd_eff={s_eff:.3f} N_ratio={(s_eff/s_eq)**2:.2f}")

# C5 power for realistic effects (複勝 fav)
m, s = ms(fuku1)
for d in (0.02, 0.04, 0.10):
    for a, za in ((0.025, 1.96), (0.05, 1.6449)):
        n50 = math.ceil((za * s / d) ** 2); n80 = math.ceil(((za + 0.8416) * s / d) ** 2)
        pw500 = 0.5 * (1 + math.erf((d * math.sqrt(500) / s - za) / math.sqrt(2)))
        out.append(f"C5 fuku_fav delta={d*100:.0f}pt alpha={a}: N50={n50} N80={n80} power@500={pw500:.2f}")
m, s = ms(tan1)
for d in (0.02, 0.04):
    za = 1.96
    out.append(f"C5 tan_fav delta={d*100:.0f}pt alpha=0.025: N50={math.ceil((za*s/d)**2)}")

# C3 futility simulation
random.seed(0)
def sim(xs, target, per_week=10, weeks=52, reps=4000, z=2.326, nmin=40):
    base = sum(xs) / len(xs); f = target / base
    ys = [x * f for x in xs]
    checkpoints = {13: 0, 17: 0, 26: 0, 52: 0}
    for _ in range(reps):
        s1 = s2 = 0.0; n = 0; cut_week = None
        for w in range(1, weeks + 1):
            for _ in range(per_week):
                v = random.choice(ys); s1 += v; s2 += v * v; n += 1
            if n >= nmin:
                mu = s1 / n; var = max(s2 / n - mu * mu, 1e-12)
                if mu + z * math.sqrt(var / n) < 1.0:
                    cut_week = w; break
        for c in checkpoints:
            if cut_week is not None and cut_week <= c:
                checkpoints[c] += 1
    return {c: v / reps for c, v in checkpoints.items()}

for name, xs in (("fuku_fav", fuku1), ("tan_fav", tan1)):
    for tgt in (0.86, 0.90, 0.95, 1.00):
        for pw in (10, 30):
            r = sim(xs, tgt, per_week=pw)
            out.append(f"C3 {name} true={tgt:.2f} {pw}/wk cut_by_wk13={r[13]:.3f} wk17={r[17]:.3f} wk26={r[26]:.3f} wk52={r[52]:.3f}")

txt = "\n".join(out)
print(txt)
open(r"C:\Users\kudou\AppData\Local\Temp\claude\C--Users-kudou---AI\21213efe-785d-4fdf-9114-1441d1c66aec\scratchpad\wf\L4_iv\sim_out.txt", "w", encoding="utf-8").write(txt)
