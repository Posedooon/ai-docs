import pytest

from keiba_ai.model import DISTANCE_CATEGORY_FEATURE_WEIGHTS, HorseRaceAdvisor


def test_prediction_prefers_horse_with_best_form():
    advisor = HorseRaceAdvisor()
    races = [
        {
            "race_id": "R001",
            "horses": [
                {"name": "Alpha", "recent_form": 8, "track_score": 7, "jockey_score": 9},
                {"name": "Bravo", "recent_form": 5, "track_score": 6, "jockey_score": 5},
                {"name": "Charlie", "recent_form": 4, "track_score": 8, "jockey_score": 7},
            ],
        }
    ]

    result = advisor.predict_top_horses(races, top_n=2)

    assert result[0]["name"] == "Alpha"
    assert [item["name"] for item in result[:2]] == ["Alpha", "Charlie"]


def test_score_returns_weighted_sum_of_features():
    advisor = HorseRaceAdvisor()

    score = advisor.score(
        {
            "recent_form": 1.0,
            "track_score": 1.0,
            "jockey_score": 1.0,
            "time_index": 1.0,
            "track_bias": 1.0,
            "course_aptitude": 1.0,
        }
    )

    assert score == pytest.approx(1.0)


def test_middle_distance_feature_weights_sum_to_one():
    weights = DISTANCE_CATEGORY_FEATURE_WEIGHTS["middle"]

    assert sum(weights.values()) == pytest.approx(1.0)


def test_middle_distance_advisor_uses_specialized_weights():
    advisor = HorseRaceAdvisor(feature_weights=DISTANCE_CATEGORY_FEATURE_WEIGHTS["middle"])

    score = advisor.score(
        {
            "recent_form": 1.0,
            "track_score": 1.0,
            "jockey_score": 1.0,
            "time_index": 1.0,
            "track_bias": 1.0,
            "course_aptitude": 1.0,
            "pace_style": 1.0,
            "track_condition_aptitude": 1.0,
            "weight_burden": 1.0,
        }
    )

    assert score == pytest.approx(1.0)

