# L3: phase131 の T*(最後の中間 + 1 分)と実際の発走時刻のずれ δ を、過去分で見積もる。
# 発走時刻 = keiba_hist の page_cache に残る netkeiba の結果のページの「HH:MM発走」(外部へのアクセスなし)。
# 中間オッズの時刻 = 0B41 の生のファイル(DB は開かない)。着順・払戻は読まない。年ごとに無作為 80R(2020〜2023-09)。
import sqlite3, re, json, random, glob, os, sys, statistics
from datetime import datetime, timedelta
from collections import Counter, defaultdict
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
RAW = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3/delta_out.json"
POST = re.compile(r"(\d{1,2}):(\d{2})発走")
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = con.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'").fetchall()
rng = random.Random(1028)
by_year = defaultdict(list)
for rid, d in races:
    by_year[d[:4]].append((rid, d))
sample = []
for y in sorted(by_year):
    sample += rng.sample(by_year[y], 80)

def post_time(rid, d):
    row = con.execute("select content from page_cache where cache_key = ?", (f"https://race.netkeiba.com/race/result.html?race_id={rid}",)).fetchone()
    if not row or not row[0]:
        return None
    m = POST.search(row[0])
    if not m:
        return None
    return datetime.fromisoformat(f"{d}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00")

def mids(rid, d):
    fs = glob.glob(os.path.join(RAW, d.replace("-", ""), f"{rid}_*.txt"))
    if not fs:
        return None
    ats = set()
    with open(sorted(fs)[-1], encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if body.startswith("O1") and body[2] == "1":
                r = o1.parse_o1(body)
                if r.announced_at:
                    ats.add(datetime.fromisoformat(r.announced_at))
    return sorted(ats)

def as_of(ats, t):
    xs = [a for a in ats if a <= t]
    return xs[-1] if xs else None

rows = []
miss = Counter()
for rid, d in sample:
    pt = post_time(rid, d)
    if pt is None:
        miss["no_post_time"] += 1; continue
    ats = mids(rid, d)
    if not ats:
        miss["no_raw_file"] += 1; continue
    last = ats[-1]
    tstar = last + timedelta(minutes=1)
    a_star = as_of(ats, tstar - timedelta(minutes=10))
    a_post = as_of(ats, pt - timedelta(minutes=10))
    gaps_end = [(b - a).total_seconds() / 60 for a, b in zip(ats[-6:], ats[-5:])]
    rows.append({"year": d[:4], "delta_post_minus_last": (pt - last).total_seconds() / 60,
                 "asof_star_minutes_before_post": (pt - a_star).total_seconds() / 60 if a_star else None,
                 "asof_post_minutes_before_post": (pt - a_post).total_seconds() / 60 if a_post else None,
                 "same_row": a_star == a_post, "last_gap": gaps_end[-1] if gaps_end else None,
                 "after_post_points": sum(1 for a in ats if a > pt)})
con.close()

def summ(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    q = lambda p: round(xs[int(p * (len(xs) - 1))], 1)
    return {"n": len(xs), "min": xs[0], "p10": q(.1), "median": q(.5), "p90": q(.9), "max": xs[-1]}

R = {"missing": dict(miss), "n": len(rows)}
for y in ["2020", "2021", "2022", "2023", "all"]:
    sub = [r for r in rows if y == "all" or r["year"] == y]
    R[y] = {"delta_post_minus_last_min": summ([r["delta_post_minus_last"] for r in sub]),
            "asof(T*-10)_minutes_before_post": summ([r["asof_star_minutes_before_post"] for r in sub]),
            "asof(post-10)_minutes_before_post": summ([r["asof_post_minutes_before_post"] for r in sub]),
            "same_row_share": round(sum(r["same_row"] for r in sub) / len(sub), 3) if sub else None,
            "last_gap_min": dict(Counter(round(r["last_gap"]) for r in sub if r["last_gap"] is not None).most_common(5)),
            "races_with_intermediate_after_post": sum(1 for r in sub if r["after_post_points"] > 0)}
json.dump(R, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
print(json.dumps(R, ensure_ascii=False, indent=1, default=str))
