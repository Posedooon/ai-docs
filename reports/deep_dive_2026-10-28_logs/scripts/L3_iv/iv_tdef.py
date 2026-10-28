"""L3_iv: T の定義(T* = 最後の中間 + 1 分 と 発走 − 10 分)の違いが、T−10 の人気の帯と票の割合をどれだけ変えるか。
読むのは 0B41 の生のファイル(DB は開かない)のオッズ・人気・票数と、page_cache の発走時刻だけ。着順・払戻は読まない。
切り口(computations): 年 × {δ の分布, T* と post−10 の as_of の行の一致, 1 番人気の一致, 帯の一致(馬単位), 票の割合, 同じ分の 2 版}。
標本: keiba_hist 2020-01〜2023-09、年ごとに無作為 200R(seed 20261028、L3 の標本とは別)。"""
import sqlite3, re, json, random, glob, os, sys
from datetime import datetime, timedelta
from collections import Counter, defaultdict
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
RAW = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3_iv/iv_tdef_out.json"
POST = re.compile(r"(\d{1,2}):(\d{2})発走")
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = con.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'").fetchall()
rng = random.Random(20261028)
by_year = defaultdict(list)
for rid, d in races:
    by_year[d[:4]].append((rid, d))
sample = []
for y in sorted(by_year):
    sample += rng.sample(by_year[y], 200)


def post_time(rid, d):
    row = con.execute("select content from page_cache where cache_key = ?", (f"https://race.netkeiba.com/race/result.html?race_id={rid}",)).fetchone()
    m = POST.search(row[0]) if row and row[0] else None
    return datetime.fromisoformat(f"{d}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00") if m else None


def load(rid, d):
    fs = glob.glob(os.path.join(RAW, d.replace("-", ""), f"{rid}_*.txt"))
    if not fs:
        return None, None, 0
    first, newest, final = {}, {}, None
    dups = 0
    with open(sorted(fs)[-1], encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if not body.startswith("O1"):
                continue
            r = o1.parse_o1(body)
            if r.data_kind == "1" and r.announced_at:
                t = datetime.fromisoformat(r.announced_at)
                if t in first:
                    dups += 1
                else:
                    first[t] = r  # INSERT OR IGNORE と同じ(最初の版)
                if t not in newest or (r.win_sold or 0) > (newest[t].win_sold or 0):
                    newest[t] = r
            elif r.data_kind == "4":
                final = r
    return first, newest, final, dups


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
    pt = post_time(rid, d)
    if pt is None:
        miss["no_post"] += 1
        continue
    got = load(rid, d)
    if got[0] is None:
        miss["no_raw"] += 1
        continue
    first, newest, final, dups = got
    if not first or final is None or not final.win_sold:
        miss["no_mid_or_final"] += 1
        continue
    last = max(first)
    tstar = last + timedelta(minutes=1)
    k_star = as_of_key(first, tstar - timedelta(minutes=10))
    k_post = as_of_key(first, pt - timedelta(minutes=10))
    if k_star is None or k_post is None:
        miss["no_asof"] += 1
        continue
    R[y]["delta"].append((pt - last).total_seconds() / 60)
    R[y]["star_min_before_post"].append((pt - k_star).total_seconds() / 60)
    R[y]["same_row"].append(int(k_star == k_post))
    ms, mp = win_map(first[k_star]), win_map(first[k_post])
    R[y]["fav_same"].append(int(fav(ms) == fav(mp)))
    rs, rp = ranks(ms), ranks(mp)
    common = set(rs) & set(rp)
    R[y]["band_same_horse"].extend(int(band(rs[h]) == band(rp[h])) for h in common)
    R[y]["pool_star"].append((first[k_star].win_sold or 0) / final.win_sold)
    R[y]["pool_post"].append((first[k_post].win_sold or 0) / final.win_sold)
    # 同じ分の 2 版が post−10 の行にあり、最初の版と新しい版で単勝が違う
    diff = int(k_post in newest and newest[k_post] is not first[k_post] and win_map(newest[k_post]) != mp)
    R[y]["dup_at_post10_diff"].append(diff)
    if diff:
        mn = win_map(newest[k_post])
        R[y]["dup_fav_changed"].append(int(fav(mn) != fav(mp)))
    R[y]["races_with_any_dup"].append(int(dups > 0))
con.close()

out = {"seed": 20261028, "per_year": 200, "missing": dict(miss)}
for y in sorted(R):
    r = R[y]
    out[y] = {"n": len(r["delta"]),
              "delta_min": {"p10": q(r["delta"], .1), "median": q(r["delta"], .5), "p90": q(r["delta"], .9), "share_ge5": round(sum(1 for x in r["delta"] if x >= 5) / len(r["delta"]), 3)},
              "asof_Tstar_minutes_before_post": {"p10": q(r["star_min_before_post"], .1), "median": q(r["star_min_before_post"], .5), "p90": q(r["star_min_before_post"], .9)},
              "same_row_share": round(sum(r["same_row"]) / len(r["same_row"]), 3),
              "fav_same_share": round(sum(r["fav_same"]) / len(r["fav_same"]), 3),
              "band_same_share_horses": round(sum(r["band_same_horse"]) / len(r["band_same_horse"]), 3),
              "pool_share_Tstar_median": q(r["pool_star"], .5), "pool_share_post10_median": q(r["pool_post"], .5),
              "dup_at_post10_with_diff_odds": sum(r["dup_at_post10_diff"]), "dup_fav_changed": sum(r["dup_fav_changed"]),
              "races_with_any_dup_minute": sum(r["races_with_any_dup"])}
json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
