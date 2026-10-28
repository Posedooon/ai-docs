"""page_cache の結果ページから発走時刻だけを読む(着順・払戻の位置は読まない)。
切り口: keiba_hist 2020-01〜2023-09 の結果ページ全件、年ごとの「発走時刻が読める割合」と「発走 の一致数」。"""
import sqlite3, re, time, collections, json
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
cur = con.cursor()
pat = re.compile(r"(\d{1,2}):(\d{2})発走")
t = time.time()
ok = collections.Counter(); tot = collections.Counter(); multi = collections.Counter()
henkou = collections.Counter()
out = {}
for key, content, status in cur.execute("select cache_key, content, status from page_cache where cache_key like '%race/result.html%'"):
    rid = re.search(r"race_id=(\d+)", key).group(1)
    y = rid[:4]
    tot[y] += 1
    if content is None:
        continue
    # 先頭から RaceData01 の付近だけを見る(発走時刻は見出しの直下)。位置を記録
    ms = pat.findall(content)
    if ms:
        ok[y] += 1
        if len(set(ms)) > 1:
            multi[y] += 1
        out[rid] = "%02d:%s" % (int(ms[0][0]), ms[0][1])
    if "発走時刻変更" in content or "時刻変更" in content:
        henkou[y] += 1
print("elapsed", round(time.time() - t, 1))
for y in sorted(tot):
    print(y, "pages", tot[y], "time_found", ok[y], "multi_distinct", multi[y], "henkou_word", henkou[y])
# 時刻の分布(年 × 時)だけ
hours = collections.Counter((r[:4], v[:2]) for r, v in out.items())
print(sorted(hours.items()))
json.dump(out, open(r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3_iv/post_times.json", "w"))
