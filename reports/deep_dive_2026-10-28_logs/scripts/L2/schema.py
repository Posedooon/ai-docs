import sqlite3
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
cur = con.cursor()
for (name, sql) in cur.execute("select name, sql from sqlite_master where type in ('table','index')"):
    print(name); print(sql); print()
print(cur.execute("select min(date), max(date), count(*) from races").fetchall())
print(cur.execute("select bet_type, count(*) from payouts group by bet_type").fetchall())
