import json, sqlite3, collections
g = json.load(open(r"C:/Users/kudou/競馬AI/data/graded_races.json", encoding="utf-8"))
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
rids = [r[0] for r in con.execute("select race_id from races")]
c = collections.Counter(g.get(r, "MISSING") for r in rids)
print(len(g), c)
# opens without grade among hist
cnt = collections.Counter()
for rid, cond, name, surf in con.execute("select race_id, conditions, race_name, surface from races"):
    gr = g.get(rid, "MISSING")
    if "オープン" in (cond or ""):
        cnt[(gr, "障害" if (cond or "").startswith(tuple("0123456789")) and "障害" in cond else "平地")] += 1
print(cnt)
