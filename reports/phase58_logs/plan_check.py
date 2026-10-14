"""phase56 の件数のクエリの実行計画だけ(EXPLAIN QUERY PLAN は行を読まない)。"""
import sqlite3
import sys

Q = ("select substr(r.date,1,4) y, count(distinct r.race_id), count(*), round(avg(e.win_odds is null),4) "
     "from races r join entries e on e.race_id=r.race_id where r.date between '2020-01-01' and '2024-12-31' group by y")
for path in sys.argv[1:]:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    print(path)
    for row in c.execute("EXPLAIN QUERY PLAN " + Q):
        print(" ", row)
