import sqlite3, re, time, random, collections
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
cur = con.cursor()
t = time.time()
keys = [r[0] for r in cur.execute("select cache_key from page_cache")]
print("page_cache rows", len(keys), round(time.time() - t, 1), "s")
kinds = collections.Counter()
for k in keys:
    m = re.match(r"https?://([^/?]+)(/[^?]*)", k)
    kinds[(m.group(1), m.group(2)) if m else k[:40]] += 1
for k, v in kinds.most_common(15):
    print(k, v)
res = [k for k in keys if "race.netkeiba.com/race/result.html" in k]
print("result pages", len(res))
ids = sorted(set(re.search(r"race_id=(\d+)", k).group(1) for k in res if re.search(r"race_id=(\d+)", k)))
yrs = collections.Counter(i[:4] for i in ids)
print("years", sorted(yrs.items()))
nraces = cur.execute("select count(*) from races").fetchone()[0]
print("races rows", nraces)
yr = cur.execute("select substr(date,1,4), count(*) from races group by 1").fetchall()
print("races by year", yr)
