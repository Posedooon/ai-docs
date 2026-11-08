"""札の候補の過去の数字: 中央 2020〜2024(phase184 と同じ窓・使用済み)。60 分前 → 発走 10 分前(札を出せる時点)の単勝の動きと着順(記述、読むだけ)。

t60_move.py の V(発走 2 分前の時点 = 6 分前ごろ)を、札を出す時点の T10 = 発走 10 分前の時点の最新の中間(phase184 の T10。15 分前より古ければ欠け)に替えた版。
60 分前 = 発走 60 分前の時点の最新の中間(70 分前より古ければ欠け)。見込み = 窓の全馬で、T10 の単勝オッズの帯の勝率・3着内率。
同じオッズの馬の回収率 = 窓の全馬で、T10 の単勝オッズの帯ごとの平均の払戻(単勝・複勝)。
"""
import json
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path.insert(0, str(ROOT / "scripts" / "archive"))
sys.path.insert(0, str(ROOT / "scripts"))
import phase184_late_move as p  # noqa: E402
from db_window import load_window  # noqa: E402

RAW = ROOT / "data" / "raw" / "jravan" / "odds_ts"
POST = ROOT / "reports" / "phase146_logs" / "post_times.json"
OUT = Path(__file__).with_name("t10_tag_out.json")
t0 = time.time()

conn = load_window(p.LO, p.HI)
post = json.loads(POST.read_text(encoding="utf-8"))["races"]
races = conn.execute("SELECT race_id, date, surface FROM races WHERE date BETWEEN ? AND ? ORDER BY race_id", (p.LO, p.HI)).fetchall()
if len(sys.argv) > 1:  # 試しの件数
    races = races[: int(sys.argv[1])]
    OUT = OUT.with_name("t10_tag_smoke.json")
miss = defaultdict(int)
rows = []
n_races = 0
for i, (rid, date, surf) in enumerate(races):
    if len(rid) != 12 or rid[4:6] not in p.JRA_TRACKS:
        continue
    if surf not in ("芝", "ダート"):
        miss["平地でない"] += 1
        continue
    e = post.get(rid)
    if not e or not e["post"] or e["n"] != 1:
        miss["予定の時刻なし"] += 1
        continue
    pt = datetime.fromisoformat(f"{date}T{e['post']}:00").replace(tzinfo=p.JST)
    recs, _bad = p.read_records(p.race_files(rid, date, RAW), rid)
    snaps = p.snaps_of(recs)
    fin = p.final_of(recs)
    t60 = p.as_of(snaps, pt - timedelta(minutes=60), 10)
    v10 = p.as_of(snaps, pt - timedelta(minutes=p.T10_MIN), p.T10_WINDOW)
    if t60 is None:
        miss["60 分前なし"] += 1
        continue
    if len(t60.odds) < p.MIN_ALIVE:
        miss["60 分前で 8 頭未満"] += 1
        continue
    if v10 is None or v10.at <= t60.at:
        miss["10 分前なし"] += 1
        continue
    if fin is None:
        miss["確定なし"] += 1
        continue
    final = p.alive(fin)
    n_races += 1
    order = sorted(v10.odds.values())
    for n in sorted(set(t60.odds) & set(v10.odds) & set(final)):
        o = v10.odds[n]
        rows.append({"rid": rid, "date": date, "num": n, "o60": t60.odds[n], "ov": o, "of": final[n],
                     "rank": 1 + sum(1 for x in order if x < o), "vmin": (pt - v10.at).total_seconds() / 60})
    if i % 2000 == 0:
        print(f"{i}/{len(races)} {time.time() - t0:.0f}s", flush=True)

fin = {(rid, int(n)): f for rid, n, f in conn.execute("SELECT race_id, horse_number, finish_position FROM entries") if n}
pay = defaultdict(dict)
for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE bet_type IN ('単勝','複勝')"):
    pay[(rid, bt)][str(comb)] = yen or 0
for h in rows:
    f = fin.get((h["rid"], h["num"]))
    h["win"] = int(f == 1)
    h["top3"] = int(isinstance(f, int) and 1 <= f <= 3)
    h["pay_w"] = pay[(h["rid"], "単勝")].get(str(h["num"]), 0)
    h["pay_p"] = pay[(h["rid"], "複勝")].get(str(h["num"]), 0)


def mean_by_bin(col, target):
    n, k = defaultdict(int), defaultdict(float)
    for h in rows:
        b = p.bin_of(h[col])
        n[b] += 1
        k[b] += h[target]
    return {b: k[b] / n[b] for b in n}


for key, col, target in (("ewv", "ov", "win"), ("ewf", "of", "win"), ("etv", "ov", "top3"),
                         ("rwv", "ov", "pay_w"), ("rpv", "ov", "pay_p")):
    r = mean_by_bin(col, target)
    for h in rows:
        h[key] = r[p.bin_of(h[col])]

days = sorted({h["date"] for h in rows})
idx = {d: j for j, d in enumerate(days)}
rng = np.random.default_rng(2431)
W = np.stack([np.bincount(rng.integers(0, len(days), len(days)), minlength=len(days)) for _ in range(2000)]).astype(float)
COLS = ("n", "win", "top3", "ewv", "ewf", "etv", "pay_w", "pay_p", "rwv", "rpv")


def summary(hs):
    if not hs:
        return {"n": 0}
    m = np.zeros((len(days), len(COLS)))
    for h in hs:
        m[idx[h["date"]]] += [1, h["win"], h["top3"], h["ewv"], h["ewf"], h["etv"], h["pay_w"], h["pay_p"], h["rwv"], h["rpv"]]
    t = m.sum(0)
    bs = W @ m

    def ci(a, b):
        with np.errstate(divide="ignore", invalid="ignore"):
            x = bs[:, a] / bs[:, b]
        return [round(float(np.nanquantile(x, 0.025)), 3), round(float(np.nanquantile(x, 0.975)), 3)]
    n = t[0]
    return {"n": int(n), "races": len({h["rid"] for h in hs}), "per_race": round(n / n_races, 3), "wins": int(t[1]),
            "exp_win": round(t[3], 1), "ae_win": round(t[1] / t[3], 3), "ae_win_ci": ci(1, 3), "ae_win_final": round(t[1] / t[4], 3),
            "top3": int(t[2]), "exp_top3": round(t[5], 1), "ae_top3": round(t[2] / t[5], 3), "ae_top3_ci": ci(2, 5),
            "roi_win": round(t[6] / n, 1), "roi_win_ci": [round(v, 1) for v in ci(6, 0)],
            "roi_win_same_odds": round(t[8] / n, 1),
            "roi_place": round(t[7] / n, 1), "roi_place_ci": [round(v, 1) for v in ci(7, 0)], "roi_place_same_odds": round(t[9] / n, 1),
            "median_o60": round(float(np.median([h["o60"] for h in hs])), 1), "median_ov": round(float(np.median([h["ov"] for h in hs])), 1),
            "median_rank": float(np.median([h["rank"] for h in hs]))}


def r(h):
    return h["ov"] / h["o60"]


le23 = [h for h in rows if r(h) <= 2 / 3]
le12 = [h for h in rows if r(h) <= 0.5]
groups = {
    "全馬": rows,
    "≤ 1/4(4 倍以上売れた)": [h for h in rows if r(h) <= 0.25],
    "≤ 1/2(2 倍以上売れた)": le12,
    "≤ 2/3(合わせて)": le23,
    "1/2 < r ≤ 2/3": [h for h in rows if 0.5 < r(h) <= 2 / 3],
    "2/3 < r < 1.5(横ばいに近い)": [h for h in rows if 2 / 3 < r(h) < 1.5],
    "≥ 1.5(売れなかった)": [h for h in rows if r(h) >= 1.5],
}
RANKS = (("1 番人気", 1, 1), ("2〜3 番人気", 2, 3), ("4〜6 番人気", 4, 6), ("7 番人気〜", 7, 99))
res = {"window": [p.LO, p.HI], "races": n_races, "horses": len(rows), "days": len(days), "missing": dict(miss),
       "v_minutes_before_post_median": round(float(np.median([h["vmin"] for h in rows])), 1),
       "groups": {k: summary(v) for k, v in groups.items()},
       "le_two_thirds_by_year": {y: summary([h for h in le23 if h["date"][:4] == y]) for y in ("2020", "2021", "2022", "2023", "2024")},
       "le_two_thirds_by_rank": {name: summary([h for h in le23 if a <= h["rank"] <= b]) for name, a, b in RANKS},
       "le_half_by_rank": {name: summary([h for h in le12 if a <= h["rank"] <= b]) for name, a, b in RANKS},
       "le_two_thirds_by_t10_band": {b: summary([h for h in le23 if p.band_of(h["ov"]) == b]) for b in ("0-5", "5-10", "10-20", "20-50", "50-inf")},
       "sec": round(time.time() - t0)}
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({k: res[k] for k in ("races", "horses", "days", "missing", "v_minutes_before_post_median", "sec")}, ensure_ascii=False))
for k, v in res["groups"].items():
    print(k, json.dumps(v, ensure_ascii=False))
