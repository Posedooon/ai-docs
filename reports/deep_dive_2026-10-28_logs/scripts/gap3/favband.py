"""gap3 C8: 5.4 中央の形(印 = 確定の人気 1〜5)の総合 ROI を、1 番人気の確定単勝オッズの帯で分ける。
「買い・少額」(自信スコアが高い = 本命が抜けたレース)の母集団の土台が 78% とずれるかの代わりの見方(代理。自信スコアそのものではない)。
keiba_hist.db 読み取り専用、中央 2020-01〜2023-09、平地・2 歳戦と新馬戦と障害を除く・5 頭以上・1÷オッズの和 ≥1.05。
"""
import math
import sqlite3
import unicodedata
from collections import defaultdict

P = "C:/Users/kudou/競馬AI/keiba_hist.db"
OUT = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/gap3/favband_out.txt"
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
k2 = lambda a, b: "-".join(str(x) for x in sorted((a, b)))
acc = defaultdict(list)
for rid, rows in ent.items():
    if len(rows) < 5 or sum(1 / r[2] for r in rows) < 1.05:
        continue
    pr = pay.get(rid)
    if not pr or not pr.get("単勝") or not pr.get("複勝") or not pr.get("馬連"):
        continue
    rows.sort()
    m = [r[1] for r in rows[:5]]
    fo = rows[0][2]
    W, F, Q = pr["単勝"], pr["複勝"], pr["馬連"]
    qs = {k2(a, b) for a in m[:2] for b in m[:5] if a != b}
    tot = sum(W.get(str(h), 0) for h in m[:2]) + F.get(str(m[0]), 0) + sum(Q.get(k, 0) for k in qs)
    b = "<2.0" if fo < 2.0 else "2.0-2.9" if fo < 3.0 else "3.0-4.9" if fo < 5.0 else ">=5.0"
    acc[b].append(tot)
n_all = sum(len(v) for v in acc.values())
with open(OUT, "w", encoding="utf-8") as f:
    for b in ("<2.0", "2.0-2.9", "3.0-4.9", ">=5.0"):
        v = acc[b]
        n = len(v)
        r = sum(v) / (1000 * n)
        sd = math.sqrt(sum((x / 1000 - r) ** 2 for x in v) / (n - 1))
        f.write(f"1番人気 {b}倍: races={n}({n/n_all*100:.0f}%) 総合 ROI={r*100:.1f}% 95%[{(r-1.96*sd/math.sqrt(n))*100:.1f},{(r+1.96*sd/math.sqrt(n))*100:.1f}] 1RのSD={sd:.3f}\n")
print("ok")
