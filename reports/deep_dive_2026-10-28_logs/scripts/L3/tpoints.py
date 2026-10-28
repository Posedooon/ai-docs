# L3: 0B41 の生のファイル(DB は開かない)と page_cache の発走時刻で、発走 30・20・10 分前の市場と確定の市場の違いを数える。
# 中央 2020-01〜2023-09、年ごとに無作為 150R。読むのはオッズ・人気・票数・取消の印だけ(着順・払戻は読まない)。
import sqlite3, re, json, random, glob, os, sys
from datetime import datetime, timedelta
from collections import Counter, defaultdict
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
RAW = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3/tpoints_out.json"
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

def post_time(rid, d):
    row = con.execute("select content from page_cache where cache_key = ?", (f"https://race.netkeiba.com/race/result.html?race_id={rid}",)).fetchone()
    m = POST.search(row[0]) if row and row[0] else None
    return datetime.fromisoformat(f"{d}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00") if m else None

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
                if t not in mids or (r.win_sold or 0) > (mids[t].win_sold or 0):  # 同じ分に 2 回ある時は票数の多い(新しい)方
                    mids[t] = r
            elif r.data_kind == "4":
                final = r
    return mids, final

def as_of(mids, t):
    xs = [a for a in mids if a <= t]
    return mids[max(xs)] if xs else None

def win_map(rec):
    return {n: v.value for n, v, _p in rec.win if v.value}

def flags(rec):
    return Counter(v.flag for _n, v, _p in rec.win)

def rank(m):
    return {k: 1 + sum(1 for o in m.values() if o < v) for k, v in m.items()}

def grp(r):
    return "1-3" if r <= 3 else ("4-8" if r <= 8 else "9+")

def band(r):
    return "1" if r == 1 else "2" if r == 2 else "3" if r == 3 else "4-5" if r <= 5 else "6-9" if r <= 9 else "10+"

def q(xs, p):
    s = sorted(xs); return round(s[int(p * (len(s) - 1))], 3) if s else None

miss = Counter()
pool = defaultdict(lambda: defaultdict(list))  # year -> T -> 票数の割合
fav_same = defaultdict(lambda: defaultdict(lambda: [0, 0]))
band_change = defaultdict(lambda: [0, 0])
ratio_by_pre = defaultdict(list); ratio_by_fin = defaultdict(list)
ratio_by_pre_y = defaultdict(lambda: defaultdict(list))
scr_t10_vs_final = Counter()
for rid, d in sample:
    y = d[:4]
    pt = post_time(rid, d)
    if pt is None:
        miss["no_post"] += 1; continue
    mids, final = load(rid, d)
    if not mids or final is None:
        miss["no_raw_or_final"] += 1; continue
    fm = win_map(final)
    if len(fm) < 5 or not final.win_sold:
        miss["final_short"] += 1; continue
    fr = rank(fm)
    for T in (30, 20, 10):
        rec = as_of(mids, pt - timedelta(minutes=T))
        if rec is None or not rec.win_sold:
            miss[f"no_asof_T{T}"] += 1; continue
        pool[y][T].append(rec.win_sold / final.win_sold)
        pm = {k: v for k, v in win_map(rec).items() if k in fm}
        if len(pm) < 5:
            continue
        pr = rank(pm)
        fav_pre = min(pm, key=lambda k: (pm[k], k)); fav_fin = min(fm, key=lambda k: (fm[k], k))
        c = fav_same[y][T]; c[0] += 1; c[1] += int(fav_pre == fav_fin)
        if T == 10:
            for k in pm:
                r = fm[k] / pm[k]
                ratio_by_pre[grp(pr[k])].append(r); ratio_by_fin[grp(fr[k])].append(r)
                ratio_by_pre_y[y][grp(pr[k])].append(r)
                band_change[band(pr[k])][0] += 1
                band_change[band(pr[k])][1] += int(band(pr[k]) != band(fr[k]))
            fl = flags(rec); ff = flags(final)
            scr_t10_vs_final["races"] += 1
            if fl.get("scratched_before", 0) + fl.get("scratched_after", 0) != ff.get("scratched_before", 0) + ff.get("scratched_after", 0):
                scr_t10_vs_final["scratch_count_differs_T10_vs_final"] += 1
            if ff.get("scratched_after", 0):
                scr_t10_vs_final["final_has_scratched_after"] += 1
con.close()

R = {"sample_per_year": 150, "missing": dict(miss)}
R["pool_share_at_T"] = {y: {f"T-{T}": {"n": len(v), "median": q(v, .5), "p10": q(v, .1), "p90": q(v, .9)} for T, v in sorted(pool[y].items(), reverse=True)} for y in sorted(pool)}
R["fav_same_as_final"] = {y: {f"T-{T}": {"n": c[0], "share": round(c[1] / c[0], 3) if c[0] else None} for T, c in sorted(fav_same[y].items(), reverse=True)} for y in sorted(fav_same)}
R["ratio_final_over_T10_by_T10_rank"] = {g: {"n": len(v), "median": q(v, .5), "p10": q(v, .1), "p90": q(v, .9)} for g, v in sorted(ratio_by_pre.items())}
R["ratio_final_over_T10_by_final_rank"] = {g: {"n": len(v), "median": q(v, .5), "p10": q(v, .1), "p90": q(v, .9)} for g, v in sorted(ratio_by_fin.items())}
R["ratio_by_T10_rank_per_year"] = {y: {g: q(v, .5) for g, v in sorted(dd.items())} for y, dd in sorted(ratio_by_pre_y.items())}
R["band_change_T10_to_final"] = {b: {"n": v[0], "share_changed": round(v[1] / v[0], 3)} for b, v in band_change.items()}
R["scratch_flags"] = dict(scr_t10_vs_final)
json.dump(R, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(R, ensure_ascii=False, indent=1))
