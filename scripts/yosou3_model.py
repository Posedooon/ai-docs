"""phase268 予想3 のモデルの部品(設計 reports/phase268_central_yosou3_design.md 1.5・1.6)。DB を開かない。

- 市場の見込み(画面の「人気から」): 3着内の 0/1 を market_d.market_cols(log q のスプライン + log q × 頭数 + log q × ダート)の
  ロジスティックで当てはめ、レースの中で合計 min(3, 頭数) になるようロジットをずらす(race_shift)。
- 予想3: 市場の見込みのロジットを出発点に木を 1 本ずつ足す(phase191 の B 型を馬ごとの 2 値に替えた形。p = σ(s)、g = y − p、
  h = p(1 − p)、目的 g/h・重み h の二乗誤差の木を 1 本(Newton の 1 歩)、ν を掛けて足す)。最後に race_shift。
- 格子は 6 通り(葉の数 15・31 × 葉の最小 200・400・800)、l2 1.0、ν 0.1、最大 400 本、50 本改善なしで止める、乱数 0。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import market_d as md  # noqa: E402

SEED = 0
NU, ROUNDS, PATIENCE, L2 = 0.1, 400, 50, 1.0
GRID = tuple({"max_leaf_nodes": a, "min_samples_leaf": b} for a in (15, 31) for b in (200, 400, 800))
CONTEXT_PARAMS = {"max_leaf_nodes": 31, "min_samples_leaf": 400}  # 比べる相手「新しい材料なしの木」(格子の真ん中に固定)
LABEL_PT = 5.0  # 予想3 − 市場の見込み が +5pt 以上 = 人気より来そう、−5pt 以下 = 人気より来にくい
EPS = 1e-12
TOP = 3.0


def sigmoid(z: np.ndarray) -> np.ndarray:
    z = np.asarray(z, dtype=float)
    out = np.empty_like(z)
    pos = z >= 0
    out[pos] = 1.0 / (1.0 + np.exp(-z[pos]))
    e = np.exp(z[~pos])
    out[~pos] = e / (1.0 + e)
    return out


def logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(np.asarray(p, dtype=float), 1e-9, 1 - 1e-9)
    return np.log(p / (1.0 - p))


def binary_ll(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    p = np.clip(p, EPS, 1 - EPS)
    return -(y * np.log(p) + (1.0 - y) * np.log(1.0 - p))


# ---- 行の束 --------------------------------------------------------------------------------------
def stack(races: list[dict]) -> dict:
    """race_arrays の並び → 馬ごとの X・y と、レースの番号 gid・合計 totals = min(3, 頭数)・日付。"""
    if not races:
        raise ValueError("レースが無い")
    n = np.array([len(r["nums"]) for r in races])
    return {"X": np.vstack([r["X"] for r in races]), "y": np.concatenate([r["y"] for r in races]),
            "place": np.concatenate([r["place"] for r in races]), "logq": np.concatenate([r["logq"] for r in races]),
            "gid": np.repeat(np.arange(len(races)), n), "totals": np.minimum(TOP, n).astype(float), "n": n,
            "n_alive": np.array([r["n_alive"] for r in races], dtype=float), "dirt": np.array([r["dirt"] for r in races], dtype=float),
            "dates": [r["date"] for r in races], "rids": [r["rid"] for r in races]}


def race_shift(z: np.ndarray, gid: np.ndarray, totals: np.ndarray, iters: int = 60) -> np.ndarray:
    """レースごとに Σ σ(z + c) = totals となる c を足したロジット(Newton 法)。"""
    R = len(totals)
    c = np.zeros(R)
    for _ in range(iters):
        p = sigmoid(z + c[gid])
        s = np.bincount(gid, weights=p, minlength=R)
        d = np.bincount(gid, weights=p * (1.0 - p), minlength=R)
        step = (s - totals) / np.maximum(d, 1e-9)
        c -= np.clip(step, -5.0, 5.0)
        if np.abs(step).max() < 1e-10:
            break
    return z + c[gid]


# ---- 市場の見込み ---------------------------------------------------------------------------------
def market_design(st: dict, knots: np.ndarray) -> np.ndarray:
    """馬ごとの market_cols(頭数はその時点で生きている馬の数、ダートはレースの値)。"""
    n = st["n_alive"][st["gid"]]
    dirt = st["dirt"][st["gid"]]
    base = md.rcs_basis(st["logq"], knots)
    if (st["logq"] > 1e-12).any() or (np.asarray(knots) >= 0).any():
        raise ValueError("log q の尺度でない")
    return np.hstack([base, (st["logq"] * n)[:, None], (st["logq"] * dirt)[:, None]])


def fit_market(Xm: np.ndarray, y: np.ndarray) -> dict:
    from sklearn.linear_model import LogisticRegression

    lr = LogisticRegression(C=1e4, max_iter=5000, tol=1e-10)
    lr.fit(Xm, y.astype(int))
    return {"coef": [float(v) for v in lr.coef_.ravel()], "intercept": float(lr.intercept_[0])}


def market_logit(Xm: np.ndarray, m: dict) -> np.ndarray:
    return Xm @ np.asarray(m["coef"], dtype=float) + float(m["intercept"])


def base_logit(st: dict, knots: np.ndarray, m: dict) -> np.ndarray:
    """市場の見込みのロジット(レースの中で合計 3 にずらした後)。木の出発点。"""
    return race_shift(market_logit(market_design(st, knots), m), st["gid"], st["totals"])


# ---- 木 ----------------------------------------------------------------------------------------------
def _reg(params: dict):
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(loss="squared_error", learning_rate=1.0, max_iter=1, l2_regularization=L2,
                                         early_stopping=False, random_state=SEED, **params)


def fit_trees(X: np.ndarray, y: np.ndarray, s0: np.ndarray, params: dict, rounds: int, nu: float = NU,
              val: dict | None = None, patience: int = PATIENCE) -> tuple[list, dict]:
    """木を 1 本ずつ足す。val = {"X", "y", "s0", "gid", "totals"} を渡すと、検証の(合計 3 にそろえた後の)対数損失で止め、
    一番よかった本数までの木を返す。val が無ければ rounds 本ちょうど。全部欠けの列は当てはめの間だけ 0 で埋める
    (sklearn の区切りが落ちるため。定数の列では木は分かれないので、予測の値は変わらない)。"""
    allnan = np.isnan(X).all(axis=0)
    if allnan.any():
        X = X.copy()
        X[:, allnan] = 0.0
    f = np.zeros(len(X))
    fv =np.zeros(len(val["X"])) if val is not None else None
    trees, curve = [], []
    if val is not None:
        curve.append(float(binary_ll(sigmoid(race_shift(val["s0"], val["gid"], val["totals"])), val["y"]).mean()))
    best_k, best_ll, since = 0, (curve[0] if curve else None), 0
    for m in range(1, rounds + 1):
        p = sigmoid(s0 + f)
        g = y - p
        h = np.clip(p * (1.0 - p), 1e-6, None)
        reg = _reg(params)
        reg.fit(X, g / h, sample_weight=h)
        f += nu * reg.predict(X)
        trees.append(reg)
        if val is None:
            continue
        fv += nu * reg.predict(val["X"])
        ll = float(binary_ll(sigmoid(race_shift(val["s0"] + fv, val["gid"], val["totals"])), val["y"]).mean())
        curve.append(ll)
        if ll < best_ll - 1e-7:
            best_k, best_ll, since = m, ll, 0
        else:
            since += 1
            if since >= patience:
                break
    if val is None:
        return trees, {"rounds": len(trees)}
    return trees[:best_k], {"rounds_run": len(trees), "best_rounds": best_k, "val_ll": round(best_ll, 7),
                            "val_ll_market": round(curve[0], 7), "curve_every10": [round(v, 7) for v in curve[::10]]}


def tree_sum(trees: list, X: np.ndarray, nu: float = NU) -> np.ndarray:
    f = np.zeros(len(X))
    for t in trees:
        f += nu * t.predict(X)
    return f


def predict(st: dict, s0: np.ndarray, trees: list, nu: float = NU) -> np.ndarray:
    """予想3 の 3着内の見込み(合計 3 にそろえた後)。trees が空なら市場の見込み。"""
    return sigmoid(race_shift(s0 + tree_sum(trees, st["X"], nu), st["gid"], st["totals"]))


def labels(p: np.ndarray, p_mkt: np.ndarray, pt: float = LABEL_PT) -> np.ndarray:
    """+1 = 人気より来そう、−1 = 人気より来にくい、0 = 人気どおり(差 ±pt ポイント)。"""
    d = (np.asarray(p) - np.asarray(p_mkt)) * 100.0
    return np.where(d >= pt - 1e-9, 1, np.where(d <= -pt + 1e-9, -1, 0))


# ---- 書き出し(当日は numpy で辿る) --------------------------------------------------------------------
def export_trees(trees: list) -> list[dict]:
    import phase206_nar_tree_display as p206  # 呼ぶだけ(地方の書き出しの関数。config は書かない)

    return [p206.export_tree(t) for t in trees]


def json_tree_sum(art: dict, X: np.ndarray) -> np.ndarray:
    """書き出した木(site_nar_value の形)の和 ν × Σ(baseline + 葉)。"""
    import site_nar_value as snv  # 呼ぶだけ

    trees = art.get("_trees") or [snv._np_tree(t) for t in art["trees"]]
    f = np.zeros(len(X))
    for t in trees:
        f += float(art["nu"]) * snv.tree_predict(t, X)
    return f
