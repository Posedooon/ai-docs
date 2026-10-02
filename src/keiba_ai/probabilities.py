"""勝率・連対率・3着内率の一括計算と整合性チェック (reports/phase3b_design.md 2節、
phase4_model_design.md 6.1節)。

着順モデル(Lo–Bacon-Shone 型の一般化Harville):
    P(a,b,c) = p_a · q_b/(1−q_a) · r_c/(1−r_a−r_b)
    q = p^λ2 の正規化、r = p^λ3 の正規化。λ2=λ3=1 で従来のHarvilleと一致。
Harvilleは人気馬の2・3着確率を過大評価しやすいため、λ2・λ3 を訓練期間のOOFで推定して補正する。
3着までの同時分布 P[a,b,c] を numpy で一度だけ計算し、連対率・3着内率・各券種の確率を集計する。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

TOLERANCE = 1e-6
_EPS = 1e-12


class ProbabilityCheckError(ValueError):
    """確率の整合性チェック違反(出力してはいけない状態)。"""


@dataclass(frozen=True)
class FinishProbabilities:
    win: dict[str, float]
    top2: dict[str, float]
    top3: dict[str, float] | None  # 頭数2以下では None(3着が存在しない)
    keys: tuple[str, ...] = field(default=(), compare=False)
    pair: np.ndarray | None = field(default=None, compare=False, repr=False)  # P(a 1着, b 2着)
    triple: np.ndarray | None = field(default=None, compare=False, repr=False)  # P(a,b,c)
    lam2: float = 1.0
    lam3: float = 1.0

    @property
    def head_count(self) -> int:
        return len(self.win)

    def place_bet_probability(self, key: str) -> float:
        """複勝の的中確率(7頭以下は2着まで、8頭以上は3着まで。R4)。"""
        if self.head_count <= 7 or self.top3 is None:
            return self.top2[key]
        return self.top3[key]

    def index(self, key: str) -> int:
        return self.keys.index(key)


def _normalized_power(p: np.ndarray, lam: float) -> np.ndarray:
    x = np.power(np.clip(p, _EPS, None), lam)
    return x / x.sum()


def compute_finish_probabilities(win_probs: dict[str, float], lam2: float = 1.0, lam3: float = 1.0) -> FinishProbabilities:
    keys = tuple(win_probs)
    p = np.array([win_probs[k] for k in keys], dtype=float)
    n = len(keys)
    if n == 0:
        return FinishProbabilities({}, {}, None, keys)
    if n == 1:
        return FinishProbabilities(dict(win_probs), {keys[0]: 1.0}, None, keys)
    q = _normalized_power(p, lam2)
    pair = p[:, None] * q[None, :] / np.clip(1.0 - q[:, None], _EPS, None)
    np.fill_diagonal(pair, 0.0)
    top2 = p + pair.sum(axis=0)
    triple = None
    top3 = None
    if n >= 3:
        r = _normalized_power(p, lam3)
        denom = np.clip(1.0 - r[:, None] - r[None, :], _EPS, None)  # (a,b)
        triple = pair[:, :, None] * r[None, None, :] / denom[:, :, None]
        idx = np.arange(n)
        triple[idx, :, idx] = 0.0  # c == a
        triple[:, idx, idx] = 0.0  # c == b
        triple[idx, idx, :] = 0.0  # a == b
        top3 = top2 + triple.sum(axis=(0, 1))
    return FinishProbabilities(
        win=dict(win_probs),
        top2=dict(zip(keys, top2.tolist())),
        top3=dict(zip(keys, top3.tolist())) if top3 is not None else None,
        keys=keys, pair=pair, triple=triple, lam2=lam2, lam3=lam3,
    )


def check_finish_probabilities(fp: FinishProbabilities) -> list[str]:
    """違反内容のリストを返す(空なら整合)。"""
    errors: list[str] = []
    n = fp.head_count
    if n == 0:
        return ["出走馬がいません"]
    for key, p1 in fp.win.items():
        p2 = fp.top2[key]
        p3 = fp.top3[key] if fp.top3 is not None else None
        values = [p1, p2] + ([p3] if p3 is not None else [])
        if any(not math.isfinite(v) for v in values):
            errors.append(f"{key}: NaN/inf を含む")
            continue
        if not (-TOLERANCE <= p1 <= p2 + TOLERANCE <= 1 + 2 * TOLERANCE):
            errors.append(f"{key}: 0 ≤ 勝率 ≤ 連対率 ≤ 1 に違反 ({p1:.6f}, {p2:.6f})")
        if p3 is not None and not (p2 - TOLERANCE <= p3 <= 1 + TOLERANCE):
            errors.append(f"{key}: 連対率 ≤ 3着内率 ≤ 1 に違反 ({p2:.6f}, {p3:.6f})")
    if abs(sum(fp.win.values()) - 1.0) > TOLERANCE:
        errors.append(f"勝率の合計 {sum(fp.win.values()):.6f} ≠ 1")
    if n >= 2 and abs(sum(fp.top2.values()) - 2.0) > TOLERANCE:
        errors.append(f"連対率の合計 {sum(fp.top2.values()):.6f} ≠ 2")
    if fp.top3 is not None and abs(sum(fp.top3.values()) - 3.0) > TOLERANCE:
        errors.append(f"3着内率の合計 {sum(fp.top3.values()):.6f} ≠ 3")
    return errors


def validate_finish_probabilities(fp: FinishProbabilities) -> None:
    errors = check_finish_probabilities(fp)
    if errors:
        raise ProbabilityCheckError("; ".join(errors))


def summary_text(fp: FinishProbabilities) -> str:
    parts = [f"Σ勝率={sum(fp.win.values()):.3f}", f"Σ連対率={sum(fp.top2.values()):.3f}"]
    if fp.top3 is not None:
        parts.append(f"Σ3着内率={sum(fp.top3.values()):.3f}")
    if fp.lam2 != 1.0 or fp.lam3 != 1.0:
        parts.append(f"2・3着補正 λ2={fp.lam2:.2f}, λ3={fp.lam3:.2f}")
    return ", ".join(parts)


def fit_place_lambdas(races: list[tuple[dict[str, float], list[str]]]) -> tuple[float, float]:
    """λ2・λ3 を、実際の2着・3着の条件付き尤度の最大化で推定する(上位確定後の条件付き)。

    races: (勝率dict, [1着, 2着, 3着の馬キー]) のリスト。
    """
    from scipy.optimize import minimize_scalar

    def nll(lam: float, stage: int) -> float:
        total = 0.0
        for probs, top in races:
            if len(top) <= stage:
                continue
            keys = list(probs)
            p = np.array([probs[k] for k in keys])
            w = _normalized_power(p, lam)
            removed = [keys.index(k) for k in top[:stage]]
            target = keys.index(top[stage])
            total -= math.log(max(w[target], _EPS)) - math.log(max(1.0 - w[removed].sum(), _EPS))
        return total

    lam2 = minimize_scalar(lambda x: nll(x, 1), bounds=(0.2, 1.5), method="bounded").x
    lam3 = minimize_scalar(lambda x: nll(x, 2), bounds=(0.2, 1.5), method="bounded").x
    return float(lam2), float(lam3)


def fit_temperature(races: list[tuple[dict[str, float], str]]) -> float:
    """p ∝ p_model^τ の τ を、勝ち馬の対数尤度最大化で推定する(必須A: 最終ブロックのOOFで使う)。"""
    from scipy.optimize import minimize_scalar

    def nll(tau: float) -> float:
        total = 0.0
        for probs, winner in races:
            keys = list(probs)
            w = _normalized_power(np.array([probs[k] for k in keys]), tau)
            total -= math.log(max(w[keys.index(winner)], _EPS))
        return total

    return float(minimize_scalar(nll, bounds=(0.2, 3.0), method="bounded").x)


def apply_temperature(probs: dict[str, float], tau: float) -> dict[str, float]:
    keys = list(probs)
    w = _normalized_power(np.array([probs[k] for k in keys]), tau)
    return dict(zip(keys, w.tolist()))
