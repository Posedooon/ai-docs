"""gap3 C5: 馬連の全組を、2 頭の確定単勝オッズの帯(両方 <20 / 片方 ≥20 / 両方 ≥20)で分けた 1 点 100 円の回収率。
keiba_hist.db 読み取り専用、中央 2020-01〜2023-09、平地・2 歳戦と新馬戦と障害を除く・5 頭以上・1÷オッズの和 ≥1.05。
あわせて ◎ 人気の帯ごとの単勝・複勝(1・2・3・4〜5・6〜9・10 以下)を同じ母集団で出す(phase145 の診断の分布で重みづけるため)。
"""
import sqlite3
import unicodedata
from collections import defaultdict
from itertools import combinations

P = "C:/Users/kudou/競馬AI/keiba_hist.db"
OUT = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/gap3/pairs_out.txt"
con = sqlite3.connect(f"file:{P}?mode=ro", uri=True, timeout=5)
cur = con.cursor()
races = set()
for rid, cond, name in cur.execute("select race_id, conditions, race_name from races where date between '2020-01-01' and '2023-09-30'"):
    t = unicodedata.normalize("NFKC", f"{cond or ''} {name or ''}")
    if not ("2歳" in t or "新馬" in t or "障害" in t):
        races.add(rid)
ent = defaultdict(list)
for rid, hn, wo, pop in cur.execute("select race_id, horse_number, win_odds, popularity from entries"):
    if rid in races and hn is not None and wo and pop is not None and 0 < pop < 99:
        ent[rid].append((pop, hn, wo))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in cur.execute("select race_id, bet_type, combination, payout_yen from payouts"):
    if rid in races:
        pay[rid][bt][comb] = pay[rid][bt].get(comb, 0) + (yen or 0)
con.close()

cls = defaultdict(lambda: [0, 0])  # 馬連の帯 -> [点数, 払戻]
band = defaultdict(lambda: [0, 0, 0])  # 人気帯 -> [頭数, 単の払戻, 複の払戻]


def pb(p):
    return "1" if p == 1 else "2" if p == 2 else "3" if p == 3 else "4-5" if p <= 5 else "6-9" if p <= 9 else "10+"


n = 0
for rid, rows in ent.items():
    if len(rows) < 5 or sum(1 / r[2] for r in rows) < 1.05:
        continue
    pr = pay.get(rid)
    if not pr or not pr.get("単勝") or not pr.get("複勝") or not pr.get("馬連"):
        continue
    n += 1
    Q = pr["馬連"]
    for (p1, h1, o1), (p2, h2, o2) in combinations(rows, 2):
        k = ">=20 x2" if o1 >= 20 and o2 >= 20 else ">=20 x1" if (o1 >= 20 or o2 >= 20) else "<20 x2"
        c = cls[k]
        c[0] += 1
        c[1] += Q.get("-".join(str(x) for x in sorted((h1, h2))), 0)
        # 人気 5 番以内同士の組(5.4 の形に近い)
        if p1 <= 5 and p2 <= 5:
            c = cls["top5 x2"]
            c[0] += 1
            c[1] += Q.get("-".join(str(x) for x in sorted((h1, h2))), 0)
        if (p1 <= 5) != (p2 <= 5) and min(p1, p2) <= 2:
            k2 = "top2 x (>=20)" if max(o1, o2) >= 20 else "top2 x (<20, 6番人気以下)"
            c = cls[k2]
            c[0] += 1
            c[1] += Q.get("-".join(str(x) for x in sorted((h1, h2))), 0)
    for p, h, o in rows:
        b = band[pb(p)]
        b[0] += 1
        b[1] += pr["単勝"].get(str(h), 0)
        b[2] += pr["複勝"].get(str(h), 0)
with open(OUT, "w", encoding="utf-8") as f:
    f.write(f"races={n}\n")
    for k, (pts, yen) in sorted(cls.items()):
        f.write(f"馬連 {k}: 点={pts} ROI={yen/(100*pts)*100:.1f}%\n")
    for k in ("1", "2", "3", "4-5", "6-9", "10+"):
        m, w, pl = band[k]
        f.write(f"人気 {k}: 頭={m} 単 {w/(100*m)*100:.1f}% 複 {pl/(100*m)*100:.1f}%\n")
print("ok")
