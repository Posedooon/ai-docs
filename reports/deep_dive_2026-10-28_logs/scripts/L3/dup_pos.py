# L3: 0B41 の生のファイルで「同じ発表の分に中間が 2 回」ある位置(発走の何分前か)と、中身(票数)の差。tpoints と同じ無作為の 600R。
import sqlite3, re, json, random, glob, os, sys
from datetime import datetime
from collections import Counter, defaultdict
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
RAW = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
POST = re.compile(r"(\d{1,2}):(\d{2})発走")
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = con.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'").fetchall()
rng = random.Random(281028)
by_year = defaultdict(list)
for rid, d in races:
    by_year[d[:4]].append((rid, d))
sample = []
for y in sorted(by_year):
    sample += rng.sample(by_year[y], 150)
pos = Counter(); n_races = n_dup = n_diff = 0; first_older = 0; per_year = Counter()
for rid, d in sample:
    row = con.execute("select content from page_cache where cache_key = ?", (f"https://race.netkeiba.com/race/result.html?race_id={rid}",)).fetchone()
    m = POST.search(row[0]) if row and row[0] else None
    fs = glob.glob(os.path.join(RAW, d.replace("-", ""), f"{rid}_*.txt"))
    if not m or not fs:
        continue
    pt = datetime.fromisoformat(f"{d}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00")
    seen = defaultdict(list)
    with open(sorted(fs)[-1], encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if body.startswith("O1") and body[2] == "1":
                r = o1.parse_o1(body)
                seen[r.announced_at].append(r)
    n_races += 1
    dups = {a: rs for a, rs in seen.items() if len(rs) > 1}
    if dups:
        n_dup += 1; per_year[d[:4]] += 1
    for a, rs in dups.items():
        pos[round((pt - datetime.fromisoformat(a)).total_seconds() / 60)] += 1
        if [(n, v.value) for n, v, _ in rs[0].win] != [(n, v.value) for n, v, _ in rs[1].win]:
            n_diff += 1
        if (rs[0].win_sold or 0) < (rs[1].win_sold or 0):
            first_older += 1
con.close()
R = {"races": n_races, "races_with_dup_minute": n_dup, "dup_by_year": dict(per_year), "dup_minutes_before_post": dict(pos.most_common(8)),
     "dup_pairs_with_different_win_odds": n_diff, "dup_pairs_first_has_fewer_votes(older_kept_by_INSERT_OR_IGNORE)": first_older}
print(json.dumps(R, ensure_ascii=False, indent=1))
json.dump(R, open(r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3/dup_pos_out.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
