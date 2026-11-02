"""バイアス検出レイヤーの統計ロジック (requirements.md 4.2.1、GPT-Terraレビュー反映版)。

条件付き好走パターンが、偶然のばらつきではなく統計的に有意な市場との乖離
(エッジ)を持つかどうかを判定する。多重比較補正(FDR)は複数パターンをまとめて
評価する際に `benjamini_hochberg` を別途適用する。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MIN_SAMPLE_SIZE = 30
MIN_UNIQUE_HORSE_COUNT = 20

_Z_SCORE_TABLE = {0.90: 1.6449, 0.95: 1.9600, 0.99: 2.5758}


def _z_score(confidence: float) -> float:
    if confidence not in _Z_SCORE_TABLE:
        raise ValueError(f"未対応の信頼水準です: {confidence}. 対応値: {sorted(_Z_SCORE_TABLE)}")
    return _Z_SCORE_TABLE[confidence]


def wilson_score_interval(successes: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    """Wilson score interval (二項比率の信頼区間)。小標本・極端な比率でも安定する。"""
    if n == 0:
        return (0.0, 0.0)
    z = _z_score(confidence)
    p_hat = successes / n
    denominator = 1 + z**2 / n
    center = p_hat + z**2 / (2 * n)
    margin = z * math.sqrt(p_hat * (1 - p_hat) / n + z**2 / (4 * n**2))
    lower = (center - margin) / denominator
    upper = (center + margin) / denominator
    return (max(0.0, lower), min(1.0, upper))


def _binomial_pmf(k: int, n: int, p: float) -> float:
    return math.comb(n, k) * (p**k) * ((1 - p) ** (n - k))


# math.comb(n, n//2)がfloatの範囲(約1.8e308)を超えてOverflowErrorになるのを防ぐため、
# これを超えるnでは正規近似に切り替える(GPT-Terraレビュー時から既知の課題への対応、
# backtest.py run_bias_filtered_backtestの条件細分化で実データのn数百~数千を扱うように
# なり顕在化した)。
_EXACT_BINOMIAL_TEST_MAX_N = 200


def _standard_normal_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _normal_approx_two_sided_p_value(successes: int, n: int, p0: float) -> float:
    """大標本(n > _EXACT_BINOMIAL_TEST_MAX_N)向けの正規近似(連続性補正あり)による
    二項検定のp値。中心極限定理に基づく近似であり、極端に小さい/大きいp0や
    n*p0(1-p0)が小さい場合は精度が落ちる点に注意(通常の用途では十分な精度)。
    """
    if p0 <= 0.0:
        return 1.0 if successes == 0 else 0.0
    if p0 >= 1.0:
        return 1.0 if successes == n else 0.0
    mean = n * p0
    std = math.sqrt(n * p0 * (1 - p0))
    if std == 0:
        return 1.0
    diff = max(abs(successes - mean) - 0.5, 0.0)  # 連続性補正
    z = diff / std
    p_value = 2 * (1 - _standard_normal_cdf(z))
    return min(1.0, max(0.0, p_value))


def binomial_test_two_sided(successes: int, n: int, p0: float) -> float:
    """二項検定(両側検定)のp値を計算する(scipy不使用)。

    n <= _EXACT_BINOMIAL_TEST_MAX_N(既定200)では厳密計算、それを超える場合は
    math.comb(n, k)のfloatオーバーフローを避けるため正規近似(連続性補正あり)に
    自動的に切り替える。
    """
    if n == 0:
        return 1.0
    if n > _EXACT_BINOMIAL_TEST_MAX_N:
        return _normal_approx_two_sided_p_value(successes, n, p0)
    observed_prob = _binomial_pmf(successes, n, p0)
    p_value = 0.0
    for k in range(n + 1):
        pmf = _binomial_pmf(k, n, p0)
        if pmf <= observed_prob * (1 + 1e-9):
            p_value += pmf
    return min(1.0, p_value)


def benjamini_hochberg(p_values: list[float], target_fdr: float = 0.1) -> list[bool]:
    """FDR(Benjamini-Hochberg法)による多重比較補正。

    requirements.md 4.2.1: Bonferroniは探索的発見タスクには保守的すぎるため、
    目標FDR(デフォルト10%)でのBH法を採用する。p_valuesと同じ長さの真偽値
    リストを返す(Trueが有意と判定されたもの)。
    """
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(range(m), key=lambda i: p_values[i])
    threshold_rank = 0
    for rank, idx in enumerate(indexed, start=1):
        if p_values[idx] <= (rank / m) * target_fdr:
            threshold_rank = rank
    significant = [False] * m
    for rank, idx in enumerate(indexed, start=1):
        if rank <= threshold_rank:
            significant[idx] = True
    return significant


@dataclass
class BiasPatternResult:
    """検出された条件付きパターンの評価結果 (data_spec.md bias_patternsテーブル対応)。"""

    condition: dict
    sample_size: int
    unique_horse_count: int
    observed_win_rate: float
    market_implied_win_rate: float
    edge: float
    p_value: float
    meets_sample_threshold: bool
    fdr_adjusted: bool = False
    status: str = "pending"


def evaluate_bias_pattern(
    condition: dict,
    successes: int,
    sample_size: int,
    unique_horse_count: int,
    market_implied_win_rate: float,
    min_sample_size: int = MIN_SAMPLE_SIZE,
    min_unique_horse_count: int = MIN_UNIQUE_HORSE_COUNT,
) -> BiasPatternResult:
    """条件付きパターンを評価する(requirements.md 4.2.1の二重閾値基準)。

    market_implied_win_rate は呼び出し側で favorite-longshot bias 補正
    (Shin's method等)を適用済みの値を渡すことを前提とする。
    """
    observed_win_rate = successes / sample_size if sample_size else 0.0
    edge = observed_win_rate - market_implied_win_rate
    meets_sample_threshold = (
        sample_size >= min_sample_size and unique_horse_count >= min_unique_horse_count
    )
    p_value = binomial_test_two_sided(successes, sample_size, market_implied_win_rate)

    return BiasPatternResult(
        condition=condition,
        sample_size=sample_size,
        unique_horse_count=unique_horse_count,
        observed_win_rate=observed_win_rate,
        market_implied_win_rate=market_implied_win_rate,
        edge=edge,
        p_value=p_value,
        meets_sample_threshold=meets_sample_threshold,
        status="pending" if not meets_sample_threshold else "candidate",
    )
