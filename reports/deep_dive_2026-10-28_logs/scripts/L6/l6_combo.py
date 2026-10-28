"""L6 C5: 組の券(ワイド・馬連・3連複)の市場の平均の回収率を、組の中で最も人気の無い馬の確定の人気(max pop)の帯で。
読み取り専用。keiba_hist.db 中央 2020-01-01〜2023-09-30。除外は roi.py と同じ。出力 l6_combo_out.txt。
帯の考え方: フォームで選んだ馬番の人気だけから、券の「土台」を引けるか(組の人気の順位は当たった組にしか無いため)。
"""
import math
import sqlite3
from collections import defaultdict
from itertools import combinations
from pathlib import Path

OUT = Path(__file__).with_name("l6_combo_out.txt")
DB = "file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro"
D0, D1 = "2020-01-01", "2023-09-30"
con = sqlite3.connect(DB, uri=True, timeout=5)
races = {r: d for r, d in con.execute("select race_id, date from races where date between ? and ?", (D0, D1))}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in con.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in con.execute("select race_id, bet_type, combination, payout_yen from payouts"):
    if rid in races:
        pay[rid][bt][comb] = yen or 0
con.close()


def band(p):
    return "1-2" if p <= 2 else "3" if p == 3 else "4-5" if p <= 5 else "6-9" if p <= 9 else "10+"


BANDS = ["1-2", "3", "4-5", "6-9", "10+"]
acc = {bt: defaultdict(lambda: defaultdict(lambda: [0.0, 0.0])) for bt in ("ワイド", "馬連", "3連複")}  # bt -> band -> date -> [stake, pay]
used = 0
for rid, rs in ent.items():
    st = [r for r in rs if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1 / r[2] for r in st) < 1.05:
        continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr:
        continue
    used += 1
    d = races[rid]
    popof = {r[0]: r[3] for r in st}
    nums = sorted(popof)
    for bt, k in (("ワイド", 2), ("馬連", 2), ("3連複", 3)):
        P = pr.get(bt)
        if not P:
            continue
        for c in combinations(nums, k):
            b = band(max(popof[x] for x in c))
            cell = acc[bt][b][d]
            cell[0] += 100
            cell[1] += P.get("-".join(str(x) for x in c), 0)

lines = [f"races used {used} ({D0}..{D1}) 帯 = 組の中で最も人気の無い馬の確定の人気"]
for bt in ("ワイド", "馬連", "3連複"):
    parts = []
    for b in BANDS:
        cl = acc[bt].get(b)
        if not cl:
            continue
        S = sum(a for a, _ in cl.values())
        Pp = sum(p for _, p in cl.values())
        q = Pp / S
        n = len(cl)
        se = math.sqrt(sum((p - q * a) ** 2 for a, p in cl.values()) * n / (n - 1)) / S
        parts.append(f"[{b}] {q*100:.1f}% [{(q-1.96*se)*100:.1f},{(q+1.96*se)*100:.1f}] n={int(S/100)}")
    lines.append(f"{bt}\t" + "\t".join(parts))
OUT.write_text("\n".join(lines), encoding="utf-8")
