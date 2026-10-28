# L3: page_cache の開催日の一覧(race_list_sub)に発走時刻があるか(件数と時刻らしい文字の数だけ)。
import sqlite3, re
P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
n_list = con.execute("select count(*) from page_cache where cache_key like '%race_list_sub%'").fetchone()[0]
n_res = con.execute("select count(*) from page_cache where cache_key like '%result.html%'").fetchone()[0]
print("race_list_sub pages", n_list, "result pages", n_res)
row = con.execute("select cache_key, content from page_cache where cache_key like '%race_list_sub%kaisai_date=20200106%'").fetchone()
if row:
    times = re.findall(r"RaceList_Itemtime\">\s*(\d{1,2}:\d{2})", row[1]) or re.findall(r">(\d{1,2}:\d{2})<", row[1])
    print(row[0], "times found", len(times), times[:14])
    print("contains 着順-like words:", any(w in row[1] for w in ("払戻", "着順")))
con.close()
