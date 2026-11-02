import pytest

from keiba_ai.pipeline import (
    apply_bias_adjustment,
    assign_marks,
    build_race_prediction,
)


def test_assign_marks_in_rank_order():
    marks = assign_marks(["A", "B", "C"])
    assert marks == {"A": "◎", "B": "〇", "C": "▲"}


def test_assign_marks_empty_beyond_sequence():
    horses = [f"H{i}" for i in range(10)]
    marks = assign_marks(horses)
    assert marks["H0"] == "◎"
    assert marks["H6"] == "β"  # MARK_SEQUENCEは7種類(index 0-6)
    assert marks["H7"] == ""  # 対応範囲外


class _FakePattern:
    def __init__(self, condition, edge, status="active"):
        self.condition = condition
        self.edge = edge
        self.status = status


def test_apply_bias_adjustment_boosts_matching_horse():
    win_probs = {"A": 0.5, "B": 0.3, "C": 0.2}
    horse_conditions = {
        "A": {"track_condition": "重"},
        "B": {"track_condition": "良"},
        "C": {"track_condition": "良"},
    }
    patterns = [_FakePattern({"track_condition": "重"}, edge=0.1)]

    adjusted = apply_bias_adjustment(win_probs, horse_conditions, patterns)

    assert sum(adjusted.values()) == pytest.approx(1.0)
    assert adjusted["A"] > win_probs["A"] / sum(win_probs.values())


def test_apply_bias_adjustment_ignores_non_active_patterns():
    win_probs = {"A": 0.5, "B": 0.5}
    horse_conditions = {"A": {"track_condition": "重"}, "B": {"track_condition": "良"}}
    patterns = [_FakePattern({"track_condition": "重"}, edge=0.5, status="pending")]

    adjusted = apply_bias_adjustment(win_probs, horse_conditions, patterns)
    assert adjusted == win_probs


def test_apply_bias_adjustment_no_patterns_returns_original():
    win_probs = {"A": 0.5, "B": 0.5}
    assert apply_bias_adjustment(win_probs, {}, []) == win_probs


def test_build_race_prediction_generates_win_quinella_wide():
    win_probs = {"A": 0.4, "B": 0.3, "C": 0.2, "D": 0.1}
    prediction = build_race_prediction("R001", win_probs)

    assert prediction.race_id == "R001"
    assert prediction.horse_scores[0]["name"] == "A"
    assert prediction.horse_scores[0]["mark"] == "◎"

    bet_types = [s.bet_type for s in prediction.suggestions]
    assert bet_types == ["単勝", "馬連", "ワイド"]

    win_suggestion = prediction.suggestions[0]
    assert win_suggestion.combination == ["A"]
    assert win_suggestion.probability == pytest.approx(0.4)
    assert win_suggestion.expected_value is None  # オッズ未指定

    quinella_suggestion = prediction.suggestions[1]
    assert quinella_suggestion.combination == ["A", "B"]
    assert quinella_suggestion.mark == "◎-〇"

    wide_suggestion = prediction.suggestions[2]
    assert wide_suggestion.combination == ["A", "D"]
    assert wide_suggestion.mark == "◎-△"


def test_build_race_prediction_computes_expected_value_when_odds_given():
    win_probs = {"A": 0.4, "B": 0.3, "C": 0.2, "D": 0.1}
    prediction = build_race_prediction("R001", win_probs, win_odds={"A": 3.0})

    win_suggestion = prediction.suggestions[0]
    assert win_suggestion.expected_value == pytest.approx(0.4 * 3.0 - 1.0)


def test_build_race_prediction_handles_two_horse_race_without_wide():
    win_probs = {"A": 0.6, "B": 0.4}
    prediction = build_race_prediction("R001", win_probs)
    bet_types = [s.bet_type for s in prediction.suggestions]
    assert bet_types == ["単勝", "馬連"]


def test_build_race_prediction_empty_input():
    prediction = build_race_prediction("R001", {})
    assert prediction.suggestions == []
    assert prediction.horse_scores == []
