import pytest

from keiba_ai.bias import (
    MIN_SAMPLE_SIZE,
    MIN_UNIQUE_HORSE_COUNT,
    benjamini_hochberg,
    binomial_test_two_sided,
    evaluate_bias_pattern,
    wilson_score_interval,
)


def test_wilson_score_interval_brackets_observed_rate():
    lower, upper = wilson_score_interval(successes=8, n=20)
    assert 0.0 <= lower < 0.4 < upper <= 1.0


def test_wilson_score_interval_zero_n_returns_zero_interval():
    assert wilson_score_interval(successes=0, n=0) == (0.0, 0.0)


def test_wilson_score_interval_rejects_unsupported_confidence():
    with pytest.raises(ValueError):
        wilson_score_interval(successes=5, n=10, confidence=0.5)


def test_binomial_test_high_p_value_when_matches_null():
    p = binomial_test_two_sided(successes=10, n=20, p0=0.5)
    assert p > 0.5


def test_binomial_test_low_p_value_when_extreme():
    p = binomial_test_two_sided(successes=18, n=20, p0=0.1)
    assert p < 0.01


def test_binomial_test_zero_n_returns_one():
    assert binomial_test_two_sided(successes=0, n=0, p0=0.2) == 1.0


def test_binomial_test_large_n_uses_normal_approximation_without_overflow():
    """n > 200(_EXACT_BINOMIAL_TEST_MAX_N)では正規近似に切り替わり、
    math.comb(n, k)のオーバーフローを起こさず計算できることを確認する。"""
    p = binomial_test_two_sided(successes=1300, n=1300, p0=0.125)
    assert 0.0 <= p < 0.01  # 全勝は帰無仮説(勝率12.5%)から大きく外れる


def test_binomial_test_large_n_high_p_value_when_matches_null():
    p = binomial_test_two_sided(successes=500, n=1000, p0=0.5)
    assert p > 0.5


def test_benjamini_hochberg_classic_example():
    p_values = [0.01, 0.02, 0.03, 0.5, 0.7]
    significant = benjamini_hochberg(p_values, target_fdr=0.05)
    assert significant == [True, True, True, False, False]


def test_benjamini_hochberg_empty_list():
    assert benjamini_hochberg([]) == []


def test_benjamini_hochberg_none_significant():
    p_values = [0.2, 0.4, 0.6]
    assert benjamini_hochberg(p_values, target_fdr=0.05) == [False, False, False]


def test_evaluate_bias_pattern_meets_threshold():
    result = evaluate_bias_pattern(
        condition={"track_condition": "重"},
        successes=15,
        sample_size=40,
        unique_horse_count=25,
        market_implied_win_rate=0.2,
    )
    assert result.meets_sample_threshold is True
    assert result.edge == pytest.approx(15 / 40 - 0.2)
    assert result.status == "candidate"


def test_evaluate_bias_pattern_below_sample_size_is_pending():
    result = evaluate_bias_pattern(
        condition={"track_condition": "重"},
        successes=5,
        sample_size=10,
        unique_horse_count=25,
        market_implied_win_rate=0.2,
    )
    assert result.meets_sample_threshold is False
    assert result.status == "pending"


def test_evaluate_bias_pattern_below_unique_horse_count_is_pending():
    """疑似反復対策: レース件数は十分でも異なる馬の頭数が閾値未満なら不採用。"""
    result = evaluate_bias_pattern(
        condition={"track_condition": "重"},
        successes=15,
        sample_size=40,
        unique_horse_count=5,
        market_implied_win_rate=0.2,
    )
    assert result.meets_sample_threshold is False


def test_default_thresholds_match_requirements_doc():
    assert MIN_SAMPLE_SIZE == 30
    assert MIN_UNIQUE_HORSE_COUNT == 20
