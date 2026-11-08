"""中央 2020〜2024(phase184 と同じ窓・使用済み): 単勝オッズの 60 分前 → 見える最後(V)の動きと着順(記述、読むだけ)。

V = 発走 2 分前の時点の最新の中間オッズ(phase184 と同じ。実際は 6 分前ごろ)。60 分前 = 発走 60 分前の時点の最新の中間(70 分前より古ければ欠け)。
群はばんえいの確かめ(11/08 台帳)と同じ「V ÷ 60 分前 ≤ 1/4(4 倍以上売れた)」と、直前の急落の物差し「≤ 2/3」。
見込み = 窓の全馬で、その時点の単勝オッズの帯の勝率・3着内率(phase184 の帯)。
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
OUT = Path(__file__).with_name("t60_move_out.json")
t0 = time.time()

conn = load_window(p.LO, p.HI)
post = json.loads(POST.read_text(encoding="utf-8"))["races"]
races = conn.execute("SELECT race_id, date, surface FROM races WHERE date BETWEEN ? AND ? ORDER BY race_id", (p.LO, p.HI)).fetchall()
if len(sys.argv) > 1:  # 試しの件数
    races = races[: int(sys.argv[1])]
    OUT = OUT.with_name("t60_move_smoke.json")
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
    v = p.as_of(snaps, pt - timedelta(minutes=2))
    if t60 is None:
        miss["60 分前なし"] += 1
        continue
    if len(t60.odds) < p.MIN_ALIVE:
        miss["60 分前で 8 頭未満"] += 1
        continue
    if v is None or v.at <= t60.at:
        miss["見える最後なし"] += 1
        continue
    if fin is None:
        miss["確定なし"] += 1
        continue
    final = p.alive(fin)
    n_races += 1
    for n in sorted(set(t60.odds) & set(v.odds) & set(final)):
        rows.append({"rid": rid, "date": date, "num": n, "o60": t60.odds[n], "ov": v.odds[n], "of": final[n],
                     "vmin": (pt - v.at).total_seconds() / 60})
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


def rate(col, target):
    n, k = defaultdict(int), defaultdict(int)
    for h in rows:
        b = p.bin_of(h[col])
        n[b] += 1
        k[b] += h[target]
    return {b: k[b] / n[b] for b in n}


for key, col, target in (("ew60", "o60", "win"), ("ewv", "ov", "win"), ("ewf", "of", "win"), ("etv", "ov", "top3"), ("etf", "of", "top3")):
    r = rate(col, target)
    for h in rows:
        h[key] = r[p.bin_of(h[col])]

days = sorted({h["date"] for h in rows})
idx = {d: j for j, d in enumerate(days)}
rng = np.random.default_rng(243)
W = np.stack([np.bincount(rng.integers(0, len(days), len(days)), minlength=len(days)) for _ in range(2000)]).astype(float)
COLS = ("n", "win", "top3", "ew60", "ewv", "ewf", "etv", "etf", "pay_w", "pay_p")


def summary(hs):
    if not hs:
        return {"n": 0}
    m = np.zeros((len(days), len(COLS)))
    for h in hs:
        m[idx[h["date"]]] += [1, h["win"], h["top3"], h["ew60"], h["ewv"], h["ewf"], h["etv"], h["etf"], h["pay_w"], h["pay_p"]]
    t = m.sum(0)
    bs = W @ m

    def ci(a, b, s=1.0):
        with np.errstate(divide="ignore", invalid="ignore"):
            x = bs[:, a] / bs[:, b] * s
        return [round(float(np.nanquantile(x, 0.025)), 3), round(float(np.nanquantile(x, 0.975)), 3)]
    n = t[0]
    return {"n": int(n), "races": len({h["rid"] for h in hs}), "wins": int(t[1]), "win_rate": round(t[1] / n, 4),
            "exp_win_v": round(t[4], 1), "ae_win_v": round(t[1] / t[4], 3), "ae_win_v_ci": ci(1, 4),
            "ae_win_f": round(t[1] / t[5], 3), "ae_win_f_ci": ci(1, 5),
            "top3": int(t[2]), "top3_rate": round(t[2] / n, 4), "exp_top3_v": round(t[6], 1), "ae_top3_v": round(t[2] / t[6], 3),
            "ae_top3_v_ci": ci(2, 6), "ae_top3_f": round(t[2] / t[7], 3),
            "roi_win": round(t[8] / n, 1), "roi_win_ci": ci(8, 0), "roi_win_ex_top": round((t[8] - max(h["pay_w"] for h in hs)) / max(n - 1, 1), 1),
            "roi_place": round(t[9] / n, 1), "roi_place_ci": ci(9, 0),
            "median_o60": round(float(np.median([h["o60"] for h in hs])), 1), "median_ov": round(float(np.median([h["ov"] for h in hs])), 1),
            "median_of": round(float(np.median([h["of"] for h in hs])), 1)}


def ratio(h, a, b):
    return h[b] / h[a]


groups = {
    "全馬": rows,
    "V/60 ≤ 1/4(4 倍以上売れた)": [h for h in rows if ratio(h, "o60", "ov") <= 0.25],
    "V/60 ≤ 1/2(2 倍以上売れた)": [h for h in rows if ratio(h, "o60", "ov") <= 0.5],
    "1/4 < V/60 ≤ 2/3": [h for h in rows if 0.25 < ratio(h, "o60", "ov") <= 2 / 3],
    "V/60 ≤ 2/3(合わせて)": [h for h in rows if ratio(h, "o60", "ov") <= 2 / 3],
    "2/3 < V/60 < 1.5(横ばいに近い)": [h for h in rows if 2 / 3 < ratio(h, "o60", "ov") < 1.5],
    "V/60 ≥ 4(4 倍以上売れなかった)": [h for h in rows if ratio(h, "o60", "ov") >= 4],
    "参考 確定/60 ≤ 1/4(締切の後まで)": [h for h in rows if ratio(h, "o60", "of") <= 0.25],
}
res = {"window": [p.LO, p.HI], "races": n_races, "horses": len(rows), "days": len(days), "missing": dict(miss),
       "v_minutes_before_post_median": round(float(np.median([h["vmin"] for h in rows])), 1),
       "groups": {k: summary(v) for k, v in groups.items()},
       "by_year_le_two_thirds": {y: summary([h for h in groups["V/60 ≤ 2/3(合わせて)"] if h["date"][:4] == y])
                                 for y in ("2020", "2021", "2022", "2023", "2024")},
       "by_o60_band_le_two_thirds": {b: summary([h for h in groups["V/60 ≤ 2/3(合わせて)"] if p.band_of(h["o60"]) == b])
                                     for b in ("0-5", "5-10", "10-20", "20-50", "50-inf")},
       "by_o60_band_le_half": {b: summary([h for h in groups["V/60 ≤ 1/2(2 倍以上売れた)"] if p.band_of(h["o60"]) == b])
                               for b in ("0-5", "5-10", "10-20", "20-50", "50-inf")},
       "sec": round(time.time() - t0)}
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({k: res[k] for k in ("races", "horses", "days", "missing", "v_minutes_before_post_median", "sec")}, ensure_ascii=False))
for k, v in res["groups"].items():
    print(k, json.dumps(v, ensure_ascii=False))
