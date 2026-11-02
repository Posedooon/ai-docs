from keiba_ai.rating import EloRatingSystem


def test_new_horse_has_initial_rating():
    elo = EloRatingSystem(initial_rating=1500.0)
    assert elo.get_rating("unknown_horse") == 1500.0


def test_winner_rating_increases_and_loser_decreases():
    elo = EloRatingSystem()
    before = elo.get_rating("A")
    elo.update_from_race(["A", "B"])
    assert elo.get_rating("A") > before
    assert elo.get_rating("B") < before


def test_equal_ratings_symmetric_update_for_two_horse_race():
    elo = EloRatingSystem()
    elo.update_from_race(["A", "B"])
    rating_a = elo.get_rating("A")
    rating_b = elo.get_rating("B")
    initial = elo.initial_rating
    assert abs((rating_a - initial) + (rating_b - initial)) < 1e-9


def test_multi_horse_race_orders_ratings_by_finishing_position():
    elo = EloRatingSystem()
    elo.update_from_race(["A", "B", "C", "D"])
    assert elo.get_rating("A") > elo.get_rating("B") > elo.get_rating("C") > elo.get_rating("D")


def test_single_horse_race_does_not_change_rating():
    elo = EloRatingSystem()
    elo.update_from_race(["A"])
    assert elo.get_rating("A") == elo.initial_rating


def test_ratings_persist_and_compound_across_multiple_races():
    elo = EloRatingSystem()
    elo.update_from_race(["A", "B"])
    first_rating = elo.get_rating("A")
    elo.update_from_race(["A", "C"])
    assert elo.get_rating("A") != first_rating
