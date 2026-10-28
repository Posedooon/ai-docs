import sqlite3, sys
sys.stdout.reconfigure(encoding="utf-8")
p = r"C:\Users\kudou\競馬AI\keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
for (name, sql) in con.execute("select name, sql from sqlite_master where type='table'"):
    print(name)
    print(sql)
    print()
print(con.execute("select min(date), max(date), count(*) from races").fetchall())
print(con.execute("select bet_type, count(*) from payouts group by bet_type").fetchall())
con.close()
