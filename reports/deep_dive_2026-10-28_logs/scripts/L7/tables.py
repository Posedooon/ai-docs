import sqlite3
for p in ["keiba_hist.db","keiba_extra.db"]:
    c = sqlite3.connect(f"file:C:/Users/kudou/競馬AI/{p}?mode=ro", uri=True)
    print("==", p)
    for (n, sql) in c.execute("select name, sql from sqlite_master where type='table'"):
        print(n, "|", (sql or "")[:400].replace("\n"," "))
    c.close()
