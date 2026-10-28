# 反証: L3-P2/P3/P4/P7 を別の乱数(各年 100R)で再計算。0B41 は生のファイルだけ(DB は開かない)。keiba_hist は ro。
# 新しい切り口: 勝ち馬の「単勝の払戻 ÷ T−10 のオッズ」を T−10 の人気の群で(P3 の期待値のずれの確かめ)。
import sqlite3, re, json, random, glob, os, sys, math, statistics
from datetime import datetime, timedelta
from collections import Counter, defaultdict
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
RAW = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
POST = re.compile(r"(\d{1,2}):(\d{2})発走")
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = con.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'").fetchall()
rng = random.Random(90210)
by_year = defaultdict(list)
for rid, d in races:
    by_year[d[:4]].append((rid, d))
sample = []
for y in sorted(by_year):
    sample += rng.sample(by_year[y], 100)

def post_time(rid, d):
    row = con.execute("select content from page_cache where cache_key = ?", (f"https://race.netkeiba.com/race/result.html?race_id={rid}",)).fetchone()
    m = POST.search(row[0]) if row and row[0] else None
    return datetime.fromisoformat(f"{d}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00") if m else None

def load(rid, d):
    fs = glob.glob(os.path.join(RAW, d.replace("-", ""), f"{rid}_*.txt"))
    if not fs:
        return None, None, None
    seq, final = [], None
    with open(sorted(fs)[-1], encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if not body.startswith("O1"):
                continue
            r = o1.parse_o1(body)
            if r.data_kind == "1" and r.announced_at:
                seq.append(r)
            elif r.data_kind == "4":
                final = r
    first = {}   # INSERT OR IGNORE と同じ: ファイルの順で最初の版
    last = {}
    dups = []
    for r in seq:
        t = datetime.fromisoformat(r.announced_at)
        if t in first:
            dups.append((t, first[t], r))
        else:
            first[t] = r
        last[t] = r
    return first, final, dups

def wm(rec):
    return {n: v.value for n, v, _p in rec.win if v.value}

def as_of(m, t):
    xs = [a for a in m if a <= t]
    return m[max(xs)] if xs else None

def grp(r):
    return "1-3" if r <= 3 else ("4-8" if r <= 8 else "9+")

def q(xs, p):
    s = sorted(xs); return round(s[int(p * (len(s) - 1))], 3) if s else None

pool = defaultdict(list); fav = defaultdict(lambda: [0, 0]); ratio_pre = defaultdict(list)
win_ratio = defaultdict(list)  # 勝ち馬: 払戻/100 ÷ T−10 オッズ
mom = defaultdict(list)
dup_stat = Counter(); dup_pos = Counter()
scr = Counter()
for rid, d in sample:
    pt = post_time(rid, d)
    mids, final, dups = load(rid, d)
    if pt is None or not mids or final is None or not final.win_sold:
        scr["skip"] += 1; continue
    if dups:
        dup_stat["races_with_dup"] += 1
    for t, a, b in dups:
        dup_stat["pairs"] += 1
        dup_pos[round((pt - t).total_seconds() / 60)] += 1
        if wm(a) != wm(b): dup_stat["pairs_diff_odds"] += 1
        if (a.win_sold or 0) < (b.win_sold or 0): dup_stat["first_fewer_votes"] += 1
        elif (a.win_sold or 0) > (b.win_sold or 0): dup_stat["first_more_votes"] += 1
    fm = wm(final)
    for T in (30, 20, 10):
        rec = as_of(mids, pt - timedelta(minutes=T))
        if rec is None or not rec.win_sold: continue
        pool[T].append(rec.win_sold / final.win_sold)
        pm = {k: v for k, v in wm(rec).items() if k in fm}
        if len(pm) >= 5:
            c = fav[T]; c[0] += 1; c[1] += int(min(pm, key=lambda k: (pm[k], k)) == min(fm, key=lambda k: (fm[k], k)))
    r10 = as_of(mids, pt - timedelta(minutes=10)); r30 = as_of(mids, pt - timedelta(minutes=30))
    if r10 is None: continue
    p10 = {k: v for k, v in wm(r10).items() if k in fm}
    rk = {k: 1 + sum(1 for o in p10.values() if o < v) for k, v in p10.items()}
    for k in p10:
        ratio_pre[grp(rk[k])].append(fm[k] / p10[k])
    # 勝ち馬
    for (yen,comb) in con.execute("select payout_yen, combination from payouts where race_id=? and bet_type='単勝'", (rid,)):
        k = int(comb)
        if k in p10 and yen:
            win_ratio[grp(rk[k])].append((yen / 100.0) / p10[k])
    if r30 is not None:
        p30 = wm(r30)
        for k in p10:
            if k in p30:
                mom[grp(rk[k])].append((math.log(p10[k] / p30[k]), math.log(fm[k] / p10[k])))
    fl = Counter(v.flag for _n, v, _p in r10.win); ff = Counter(v.flag for _n, v, _p in final.win)
    scr["races"] += 1
    if ff.get("scratched_after", 0): scr["final_scr_after"] += 1
    if fl.get("scratched_before", 0) + fl.get("scratched_after", 0) != ff.get("scratched_before", 0) + ff.get("scratched_after", 0):
        scr["scr_differs"] += 1

def pearson(v):
    xs = [a for a, _ in v]; ys = [b for _, b in v]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs)); sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy), 3)

R = {"scr": dict(scr), "dup": dict(dup_stat), "dup_minutes_before_post": dict(dup_pos.most_common(8)),
     "pool_share": {f"T-{T}": q(v, .5) for T, v in pool.items()},
     "fav_same": {f"T-{T}": round(c[1] / c[0], 3) for T, c in fav.items()},
     "ratio_final_over_T10_by_T10_rank": {g: {"n": len(v), "median": q(v, .5), "mean": round(statistics.fmean(v), 3)} for g, v in sorted(ratio_pre.items())},
     "WINNERS_payout_over_T10odds_by_T10_rank": {g: {"n": len(v), "median": q(v, .5), "mean": round(statistics.fmean(v), 3)} for g, v in sorted(win_ratio.items())},
     "momentum": {g: {"n": len(v), "r": pearson(v)} for g, v in sorted(mom.items())}}
# P4(c) 202010010504
e = con.execute("select horse_number, win_odds, popularity, finish_position from entries where race_id='202010010504' order by horse_number").fetchall()
p = con.execute("select bet_type, combination, payout_yen from payouts where race_id='202010010504' and bet_type in ('単勝','複勝')").fetchall()
R["race_202010010504_entries_odds"] = [(a, b, c) for a, b, c, _ in e]
R["race_202010010504_win_place_pay"] = p
fs = glob.glob(os.path.join(RAW, "*", "202010010504_*.txt"))
if fs:
    with open(sorted(fs)[-1], encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if body.startswith("O1") and body[2] == "4":
                R["race_202010010504_jv_final"] = sorted(wm(o1.parse_o1(body)).items())
con.close()
print(json.dumps(R, ensure_ascii=False, indent=1, default=str))
