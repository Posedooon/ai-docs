"""索引の定義だけを読む(sqlite_master。データの行は読まない)。"""
import sqlite3
import sys

for path in sys.argv[1:]:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    print(path)
    for name, tbl, sql in c.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type='index' AND tbl_name IN ('races','entries','payouts')"):
        print(" ", tbl, name, sql)
    for name, sql in c.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name IN ('races','entries','payouts')"):
        print(" ", name, (sql or "")[:160].replace("\n", " "))
