import sqlite3
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
for (name, sql) in con.execute("select name, sql from sqlite_master where type in ('table','index')"):
    print(name, "|", (sql or "")[:400])
print(con.execute("select min(date), max(date), count(*) from races").fetchone())
