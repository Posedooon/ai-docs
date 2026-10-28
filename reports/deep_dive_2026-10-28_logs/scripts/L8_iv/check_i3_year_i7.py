"""L8_iv の検算 2(読むだけ)。keiba_hist.db 2020-01〜2023-09。
C_iv3: 枠連と同じ事象の勝ち組の 枠連/馬連 を、馬連の人気 2〜10 位に限って年ごと(合計の比・log 比の平均)。
C_iv4: 出走頭数(単勝オッズのある馬)の ln の平均(ΔR² と nats/R の換算用)。除外は market_band_roi.py と同じ。
"""
import math
import sqlite3
from collections import defaultdict
from datetime import date

DB = "C:/Users/kudou/競馬AI/keiba_hist.db"
D0, D1 = "2020-01-01", "2023-09-30"


def months(d0, d1):
    y, m = int(d0[:4]), int(d0[5:7])
    while f"{y:04d}-{m:02d}-01" <= d1:
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        last = date.fromordinal(date(ny, nm, 1).toordinal() - 1).isoformat()
        yield max(d0, f"{y:04d}-{m:02d}-01"), min(d1, last)
        y, m = ny, nm


conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=5)
yr = defaultdict(lambda: [0, 0, 0, []])
lnn = []
for d0, d1 in months(D0, D1):
    races = dict(conn.execute("SELECT race_id, date FROM races WHERE date BETWEEN ? AND ?", (d0, d1)).fetchall())
    ent = defaultdict(list)
    for rid, pp, hn, fp, wo, pop in conn.execute(
            "SELECT e.race_id, e.post_position, e.horse_number, e.finish_position, e.win_odds, e.popularity FROM entries e JOIN races r ON r.race_id=e.race_id WHERE r.date BETWEEN ? AND ?", (d0, d1)):
        ent[rid].append((pp, hn, fp, wo, pop))
    pay = defaultdict(lambda: defaultdict(dict))
    for rid, bt, comb, yen, pr in conn.execute(
            "SELECT p.race_id, p.bet_type, p.combination, p.payout_yen, p.popularity_rank FROM payouts p JOIN races r ON r.race_id=p.race_id WHERE r.date BETWEEN ? AND ? AND p.bet_type IN ('単勝','複勝','枠連','馬連')", (d0, d1)):
        pay[rid][bt][comb] = (yen or 0, pr)
    for rid, rows in ent.items():
        d = races.get(rid)
        if d is None:
            continue
        st = [r for r in rows if r[2] is not None and r[2] > 0 and r[3] and r[3] > 0 and r[4] is not None and 0 < r[4] < 99]
        if len(st) < 5 or sum(1.0 / r[3] for r in st) < 1.05:
            continue
        pr = pay.get(rid, {})
        if "単勝" not in pr or "複勝" not in pr:
            continue
        runners = [r for r in rows if r[3] and r[3] > 0]
        lnn.append(math.log(len(runners)))
        if "馬連" not in pr or len(pr["馬連"]) != 1 or "枠連" not in pr:
            continue
        comb, (uy, ur) = next(iter(pr["馬連"].items()))
        if ur is None or not (2 <= ur <= 10):
            continue
        h1, h2 = (int(x) for x in comb.split("-"))
        fr = defaultdict(int)
        for r in runners:
            fr[r[0]] += 1
        pp = {r[1]: r[0] for r in rows}
        a, c = pp.get(h1), pp.get(h2)
        if a is None or c is None:
            continue
        if not ((a != c and fr[a] == 1 and fr[c] == 1) or (a == c and fr[a] == 2)):
            continue
        key = "-".join(str(x) for x in sorted((a, c)))
        if key not in pr["枠連"]:
            continue
        wy = pr["枠連"][key][0]
        v = yr[d[:4]]
        v[0] += 1; v[1] += wy; v[2] += uy; v[3].append(math.log(wy / uy))
conn.close()
print("C_iv3 馬連人気 2〜10 位の同じ事象: 年 -> (n, 枠連/馬連 合計の比, log 比の平均, 枠連>馬連 の割合)")
for y, v in sorted(yr.items()):
    lg = v[3]
    print(y, v[0], round(v[1] / v[2], 4), round(sum(lg) / len(lg), 4), round(sum(1 for x in lg if x > 0) / len(lg), 3))
print("C_iv4 ln(出走頭数) の平均", round(sum(lnn) / len(lnn), 4), "レース数", len(lnn))
