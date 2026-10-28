"""L8_iv の検算(読むだけ)。keiba_hist.db 2020-01〜2023-09、確定オッズ・確定の配当。
C_iv1: 1 番人気の複勝の回収率を 1 番人気の確定の単勝オッズの帯で(プラス10 込み / 110 円を 100 円に置き換えた値)。年ごと(<=1.4)。
C_iv2: 勝った馬連の組が枠連と同じ事象(1 頭だけの枠どうし・2 頭だけの枠のゾロ目)のとき、枠連の払戻 / 馬連の払戻 を馬連の人気の帯で。
除外は market_band_roi.py と同じ(出走 5 頭未満・1/オッズの和 < 1.05・単勝か複勝の払戻なし)。
"""
import math
import sqlite3
import sys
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


def summ(by_day):
    S = sum(v[0] for v in by_day.values()); P = sum(v[1] for v in by_day.values())
    if not S:
        return None
    r = P / S; k = len(by_day)
    se = math.sqrt(sum((v[1] - r * v[0]) ** 2 for v in by_day.values()) * k / (k - 1)) / S if k > 1 else float('nan')
    return (sum(v[2] for v in by_day.values()), round(r, 4), round(r - 1.96 * se, 4), round(r + 1.96 * se, 4))


def oband(o):
    if o <= 1.2: return "a<=1.2"
    if o <= 1.4: return "b1.3-1.4"
    if o <= 1.9: return "c1.5-1.9"
    if o <= 2.9: return "d2.0-2.9"
    return "e>=3.0"


def uband(r):
    if r is None: return "na"
    if r == 1: return "1"
    if r <= 3: return "2-3"
    if r <= 10: return "4-10"
    if r <= 30: return "11-30"
    return "31+"


conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=5)
fav = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))      # band -> day -> [stake, pay, n, hit]
fav_np = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))   # 110 -> 100
fav_year = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))
p110 = defaultdict(int); nband = defaultdict(int)
wk = defaultdict(lambda: [0, 0, 0])  # uband -> [n, sum waku, sum umaren]
wk_year = defaultdict(lambda: [0, 0, 0])
wk_logs = defaultdict(list)
won_umaren = 0; same_event = 0; waku_sold = 0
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
        st.sort(key=lambda r: (r[4], r[1]))
        f = st[0]
        b = oband(f[3])
        py = pr["複勝"].get(str(f[1]), (0, None))[0]
        nband[b] += 1
        if py == 110:
            p110[b] += 1
        for tab, val in ((fav, py), (fav_np, 100 if py == 110 else py)):
            v = tab[b][d]; v[0] += 100; v[1] += val; v[2] += 1; v[3] += int(val > 0)
        if f[3] <= 1.4:
            v = fav_year[d[:4]][d]; v[0] += 100; v[1] += py; v[2] += 1; v[3] += int(py > 0)
        # C_iv2
        if "馬連" in pr and len(pr["馬連"]) == 1:
            won_umaren += 1
            comb, (uy, ur) = next(iter(pr["馬連"].items()))
            try:
                h1, h2 = (int(x) for x in comb.split("-"))
            except ValueError:
                continue
            runners = [r for r in rows if r[3] and r[3] > 0]  # 単勝オッズのある馬 = 出走(取消は外れる)
            fr = defaultdict(int)
            for r in runners:
                fr[r[0]] += 1
            pp = {r[1]: r[0] for r in rows}
            a, c = pp.get(h1), pp.get(h2)
            if a is None or c is None:
                continue
            same = (a != c and fr[a] == 1 and fr[c] == 1) or (a == c and fr[a] == 2)
            if not same:
                continue
            same_event += 1
            if "枠連" not in pr:
                continue
            key = "-".join(str(x) for x in sorted((a, c)))
            if key not in pr["枠連"]:
                continue
            waku_sold += 1
            wy = pr["枠連"][key][0]
            ub = uband(ur)
            for tab in (wk[ub], wk_year[d[:4]]):
                tab[0] += 1; tab[1] += wy; tab[2] += uy
            wk_logs[ub].append(math.log(wy / uy) if wy > 0 and uy > 0 else 0.0)
conn.close()

print("C_iv1 1番人気の複勝 x 確定の単勝オッズの帯 (n, roi, lo, hi) / 110 円を 100 円にした値 / 110 円の割合")
for b in sorted(nband):
    print(b, summ(fav[b]), summ(fav_np[b]), round(p110[b] / nband[b], 3))
allle = {}
for b in ("a<=1.2", "b1.3-1.4"):
    for dd, v in fav[b].items():
        w = allle.setdefault(dd, [0, 0, 0, 0])
        for i in range(4): w[i] += v[i]
allnp = {}
for b in ("a<=1.2", "b1.3-1.4"):
    for dd, v in fav_np[b].items():
        w = allnp.setdefault(dd, [0, 0, 0, 0])
        for i in range(4): w[i] += v[i]
print("<=1.4 合計", summ(allle), "110->100", summ(allnp))
print("<=1.4 年ごと", {y: summ(v) for y, v in sorted(fav_year.items())})
print()
print("C_iv2 馬連の勝ち組の数", won_umaren, "枠連と同じ事象", same_event, "うち枠連の払戻あり", waku_sold)
for ub in ("1", "2-3", "4-10", "11-30", "31+", "na"):
    if ub in wk:
        n, sw, su = wk[ub]
        lg = wk_logs[ub]; m = sum(lg) / len(lg)
        sd = math.sqrt(sum((x - m) ** 2 for x in lg) / (len(lg) - 1)) if len(lg) > 1 else float('nan')
        print(ub, "n", n, "枠連/馬連(合計の比)", round(sw / su, 4), "log 比の平均", round(m, 4), "±1.96se", round(1.96 * sd / math.sqrt(len(lg)), 4), "枠連 > 馬連の割合", round(sum(1 for x in lg if x > 0) / len(lg), 3))
print("年ごと(全帯)", {y: (v[0], round(v[1] / v[2], 4)) for y, v in sorted(wk_year.items())})
