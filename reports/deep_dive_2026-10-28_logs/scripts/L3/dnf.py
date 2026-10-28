# L3: 競走中止(着順なし・オッズあり)を「出走」から落とす定義(market_band_roi.py:54・roi.py:32)が「土台」の表をどちらに動かすか。
# keiba_hist 2020-01〜2023-09、読み取り専用。人気 = entries.popularity(確定)、払戻 = 確定。
import sqlite3, json, math
from collections import defaultdict, Counter

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3/dnf_out.json"
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = {r[0]: r[1] for r in con.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'")}
ent = defaultdict(list)
for rid, hn, fp, wo, pop in con.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in con.execute("select race_id, bet_type, combination, payout_yen from payouts where bet_type in ('単勝','複勝')"):
    if rid in races:
        pay[rid][bt][comb] = (pay[rid][bt].get(comb, 0) or 0) + (yen or 0)
con.close()

def band(p):
    return "1" if p == 1 else "2" if p == 2 else "3" if p == 3 else "4-5" if p <= 5 else "6-9" if p <= 9 else "10+"

BANDS = ["1", "2", "3", "4-5", "6-9", "10+"]

def run(include_dnf: bool, overround_filter: bool):
    win = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    plc = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    fav = defaultdict(lambda: [0, 0])
    used = skipped = 0
    for rid, rows in ent.items():
        if include_dnf:
            st = [r for r in rows if r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]  # オッズのある馬 = 発走した馬
        else:
            st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
        if len(st) < 5:
            skipped += 1; continue
        s = sum(1.0 / r[2] for r in st)
        if overround_filter and s < 1.05:
            skipped += 1; continue
        pr = pay.get(rid, {})
        if "単勝" not in pr or "複勝" not in pr:
            skipped += 1; continue
        used += 1
        d = races[rid]
        for hn, fp, wo, pop in st:
            w = pr["単勝"].get(str(hn), 0) or 0
            p = pr["複勝"].get(str(hn), 0) or 0
            c = win[band(pop)][d]; c[0] += 100; c[1] += w
            c = plc[band(pop)][d]; c[0] += 100; c[1] += p
        a = min(st, key=lambda r: (r[3], r[0]))
        c = fav[d]; c[0] += 100; c[1] += pr["複勝"].get(str(a[0]), 0) or 0
    def summ(cl):
        S = sum(v[0] for v in cl.values()); Pp = sum(v[1] for v in cl.values())
        r = Pp / S; k = len(cl)
        se = math.sqrt(sum((v[1] - r * v[0]) ** 2 for v in cl.values()) * k / (k - 1)) / S
        return {"n": S // 100, "roi": round(r * 100, 2), "ci95": [round((r - 1.96 * se) * 100, 2), round((r + 1.96 * se) * 100, 2)]}
    return {"used": used, "skipped": skipped,
            "win": {b: summ(win[b]) for b in BANDS}, "place": {b: summ(plc[b]) for b in BANDS}, "fav_place": summ(fav)}

R = {}
R["current_def(dnf_dropped,overround_filter)"] = run(False, True)
R["dnf_included,overround_filter"] = run(True, True)
R["dnf_included,no_filter"] = run(True, False)

# 競走中止の馬の確定の人気の内訳と、1 番人気が中止したレースの数
cnt = Counter(); fav_dnf = 0
for rid, rows in ent.items():
    for hn, fp, wo, pop in rows:
        if fp is None and wo:
            cnt[band(pop) if pop and pop < 99 else "none"] += 1
            if pop == 1:
                fav_dnf += 1
R["dnf_by_band"] = dict(cnt); R["races_fav_dnf"] = fav_dnf
json.dump(R, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(R, ensure_ascii=False, indent=1))
