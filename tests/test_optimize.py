import sqlite3

import pytest

from keiba_ai import storage
from keiba_ai.model import HorseRaceAdvisor
from keiba_ai.optimize import (
    TrainingRow,
    build_training_rows,
    evaluate_advisor_on_rows,
    fit_logistic_regression_advisor,
    split_rows_chronologically,
)


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    storage.init_db(connection)
    yield connection
    connection.close()


def _insert_race(conn, race_id: str, date: str, distance_m: int | None = None) -> None:
    storage.insert_race(conn, {"race_id": race_id, "date": date, "distance_m": distance_m})


def _insert_entry(
    conn, race_id: str, horse_id: str, finish_position: int, win_odds: float | None = None
) -> None:
    storage.insert_entry(
        conn,
        {
            "race_id": race_id,
            "horse_id": horse_id,
            "horse_number": int(horse_id[1:]),
            "finish_position": finish_position,
            "win_odds": win_odds,
        },
    )


def test_build_training_rows_on_empty_db_returns_empty_list(conn):
    assert build_training_rows(conn) == []


def test_build_training_rows_labels_winner_as_one(conn):
    _insert_race(conn, "R001", "2024-05-01")
    _insert_entry(conn, "R001", "H1", finish_position=1)
    _insert_entry(conn, "R001", "H2", finish_position=2)

    rows = build_training_rows(conn)

    assert len(rows) == 2
    labels = {row.horse_key: row.label for row in rows}
    assert labels == {"H1": 1, "H2": 0}


def test_build_training_rows_distance_category_filter_excludes_non_matching_races(conn):
    _insert_race(conn, "S001", "2024-05-01", distance_m=1400)  # short_mile
    _insert_entry(conn, "S001", "H1", finish_position=1)
    _insert_entry(conn, "S001", "H2", finish_position=2)

    _insert_race(conn, "M001", "2024-05-02", distance_m=2000)  # middle
    _insert_entry(conn, "M001", "H1", finish_position=1)
    _insert_entry(conn, "M001", "H2", finish_position=2)

    rows = build_training_rows(conn, distance_category="middle")

    assert {row.race_id for row in rows} == {"M001"}


def test_split_rows_chronologically_respects_fraction():
    rows = [
        TrainingRow(race_id=f"R{i}", date=None, horse_key="H1", features={}, label=0, win_odds=None)
        for i in range(10)
    ]

    train, test = split_rows_chronologically(rows, train_fraction=0.7)

    assert len(train) == 7
    assert len(test) == 3
    assert train == rows[:7]
    assert test == rows[7:]


@pytest.mark.parametrize("fraction", [0.0, 1.0, -0.1, 1.5])
def test_split_rows_chronologically_rejects_invalid_fraction(fraction):
    with pytest.raises(ValueError):
        split_rows_chronologically([], train_fraction=fraction)


def test_fit_logistic_regression_advisor_learns_separating_feature():
    """recent_formが高い馬=勝者、低い馬=敗者という明確なパターンの合成データで
    学習すると、未知の馬でもrecent_formが高い方を高くスコアすることを確認する。"""
    train_rows = []
    for i in range(30):
        train_rows.append(
            TrainingRow(
                race_id=f"R{i}",
                date=None,
                horse_key="WINNER",
                features={
                    "recent_form": 0.9,
                    "track_score": 0.5,
                    "jockey_score": 0.5,
                    "time_index": 0.5,
                    "track_bias": 0.5,
                    "course_aptitude": 0.5,
                    "track_condition_aptitude": 0.5,
                    "pace_style": 0.5,
                    "weight_burden": 0.5,
                },
                label=1,
                win_odds=None,
            )
        )
        train_rows.append(
            TrainingRow(
                race_id=f"R{i}",
                date=None,
                horse_key="LOSER",
                features={
                    "recent_form": 0.1,
                    "track_score": 0.5,
                    "jockey_score": 0.5,
                    "time_index": 0.5,
                    "track_bias": 0.5,
                    "course_aptitude": 0.5,
                    "track_condition_aptitude": 0.5,
                    "pace_style": 0.5,
                    "weight_burden": 0.5,
                },
                label=0,
                win_odds=None,
            )
        )

    advisor = fit_logistic_regression_advisor(train_rows)

    high_form_score = advisor.score({"recent_form": 0.9, "track_score": 0.5})
    low_form_score = advisor.score({"recent_form": 0.1, "track_score": 0.5})

    assert high_form_score > low_form_score
    assert advisor.coefficients()["recent_form"] > 0


def test_evaluate_advisor_on_rows_computes_hit_rate_and_roi():
    rows = [
        TrainingRow(
            race_id="R001",
            date=None,
            horse_key="H1",
            features={"recent_form": 1.0},
            label=1,
            win_odds=2.0,
        ),
        TrainingRow(
            race_id="R001",
            date=None,
            horse_key="H2",
            features={"recent_form": 0.0},
            label=0,
            win_odds=5.0,
        ),
    ]
    advisor = HorseRaceAdvisor(feature_weights={"recent_form": 1.0})

    report = evaluate_advisor_on_rows(rows, advisor)

    assert report.races_evaluated == 1
    assert report.win_hits == 1
    assert report.win_stake == 1.0
    assert report.win_payout == pytest.approx(2.0)
    assert report.win_roi == pytest.approx(2.0)
