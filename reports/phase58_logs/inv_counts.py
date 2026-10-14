"""入力側の件数と欠けだけ(結果の列 finish などは読まない)。読み取り専用。"""
import sqlite3
import sys

for path in sys.argv[1:]:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    ecols = [r[1] for r in c.execute("pragma table_info(entries)")]
    want = [x for x in ("win_odds", "passing_order", "time_seconds", "final_3f", "horse_weight", "jockey_id") if x in ecols]
    print(path, "entries cols used:", want)
    q = ("select substr(r.date,1,4) y, count(distinct r.race_id), count(*), "
         + ", ".join(f"round(avg(e.{x} is null),4)" for x in want)
         + " from races r join entries e on e.race_id=r.race_id where r.date between '2020-01-01' and '2024-12-31' group by y")
    for row in c.execute(q):
        print(row)
