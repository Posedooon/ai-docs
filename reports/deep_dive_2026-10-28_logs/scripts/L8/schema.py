import sqlite3
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
for (name, sql) in con.execute("select name, sql from sqlite_master where type='table'"):
    print(name)
    print(sql)
    print()
