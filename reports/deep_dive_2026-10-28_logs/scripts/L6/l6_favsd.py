"""L6 C6b: 1 番人気の複勝 1 点の払戻の SD(確定オッズ <1.5・1.5-2)と、土台との差を見分ける点数の目安(片側 5%・検出力 80%、各点独立)。
読み取り専用。keiba_hist.db 中央 2020-01-01〜2023-09-30。"""
import math
import sqlite3
from collections import defaultdict
from pathlib import Path

DB = "file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro"
con = sqlite3.connect(DB, uri=True, timeout=5)
races = {r for (r,) in con.execute("select race_id from races where date between '2020-01-01' and '2023-09-30'")}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in con.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(dict)
fw = defaultdict(set)
for rid, bt, comb, yen in con.execute("select race_id, bet_type, combination, payout_yen from payouts where bet_type in ('単勝','複勝')"):
    if rid in races:
        pay[rid][(bt, comb)] = yen or 0
        fw[rid].add(bt)
con.close()
xs = defaultdict(list)
for rid, rs in ent.items():
    st = [r for r in rs if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1 / r[2] for r in st) < 1.05 or not {"単勝", "複勝"} <= fw[rid]:
        continue
    st.sort(key=lambda r: (r[3], r[0]))
    f = st[0]
    b = "<1.5" if f[2] < 1.5 else "1.5-2" if f[2] < 2 else "2+"
    xs[b].append(pay[rid].get(("複勝", str(f[0])), 0) / 100)
z = 1.6449 + 0.8416
lines = []
for b in ("<1.5", "1.5-2", "2+"):
    v = xs[b]
    m = sum(v) / len(v)
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / len(v))
    hit = sum(1 for x in v if x > 0) / len(v)
    n4 = math.ceil((z * sd / 0.04) ** 2)
    n10 = math.ceil((z * sd / 0.10) ** 2)
    lines.append(f"{b}\tn={len(v)}\t的中 {hit*100:.1f}%\t平均 {m*100:.1f}%\tSD {sd:.3f}\t4pt の差に {n4} 点\t10pt の差に {n10} 点\t年あたり {len(v)/3.75:.0f} 点")
Path(__file__).with_name("l6_favsd_out.txt").write_text("\n".join(lines), encoding="utf-8")
