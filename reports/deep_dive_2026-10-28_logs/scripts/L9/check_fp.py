import sqlite3, collections
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
q = """select (finish_position is null) fpn, (finish_position=0) fp0, (win_odds is null or win_odds<=0) won, (popularity is null or popularity>=99) popn, count(*) from entries group by 1,2,3,4"""
for r in con.execute(q): print(r)
# sample of finish null but odds present
print(con.execute("select race_id, horse_number, finish_position, time, win_odds, popularity from entries where finish_position is null and win_odds>0 limit 5").fetchall())
# wide rows per race by head_count
q2 = """select r.head_count, count(distinct p.race_id), count(*) from payouts p join races r on r.race_id=p.race_id where p.bet_type='ワイド' and r.head_count<=8 group by r.head_count"""
print(con.execute(q2).fetchall())
q3 = """select r.head_count, count(distinct p.race_id), count(*) from payouts p join races r on r.race_id=p.race_id where p.bet_type='複勝' and r.head_count<=8 group by r.head_count"""
print(con.execute(q3).fetchall())
print(con.execute("select combination from payouts where bet_type='ワイド' limit 5").fetchall())
print(con.execute("select combination from payouts where bet_type='3連複' limit 3").fetchall())
