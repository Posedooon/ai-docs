import sqlite3
for p in ["keiba_hist.db", "keiba_extra.db"]:
    c = sqlite3.connect(f"file:C:/Users/kudou/競馬AI/{p}?mode=ro", uri=True, timeout=5)
    print(p, [r[0] for r in c.execute("select name from sqlite_master where type='table'")])
    c.close()
