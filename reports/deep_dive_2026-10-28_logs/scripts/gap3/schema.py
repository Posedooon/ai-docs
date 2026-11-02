import sqlite3
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
for t in ("races", "entries", "payouts"):
    print(t, [r[1] for r in con.execute(f"pragma table_info({t})")])
print(con.execute("select min(date), max(date), count(*) from races").fetchone())
print(con.execute("select conditions, race_name from races where date between '2022-06-01' and '2022-06-05' limit 8").fetchall())
