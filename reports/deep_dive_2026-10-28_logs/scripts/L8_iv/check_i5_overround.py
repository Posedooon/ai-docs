"""L8_iv の検算 3(読むだけ)。keiba_hist.db 2020-01〜2023-09。着順・払戻は使わない(確定の単勝オッズだけ)。
C_iv5: レースごとの単勝の Σ1/オッズ(取消・オッズ無しを除く、出走 5 頭以上)を開催日ごとに平均し、
払戻率が通常(単勝 80%)と違う日があるかを分布の外れで見る。
"""
import sqlite3
import statistics
from collections import defaultdict

DB = "C:/Users/kudou/競馬AI/keiba_hist.db"
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=5)
ov = defaultdict(list)
cur = None
rows = conn.execute(
    "SELECT r.date, e.race_id, e.win_odds FROM entries e JOIN races r ON r.race_id=e.race_id "
    "WHERE r.date BETWEEN '2020-01-01' AND '2023-09-30' AND e.win_odds > 0 ORDER BY e.race_id")
acc = defaultdict(lambda: [None, 0.0, 0])
for d, rid, o in rows:
    a = acc[rid]
    a[0] = d; a[1] += 1.0 / o; a[2] += 1
conn.close()
for rid, (d, s, n) in acc.items():
    if n >= 5:
        ov[d].append(s)
day = {d: statistics.mean(v) for d, v in ov.items()}
vals = sorted(day.values())
print("開催日", len(day), "日平均の Σ1/オッズ: 最小", round(vals[0], 4), "5%", round(vals[len(vals)//20], 4), "中央", round(statistics.median(vals), 4), "95%", round(vals[-len(vals)//20], 4), "最大", round(vals[-1], 4))
print("低い 8 日", [(d, round(v, 4), len(ov[d])) for d, v in sorted(day.items(), key=lambda x: x[1])[:8]])
allr = [s for v in ov.values() for s in v]
print("レース単位 中央", round(statistics.median(allr), 4), "1/中央", round(1 / statistics.median(allr), 4))
