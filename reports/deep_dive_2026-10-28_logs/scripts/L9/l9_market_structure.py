"""L9 市場構造の定量(keiba_hist.db 読み取り専用、中央 2020-01-01〜2023-09-30)。
切り口は実行の前に固定(この docstring の Q1〜Q4 だけ。結果を見て足さない):
 Q1 単勝・複勝の市場回収率 × 確定単勝オッズの帯 9 個
    [1.0,1.5) [1.5,2.0) [2.0,3.0) [3.0,5.0) [5.0,10) [10,20) [20,50) [50,100) [100,inf)
    複勝は払戻 100 円・110 円の件数と、回収率への寄与(pt)を帯ごとに。
 Q2 頭数(確定オッズのある馬の数) 〜8 / 9–12 / 13–16 / 17–18 × 1 番人気の単勝・複勝の回収率。
 Q3 単勝オッズ(確定、1/o を頭数の中で正規化)から Harville で出した
    人気 1-2・1-3・2-3 の馬連・ワイドの当たる確率、3連複 1-2-3 の当たる確率と、
    実際の的中率の比(実際 ÷ Harville)と回収率。
 Q4 クラス(新馬 / 未勝利 / 1勝 / 2勝 / 3勝 / OP・L / 重賞 / 障害)× 1 番人気の単勝・複勝の回収率。
    障害 = 条件の文字列(NFKC)に「障害」。重賞 = data/graded_races.json が G1/G2/G3(平地)。
    OP・L = L・OP、または条件に「オープン」で格付けなし。それ以外は class_of_fixed(phase46 修正版)と同じ語。
共通: レースの除外は roi_issues の roi.py と同じ(出走 5 頭未満・1/オッズの和 < 1.05・単勝か複勝の払戻なし)。
 「出走」= 着順あり(>0)・オッズ > 0・0 < 人気 < 99。1 番人気 = 出走を(人気, 馬番)で並べた先頭(roi2.py と同じ)。
 区間 = 開催日のまとまりのデルタ法の正規近似 95%(roi.py と同じ式)。
"""
import sqlite3, math, json, unicodedata, hashlib, sys
from collections import defaultdict
from itertools import permutations

ROOT = "C:/Users/kudou/競馬AI"
D0, D1 = "2020-01-01", "2023-09-30"
OUT = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L9/l9_out.json"

con = sqlite3.connect(f"file:{ROOT}/keiba_hist.db?mode=ro", uri=True, timeout=5)
cur = con.cursor()
races = {r[0]: (r[1], r[2], r[3]) for r in cur.execute(
    "select race_id, date, conditions, race_name from races where date between ? and ?", (D0, D1))}
maxdate = max(v[0] for v in races.values())
assert maxdate <= D1, maxdate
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


ODDS_BANDS = [(1.0, 1.5, "1.0-1.4"), (1.5, 2.0, "1.5-1.9"), (2.0, 3.0, "2.0-2.9"), (3.0, 5.0, "3.0-4.9"),
              (5.0, 10.0, "5.0-9.9"), (10.0, 20.0, "10-19.9"), (20.0, 50.0, "20-49.9"), (50.0, 100.0, "50-99.9"),
              (100.0, 1e12, "100+")]


def oband(o):
    for lo, hi, lab in ODDS_BANDS:
        if lo <= o < hi:
            return lab
    return None


def fband(n):
    if n <= 8: return "~8"
    if n <= 12: return "9-12"
    if n <= 16: return "13-16"
    return "17-18"


def cell():
    return defaultdict(lambda: [0.0, 0.0, 0, 0])  # date -> [stake(or expected), pay(or hits), n, hits]


tab = defaultdict(cell)  # key -> date -> [S, P, n]
place_small = defaultdict(lambda: [0, 0, 0.0])  # odds band -> [n100, n110, place stake]
dq = {"races_in_period": len(races), "used": 0, "skipped": 0, "fav_fp_null_with_odds": 0,
      "q3_missing": defaultdict(int), "class_counts": defaultdict(int), "fband_counts": defaultdict(int)}


def add(key, d, s, p):
    c = tab[key][d]; c[0] += s; c[1] += p; c[2] += 1; c[3] += 1 if p > 0 else 0


k2 = lambda a, b: "-".join(str(x) for x in sorted((a, b)))
k3 = lambda a, b, c: "-".join(str(x) for x in sorted((a, b, c)))

for rid, rows in ent.items():
    d, cond, name = races[rid]
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] is not None and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < 5 or sum(1.0 / r[2] for r in st) < 1.05:
        dq["skipped"] += 1; continue
    pr = pay.get(rid)
    if not pr or "単勝" not in pr or "複勝" not in pr:
        dq["skipped"] += 1; continue
    dq["used"] += 1
    W, F = pr["単勝"], pr["複勝"]
    pool = [r for r in rows if r[2] is not None and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if any(r[1] is None and r[3] == 1 for r in pool):
        dq["fav_fp_null_with_odds"] += 1
    # Q1
    for hn, fp, wo, pop in st:
        b = oband(wo)
        w = W.get(str(hn), 0); pl = F.get(str(hn), 0)
        add(("Q1", "単勝", b), d, 100, w)
        add(("Q1", "複勝", b), d, 100, pl)
        ps = place_small[b]; ps[2] += 100
        if pl == 100: ps[0] += 1
        elif pl == 110: ps[1] += 1
    st.sort(key=lambda r: (r[3], r[0]))
    fav = st[0][0]
    fw, fpl = W.get(str(fav), 0), F.get(str(fav), 0)
    # Q2
    fb = fband(len(pool)); dq["fband_counts"][fb] += 1
    add(("Q2", "単勝", fb), d, 100, fw); add(("Q2", "複勝", fb), d, 100, fpl)
    # Q4
    cl = race_class(rid, cond, name); dq["class_counts"][cl] += 1
    add(("Q4", "単勝", cl), d, 100, fw); add(("Q4", "複勝", cl), d, 100, fpl)
    # Q3 Harville
    z = sum(1.0 / r[2] for r in pool)
    p = {r[0]: (1.0 / r[2]) / z for r in pool}
    m = [r[0] for r in st[:3]]

    def ex3(a, b, c):
        return p[a] * p[b] / (1 - p[a]) * p[c] / (1 - p[a] - p[b])

    def trio(a, b, c):
        return sum(ex3(*q) for q in permutations((a, b, c)))

    others = [h for h in p]
    for (i, j), lab in (((m[0], m[1]), "1-2"), ((m[0], m[2]), "1-3"), ((m[1], m[2]), "2-3")):
        hq = p[i] * p[j] / (1 - p[i]) + p[j] * p[i] / (1 - p[j])
        hw = sum(trio(i, j, k) for k in others if k not in (i, j))
        for bt, h in (("馬連", hq), ("ワイド", hw)):
            if bt not in pr:
                dq["q3_missing"][bt] += 1; continue
            y = pr[bt].get(k2(i, j), 0)
            add(("Q3", bt, lab, "ratio"), d, h, 1 if y > 0 else 0)
            add(("Q3", bt, lab, "roi"), d, 100, y)
    if "3連複" in pr:
        h = trio(*m)
        y = pr["3連複"].get(k3(*m), 0)
        add(("Q3", "3連複", "1-2-3", "ratio"), d, h, 1 if y > 0 else 0)
        add(("Q3", "3連複", "1-2-3", "roi"), d, 100, y)
    else:
        dq["q3_missing"]["3連複"] += 1


def summ(cl, scale=100.0):
    S = sum(v[0] for v in cl.values()); P = sum(v[1] for v in cl.values()); N = sum(v[2] for v in cl.values())
    H = sum(v[3] for v in cl.values())
    r = P / S; n = len(cl)
    se = math.sqrt(sum((v[1] - r * v[0]) ** 2 for v in cl.values()) * n / (n - 1)) / S
    return {"n": N, "days": n, "value": round(r * scale, 2), "lo": round((r - 1.96 * se) * scale, 2),
            "hi": round((r + 1.96 * se) * scale, 2), "hit_rate": round(H / N, 4), "S": S, "P": P}


res = {"meta": {"period": [D0, D1], "max_date": maxdate, **{k: (dict(v) if isinstance(v, defaultdict) else v) for k, v in dq.items()},
                "script_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest()}}
out = defaultdict(dict)
for key, cl in tab.items():
    q = key[0]
    if q == "Q3":
        if key[3] == "ratio":
            s = summ(cl, 1.0)
            s["harville_mean"] = round(s["S"] / s["n"], 4); s["hit_rate"] = round(s["P"] / s["n"], 4)
            out[q]["|".join(key[1:])] = s
        else:
            out[q]["|".join(key[1:])] = summ(cl)
    else:
        out[q]["|".join(key[1:])] = summ(cl)
for b, (n100, n110, stake) in place_small.items():
    out["Q1_place_floor"][b] = {"n_tickets": int(stake / 100), "n100": n100, "n110": n110,
                                "pt_from_100": round(100 * n100 / stake * 100, 2),
                                "pt_from_110": round(110 * n110 / stake * 100, 2),
                                "pt_plus10_part": round(10 * n110 / stake * 100, 2)}
res["results"] = out
for q in out:
    for k in out[q]:
        out[q][k].pop("S", None) if q != "Q1_place_floor" else None
        out[q][k].pop("P", None) if q != "Q1_place_floor" else None
json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
