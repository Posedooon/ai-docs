import sqlite3
p = "C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
cur = con.cursor()
for (name, sql) in cur.execute("select name, sql from sqlite_master where type='table'"):
    print(name, "|", (sql or "")[:400].replace("\n", " "))
print(cur.execute("select min(date), max(date), count(*) from races").fetchone())
