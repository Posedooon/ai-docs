import sqlite3
c = sqlite3.connect("file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro", uri=True)
print(c.execute("select track_code, track_name, count(*), min(date), max(date) from races group by track_code order by track_code").fetchall())
print(c.execute("select bet_type, count(*) from payouts p join races r using(race_id) where r.date between '2020-01-01' and '2023-09-30' group by bet_type").fetchall())
c.close()
