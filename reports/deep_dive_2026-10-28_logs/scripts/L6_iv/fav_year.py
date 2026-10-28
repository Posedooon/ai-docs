"""L6_iv V1: L6-I6 の点検。1 番人気(確定)の確定単勝オッズ <1.5・1.5-2 の複勝を、年ごと(2020〜2023-09)と払戻の分布で。
読み取り専用。keiba_hist.db 中央 2020-01-01〜2023-09-30。除外は l6_fav.py と同じ。単勝は数えない(複勝だけ)。
切り口: V1a 帯 × 年 の複勝 回収率・的中率(2 帯 × 4 年 = 8)、V1b 帯ごとの的中時の複勝払戻の分布(100/110/120/130-150/160+)と平均、100% に要る的中率。
"""
import sqlite3
from collections import defaultdict, Counter
from pathlib import Path

OUT = Path(__file__).with_name("fav_year_out.txt")
DB = "file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro"
D0, D1 = "2020-01-01", "2023-09-30"
con = sqlite3.connect(DB, uri=True, timeout=5)
races = {r: d for r, d in con.execute("select race_id, date from races where date between ? and ?", (D0, D1))}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in con.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in con.execute("select race_id, bet_type, combination, payout_yen from payouts where bet_type in ('単勝','複勝')"):
    if rid in races:
        pay[rid][bt][comb] = yen or 0
con.close()


def ob(o):
    return "<1.5" if o < 1.5 else "1.5-2" if o < 2 else None


def pb(y):
    return "100" if y <= 100 else "110" if y <= 110 else "120" if y <= 120 else "130-150" if y <= 150 else "160+"


acc = defaultdict(lambda: [0, 0, 0])  # (band, year) -> [n, hits, pay]
dist = defaultdict(Counter)
for rid, rs in ent.items():
    st = [r for r in rs if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1 / r[2] for r in st) < 1.05:
        continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr:
        continue
    st.sort(key=lambda r: (r[3], r[0]))
    fav = st[0]
    b = ob(fav[2])
    if b is None:
        continue
    p = pr["複勝"].get(str(fav[0]), 0)
    y = races[rid][:4]
    for key in ((b, y), (b, "all")):
        a = acc[key]
        a[0] += 1
        a[1] += 1 if p > 0 else 0
        a[2] += p
    if p > 0:
        dist[b][pb(p)] += 1

lines = ["V1a 1 番人気(確定)の確定単勝オッズ帯 × 年: 複勝 1 点の回収率・的中率(中央 keiba_hist 2020-01〜2023-09)"]
for b in ("<1.5", "1.5-2"):
    for y in ("2020", "2021", "2022", "2023", "all"):
        n, h, s = acc[(b, y)]
        if n:
            lines.append(f"{b}\t{y}\tn={n}\t的中 {h/n*100:.1f}%\t回収 {s/n:.1f}%")
lines.append("V1b 的中時の複勝払戻の分布(円/100円)と 100% に要る的中率")
for b in ("<1.5", "1.5-2"):
    c = dist[b]
    tot = sum(c.values())
    n, h, s = acc[(b, "all")]
    mean_hit = s / h if h else 0
    parts = "  ".join(f"{k}:{c[k]/tot*100:.1f}%" for k in ("100", "110", "120", "130-150", "160+"))
    lines.append(f"{b}\t的中 {tot}\t{parts}\t的中時の平均 {mean_hit:.1f} 円\t100% に要る的中率 {100/mean_hit*100:.1f}%")
OUT.write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines))
