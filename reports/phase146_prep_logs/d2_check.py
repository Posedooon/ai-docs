"""D 節の補足: 表示の「最低」が、不足分の負担 B(他の的中馬から差し引く)を入れて計算されているかの確認。
0B41 2020 年の O1(中間、各レースの最後の発表)だけ。オッズと複勝票数の合計だけを使い、結果の列は読まない。
式 T で票を逆算し、F 以外の馬 i の最低の組 {i, 票の多い他の 2 頭} の中に計算の払戻が 100 円未満の馬が居る場合
(= B なら i の払戻が差し引かれる場合)に、表示の最低が A(差し引きなし)と B のどちらに合うかを数える。"""
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, r"C:\Users\kudou\競馬AI")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import numpy as np

import place_invert as pi
from scripts.jvodds.o1 import ParseError, parse_o1
from synth_place import pay_sets

files = sorted(glob.glob(os.path.join(r"C:\Users\kudou\競馬AI\data\raw\jravan\odds_ts", "2020*", "*.txt")))
step = max(1, len(files) // 600)
picked = files[::step][:600]
n_race = n_sens_race = 0
cnt = {"both": 0, "A_only": 0, "B_only": 0, "neither": 0}
exact_all = []
for p in picked:
    recs = []
    with open(p, encoding="cp932", errors="replace") as fh:
        for line in fh:
            if "\t" not in line:
                continue
            rec = line.rstrip("\r\n").split("\t", 1)[1]
            if not rec.startswith("O1"):
                continue
            try:
                r = parse_o1(rec)
            except ParseError:
                continue
            if r.data_kind == "1" and r.place_sold and r.n_runners and r.n_runners >= 8:
                recs.append(r)
    if not recs:
        continue
    r = max(recs, key=lambda z: z.announced_at or "")
    d = pi.estimate_place_votes_detail(r.place, r.place_sold, r.n_runners, formula="T", with_range=False)
    if not d["shares"]:
        continue
    n_race += 1
    exact_all.append(d["exact"])
    nums = list(d["shares"].keys())
    x = np.array([d["shares"][k] for k in nums])
    disp_lo = {}
    for num, lo_v, hi_v, _pop in r.place:
        if lo_v.flag == "ok":
            disp_lo[int(num)] = lo_v.value
    order = np.argsort(-x, kind="stable")
    sens = False
    for i in range(len(nums)):
        if x[i] <= 0 or nums[i] not in disp_lo or disp_lo[nums[i]] <= 1.0:
            continue
        others = [j for j in order if j != i][:2]
        hits = [i] + others
        raw = pi.raw_pay(x[hits], x[hits].sum(), 1.0, 3, 0.8, "T")
        if not (raw[1:] < 1.0).any():
            continue
        sens = True
        ya = pay_sets(x, [hits], burden="A")[0][0] / 100
        yb = pay_sets(x, [hits], burden="B")[0][0] / 100
        o = disp_lo[nums[i]]
        a_ok, b_ok = abs(max(ya, 1.0) - o) < 0.05, abs(max(yb, 1.0) - o) < 0.05
        cnt["both" if a_ok and b_ok else "A_only" if a_ok else "B_only" if b_ok else "neither"] += 1
    n_sens_race += sens
print(f"8 頭以上 {n_race} レース(表示の再現率の平均 {np.mean(exact_all):.4f})。最低の組に 100 円未満の馬が入る馬が居るレース {n_sens_race}")
print("その馬の表示の最低が合う方:", cnt)
