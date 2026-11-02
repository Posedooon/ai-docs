import sqlite3
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
cur = con.cursor()
for r in cur.execute("select race_id, date, race_name, grade, conditions, head_count from races where date between '2022-10-01' and '2022-10-02' limit 15"):
    print(r)
for r in cur.execute("select race_id, bet_type, combination, payout_yen, popularity_rank from payouts where race_id=(select race_id from races where date='2022-10-02' limit 1)"):
    print(r)
