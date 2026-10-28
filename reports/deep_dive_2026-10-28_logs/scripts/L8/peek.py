import sqlite3, time
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
t = time.time()
print("odds_history rows:", con.execute("select count(*) from odds_history").fetchone())
print("races range:", con.execute("select min(date), max(date), count(*) from races").fetchone())
print("bet types (2020-01..2023-09):")
for r in con.execute("""select p.bet_type, count(*), sum(p.payout_yen=100), sum(p.payout_yen=110), min(p.payout_yen)
                        from payouts p join races r on r.race_id=p.race_id
                        where r.date between '2020-01-01' and '2023-09-30' group by p.bet_type"""):
    print(r)
print("track codes:", con.execute("select group_concat(distinct track_code) from races").fetchone())
print("sample payouts:", con.execute("select * from payouts limit 12").fetchall())
print(time.time() - t)
