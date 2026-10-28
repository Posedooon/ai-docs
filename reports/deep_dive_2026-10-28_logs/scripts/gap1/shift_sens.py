"""gap1: 判断の時点を発走 − 15 / − 10 / − 6 分(T3 の窓の上の端)にずらすと、0B41 の as_of の行・1 番人気・人気の帯・票の割合がどれだけ変わるか。
読むのは 0B41 の生のファイル(data/raw/jravan/odds_ts。DB は開かない)の単勝オッズ・票数と、keiba_hist の races(日付)、
L3_iv が keiba_hist の page_cache から抜いた発走時刻だけ。着順・払戻は読まない。
標本: keiba_hist 2021-01〜2023-09、年ごとに無作為 200R(seed 20261029。L3・L3_iv とは別の seed)。
切り口(computations に全部書く): 年 × 時点 {−15, −10, −6} × {as_of の行の発走前の分, 票の割合(÷ 確定の票数), 1 番人気が確定と同じ割合}
  + 年 × {−10 と −6 の行が同じ割合, −10 と −6 で 1 番人気が同じ割合, −10 と −6 で人気の帯が同じ割合(馬単位)}
  + 年 × {−10 と −15 の同じ 3 つ}。
"""
import sqlite3, json, random, glob, os, sys
from datetime import datetime, timedelta
from collections import defaultdict, Counter
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1

DB = r"C:/Users/kudou/競馬AI/keiba_hist.db"
RAW = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
PT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3_iv/post_times.json"
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/gap1/shift_sens_out.json"

posts = json.load(open(PT, encoding="utf-8"))
con = sqlite3.connect("file:" + DB + "?mode=ro", uri=True)
races = con.execute("select race_id, date from races where date between '2021-01-01' and '2023-09-30'").fetchall()
con.close()
rng = random.Random(20261029)
by_year = defaultdict(list)
for rid, d in races:
    by_year[d[:4]].append((rid, d))
sample = []
for y in sorted(by_year):
    sample += rng.sample(by_year[y], 200)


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
                mids.setdefault(t, r)  # INSERT OR IGNORE と同じ(最初の版)
            elif r.data_kind == "4":
                final = r
    return mids, final


def as_of_key(mids, t):
    xs = [a for a in mids if a <= t]
    return max(xs) if xs else None


def win_map(rec):
    return {n: v.value for n, v, _p in rec.win if v.value}


def ranks(m):
    return {k: 1 + sum(1 for o in m.values() if o < v) for k, v in m.items()}


def band(r):
    return "1" if r == 1 else "2" if r == 2 else "3" if r == 3 else "4-5" if r <= 5 else "6-9" if r <= 9 else "10+"


def fav(m):
    return min(m, key=lambda k: (m[k], k)) if m else None


def q(xs, p):
    s = sorted(xs)
    return round(s[int(p * (len(s) - 1))], 3) if s else None


R = defaultdict(lambda: defaultdict(list))
miss = Counter()
for rid, d in sample:
    y = d[:4]
    p = posts.get(rid)
    if not p:
        miss["no_post"] += 1
        continue
    h, m = map(int, p.split(":"))
    pt = datetime.fromisoformat(f"{d}T{h:02d}:{m:02d}:00+09:00")
    mids, final = load(rid, d)
    if mids is None or not mids or final is None or not final.win_sold:
        miss["no_raw_or_final"] += 1
        continue
    keys = {k: as_of_key(mids, pt - timedelta(minutes=k)) for k in (15, 10, 6)}
    if any(v is None for v in keys.values()):
        miss["no_asof"] += 1
        continue
    mf = win_map(final)
    ffav = fav(mf)
    maps = {k: win_map(mids[v]) for k, v in keys.items()}
    for k, v in keys.items():
        R[y][f"min_before_post_{k}"].append((pt - v).total_seconds() / 60)
        R[y][f"pool_{k}"].append((mids[v].win_sold or 0) / final.win_sold)
        R[y][f"fav_eq_final_{k}"].append(int(fav(maps[k]) == ffav))
    for a, b in ((10, 6), (10, 15)):
        R[y][f"same_row_{a}_{b}"].append(int(keys[a] == keys[b]))
        R[y][f"fav_same_{a}_{b}"].append(int(fav(maps[a]) == fav(maps[b])))
        ra, rb = ranks(maps[a]), ranks(maps[b])
        R[y][f"band_same_{a}_{b}"].extend(int(band(ra[hh]) == band(rb[hh])) for hh in set(ra) & set(rb))
        # 1 番人気(時点 a)の馬の単勝が時点 b で何倍になったか(b ÷ a)
        fa = fav(maps[a])
        if fa in maps[b]:
            R[y][f"fav_ratio_{b}_over_{a}"].append(maps[b][fa] / maps[a][fa])

out = {"seed": 20261029, "per_year": 200, "missing": dict(miss)}
for y in sorted(R):
    r = R[y]
    o = {"n": len(r["pool_10"])}
    for k in (15, 10, 6):
        o[f"T-{k}"] = {"asof_min_before_post_p10_med_p90": [q(r[f"min_before_post_{k}"], .1), q(r[f"min_before_post_{k}"], .5), q(r[f"min_before_post_{k}"], .9)],
                       "pool_share_median": q(r[f"pool_{k}"], .5),
                       "fav_eq_final_share": round(sum(r[f"fav_eq_final_{k}"]) / len(r[f"fav_eq_final_{k}"]), 3)}
    for a, b in ((10, 6), (10, 15)):
        o[f"{a}_vs_{b}"] = {"same_row_share": round(sum(r[f"same_row_{a}_{b}"]) / len(r[f"same_row_{a}_{b}"]), 3),
                           "fav_same_share": round(sum(r[f"fav_same_{a}_{b}"]) / len(r[f"fav_same_{a}_{b}"]), 3),
                           "band_same_share_horses": round(sum(r[f"band_same_{a}_{b}"]) / len(r[f"band_same_{a}_{b}"]), 3),
                           "fav_odds_ratio_med_p10_p90": [q(r[f"fav_ratio_{b}_over_{a}"], .5), q(r[f"fav_ratio_{b}_over_{a}"], .1), q(r[f"fav_ratio_{b}_over_{a}"], .9)]}
    out[y] = o
json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
