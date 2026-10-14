"""phase58 8章 中3: races の race_id と date だけで、年の食い違いと形の違いを数える(件数だけ。他の列・表は読まない)。"""
import json
import sqlite3
import sys

out = {}
for path in sys.argv[1:]:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    q = {
        "rows": "SELECT count(*) FROM races",
        "year_mismatch": "SELECT count(*) FROM races WHERE substr(race_id,1,4) <> substr(date,1,4)",
        "date_null": "SELECT count(*) FROM races WHERE date IS NULL OR date = ''",
        "not_12_digits": "SELECT count(*) FROM races WHERE length(race_id) <> 12 OR race_id GLOB '*[^0-9]*'",
        "date_not_iso": "SELECT count(*) FROM races WHERE date NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'",
    }
    out[path] = {k: c.execute(s).fetchone()[0] for k, s in q.items()}
    # 食い違いがあれば、年の組だけ(日付・race_id そのものは出さない)
    out[path]["mismatch_year_pairs"] = c.execute(
        "SELECT substr(race_id,1,4), substr(date,1,4), count(*) FROM races "
        "WHERE substr(race_id,1,4) <> substr(date,1,4) GROUP BY 1,2").fetchall()
print(json.dumps(out, ensure_ascii=False, indent=1))
