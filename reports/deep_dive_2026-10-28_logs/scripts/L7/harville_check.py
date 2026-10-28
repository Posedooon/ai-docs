"""L7: 勝率 → 3着内の変換(Harville λ、地方の λ2 0.789・λ3 0.656 と λ=1)が、強い 1 番人気の 3着内を高く見るかを、
中央の市場の確率(確定単勝の 1/オッズを正規化)で確かめる。keiba_hist.db 読み取りのみ、2020-01-01〜2023-09-30、市場とレースの構造だけ。
帯は 1 番人気の q。実際の勝ち・3着内(着順 ≤ 3)と、変換の 3着内の平均を比べる。"""
import json
import sqlite3
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, r"C:/Users/kudou/競馬AI/src")
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402

cal = json.load(open(r"C:/Users/kudou/競馬AI/config/nar_model.json", encoding="utf-8"))["calibration"]
L2, L3 = cal["lam2"], cal["lam3"]
con = sqlite3.connect("file:C:/Users/kudou/競馬AI/keiba_hist.db?mode=ro", uri=True, timeout=5)
runners = defaultdict(list)
for rid, num, odds, fin in con.execute(
        """select e.race_id, e.horse_number, e.win_odds, e.finish_position from entries e join races r using(race_id)
        where r.date between '2020-01-01' and '2023-09-30'"""):
    runners[rid].append((num, odds, fin))
con.close()
bands = [(0.5, 1.01), (0.4, 0.5), (0.3, 0.4), (0.2, 0.3), (0.0, 0.2)]
acc = {b: defaultdict(float) for b in bands}
acc2 = {b: defaultdict(float) for b in bands}  # 2nd favourite
n_used = 0
for rid, rs in runners.items():
    act = [x for x in rs if x[1] and x[1] > 0 and x[2] is not None]
    if len(act) < 5:
        continue
    inv = np.array([1 / x[1] for x in act])
    if inv.sum() < 1.05:
        continue
    q = inv / inv.sum()
    n_used += 1
    order = np.argsort(-q, kind="mergesort")
    fpl = compute_finish_probabilities({str(i): float(v) for i, v in enumerate(q)}, L2, L3)
    fp1 = compute_finish_probabilities({str(i): float(v) for i, v in enumerate(q)}, 1.0, 1.0)
    for rank, store in ((0, acc), (1, acc2)):
        i = int(order[rank])
        qf = float(q[order[0]])
        b = next(bb for bb in bands if bb[0] <= qf < bb[1])
        a = store[b]
        a["n"] += 1
        a["q"] += float(q[i])
        a["win"] += 1.0 if act[i][2] == 1 else 0.0
        a["top3"] += 1.0 if act[i][2] <= 3 else 0.0
        a["t3_lam"] += fpl.top3[str(i)]
        a["t3_l1"] += fp1.top3[str(i)]
print(f"races used {n_used} (JRA 2020-01..2023-09, >=5 runners, sum(1/odds)>=1.05). lam2={L2:.3f} lam3={L3:.3f}")
for label, store in (("1番人気", acc), ("2番人気 (band = 1番人気の q)", acc2)):
    print("==", label)
    for b in bands:
        a = store[b]
        n = a["n"]
        if not n:
            continue
        print(f"  q_fav[{b[0]:.1f},{b[1]:.2f}): n={int(n)} mean_q={a['q']/n:.3f} actual_win={a['win']/n:.3f} "
              f"actual_top3={a['top3']/n:.3f} harville_lam_top3={a['t3_lam']/n:.3f} harville_1_top3={a['t3_l1']/n:.3f} "
              f"gap(lam-actual)={100*(a['t3_lam']-a['top3'])/n:+.1f}pt")
