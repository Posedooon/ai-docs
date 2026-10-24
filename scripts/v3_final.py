"""v3 の最終の参考の評価の計算(reports/phase103_v3_going_design.md 9章)。データの読み込みと守りは train_v3.py。

- 主指標: レースごとの勝ち馬の対数損失の差(v3 full − v2)。θ = −d(正 = v3 が良い)。開催日ブロックのブートストラップ。
- 軸1 だけを書く。軸2 は M 未設定のため判定不可。
"""

from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

N_BOOT = 10_000
SEED = 0
N_FOLDS = 5  # 市場 + モデルの交差当てはめ(開催日の連続ブロック)
BANDS = ((0.0, 0.05, "5%未満"), (0.05, 0.20, "5〜20%"), (0.20, 1.01, "20%以上"))
EPS = 1e-12


def win_ll(p: np.ndarray, w: int) -> float:
    return -math.log(max(float(p[w]), EPS))


def boot_ratio(num, den, dates, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """sum(num) / sum(den) と、開催日を単位に復元抽出した分位点の両側 95% 区間。"""
    num, den = np.asarray(num, float), np.asarray(den, float)
    keys = sorted(set(dates))
    idx = {d: i for i, d in enumerate(keys)}
    s, n = np.zeros(len(keys)), np.zeros(len(keys))
    for x, c, d in zip(num, den, dates):
        s[idx[d]] += x
        n[idx[d]] += c
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(keys), size=(n_boot, len(keys)))
    est = s[pick].sum(axis=1) / n[pick].sum(axis=1)
    lo, hi = np.quantile(est, [0.025, 0.975])
    return {"point": float(s.sum() / n.sum()), "lo": float(lo), "hi": float(hi), "races": int(len(num)), "days": len(keys)}


def axis1(theta: dict) -> str:
    """θ(正 = 良い)の区間から軸1 の言葉。境界が 0 ちょうどは区別できない側(research_policy 5章)。"""
    if theta["lo"] > 0:
        return "0 より良いと区別できる"
    if theta["hi"] < 0:
        return "0 より悪いと区別できる"
    return "0 と区別できない"


def negate(r: dict) -> dict:
    return {**r, "point": -r["point"], "lo": -r["hi"], "hi": -r["lo"]}


def oof_calibration(rows, fit, n_blocks: int = 4) -> dict:
    """train_v2 の _calibrate と同じ手順: 拡大窓の OOF、最後のブロックで τ、τ の後の OOF 全体で λ2・λ3。"""
    from keiba_ai.train_v2 import _blocks, _calibrate

    blocks = _blocks(rows, n_blocks)
    oof_by_block, oof = {}, []
    for k in range(1, n_blocks):
        model = fit([r for b in blocks[:k] for r in b])
        preds = [(r, dict(zip(r.keys, model.win_probabilities(r.X).tolist()))) for r in blocks[k]]
        oof_by_block[k] = preds
        oof.extend(preds)
    calib = _calibrate(oof_by_block[n_blocks - 1], oof)
    calib["blocks"] = [[b[0].date, b[-1].date, len(b)] for b in blocks]
    return calib


def date_folds(dates, k: int = N_FOLDS) -> dict:
    keys = sorted(set(dates))
    return {d: min(k - 1, i * k // len(keys)) for i, d in enumerate(keys)}


def mix_probs(logq: np.ndarray, logp: np.ndarray, a: float, b: float) -> np.ndarray:
    s = a * logq + b * logp
    e = np.exp(s - s.max())
    return e / e.sum()


def fit_mix(cases) -> tuple[float, float]:
    """cases = [(logq, logp, 勝ち馬の位置)]。p ∝ q^a · p^b の a・b を勝ち馬の対数尤度で当てはめる。"""
    from scipy.optimize import minimize

    def nll(v):
        return sum(win_ll(mix_probs(lq, lp, v[0], v[1]), w) for lq, lp, w in cases)

    res = minimize(nll, x0=np.array([1.0, 0.0]), method="L-BFGS-B")
    return float(res.x[0]), float(res.x[1])


def crossfit_mix(cases, dates, k: int = N_FOLDS) -> tuple[list[np.ndarray], list]:
    """開催日の連続 k ブロックで交差当てはめ。各レースの確率は自分を含まないブロックで当てはめた a・b で作る。"""
    fold = date_folds(dates, k)
    out: list[np.ndarray | None] = [None] * len(cases)
    params = []
    for f in range(k):
        a, b = fit_mix([c for c, d in zip(cases, dates) if fold[d] != f])
        params.append([a, b])
        for i, (c, d) in enumerate(zip(cases, dates)):
            if fold[d] == f:
                out[i] = mix_probs(c[0], c[1], a, b)
    return out, params


def place_ll(p: np.ndarray, top3: np.ndarray, lam2: float, lam3: float) -> tuple[float, int]:
    """3着内の 0/1 の対数損失の合計と頭数(Harville + λ)。"""
    from keiba_ai.probabilities import compute_finish_probabilities

    fp = compute_finish_probabilities({i: float(x) for i, x in enumerate(p)}, lam2, lam3)
    t = fp.top3 if fp.top3 is not None else fp.top2
    q = np.clip(np.array([t[i] for i in range(len(p))]), EPS, 1 - EPS)
    return float(-(top3 * np.log(q) + (1 - top3) * np.log(1 - q)).sum()), len(p)


def bands(probs_list, winners) -> dict:
    """勝率の帯ごとの実績 ÷ 予測。"""
    acc = defaultdict(lambda: [0.0, 0])
    for p, w in zip(probs_list, winners):
        for i, x in enumerate(p):
            for lo, hi, name in BANDS:
                if lo <= x < hi:
                    acc[name][0] += float(x)
                    acc[name][1] += int(i == w)
    return {name: {"predicted": acc[name][0], "wins": acc[name][1],
                   "ratio": acc[name][1] / acc[name][0] if acc[name][0] else None} for _, _, name in BANDS}
