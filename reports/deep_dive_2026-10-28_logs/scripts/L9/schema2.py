import sqlite3, collections
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
cur = con.cursor()
print("grade", cur.execute("select grade, count(*) from races group by grade").fetchall())
print("surface", cur.execute("select surface, count(*) from races group by surface").fetchall())
print("conditions top", cur.execute("select conditions, count(*) c from races group by conditions order by c desc limit 40").fetchall())
print("race_name sample", cur.execute("select race_name, grade, conditions, surface from races order by random() limit 40").fetchall())
print("bet types", cur.execute("select bet_type, count(*) from payouts group by bet_type").fetchall())
print("head_count", cur.execute("select head_count, count(*) from races group by head_count").fetchall())
