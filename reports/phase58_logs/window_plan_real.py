"""db_window の文の実行計画を本物の DB で確かめる(EXPLAIN QUERY PLAN だけ。行は読まない)。"""
import sys
from pathlib import Path

sys.path.insert(0, r"C:\Users\kudou\競馬AI\scripts")
import db_window as dw  # noqa: E402

conn = dw.attach()
p = {"y0": "2020", "y1": "2025", "s": "2020-01-01", "e": "2024-12-31"}
for sql in dw.SELECT_WIN + dw.copy_statements():
    print(sql[:90])
    for row in conn.execute("EXPLAIN QUERY PLAN " + sql, p if ":y0" in sql else {}):
        print("   ", row[3])
