import pytest

from keiba_ai.betting import (
    exacta_probability,
    expected_value,
    place_probability,
    quinella_probability,
    scores_to_win_probabilities,
    show_probability,
    trifecta_probability,
    trio_probability,
    wide_probability,
)


def test_scores_to_win_probabilities_sums_to_one_and_preserves_order():
    probs = scores_to_win_probabilities({"A": 3.0, "B": 1.0, "C": 0.5})
    assert sum(probs.values()) == pytest.approx(1.0)
    assert probs["A"] > probs["B"] > probs["C"]


def test_scores_to_win_probabilities_empty_input():
    assert scores_to_win_probabilities({}) == {}


def test_exacta_and_quinella_relationship():
    win_probs = {"A": 0.5, "B": 0.3, "C": 0.2}
    ab = exacta_probability(win_probs, "A", "B")
    ba = exacta_probability(win_probs, "B", "A")
    assert quinella_probability(win_probs, "A", "B") == pytest.approx(ab + ba)
    assert quinella_probability(win_probs, "A", "B") == pytest.approx(
        quinella_probability(win_probs, "B", "A")
    )


def test_trio_probability_sums_all_six_orderings():
    win_probs = {"A": 0.5, "B": 0.3, "C": 0.2}
    trio = trio_probability(win_probs, "A", "B", "C")
    # 3頭しかいないレースでは、この3頭が上位3着を占めるのは自明(確率1.0)
    assert trio == pytest.approx(1.0)


def test_trifecta_matches_single_sequential_probability():
    win_probs = {"A": 0.5, "B": 0.3, "C": 0.2}
    trifecta = trifecta_probability(win_probs, "A", "B", "C")
    expected = 0.5 * (0.3 / 0.5) * (0.2 / 0.2)
    assert trifecta == pytest.approx(expected)


def test_place_probabilities_sum_to_two():
    win_probs = {"A": 0.5, "B": 0.3, "C": 0.2}
    total = sum(place_probability(win_probs, h) for h in win_probs)
    assert total == pytest.approx(2.0)


def test_show_probabilities_sum_to_three_with_four_horses():
    win_probs = {"A": 0.4, "B": 0.3, "C": 0.2, "D": 0.1}
    total = sum(show_probability(win_probs, h) for h in win_probs)
    assert total == pytest.approx(3.0)


def test_wide_probability_equals_one_when_only_three_horses_total():
    win_probs = {"A": 0.5, "B": 0.3, "C": 0.2}
    # 出走3頭のみのレースでは、どの2頭を選んでも必ず上位3着(=全馬)に入る
    assert wide_probability(win_probs, "A", "B") == pytest.approx(1.0)


def test_wide_probability_between_quinella_and_show_sum_with_four_horses():
    win_probs = {"A": 0.4, "B": 0.3, "C": 0.2, "D": 0.1}
    wide_ab = wide_probability(win_probs, "A", "B")
    quinella_ab = quinella_probability(win_probs, "A", "B")
    # ワイドは同一2頭の馬連確率よりも必ず大きい(3着争いの相手が広がる分)
    assert wide_ab > quinella_ab
    assert wide_ab < 1.0


def test_expected_value():
    assert expected_value(0.5, 3.0) == pytest.approx(0.5)
    assert expected_value(0.1, 5.0) == pytest.approx(-0.5)
    assert expected_value(0.2, 5.0) == pytest.approx(0.0)
