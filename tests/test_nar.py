"""地方競馬の取得・パース(phase14)のテスト。実ページ(tests/fixtures/nar、手元のテスト専用)と合成の文字列を使う。"""

import sqlite3
from pathlib import Path

import pytest

from keiba_ai import nar, storage
from keiba_ai.cache import TwoStageCache

FIX = Path(__file__).resolve().parent / "fixtures" / "nar"


def _html(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_corner_ranks_rules():
    # カッコ内は同順位、次のグループは「前の頭数+1」
    assert nar.corner_ranks("(1,11),(3,4,7)-10-(2,6),5,(9,8)") == {1: 1, 11: 1, 3: 3, 4: 3, 7: 3, 10: 6, 2: 7, 6: 7, 5: 9, 9: 10, 8: 10}
    # カッコ内の「*」の馬だけがその順位、残りは +1
    assert nar.corner_ranks("(*7,5)(3,6)8(1,4,2)") == {7: 1, 5: 2, 3: 3, 6: 3, 8: 5, 1: 6, 4: 6, 2: 6}
    # カッコ外の「*」は無視、区切り記号(= や空白)は順位に使わない
    assert nar.corner_ranks("*3=1   2") == {3: 1, 1: 2, 2: 3}


def test_passing_orders_skip_empty_and_missing_horse_is_none():
    rows = [("1コーナー", ""), ("2コーナー", ""), ("3コーナー", "(*7,5)(3,6)8"), ("4コーナー", "7,5,3,6")]
    orders, reason = nar.passing_orders(rows, [7, 5, 3, 6, 8])
    assert reason is None
    assert orders[7] == "1-1" and orders[5] == "2-2" and orders[6] == "3-4"
    assert orders[8] is None  # 4角に載っていない馬は部分的な値を作らない


def test_passing_orders_unknown_heading_gives_none():
    orders, reason = nar.passing_orders([("1周目", "1,2"), ("3コーナー", "1,2")], [1, 2])
    assert reason and all(v is None for v in orders.values())


def test_parse_monbetsu_matches_db_netkeiba_passing():
    res = nar.parse_nar_race_result(_html("result_202630092901.html"), "202630092901")
    by_num = {e["horse_number"]: e for e in res["entries"]}
    # db.netkeiba.com のレースページの「通過」列(照合済み)
    assert by_num[11]["passing_order"] == "1-1"
    assert by_num[4]["passing_order"] == "3-2" and by_num[7]["passing_order"] == "3-2"
    assert by_num[11]["jockey_id"] == "a06c2"  # 英字を含む騎手 ID
    assert by_num[11]["trainer_name"] == "小野望" and by_num[11]["affiliation"] == "北海道"
    assert res["race"]["track_code"] == "30" and res["race"]["surface"] == "ダート" and res["race"]["distance_m"] == 1000
    assert len(res["entries"]) == 11


def test_parse_funabashi_affiliation_and_passing_present():
    res = nar.parse_nar_race_result(_html("result_202643092911.html"), "202643092911")
    assert all(e["passing_order"] for e in res["entries"])
    assert {e["affiliation"] for e in res["entries"]} >= {"船橋"}
    assert all(e["trainer_name"] and not e["trainer_name"].startswith("船橋") for e in res["entries"])


def test_parse_banei_keeps_unknowns_and_alnum_horse_id():
    res = nar.parse_nar_race_result(_html("result_202665092801.html"), "202665092801")
    assert nar.is_banei(res["race"]["track_code"])
    assert res["race"]["surface"] is None and res["race"]["distance_m"] is None  # 推測で埋めない
    assert res["entries"][0]["horse_id"] == "B202300327"


def test_id_pattern_does_not_return_path_words():
    assert nar._ID_PATTERN.search("https://db.netkeiba.com/jockey/result/recent/") is None
    assert nar._ID_PATTERN.search("https://db.netkeiba.com/jockey/result/recent/05685/").group(1) == "05685"


def test_discover_filters_jra_and_date_mismatch():
    keep, skipped = nar.discover_nar_race_ids(_html("list_20260929.html"), "20260929")
    assert keep and all(r[6:10] == "0929" and r[4:6] not in nar.JRA_TRACK_CODES for r in keep)
    keep2, skipped2 = nar.discover_nar_race_ids("race_id=202605040211 race_id=202630092801 race_id=202630092901", "20260929")
    assert keep2 == ["202630092901"] and set(skipped2) == {"202605040211", "202630092801"}


class _Fetcher:
    def __init__(self, html):
        self.html, self.calls = html, 0

    def get(self, url):
        self.calls += 1
        return type("R", (), {"text": self.html})()


def test_fetch_and_store_writes_and_reuses_cache():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    cache = TwoStageCache(conn)
    f = _Fetcher(_html("result_202643092911.html"))
    out = nar.fetch_and_store_nar_race("202643092911", f, cache, conn, known_date="2026-09-29")
    assert out["status"] == "stored" and out["entries"] == 10 and out["payouts"] >= 10
    assert storage.get_race(conn, "202643092911")["date"] == "2026-09-29"
    nar.fetch_and_store_nar_race("202643092911", f, cache, conn, known_date="2026-09-29")
    assert f.calls == 1  # 2回目はキャッシュ


def test_abnormal_page_is_not_cached_or_stored():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    cache = TwoStageCache(conn)
    with pytest.raises(nar.NarPageError):
        nar.fetch_and_store_nar_race("202643092911", _Fetcher("<html><body>メンテナンス中</body></html>"), cache, conn, "2026-09-29")
    assert cache.get(nar.NAR_RESULT_URL.format(race_id="202643092911")) is None
    assert storage.get_race(conn, "202643092911") is None


def test_page_with_stopped_horse_reads_all_rows():
    # 競走中止の馬の行だけに HorseList が付くページ(照合で発見)。全行を読み、中止扱いにしない
    html = _html("result_202648042411.html")
    res = nar.parse_nar_race_result(html, "202648042411")
    by_num = {e["horse_number"]: e for e in res["entries"]}
    assert len(res["entries"]) == 11 and by_num[5]["finish_position"] == 1
    assert by_num[5]["passing_order"] == "2-1-1" and by_num[9]["passing_order"] == "10-6-7"  # db.netkeiba の「通過」
    assert by_num[2]["finish_position"] is None and by_num[2]["passing_order"] is None  # 中止の馬
    assert not nar.is_cancelled_page(html, res["entries"])


def test_two_lap_corner_headings():
    res = nar.parse_nar_race_result(_html("result_202643060211.html"), "202643060211")
    by_num = {e["horse_number"]: e for e in res["entries"]}
    assert by_num[9]["passing_order"] == "7-7-2-2" and by_num[3]["passing_order"] == "3-3-1-1"  # 「2周目 3コーナー」
    assert res["notes"] == []
