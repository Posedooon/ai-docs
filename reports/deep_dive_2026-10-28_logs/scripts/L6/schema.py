import sqlite3, numpy
print(numpy.__version__)
c = sqlite3.connect("file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro", uri=True, timeout=5)
for (s,) in c.execute("select sql from sqlite_master where name in ('races','entries','payouts')"):
    print(s)
print(c.execute("select min(date), max(date), count(*) from races").fetchone())
for y in ("2020", "2021", "2022", "2023"):
    print(y, c.execute("select count(*) from races where substr(date,1,4)=?", (y,)).fetchone())
c.close()
