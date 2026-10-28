import sqlite3, sys
sys.stdout.reconfigure(encoding="utf-8")
p = r"C:\Users\kudou\競馬AI\keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
print(con.execute("select count(*) from odds_history").fetchone())
print(con.execute("select count(*) from predictions").fetchone())
print(con.execute("select bet_type, combination, payout_yen, popularity_rank from payouts where race_id=(select race_id from races where date='2022-05-01' limit 1) and bet_type in ('単勝','複勝')").fetchall())
print(con.execute("select horse_number, win_odds, popularity, finish_position from entries where race_id=(select race_id from races where date='2022-05-01' limit 1) order by popularity limit 5").fetchall())
print(con.execute("select substr(date,1,4), count(distinct date), count(*) from races group by 1").fetchall())
con.close()
