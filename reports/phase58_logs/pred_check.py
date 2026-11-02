import sqlite3
import sys

c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print("races", c.execute("select min(date), max(date), count(*) from races").fetchone())
cols = [r[1] for r in c.execute("pragma table_info(predictions)")]
print(cols)
key = "model_name" if "model_name" in cols else ("model" if "model" in cols else None)
ts = "predicted_at" if "predicted_at" in cols else ("created_at" if "created_at" in cols else None)
if key and ts:
    for row in c.execute(f"select {key}, min({ts}), max({ts}), count(*) from predictions group by {key}"):
        print(row)
for row in c.execute("select model_kind, rules_hash, min(predicted_at), max(predicted_at), count(*) from predictions group by model_kind, rules_hash"): print(row)
