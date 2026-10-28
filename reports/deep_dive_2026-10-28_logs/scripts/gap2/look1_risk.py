"""look 1(2026-10-28〜12-27 の 61 日)で除外 > 20% / > 15% になる見込みの粗い試算(推測の模型)。
模型: 1 日あたりの朝の予想 r = 39.5R(10/16〜25 の 395R/10 日、nar_predict の要約)。
通信の不調(10 分以上、地方の開催時間帯)の日の確率 p。その日は phase132 の DAY_STOP で残りを失い、失う割合 f = 0.87(10/25 88%・10/27 86% の反実仮想)。
基礎の除外 b = odds_missing 4/388。日ごとに独立と置く(実際は 10/25〜27 に固まっており、独立は楽観側)。"""
import numpy as np
from scipy.stats import binom

D, r, f, b = 61, 39.5, 0.87, 4 / 388
print(f"基礎の除外 b={b:.4f}")
for p in (2 / 18, 0.15, 0.20, 0.25, 0.30):
    x20 = int(np.floor((0.20 - b) * D / f)) + 1  # この日数以上で 20% 超
    x15 = int(np.floor((0.15 - b) * D / f)) + 1
    exp_share = b + p * f
    p20 = binom.sf(x20 - 1, D, p)
    p15 = binom.sf(x15 - 1, D, p)
    # 2 開催日以内に 2 回(phase132 の ALL_STOP に上がる)が 1 回でも起きる確率(シミュレーション)
    rng = np.random.default_rng(0)
    sims = rng.random((20000, D)) < p
    esc = 0
    for s in sims:
        days = np.flatnonzero(s)
        if len(days) >= 2 and np.any(np.diff(days) <= 2):
            esc += 1
    print(f"p={p:.3f}: 期待の除外 {exp_share:.3f}、20% 超に要る日数 ≥{x20}(P={p20:.3f})、15% 超 ≥{x15}(P={p15:.3f})、ALL_STOP への格上げが起きる P={esc / len(sims):.3f}")

# 反実仮想: 10/16〜25 を phase132 の規則で動かしていたら
lost_1018 = 1   # 再起動の空白(17:31〜17:56)で窓を過ぎた 1R。pause の残りは clear_preboot_locks(6f9b10b)で消える
lost_1025 = 37  # 13:25 以降の 37R
odds_missing = 4
print(f"反実仮想 10/16〜25: ({lost_1018}+{lost_1025}+{odds_missing})/388 = {(lost_1018 + lost_1025 + odds_missing) / 388:.3f}")
# 10/26・27 を足す(母数は朝の予想の件数。races 表の件数は DB を開けないので確認できない)
print(f"反実仮想 10/16〜27: ({lost_1018 + lost_1025 + odds_missing}+0+51)/(388+36+59) = {(lost_1018 + lost_1025 + odds_missing + 51) / (388 + 36 + 59):.3f}")
# 実際(古い規則)の 10/16〜25
print(f"実際 10/16〜25: 19/388 = {19 / 388:.4f}、no_snapshot 15/388 = {15 / 388:.4f}、うち 10/18 8・10/25 7")
