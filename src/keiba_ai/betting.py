"""Harville/Plackett-Luce 組合せ確率変換層 (requirements.md 4.3節、固定コンポーネント)。

層1(強さ推定モデル: model.py の候補A1 や rating.py のElo型)が生成したスコア・
単勝確率を受け取り、連対率・複勝率・馬連・ワイド・三連複などの的中確率を
理論的整合性を保って導出する(docs/model_candidates.md 0節: 層1/層2の分離設計)。
"""

from __future__ import annotations

import math
from itertools import permutations


def scores_to_win_probabilities(scores: dict[str, float], beta: float = 1.0) -> dict[str, float]:
    """スコアをsoftmaxで単勝確率に変換する(全馬の合計は1になる)。

    beta: 温度の逆数(p ∝ exp(beta × score))。既定1.0は従来どおり。
    候補A1のスコアは0〜1程度の幅しかないため、beta=1.0では確率がほぼ一様に
    圧縮される(reports/phase1_analysis.md R4)。calibration.pyで推定したbetaを渡す。
    """
    if not scores:
        return {}
    max_score = max(scores.values())
    exp_scores = {horse: math.exp(beta * (score - max_score)) for horse, score in scores.items()}
    total = sum(exp_scores.values())
    return {horse: value / total for horse, value in exp_scores.items()}


def _sequential_probability(win_probs: dict[str, float], order: tuple[str, ...]) -> float:
    """指定した順序で着順が確定する確率 (Harvilleモデルの逐次条件付き確率)。"""
    remaining_mass = 1.0
    prob = 1.0
    for horse in order:
        p = win_probs[horse]
        prob *= p / remaining_mass
        remaining_mass -= p
    return prob


def exacta_probability(win_probs: dict[str, float], first: str, second: str) -> float:
    """馬単: firstが1着・secondが2着になる確率。"""
    return _sequential_probability(win_probs, (first, second))


def quinella_probability(win_probs: dict[str, float], a: str, b: str) -> float:
    """馬連: a・bが着順を問わず1-2着になる確率。"""
    return exacta_probability(win_probs, a, b) + exacta_probability(win_probs, b, a)


def trio_probability(win_probs: dict[str, float], a: str, b: str, c: str) -> float:
    """三連複: a・b・cが着順を問わず1-3着を占める確率。"""
    return sum(_sequential_probability(win_probs, order) for order in permutations((a, b, c)))


def trifecta_probability(win_probs: dict[str, float], first: str, second: str, third: str) -> float:
    """三連単: 指定した着順どおりに1-2-3着になる確率。"""
    return _sequential_probability(win_probs, (first, second, third))


def place_probability(win_probs: dict[str, float], horse: str) -> float:
    """連対率: 指定馬が1着または2着になる確率(全馬合計は常に2.0)。"""
    total = win_probs[horse]
    for other in win_probs:
        if other == horse:
            continue
        total += exacta_probability(win_probs, other, horse)
    return total


def show_probability(win_probs: dict[str, float], horse: str) -> float:
    """複勝率: 指定馬が1〜3着になる確率(全馬合計は常に3.0、出走頭数≧3の場合)。"""
    others = [h for h in win_probs if h != horse]
    total = win_probs[horse]
    for j in others:
        total += exacta_probability(win_probs, j, horse)
    for j in others:
        for k in others:
            if j == k:
                continue
            total += _sequential_probability(win_probs, (j, k, horse))
    return total


def wide_probability(win_probs: dict[str, float], a: str, b: str) -> float:
    """ワイド: a・bが両方とも1〜3着になる確率(3着争いの相手は問わない)。"""
    others = [h for h in win_probs if h not in (a, b)]
    total = 0.0
    for other in others:
        for order in permutations((a, b, other)):
            total += _sequential_probability(win_probs, order)
    return total


def expected_value(probability: float, odds: float) -> float:
    """期待値 EV = 確率 × オッズ - 1 (requirements.md 4.3節)。"""
    return probability * odds - 1.0
