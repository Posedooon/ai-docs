import sqlite3
c = sqlite3.connect("file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro", uri=True)
print(c.execute("select sql from sqlite_master where name='entries'").fetchone()[0])
print(c.execute("select count(*) from odds_history").fetchone())
c.close()
