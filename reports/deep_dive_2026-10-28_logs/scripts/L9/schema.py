import sqlite3
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
cur = con.cursor()
for (name, sql) in cur.execute("select name, sql from sqlite_master where type in ('table','view')"):
    print(name); print(sql); print()
print(cur.execute("select min(date), max(date), count(*) from races").fetchall())
