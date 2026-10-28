"""S6: per-race SD of the ROI difference 'rule - comparator' (phase48 default main metric = difference vs plan A).
Same race filter and popularity proxy as reports/roi_issues_2026-10-28_logs/roi2.py (JRA 2020-01..2023-09, final popularity).
rule candidates (already in roi_out2): 複勝 1番人気 (100), ワイド 1-2番人気 (100), 単勝 1番人気 (100).
comparator: 総合 5.4 中央の形 (単2+複1+馬連7, 1000 yen/race).
Delta-method: d_i = (P_r - th_r*S_r)/Sbar_r - (P_c - th_c*S_c)/Sbar_c ; N(80% power, one-sided 5%) = (2.486*sd(d)/Delta)^2
"""
import sqlite3, math, sys
from collections import defaultdict
sys.stdout.reconfigure(encoding="utf-8")
p = r"C:\Users\kudou\競馬AI\keiba_hist.db"
con = sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro", uri=True)
cur = con.cursor()
races = {r[0]: r[1] for r in cur.execute("select race_id, date from races where date <= '2024-12-31'")}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races: ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen, pr in cur.execute("select race_id, bet_type, combination, payout_yen, popularity_rank from payouts"):
    if rid in races: pay[rid][bt][comb] = yen or 0
con.close()
k2 = lambda a, b: "-".join(str(x) for x in sorted((a, b)))
recs = []  # (comp_S, comp_P, fuku1, wide12, tan1)
for rid, rows in ent.items():
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5: continue
    if sum(1/r[2] for r in st) < 1.05: continue
    pr = pay.get(rid)
    if not pr: continue
    st.sort(key=lambda r: (r[3], r[0]))
    m = [r[0] for r in st[:5]]
    W = pr.get("単勝", {}); F = pr.get("複勝", {}); Q = pr.get("馬連", {}); WD = pr.get("ワイド", {})
    win = sum(W.get(str(h), 0) for h in m[:2])
    qs = set()
    for a in m[:2]:
        for b in m[:5]:
            if a != b: qs.add(k2(a, b))
    cS = 200 + 100 + 100 * len(qs)
    cP = win + F.get(str(m[0]), 0) + sum(Q.get(k, 0) for k in qs)
    recs.append((cS, cP, F.get(str(m[0]), 0), WD.get(k2(m[0], m[1]), 0), W.get(str(m[0]), 0)))
n = len(recs)
cS = [r[0] for r in recs]; cP = [r[1] for r in recs]
thc = sum(cP) / sum(cS); Sbc = sum(cS) / n
ec = [(P - thc * S) / Sbc for P, S in zip(cP, cS)]
sd_c = math.sqrt(sum(e * e for e in ec) / n)
print(f"races {n}  comparator ROI {thc:.4f}  per-race sd (per unit stake) {sd_c:.3f}")
Z = 1.6449 + 0.8416
for j, name in ((2, "複勝 1番人気"), (3, "ワイド 1-2番人気"), (4, "単勝 1番人気")):
    rp = [r[j] for r in recs]
    thr = sum(rp) / (100 * n)
    er = [x / 100 - thr for x in rp]
    sd_r = math.sqrt(sum(e * e for e in er) / n)
    d = [a - b for a, b in zip(er, ec)]
    sd_d = math.sqrt(sum(x * x for x in d) / n)
    cov = sum(a * b for a, b in zip(er, ec)) / n
    print(f"{name}: ROI {thr:.4f} sd_rule {sd_r:.3f} sd_diff {sd_d:.3f} corr {cov/(sd_r*sd_c):.3f} "
          f"N(rule vs const, Δ=.10) {math.ceil((Z*sd_r/0.10)**2)}  N(rule - planA, Δ=.10) {math.ceil((Z*sd_d/0.10)**2)}  ratio {(sd_d/sd_r)**2:.2f}")
