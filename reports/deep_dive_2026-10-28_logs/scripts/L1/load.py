"""keiba_hist (2020-01-05..2023-09-30) を読み取り専用で読み、レースごとの配列を pickle にする。"""
import sqlite3, pickle, sys
from collections import defaultdict
import numpy as np

P = "C:/Users/kudou/競馬AI/keiba_hist.db"
OUT = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1/races.pkl"
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
cur = con.cursor()
races = {}
for rid, d, surf, cond, hc in cur.execute(
        "select race_id, date, surface, conditions, head_count from races where date between '2020-01-01' and '2023-09-30'"):
    races[rid] = (d, surf or "", cond or "")
surf_count = defaultdict(int)
for v in races.values():
    surf_count[v[1]] += 1
print("surfaces", dict(surf_count))
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in cur.execute("select race_id, bet_type, combination, payout_yen from payouts where bet_type in ('単勝','複勝','馬連','ワイド')"):
    if rid in races:
        pay[rid][bt][comb] = yen or 0
out = []
skip = defaultdict(int)
for rid, rows in ent.items():
    d, surf, cond = races[rid]
    if "障" in surf:
        skip["jump"] += 1; continue
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5:
        skip["lt5"] += 1; continue
    s = sum(1.0 / r[2] for r in st)
    if s < 1.05:
        skip["overround<1.05"] += 1; continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr:
        skip["nopay"] += 1; continue
    st.sort(key=lambda r: (r[3], r[0]))  # 人気順
    hn = np.array([r[0] for r in st]); fpos = np.array([r[1] for r in st]); odds = np.array([float(r[2]) for r in st]); pop = np.array([r[3] for r in st])
    W = pr["単勝"]; F = pr["複勝"]; Q = pr.get("馬連", {}); WD = pr.get("ワイド", {})
    winpay = np.array([W.get(str(h), 0) for h in hn], dtype=float)
    plcpay = np.array([F.get(str(h), 0) for h in hn], dtype=float)
    out.append(dict(rid=rid, date=d, surf=surf, cond=cond, hn=hn, fp=fpos, odds=odds, pop=pop, winpay=winpay, plcpay=plcpay,
                    Q=dict(Q), WD=dict(WD)))
print("races used", len(out), "skipped", dict(skip))
pickle.dump(out, open(OUT, "wb"))
