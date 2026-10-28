# L3: 「確定 ÷ 発走前」を確定の人気で層別すると、系統的な動きが 0 でも人気馬 <1・穴 >1 に見えるか(合成データの模擬)。
# 型だけ keiba_hist 2021-01〜2023-09 の確定オッズ(頭数・オッズの並び)を借りる。着順・払戻は読まない。
# 発走前の値 = 実際の確定オッズを仮に「T−10」とみなし、各馬の確率に平均 0 の対数の揺れ(標準偏差 s)を掛けて「確定」を作る。
import sqlite3, json, random, math, statistics
from collections import defaultdict

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3/rank_sim_out.json"
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = {r[0] for r in con.execute("select race_id from races where date between '2021-01-01' and '2023-09-30'")}
odds = defaultdict(list)
for rid, wo in con.execute("select race_id, win_odds from entries where win_odds is not null and win_odds > 0"):
    if rid in races:
        odds[rid].append(wo)
con.close()
races = [r for r in odds if len(odds[r]) >= 5]

def grp(rank):
    return "1-3" if rank <= 3 else ("4-8" if rank <= 8 else "9+")

def q(xs, p):
    s = sorted(xs); return round(s[int(p * (len(s) - 1))], 3)

R = {"races": len(races)}
rng = random.Random(20261028)
for s in (0.10, 0.20, 0.30, 0.50):
    by_final, by_pre = defaultdict(list), defaultdict(list)
    for rid in races:
        p = [1.0 / o for o in odds[rid]]
        tot = sum(p); p = [x / tot for x in p]
        p2 = [x * math.exp(s * rng.gauss(0, 1)) for x in p]
        t2 = sum(p2); p2 = [x / t2 for x in p2]
        ratio = [a / b for a, b in zip(p, p2)]  # 確定のオッズ ÷ 発走前のオッズ(控除率は同じと置く)
        rank_pre = {i: 1 + sum(1 for y in p if y > p[i]) for i in range(len(p))}
        rank_fin = {i: 1 + sum(1 for y in p2 if y > p2[i]) for i in range(len(p2))}
        for i, r in enumerate(ratio):
            by_final[grp(rank_fin[i])].append(r)
            by_pre[grp(rank_pre[i])].append(r)
    R[f"s={s}"] = {"by_final_rank": {g: {"median": q(v, .5), "p90": q(v, .9), "n": len(v)} for g, v in sorted(by_final.items())},
                   "by_pre_rank": {g: {"median": q(v, .5), "p90": q(v, .9)} for g, v in sorted(by_pre.items())}}
json.dump(R, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(R, ensure_ascii=False, indent=1))
