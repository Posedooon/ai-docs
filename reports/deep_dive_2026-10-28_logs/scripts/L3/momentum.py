# L3: 買う時点で見える動き(T−30 → T−10)と、見えない動き(T−10 → 確定)の関係。オッズだけ(着順・払戻は読まない)。
# tpoints.py と同じ無作為の 600R(2020〜2023-09、年 150R)。発走時刻 = page_cache、オッズ = 0B41 の生のファイル。
import sqlite3, re, json, random, glob, os, sys, math, statistics
from datetime import datetime, timedelta
from collections import defaultdict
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

def load(rid, d):
    fs = glob.glob(os.path.join(RAW, d.replace("-", ""), f"{rid}_*.txt"))
    if not fs:
        return None, None
    mids, final = {}, None
    with open(sorted(fs)[-1], encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if not body.startswith("O1"):
                continue
            r = o1.parse_o1(body)
            if r.data_kind == "1" and r.announced_at:
                t = datetime.fromisoformat(r.announced_at)
                if t not in mids or (r.win_sold or 0) > (mids[t].win_sold or 0):
                    mids[t] = r
            elif r.data_kind == "4":
                final = r
    return mids, final

def as_of(mids, t):
    xs = [a for a in mids if a <= t]
    return mids[max(xs)] if xs else None

def wm(rec):
    return {n: v.value for n, v, _p in rec.win if v.value}

pairs = defaultdict(list)
for rid, d in sample:
    row = con.execute("select content from page_cache where cache_key = ?", (f"https://race.netkeiba.com/race/result.html?race_id={rid}",)).fetchone()
    m = POST.search(row[0]) if row and row[0] else None
    if not m:
        continue
    pt = datetime.fromisoformat(f"{d}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00")
    mids, final = load(rid, d)
    if not mids or final is None:
        continue
    a30, a10 = as_of(mids, pt - timedelta(minutes=30)), as_of(mids, pt - timedelta(minutes=10))
    if a30 is None or a10 is None:
        continue
    o30, o10, of = wm(a30), wm(a10), wm(final)
    keys = [k for k in o10 if k in o30 and k in of]
    if len(keys) < 5:
        continue
    rank10 = {k: 1 + sum(1 for j in keys if o10[j] < o10[k]) for k in keys}
    for k in keys:
        g = "1-3" if rank10[k] <= 3 else ("4-8" if rank10[k] <= 8 else "9+")
        pairs[g].append((math.log(o10[k] / o30[k]), math.log(of[k] / o10[k])))
con.close()

def pearson(xs, ys):
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs)); sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)

R = {}
for g, v in sorted(pairs.items()):
    xs = [a for a, _ in v]; ys = [b for _, b in v]
    s = sorted(v)
    n = len(s); t1, t2 = s[: n // 3], s[2 * n // 3:]
    R[g] = {"n": n, "pearson_early_vs_late": round(pearson(xs, ys), 3),
            "late_median_ratio_if_early_shortened(下位1/3)": round(math.exp(statistics.median(b for _, b in t1)), 3),
            "late_median_ratio_if_early_lengthened(上位1/3)": round(math.exp(statistics.median(b for _, b in t2)), 3),
            "early_median_ratio": round(math.exp(statistics.median(xs)), 3)}
print(json.dumps(R, ensure_ascii=False, indent=1))
json.dump(R, open(r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3/momentum_out.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
