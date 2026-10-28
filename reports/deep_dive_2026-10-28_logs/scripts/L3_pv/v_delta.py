# 反証: L3-P1 の δ を別の乱数・別の発走時刻の取り方で再計算。DB は keiba_hist のみ ro。着順・払戻は読まない。
import sqlite3, re, json, random, glob, os, sys
from datetime import datetime, timedelta
from collections import Counter, defaultdict
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
RAW = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = con.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'").fetchall()
print("races", len(races))
n_pc = con.execute("select count(*) from page_cache where cache_key like 'https://race.netkeiba.com/race/result.html?race_id=%'").fetchone()[0]
print("page_cache result pages", n_pc)
rng = random.Random(777)
by_year = defaultdict(list)
for rid, d in races:
    by_year[d[:4]].append((rid, d))
sample = []
for y in sorted(by_year):
    sample += rng.sample(by_year[y], 60)

RD = re.compile(r'class="RaceData01"[^>]*>(.*?)</div>', re.S)
POST = re.compile(r"(\d{1,2}):(\d{2})発走")
ctx_examples = []
nmatch = Counter()
def post_time(rid, d):
    row = con.execute("select content from page_cache where cache_key = ?", (f"https://race.netkeiba.com/race/result.html?race_id={rid}",)).fetchone()
    if not row or not row[0]:
        return None, None
    c = row[0]
    allm = POST.findall(c)
    nmatch[len(allm)] += 1
    m = RD.search(c)
    rd = POST.search(m.group(1)) if m else None
    first = POST.search(c)
    if len(ctx_examples) < 3 and first:
        ctx_examples.append(c[max(0, first.start()-200): first.end()+60])
    pt_rd = datetime.fromisoformat(f"{d}T{int(rd.group(1)):02d}:{rd.group(2)}:00+09:00") if rd else None
    pt_first = datetime.fromisoformat(f"{d}T{int(first.group(1)):02d}:{first.group(2)}:00+09:00") if first else None
    return pt_rd, pt_first

def mids(rid, d):
    fs = glob.glob(os.path.join(RAW, d.replace("-", ""), f"{rid}_*.txt"))
    if not fs:
        return None, 0
    ats = set()
    with open(sorted(fs)[-1], encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if body.startswith("O1") and body[2] == "1":
                r = o1.parse_o1(body)
                if r.announced_at:
                    ats.add(datetime.fromisoformat(r.announced_at))
    return sorted(ats), len(fs)

res = defaultdict(list)
miss = Counter(); disagree = 0
for rid, d in sample:
    pt_rd, pt_first = post_time(rid, d)
    if pt_rd is None:
        miss["no_rd"] += 1
    if pt_rd and pt_first and pt_rd != pt_first:
        disagree += 1
    pt = pt_rd or pt_first
    if pt is None:
        miss["no_post"] += 1; continue
    ats, nf = mids(rid, d)
    if not ats:
        miss["no_raw"] += 1; continue
    last = ats[-1]
    delta = (pt - last).total_seconds() / 60
    tstar = last + timedelta(minutes=1)
    a_star = max([a for a in ats if a <= tstar - timedelta(minutes=10)], default=None)
    a_post = max([a for a in ats if a <= pt - timedelta(minutes=10)], default=None)
    res[d[:4]].append((delta, (pt - a_star).total_seconds()/60 if a_star else None, (pt - a_post).total_seconds()/60 if a_post else None, a_star == a_post))

def med(xs):
    xs = sorted(x for x in xs if x is not None); return xs[len(xs)//2] if xs else None
def pct(xs, p):
    xs = sorted(x for x in xs if x is not None); return xs[int(p*(len(xs)-1))] if xs else None
out = {"miss": dict(miss), "rd_vs_first_disagree": disagree, "n_post_matches_per_page": dict(nmatch)}
for y, rows in sorted(res.items()):
    out[y] = {"n": len(rows), "delta_med": med([r[0] for r in rows]), "delta_p10": pct([r[0] for r in rows], .1), "delta_p90": pct([r[0] for r in rows], .9),
              "asof_star_med": med([r[1] for r in rows]), "asof_star_p90": pct([r[1] for r in rows], .9),
              "asof_post_med": med([r[2] for r in rows]), "same_row": round(sum(r[3] for r in rows)/len(rows), 3),
              "delta_counts": dict(Counter(round(r[0]) for r in rows).most_common(6))}
print(json.dumps(out, ensure_ascii=False, indent=1))
print("CTX", ctx_examples[:2])
