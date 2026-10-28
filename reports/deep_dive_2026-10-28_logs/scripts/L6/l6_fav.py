"""L6 C6: 1 番人気の単勝・複勝の市場の平均の回収率を、1 番人気の確定の単勝オッズの帯・頭数の帯・芝ダで。
「土台」を人気の帯でなくオッズの帯で引くと、レースごとにどれだけ違う値になるか。読み取り専用。keiba_hist.db 中央 2020-01-01〜2023-09-30。
"""
import math
import sqlite3
from collections import defaultdict
from pathlib import Path

OUT = Path(__file__).with_name("l6_fav_out.txt")
DB = "file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro"
D0, D1 = "2020-01-01", "2023-09-30"
con = sqlite3.connect(DB, uri=True, timeout=5)
races = {r: (d, s, h) for r, d, s, h in con.execute("select race_id, date, surface, head_count from races where date between ? and ?", (D0, D1))}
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
    return "<1.5" if o < 1.5 else "1.5-2" if o < 2 else "2-3" if o < 3 else "3-4" if o < 4 else "4+"


def hb(n):
    return "5-10" if n <= 10 else "11-14" if n <= 14 else "15-18"


acc = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0]))  # slice -> date -> [stake, win_pay, place_pay]
for rid, rs in ent.items():
    st = [r for r in rs if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1 / r[2] for r in st) < 1.05:
        continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr:
        continue
    st.sort(key=lambda r: (r[3], r[0]))
    fav = st[0]
    d, surf, _ = races[rid]
    w = pr["単勝"].get(str(fav[0]), 0)
    p = pr["複勝"].get(str(fav[0]), 0)
    s = (surf or "?")[:1]
    for key in (f"odds {ob(fav[2])}", f"head {hb(len(st))}", f"surf {s}", f"odds×head {ob(fav[2])}|{hb(len(st))}"):
        c = acc[key][d]
        c[0] += 100
        c[1] += w
        c[2] += p


def ci(cl, j):
    S = sum(v[0] for v in cl.values())
    Pp = sum(v[j] for v in cl.values())
    q = Pp / S
    n = len(cl)
    se = math.sqrt(sum((v[j] - q * v[0]) ** 2 for v in cl.values()) * n / max(n - 1, 1)) / S
    return q, se, int(S / 100)


lines = ["1 番人気(確定)の単勝・複勝 1 点の回収率 %(95% は開催日のまとまり)"]
for key in sorted(acc):
    cl = acc[key]
    qw, sw, n = ci(cl, 1)
    qp, sp, _ = ci(cl, 2)
    lines.append(f"{key}\tn={n}\t単 {qw*100:.1f} [{(qw-1.96*sw)*100:.1f},{(qw+1.96*sw)*100:.1f}]\t複 {qp*100:.1f} [{(qp-1.96*sp)*100:.1f},{(qp+1.96*sp)*100:.1f}]")
OUT.write_text("\n".join(lines), encoding="utf-8")
