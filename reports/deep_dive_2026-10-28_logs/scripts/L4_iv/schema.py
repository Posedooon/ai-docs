import sqlite3
con = sqlite3.connect(r"file:C:\Users\kudou\競馬AI\keiba_hist.db?mode=ro", uri=True, timeout=5)
for t in ("races","entries","payouts"):
    print(t, [r[1] for r in con.execute(f"pragma table_info({t})")])
