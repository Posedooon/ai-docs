# 反証: (1) 勝ち馬の「単勝の払戻 ÷ 発走 10 分前のオッズ」を発走 10 分前の人気の群で(各年 400R)。
# (2) δ(発走 − 最後の中間)の月ごとの割合(2021-07〜2023-06、各月 15R)で配信の形の変わった時期を見る。
# 0B41 は生のファイルだけ。keiba_hist は ro。着順は使わず、払戻(単勝)の組番で勝ち馬を決める。
import sqlite3, re, json, random, glob, os, sys, statistics
from datetime import datetime, timedelta
from collections import defaultdict, Counter
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
RAW = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
POST = re.compile(r"(\d{1,2}):(\d{2})発走")
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = con.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'").fetchall()

def post_time(rid, d):
    row = con.execute("select content from page_cache where cache_key = ?", (f"https://race.netkeiba.com/race/result.html?race_id={rid}",)).fetchone()
    m = POST.search(row[0]) if row and row[0] else None
    return datetime.fromisoformat(f"{d}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00") if m else None

def mids_of(rid, d, need_final=False):
    fs = glob.glob(os.path.join(RAW, d.replace("-", ""), f"{rid}_*.txt"))
    if not fs:
        return None
    m = {}
    with open(sorted(fs)[-1], encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if body.startswith("O1") and body[2] == "1":
                r = o1.parse_o1(body)
                if r.announced_at:
                    t = datetime.fromisoformat(r.announced_at)
                    if t not in m:
                        m[t] = r
    return m

def grp(r):
    return "1-3" if r <= 3 else ("4-8" if r <= 8 else "9+")

R = {}
# (1)
rng = random.Random(5150)
by_year = defaultdict(list)
for rid, d in races:
    by_year[d[:4]].append((rid, d))
win_ratio = defaultdict(list)
n = 0
for y in sorted(by_year):
    for rid, d in rng.sample(by_year[y], 400):
        pt = post_time(rid, d); m = mids_of(rid, d)
        if pt is None or not m:
            continue
        xs = [a for a in m if a <= pt - timedelta(minutes=10)]
        if not xs:
            continue
        rec = m[max(xs)]
        p10 = {k: v.value for k, v, _ in rec.win if v.value}
        rk = {k: 1 + sum(1 for o in p10.values() if o < v) for k, v in p10.items()}
        n += 1
        for yen, comb in con.execute("select payout_yen, combination from payouts where race_id=? and bet_type='単勝'", (rid,)):
            k = int(comb)
            if k in p10 and yen:
                win_ratio[grp(rk[k])].append((yen / 100.0) / p10[k])
def q(xs, p):
    s = sorted(xs); return round(s[int(p * (len(s) - 1))], 3) if s else None
R["races"] = n
R["WINNERS_payout_over_T10odds_by_T10_rank"] = {g: {"n": len(v), "median": q(v, .5), "mean": round(statistics.fmean(v), 3), "p10": q(v, .1), "p90": q(v, .9)} for g, v in sorted(win_ratio.items())}
# (2)
by_month = defaultdict(list)
for rid, d in races:
    if "2021-07" <= d[:7] <= "2023-06":
        by_month[d[:7]].append((rid, d))
rng2 = random.Random(11)
mon = {}
for mth in sorted(by_month):
    c = Counter()
    for rid, d in rng2.sample(by_month[mth], min(15, len(by_month[mth]))):
        pt = post_time(rid, d); m = mids_of(rid, d)
        if pt is None or not m:
            continue
        delta = (pt - max(m)).total_seconds() / 60
        c["d<=2" if delta <= 2 else "d>=3"] += 1
    mon[mth] = dict(c)
R["delta_by_month"] = mon
con.close()
print(json.dumps(R, ensure_ascii=False, indent=1))
