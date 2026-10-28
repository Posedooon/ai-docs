"""gap1: 発走時刻(レースの構造)だけの集計。着順・払戻・オッズは読まない。
入力: keiba_hist.db の races(race_id, date。mode=ro)と、L3_iv が keiba_hist の page_cache(netkeiba 結果ページ)から抜いた発走時刻 post_times.json。
切り口(computations に全部書く):
  A. 2021-01〜2023-09 の races に発走時刻が付く割合(年ごと)
  B. 同じ日の全場で、発走時刻が同じ分のレースの組の数(T3 は 1 レースずつ順に取るので、同じ T−10 のレースは後ろが遅れる)
  C. 同じ日の全場で、発走時刻の順に並べた隣の差(分)の分布
  D. 発走時刻の分の 1 の位(5 分刻みにそろうか。0B41 の中間が発走 − 1・−6・−11 にそろう理由の確認)
"""
import json, sqlite3
from collections import Counter, defaultdict

DB = r"C:/Users/kudou/競馬AI/keiba_hist.db"
PT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3_iv/post_times.json"
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/gap1/post_grid_out.json"

posts = json.load(open(PT, encoding="utf-8"))
con = sqlite3.connect("file:" + DB + "?mode=ro", uri=True)
races = con.execute("select race_id, date from races where date between '2021-01-01' and '2023-09-30'").fetchall()
con.close()

out = {"n_races": len(races)}
cov = defaultdict(lambda: [0, 0])
by_day = defaultdict(list)
for rid, d in races:
    y = d[:4]
    cov[y][0] += 1
    p = posts.get(rid)
    if p:
        cov[y][1] += 1
        h, m = map(int, p.split(":"))
        by_day[d].append((h * 60 + m, rid[4:6], rid))
out["A_coverage"] = {y: {"races": a, "with_post": b, "share": round(b / a, 4)} for y, (a, b) in sorted(cov.items())}

same = Counter()      # 同じ分のレースの組の大きさ(2 以上)
same_days = 0
gaps = Counter()
mins_last_digit = Counter()
for d, xs in by_day.items():
    xs.sort()
    c = Counter(t for t, _v, _r in xs)
    hit = False
    for t, k in c.items():
        if k >= 2:
            same[k] += 1
            hit = True
    same_days += int(hit)
    for (a, _va, _ra), (b, _vb, _rb) in zip(xs, xs[1:]):
        g = b - a
        gaps["0" if g == 0 else "1-4" if g < 5 else "5-9" if g < 10 else "10-14" if g < 15 else "15+"] += 1
    for t, _v, _r in xs:
        mins_last_digit[t % 5] += 1
out["B_same_minute_groups"] = dict(same)
out["B_days"] = len(by_day)
out["B_days_with_same_minute"] = same_days
out["C_adjacent_gap_min"] = dict(gaps)
out["D_minute_mod5"] = dict(sorted(mins_last_digit.items()))
json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
