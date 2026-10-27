"""phase140 地方の3着内を直接学ぶモデル(影)。reports/phase140_nar_top3_direct_design.md 2 章。

勝率のモデル(nar_v1 と同じ条件付きロジット)の強さ s と、レースの中の位置・頭数から、3着内の 0/1 をロジスティック回帰で直接学ぶ。
出力はレースごとに定数 c を二分法で決め、Σ max(勝率, min(0.999, σ(z + c))) = 3 にそろえる(下限・上限を含めたまま単調)。
運用(nar_predict・live_launcher)とサイト(build_site・site_*)からは import しない(テストで確かめる)。
"""
from __future__ import annotations

import numpy as np

from keiba_ai.nar_model import FEATURES

CAP = 0.999
TOTAL = 3.0
MIN_RUNNERS = 4  # 3 頭以下は評価から除く(設計 2 章)
RAW = ("finish_mean5", "time_z_mean3", "no_history", "outside_db")
NAMES = ("s_centered", "s_rank", "s_gap3", "log_n", "s_centered_x_log_n", "s_gap3_x_log_n") + RAW
_RAW_IDX = [FEATURES.index(n) for n in RAW]


def rank_norm(s: np.ndarray) -> np.ndarray:
    """レース内の s の順位(高い方が 0、低い方が 1)。同じ値は平均の順位。(順位 − 1)/(頭数 − 1)。"""
    s = np.asarray(s, dtype=float)
    n = len(s)
    order = np.argsort(-s, kind="mergesort")
    ranks = np.empty(n)
    ranks[order] = np.arange(n, dtype=float)
    for v in np.unique(s):  # 同じ値は平均の順位
        m = s == v
        if m.sum() > 1:
            ranks[m] = ranks[m].mean()
    return ranks / (n - 1) if n > 1 else np.zeros(n)


def race_features(s: np.ndarray, X: np.ndarray) -> np.ndarray:
    """1 レース分の説明変数(頭数 × 10、並びは NAMES)。X は FEATURES の並び。"""
    s = np.asarray(s, dtype=float)
    X = np.asarray(X, dtype=float)
    if X.shape[1] != len(FEATURES):
        raise ValueError(f"X の列数 {X.shape[1]} が FEATURES({len(FEATURES)})と合いません")
    n = len(s)
    if n < MIN_RUNNERS:
        raise ValueError("3 頭以下のレースは対象外")
    sc = s - s.mean()
    gap3 = s - np.sort(s)[::-1][2]
    ln = np.full(n, np.log(n))
    return np.column_stack([sc, rank_norm(s), gap3, ln, sc * ln, gap3 * ln, X[:, _RAW_IDX]])


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.tanh(0.5 * x))


def normalize(z: np.ndarray, win: np.ndarray, total: float = TOTAL, cap: float = CAP, iters: int = 200) -> np.ndarray:
    """Σ max(win, min(cap, σ(z + c))) = total となる c を二分法で求めて、その値を返す(4 頭以上)。"""
    z, win = np.asarray(z, dtype=float), np.asarray(win, dtype=float)
    if len(z) < MIN_RUNNERS:
        raise ValueError("3 頭以下のレースは対象外")

    def f(c):
        return np.maximum(win, np.minimum(cap, _sigmoid(z + c)))

    lo, hi = -60.0, 60.0
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        if f(mid).sum() < total:
            lo = mid
        else:
            hi = mid
    return f(0.5 * (lo + hi))


def fit_logistic(F: np.ndarray, y: np.ndarray, l2: float) -> dict:
    """標準化した説明変数のロジスティック回帰。損失 = 平均の対数損失 + l2·‖w‖²(切片は罰しない)。"""
    from scipy.optimize import minimize

    F, y = np.asarray(F, dtype=float), np.asarray(y, dtype=float)
    mean = F.mean(axis=0)
    std = F.std(axis=0)
    std[std < 1e-9] = 1.0
    Z = (F - mean) / std
    n, k = Z.shape

    def loss(w):
        b, coef = w[0], w[1:]
        t = b + Z @ coef
        ll = np.logaddexp(0.0, t) - y * t
        p = _sigmoid(t)
        g_t = (p - y) / n
        grad = np.concatenate([[g_t.sum()], Z.T @ g_t + 2 * l2 * coef])
        return ll.mean() + l2 * coef @ coef, grad

    res = minimize(loss, np.zeros(k + 1), jac=True, method="L-BFGS-B", options={"maxiter": 2000})
    return {"intercept": float(res.x[0]), "coef": res.x[1:].tolist(), "mean": mean.tolist(), "std": std.tolist(),
            "names": list(NAMES), "l2": float(l2), "converged": bool(res.success), "n": int(n)}


def logits(F: np.ndarray, model: dict) -> np.ndarray:
    if list(model["names"]) != list(NAMES):
        raise ValueError("説明変数の並びが保存したモデルと合いません")
    Z = (np.asarray(F, dtype=float) - np.array(model["mean"])) / np.array(model["std"])
    return model["intercept"] + Z @ np.array(model["coef"])


def top3(s: np.ndarray, X: np.ndarray, win: np.ndarray, model: dict) -> np.ndarray:
    """1 レース分の3着内率(4 頭以上)。win は勝率(下限)。"""
    return normalize(logits(race_features(s, X), model), win)
