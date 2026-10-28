# L3: keiba_hist の page_cache に発走時刻が残っているか(件数と鍵の形と「発走」の文字の有無だけ。読み取り専用)。
import sqlite3, re
P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
print("rows", con.execute("select count(*) from page_cache").fetchone())
for k, st, ln in con.execute("select cache_key, status, length(content) from page_cache limit 5"):
    print(k[:120], st, ln)
row = con.execute("select cache_key, content from page_cache where cache_key like '%race%' and cache_key like '%202008010210%' limit 1").fetchone()
if row:
    m = re.findall(r"(\d{1,2}:\d{2})\s*発走|発走\s*[:：]?\s*(\d{1,2}:\d{2})", row[1] or "")
    print("key", row[0][:120], "post-time-like", m[:3])
else:
    print("no cached page for 202008010210")
con.close()
