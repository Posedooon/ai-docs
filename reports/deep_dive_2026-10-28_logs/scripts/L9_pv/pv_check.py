"""L9 反証の検算(keiba_hist.db mode=ro、中央 2020-01-01〜2023-09-30 だけ。市場・レースの構造だけ)。
切り口(実行前に固定):
 C1 1 番人気の複勝 110 円の件数 → 10 円分の寄与(D2 の正確な値)
 C2 1 番人気の確定単勝オッズの帯の分布(<1.5 / 1.5-1.9 / 2.0-2.9 / 3.0+)
 C3 確定単勝オッズ 100+ と 10-19.9 の馬の人気帯(1/2/3/4-5/6-9/10+)の分布
 C4 3.0-9.9 倍で複勝 100/110 円の馬: 同じレースの複勝の払戻が全部 ≤110 か、そのレースの 1 番人気の単勝 <1.5 か
 C5 複勝 100 円・110 円の年ごとの件数(全馬)
 C6 クラス(L9 と同じ定義)× 1 番人気の複勝: 回収率・10 円分を除いた回収率・1 番人気の単勝 <2.0 の割合
 C7 上のクラス(3勝・OP・L・重賞)を 1 つにまとめた 1 番人気の複勝の回収率と区間、年ごとの値
 C8 単勝 5.0-9.9 / 10-19.9 / 20-49.9 × 年(2020〜2023)の回収率
 C9 頭数 ≤7 のレースのワイドの払戻の行数(Harville のワイドの定義の確認)
除外・出走・1 番人気・区間は L9 の l9_market_structure.py と同じ。
"""
import sqlite3, math, json, unicodedata
from collections import defaultdict, Counter

ROOT = "C:/Users/kudou/競馬AI"
D0, D1 = "2020-01-01", "2023-09-30"
OUT = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L9_pv/pv_out.json"
con = sqlite3.connect(f"file:{ROOT}/keiba_hist.db?mode=ro", uri=True, timeout=5)
cur = con.cursor()
races = {r[0]: (r[1], r[2], r[3], r[4]) for r in cur.execute(
    "select race_id, date, conditions, race_name, head_count from races where date between ? and ?", (D0, D1))}
assert max(v[0] for v in races.values()) <= D1
ent = defaultdict(list)
for rid, hn, fp, wo, pop in cur.execute("select race_id, horse_number, finish_position, win_odds, popularity from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in cur.execute("select race_id, bet_type, combination, payout_yen from payouts"):
    if rid in races:
        pay[rid][bt][comb] = yen or 0
con.close()
grades = json.load(open(f"{ROOT}/data/graded_races.json", encoding="utf-8"))


def class_of_fixed(conditions, name=None):
    t = unicodedata.normalize("NFKC", f"{conditions or ''} {name or ''}")
    for c, keys in (("新馬", ("新馬",)), ("未勝利", ("未勝利",)), ("1勝", ("1勝", "500万")), ("2勝", ("2勝", "1000万")),
                    ("3勝", ("3勝", "1600万"))):
        if any(k in t for k in keys):
            return c
    return "OP・L"


def race_class(rid, cond, name):
    t = unicodedata.normalize("NFKC", cond or "")
    g = grades.get(rid, None)
    if "障害" in t:
        return "障害"
    if g in ("G1", "G2", "G3"):
        return "重賞"
    if g in ("L", "OP"):
        return "OP・L"
    return class_of_fixed(cond, name)


def popband(p):
    return "1" if p == 1 else "2" if p == 2 else "3" if p == 3 else "4-5" if p <= 5 else "6-9" if p <= 9 else "10+"


def oband_fav(o):
    return "<1.5" if o < 1.5 else "1.5-1.9" if o < 2.0 else "2.0-2.9" if o < 3.0 else "3.0+"


def wband(o):
    return "5.0-9.9" if 5 <= o < 10 else "10-19.9" if 10 <= o < 20 else "20-49.9" if 20 <= o < 50 else None


def cluster_ci(cl):
    S = sum(v[0] for v in cl.values()); P = sum(v[1] for v in cl.values()); n = len(cl)
    r = P / S
    se = math.sqrt(sum((v[1] - r * v[0]) ** 2 for v in cl.values()) * n / (n - 1)) / S
    return {"n": int(S / 100), "roi": round(100 * r, 2), "lo": round(100 * (r - 1.96 * se), 2), "hi": round(100 * (r + 1.96 * se), 2)}


C1 = Counter(); C2 = Counter(); C3 = {"100+": Counter(), "10-19.9": Counter()}
C4 = Counter(); C5 = defaultdict(Counter)
C6 = defaultdict(lambda: {"n": 0, "pay": 0, "n110": 0, "lt2": 0})
C7 = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0])); C7y = defaultdict(lambda: [0, 0])
C8 = defaultdict(lambda: [0, 0])
C9 = Counter()
used = 0
for rid, rows in ent.items():
    d, cond, name, hc = races[rid]
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] is not None and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1.0 / r[2] for r in st) < 1.05:
        continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr:
        continue
    used += 1
    W, F = pr["単勝"], pr["複勝"]
    y = d[:4]
    pool = [r for r in rows if r[2] is not None and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(pool) <= 7:
        C9[(len(pool), len(pr.get("ワイド", {})), len(F))] += 1
    stsorted = sorted(st, key=lambda r: (r[3], r[0]))
    fav = stsorted[0]
    fpl = F.get(str(fav[0]), 0)
    if fpl == 110: C1["fav110"] += 1
    if fpl == 100: C1["fav100"] += 1
    C1["fav_n"] += 1
    C2[oband_fav(fav[2])] += 1
    allle110 = all(v <= 110 for v in F.values())
    for hn, fp, wo, pop in st:
        pl = F.get(str(hn), 0)
        if wo >= 100: C3["100+"][popband(pop)] += 1
        elif 10 <= wo < 20: C3["10-19.9"][popband(pop)] += 1
        if pl in (100, 110):
            C5[y][pl] += 1
            if 3.0 <= wo < 10.0:
                C4["n"] += 1
                C4["race_all_place_le110"] += 1 if allle110 else 0
                C4["fav_win_lt1.5"] += 1 if fav[2] < 1.5 else 0
                C4["fav_win_lt2.0"] += 1 if fav[2] < 2.0 else 0
                C4["fav_also_placed"] += 1 if F.get(str(fav[0]), 0) > 0 else 0
        b = wband(wo)
        if b:
            c = C8[(b, y)]; c[0] += 100; c[1] += W.get(str(hn), 0)
    cl = race_class(rid, cond, name)
    c6 = C6[cl]; c6["n"] += 1; c6["pay"] += fpl; c6["n110"] += 1 if fpl == 110 else 0; c6["lt2"] += 1 if fav[2] < 2.0 else 0
    grp = "upper" if cl in ("3勝", "OP・L", "重賞") else ("lower" if cl in ("新馬", "未勝利", "1勝", "2勝") else "障害")
    cc = C7[grp][d]; cc[0] += 100; cc[1] += fpl
    if grp == "upper":
        C7y[y][0] += 100; C7y[y][1] += fpl

res = {"used": used}
res["C1"] = dict(C1); res["C1"]["pt_plus10_fav"] = round(10 * C1["fav110"] / (100 * C1["fav_n"]) * 100, 3)
res["C2"] = dict(C2)
res["C3"] = {k: dict(v) for k, v in C3.items()}
res["C4"] = dict(C4)
res["C5"] = {y: dict(v) for y, v in sorted(C5.items())}
res["C6"] = {k: {"n": v["n"], "roi": round(v["pay"] / v["n"], 2), "roi_minus10": round((v["pay"] - 10 * v["n110"]) / v["n"], 2),
                 "share_fav_lt2": round(v["lt2"] / v["n"], 3)} for k, v in C6.items()}
res["C7"] = {g: cluster_ci(cl) for g, cl in C7.items()}
res["C7_upper_by_year"] = {y: round(v[1] / v[0] * 100, 1) for y, v in sorted(C7y.items())}
res["C8"] = {f"{b}|{y}": {"n": v[0] // 100, "roi": round(v[1] / v[0] * 100, 1)} for (b, y), v in sorted(C8.items())}
res["C9"] = {f"pool{a}_wide{b}_place{c}": n for (a, b, c), n in sorted(C9.items())}
json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
