import sqlite3
c = sqlite3.connect('file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro', uri=True, timeout=5)
for t in ('races','entries','payouts'):
    print(t, [r[1] for r in c.execute(f'PRAGMA table_info({t})')])
print(c.execute("select bet_type, count(*) from payouts p join races r on r.race_id=p.race_id where r.date between '2023-01-01' and '2023-01-31' group by bet_type").fetchall())
print(c.execute("select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r on r.race_id=p.race_id where r.date='2023-01-05' and p.bet_type in ('枠連','馬連') limit 6").fetchall())
