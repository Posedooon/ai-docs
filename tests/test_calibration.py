"""calibration.py(温度β推定とゲート判定)のテスト。データはすべてテスト専用の合成値。"""

import math
import random

import pytest

from keiba_ai.betting import scores_to_win_probabilities, show_probability
from keiba_ai.calibration import (
    MIN_WINNERS_PER_BAND,
    CalibrationResult,
    RaceSample,
    build_race_samples,
    evaluate,
    fit_beta,
    judge_gate,
    load_calibration,
    run_calibration,
    save_calibrations,
    show_probabilities,
    split_by_date,
)
from keiba_ai.optimize import TrainingRow


def test_scores_to_win_probabilities_beta_default_is_backward_compatible():
    scores = {"a": 0.2, "b": 0.8}
    assert scores_to_win_probabilities(scores) == scores_to_win_probabilities(scores, beta=1.0)
    sharp = scores_to_win_probabilities(scores, beta=10.0)
    assert sharp["b"] > scores_to_win_probabilities(scores)["b"]
    assert sum(sharp.values()) == pytest.approx(1.0)


def test_show_probabilities_matches_betting_module():
    probs = [0.4, 0.25, 0.2, 0.1, 0.05]
    named = {str(i): p for i, p in enumerate(probs)}
    fast = show_probabilities(probs)
    for i in range(len(probs)):
        assert fast[i] == pytest.approx(show_probability(named, str(i)))
    assert sum(fast) == pytest.approx(3.0)


def _synthetic_samples(true_beta, n_races, seed=0, start_day=0):
    rng = random.Random(seed)
    samples = []
    for r in range(n_races):
        scores = [rng.random() for _ in range(10)]
        probs = scores_to_win_probabilities({str(i): s for i, s in enumerate(scores)}, beta=true_beta)
        u, acc, winner = rng.random(), 0.0, 9
        for i in range(10):
            acc += probs[str(i)]
            if u <= acc:
                winner = i
                break
        labels = [1 if i == winner else 0 for i in range(10)]
        # 合成オッズ: 真の確率に20%の控除を入れた値(テスト専用)
        odds = [max(1.0, 0.8 / probs[str(i)]) for i in range(10)]
        day = start_day + r // 12
        samples.append(RaceSample(f"r{r}", f"2025-{1 + day // 28:02d}-{1 + day % 28:02d}", scores, labels, odds, [None] * 10))
    return samples


def test_fit_beta_recovers_true_temperature():
    samples = _synthetic_samples(true_beta=6.0, n_races=1500, seed=1)
    beta = fit_beta(samples)
    assert 4.5 < beta < 7.5


def test_split_by_date_keeps_days_together():
    samples = _synthetic_samples(true_beta=3.0, n_races=120)
    train, test = split_by_date(samples, 0.7)
    assert train and test
    assert max(s.date for s in train) < min(s.date for s in test)
    assert len(train) + len(test) == len(samples)


def test_build_race_samples_excludes_bad_races():
    def row(race, key, label, odds, date="2025-01-01"):
        return TrainingRow(race, date, key, {"recent_form": 0.5}, label, odds, 1 if label else 5)

    rows = [
        row("ok", "a", 1, 2.0), row("ok", "b", 0, 3.0),
        row("missing_odds", "a", 1, None), row("missing_odds", "b", 0, 3.0),
        row("dead_heat", "a", 1, 2.0), row("dead_heat", "b", 1, 3.0),
        row("no_date", "a", 1, 2.0, None), row("no_date", "b", 0, 3.0, None),
    ]
    samples = build_race_samples(rows, lambda f: f["recent_form"])
    assert [s.race_id for s in samples] == ["ok"]


def test_gate_fails_for_uniform_like_model_and_passes_for_true_model():
    samples = _synthetic_samples(true_beta=6.0, n_races=3000, seed=2)
    good = evaluate(samples, 6.0)
    flat = evaluate(samples, 0.5)
    assert flat["logloss_gap_vs_market"] > good["logloss_gap_vs_market"]
    flat_passed, flat_details = judge_gate(flat)
    assert not flat_passed
    # 圧縮されたモデルは20倍超の帯を過大評価する(R4の再現)
    assert flat["bands"]["20+"]["ratio"] is None or flat["bands"]["20+"]["ratio"] > 1.25 or not flat_details["band_20+_ok"]


def test_gate_requires_minimum_winners_per_band():
    metrics = {
        "logloss_gap_vs_market": 0.0,
        "bands": {"1-5": {"wins": MIN_WINNERS_PER_BAND - 1, "ratio": 1.0}},
    }
    passed, details = judge_gate(metrics)
    assert not passed
    assert "件数不足" in details["band_1-5_note"]


def test_run_calibration_with_insufficient_data_is_not_passed():
    result = run_calibration([], lambda f: 0.0, "a1:general")
    assert not result.gate_passed and result.beta == 1.0


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "calibration.json"
    result = CalibrationResult(
        model_key="a1:general", beta=7.5, gate_passed=False, place_gate_passed=False,
        train_period=("2024-01-01", "2025-01-01"), test_period=("2025-01-02", "2025-06-01"),
        n_train_races=10, n_test_races=5, fitted_at="2026-10-02T03:00:00+09:00",
    )
    save_calibrations({"a1:general": result}, path)
    loaded = load_calibration("a1:general", path)
    assert loaded == result
    assert load_calibration("a1:middle", path) is None
    assert load_calibration("a1:general", tmp_path / "missing.json") is None


def test_evaluate_logloss_values_are_finite():
    samples = _synthetic_samples(true_beta=4.0, n_races=50)
    m = evaluate(samples, 4.0)
    assert math.isfinite(m["model_logloss"]) and math.isfinite(m["market_logloss"])
