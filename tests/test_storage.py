import sqlite3

import pytest

from keiba_ai import storage


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    storage.init_db(connection)
    yield connection
    connection.close()


def test_init_db_creates_all_tables(conn):
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = {row[0] for row in cursor.fetchall()}
    assert {
        "races",
        "entries",
        "horses",
        "odds_history",
        "payouts",
        "bias_patterns",
    } <= tables


def test_insert_and_get_race(conn):
    race = {
        "race_id": "202405010101",
        "date": "2024-05-01",
        "track_code": "05",
        "track_name": "東京",
        "race_number": 1,
        "race_name": "3歳未勝利",
        "grade": None,
        "surface": "芝",
        "distance_m": 1600,
        "direction": "左",
        "weather": "晴",
        "track_condition": "良",
        "head_count": 16,
    }
    storage.insert_race(conn, race)

    fetched = storage.get_race(conn, "202405010101")
    assert fetched["race_id"] == "202405010101"
    assert fetched["track_name"] == "東京"
    assert fetched["head_count"] == 16


def test_insert_race_upserts_on_duplicate_id(conn):
    race = {"race_id": "R1", "date": "2024-05-01", "track_name": "東京"}
    storage.insert_race(conn, race)
    race["track_name"] = "中山"
    storage.insert_race(conn, race)

    fetched = storage.get_race(conn, "R1")
    assert fetched["track_name"] == "中山"
    assert conn.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 1


def test_insert_and_get_entries_for_race(conn):
    storage.insert_race(conn, {"race_id": "R1", "date": "2024-05-01"})
    entry = {
        "race_id": "R1",
        "horse_id": "H001",
        "post_position": 1,
        "horse_number": 1,
        "horse_name": "テストホース",
        "jockey_name": "武豊",
        "jockey_id": "00666",
        "finish_position": None,
        "win_odds": 3.5,
        "popularity": 1,
        "body_weight": 480,
        "body_weight_diff": None,
    }
    storage.insert_entry(conn, entry)

    entries = storage.get_entries_for_race(conn, "R1")
    assert len(entries) == 1
    assert entries[0]["horse_name"] == "テストホース"
    assert entries[0]["jockey_id"] == "00666"
    # マスク値(**)は欠損としてNoneで保存される想定
    assert entries[0]["body_weight_diff"] is None


def test_insert_and_get_horse(conn):
    horse = {
        "horse_id": "H001",
        "horse_name": "テストホース",
        "birth_date": "2021-03-01",
        "sex": "牡",
        "trainer_id": "T001",
        "sire": "サンデーサイレンス",
        "dam": None,
    }
    storage.insert_horse(conn, horse)

    fetched = storage.get_horse(conn, "H001")
    assert fetched["horse_name"] == "テストホース"
    assert fetched["sire"] == "サンデーサイレンス"


def test_insert_odds_history(conn):
    storage.insert_race(conn, {"race_id": "R1", "date": "2024-05-01"})
    odds = {
        "race_id": "R1",
        "combination": "1",
        "captured_at": "2024-05-01T10:00:00",
        "bet_type": "win",
        "odds_value": 3.5,
    }
    storage.insert_odds_history(conn, odds)

    history = storage.get_odds_history_for_race(conn, "R1")
    assert len(history) == 1
    assert history[0]["odds_value"] == 3.5


def test_insert_payout(conn):
    storage.insert_race(conn, {"race_id": "R1", "date": "2024-05-01"})
    payout = {
        "race_id": "R1",
        "bet_type": "win",
        "combination": "1",
        "payout_yen": 350,
        "popularity_rank": 1,
    }
    storage.insert_payout(conn, payout)

    payouts = storage.get_payouts_for_race(conn, "R1")
    assert len(payouts) == 1
    assert payouts[0]["payout_yen"] == 350


def test_upsert_bias_pattern_inserts_with_pending_status_by_default(conn):
    pattern = {
        "pattern_id": "P1",
        "condition": {"track_condition": "重", "running_style": "逃げ"},
        "sample_size": 10,
        "unique_horse_count": 5,
        "observed_win_rate": 0.3,
        "market_implied_win_rate": 0.2,
        "edge": 0.1,
        "p_value": 0.2,
        "fdr_adjusted": False,
        "valid_from": "2024-04-01",
        "valid_until": None,
        "status": "pending",
    }
    storage.upsert_bias_pattern(conn, pattern)

    fetched = storage.get_bias_pattern(conn, "P1")
    assert fetched["status"] == "pending"
    # JSON条件が往復できる(dictとして復元される)こと
    assert fetched["condition"] == {"track_condition": "重", "running_style": "逃げ"}


def test_upsert_bias_pattern_updates_status_without_deleting_history(conn):
    pattern = {
        "pattern_id": "P1",
        "condition": {"a": 1},
        "sample_size": 40,
        "unique_horse_count": 25,
        "observed_win_rate": 0.3,
        "market_implied_win_rate": 0.2,
        "edge": 0.1,
        "p_value": 0.01,
        "fdr_adjusted": True,
        "valid_from": "2024-04-01",
        "valid_until": None,
        "status": "pending",
    }
    storage.upsert_bias_pattern(conn, pattern)
    pattern["status"] = "active"
    storage.upsert_bias_pattern(conn, pattern)

    fetched = storage.get_bias_pattern(conn, "P1")
    assert fetched["status"] == "active"
    assert conn.execute("SELECT COUNT(*) FROM bias_patterns").fetchone()[0] == 1


def test_get_race_returns_none_when_missing(conn):
    assert storage.get_race(conn, "nonexistent") is None


def test_get_horse_returns_none_when_missing(conn):
    assert storage.get_horse(conn, "nonexistent") is None
