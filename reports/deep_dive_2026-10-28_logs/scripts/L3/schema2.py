import sqlite3
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
print(con.execute("select sql from sqlite_master where name='entries'").fetchone()[0])
print("odds_history rows", con.execute("select count(*) from odds_history").fetchone())
print(con.execute("select bet_type, count(*) from payouts group by bet_type").fetchall())
