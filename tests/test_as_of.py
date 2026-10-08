"""予想時点(as_of)のリーク防止と、出馬表タイトルからの開催日取得のテスト(合成データ)。"""

import sqlite3

from keiba_ai import parser, storage
from keiba_ai.backtest import build_feature_history


def _store_race(conn, race_id, date, winner_key):
    storage.insert_race(conn, {"race_id": race_id, "date": date, "track_code": "05", "surface": "芝",
                               "distance_m": 1600, "direction": "左", "track_condition": "良"})
    for i, key in enumerate(["2020000001", "2020000002"]):
        storage.insert_entry(conn, {
            "race_id": race_id, "horse_id": key, "horse_name": key, "horse_number": i + 1,
            "finish_position": 1 if key == winner_key else 2, "jockey_name": "j",
        })


def test_build_feature_history_excludes_races_on_or_after_before_date():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    _store_race(conn, "202405010101", "2024-05-01", "2020000001")
    _store_race(conn, "202405020101", "2024-05-08", "2020000002")  # 予想対象日以降の結果

    full = build_feature_history(conn)
    cut = build_feature_history(conn, before_date="2024-05-08")
    excluded = build_feature_history(conn, exclude_race_ids={"202405020101"})

    f_full = full.get_features("2020000002", "j", "05")
    f_cut = cut.get_features("2020000002", "j", "05")
    assert f_full["recent_form"] != f_cut["recent_form"]
    assert excluded.get_features("2020000002", "j", "05") == f_cut


def test_parse_shutuba_reads_date_from_title():
    html = (
        "<html><head><title>毎日王冠(G2) 出馬表 | 2026年10月4日 東京11R レース情報(JRA) - netkeiba</title></head>"
        '<body><div class="RaceName">毎日王冠</div><table class="Shutuba_Table"></table></body></html>'
    )
    assert parser.parse_shutuba(html, "202605040211")["race"]["date"] == "2026-10-04"


def test_parse_shutuba_without_date_keeps_none():
    html = '<html><body><div class="RaceName">X</div><table class="Shutuba_Table"></table></body></html>'
    assert parser.parse_shutuba(html, "202605040211")["race"]["date"] is None
