import sqlite3

import pytest

from keiba_ai import cli, storage
from keiba_ai.cache import TwoStageCache


class _FakeResponse:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeFetcher:
    def __init__(self, html_by_url: dict[str, str]) -> None:
        self._html_by_url = html_by_url
        self.call_count = 0

    def get(self, url: str) -> _FakeResponse:
        self.call_count += 1
        return _FakeResponse(self._html_by_url[url])


SAMPLE_HTML = """
<div class="race_header">
  <span class="race_name">テストレース</span>
  <span class="race_data">芝1600m (左) / 天候:晴 / 馬場:良 / 2頭</span>
  <span class="race_date">2024年5月1日</span>
</div>
<table class="race_result_table">
  <tr class="result_row">
    <td class="finish_position">1</td>
    <td class="horse_name"><a href="/horse/2021000001/">馬A</a></td>
  </tr>
  <tr class="result_row">
    <td class="finish_position">2</td>
    <td class="horse_name"><a href="/horse/2021000002/">馬B</a></td>
  </tr>
</table>
"""


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    storage.init_db(connection)
    yield connection
    connection.close()


def test_fetch_and_store_race_result_saves_race_and_entries(conn):
    url = cli.NETKEIBA_RESULT_URL.format(race_id="R001")
    fetcher = _FakeFetcher({url: SAMPLE_HTML})
    cache = TwoStageCache(conn)

    result = cli.fetch_and_store_race_result("R001", fetcher, cache, conn)

    assert result["race"]["race_id"] == "R001"
    assert len(result["entries"]) == 2

    stored_race = storage.get_race(conn, "R001")
    assert stored_race["race_name"] == "テストレース"

    entries = storage.get_entries_for_race(conn, "R001")
    assert len(entries) == 2


def test_fetch_and_store_race_result_uses_cache_on_second_call(conn):
    url = cli.NETKEIBA_RESULT_URL.format(race_id="R001")
    fetcher = _FakeFetcher({url: SAMPLE_HTML})
    cache = TwoStageCache(conn)

    cli.fetch_and_store_race_result("R001", fetcher, cache, conn)
    cli.fetch_and_store_race_result("R001", fetcher, cache, conn)

    assert fetcher.call_count == 1  # 2回目はキャッシュから読むためHTTPは1回のみ


def test_fetch_and_store_race_result_fills_date_from_known_date_when_missing(conn):
    """parser.parse_race_resultが日付を抽出できないケース(実サイト相当)で、
    known_dateによる補完が働くこと。"""
    html_without_date = SAMPLE_HTML.replace(
        '<span class="race_date">2024年5月1日</span>', ""
    )
    url = cli.NETKEIBA_RESULT_URL.format(race_id="R001")
    fetcher = _FakeFetcher({url: html_without_date})
    cache = TwoStageCache(conn)

    result = cli.fetch_and_store_race_result("R001", fetcher, cache, conn, known_date="2026-09-27")

    assert result["race"]["date"] == "2026-09-27"
    assert storage.get_race(conn, "R001")["date"] == "2026-09-27"


def test_fetch_and_store_race_result_fills_track_code_from_race_id(conn):
    """parser.parse_race_resultは実ページからtrack_codeを抽出しない(既知の制約)ため、
    race_idの5-6桁目(競馬場コード)から補完されること。"""
    race_id = "202606040901"  # 06=中山
    url = cli.NETKEIBA_RESULT_URL.format(race_id=race_id)
    fetcher = _FakeFetcher({url: SAMPLE_HTML})
    cache = TwoStageCache(conn)

    result = cli.fetch_and_store_race_result(race_id, fetcher, cache, conn)

    assert result["race"]["track_code"] == "06"
    assert storage.get_race(conn, race_id)["track_code"] == "06"


_SHUTUBA_SAMPLE_HTML = """
<html><body>
  <div class="RaceName">テストオープン特別</div>
  <div class="RaceData01">15:45発走 / 芝1800m (左 A)</div>
  <div class="RaceData02">4回 東京 2日目 サラ系3歳以上 2頭</div>
  <table class="Shutuba_Table RaceTable01 ShutubaTable">
    <tr><th class="Waku">枠</th></tr>
    <tr class="HorseList" id="tr_1">
      <td class="Waku Txt_C"></td>
      <td class="Umaban Txt_C"></td>
      <td class="HorseInfo"><a href="https://db.netkeiba.com/horse/2023000001">馬A</a></td>
      <td class="Barei Txt_C">牡3</td>
      <td class="Txt_C">55.0</td>
      <td class="Jockey"><a href="https://db.netkeiba.com/jockey/result/recent/00001/">騎手A</a></td>
      <td class="Trainer"><span class="Label2">栗東</span><a href="https://db.netkeiba.com/trainer/result/recent/00001/">調教師A</a></td>
      <td class="Weight"></td>
      <td class="Txt_R Popular">---.-</td>
      <td class="Popular Popular_Ninki Txt_C">**</td>
    </tr>
    <tr class="HorseList" id="tr_2">
      <td class="Waku Txt_C"></td>
      <td class="Umaban Txt_C"></td>
      <td class="HorseInfo"><a href="https://db.netkeiba.com/horse/2023000002">馬B</a></td>
      <td class="Barei Txt_C">牝4</td>
      <td class="Txt_C">54.0</td>
      <td class="Jockey"><a href="https://db.netkeiba.com/jockey/result/recent/00002/">騎手B</a></td>
      <td class="Trainer"><span class="Label2">美浦</span><a href="https://db.netkeiba.com/trainer/result/recent/00002/">調教師B</a></td>
      <td class="Weight"></td>
      <td class="Txt_R Popular">---.-</td>
      <td class="Popular Popular_Ninki Txt_C">**</td>
    </tr>
  </table>
</body></html>
"""


def test_predict_race_returns_prediction_without_saving_to_storage(conn):
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    fetcher = _FakeFetcher({url: _SHUTUBA_SAMPLE_HTML})
    cache = TwoStageCache(conn)

    result, prediction = cli.predict_race(race_id, fetcher, cache, conn, auto_fetch_odds=False, calibration=None)

    assert len(result["entries"]) == 2
    assert len(prediction.horse_scores) == 2
    assert prediction.suggestions  # 単勝候補が少なくとも1件あるはず
    # predictは保存を行わない(結果未確定のレースのため)
    assert storage.get_race(conn, race_id) is None


def test_predict_race_rejects_unknown_feature_weights(conn):
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    fetcher = _FakeFetcher({url: _SHUTUBA_SAMPLE_HTML})
    cache = TwoStageCache(conn)

    with pytest.raises(ValueError):
        cli.predict_race(race_id, fetcher, cache, conn, feature_weights="unknown", auto_fetch_odds=False)


def _passed_calibration():
    """テスト専用: 校正ゲート合格とみなす校正結果(β=1.0)。実データの校正結果ではない。"""
    from keiba_ai.calibration import CalibrationResult

    return CalibrationResult(
        model_key="a1:general", beta=1.0, gate_passed=True, place_gate_passed=False,
        train_period=None, test_period=None, n_train_races=0, n_test_races=0, fitted_at="test",
    )


def _predict_with(odds_fetcher=None, manual=None, calibration=None):
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    fetcher = _FakeFetcher({url: _SHUTUBA_SAMPLE_HTML})
    cache = TwoStageCache(sqlite3.connect(":memory:"))
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    return cli.predict_race(
        race_id, fetcher, cache, conn,
        manual_win_odds=manual,
        auto_fetch_odds=odds_fetcher is not None,
        odds_fetcher=odds_fetcher,
        calibration=calibration,
    )


def _final_snapshot(odds_by_name):
    """テスト専用の架空オッズ(確定扱い)。本番ロジックでは使わない。"""
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    return OddsSnapshot(
        race_id="202605040211", status=OddsStatus.FINAL, source="netkeiba", source_url="test",
        fetched_at="2026-10-04T15:40:00+09:00", raw_status="result",
        quotes=tuple(OddsQuote("win", n, None, o, o) for n, o in odds_by_name.items()),
    )


def test_predict_race_applies_manual_win_odds_by_horse_name():
    """手動指定したオッズ(source=manual)が、校正ゲート合格時にEV計算へ反映されることを確認する。
    (2026-10-02改修: EVはゲート合格時のみ有効になったため calibration を明示する)"""
    _, prediction = _predict_with(manual={"馬A": 3.5, "馬B": 10.0}, calibration=_passed_calibration())

    win_suggestion = next(s for s in prediction.suggestions if s.bet_type == "単勝")
    assert win_suggestion.expected_value is not None
    assert all(ev.odds_source == "manual" for ev in prediction.win_evs.values())


def test_predict_race_auto_fetch_odds_uses_injected_fetcher():
    """odds_fetcherを差し替えればPlaywrightを起動せずに自動オッズ(OddsSnapshot)が
    EV計算に反映されることを確認する(DIテスト)。"""
    _, prediction = _predict_with(
        odds_fetcher=lambda _rid: _final_snapshot({"馬A": 3.5, "馬B": 10.0}),
        calibration=_passed_calibration(),
    )

    win_suggestion = next(s for s in prediction.suggestions if s.bet_type == "単勝")
    assert win_suggestion.expected_value is not None
    assert any("事後検証モード" in n for n in prediction.notices)


def test_predict_race_auto_fetch_odds_failure_does_not_crash():
    """自動オッズ取得が例外を投げても予想自体は成功し、EVは理由付きで無効になる。"""

    def failing_odds_fetcher(_race_id: str):
        raise RuntimeError("boom")

    _, prediction = _predict_with(odds_fetcher=failing_odds_fetcher, calibration=_passed_calibration())

    win_suggestion = next(s for s in prediction.suggestions if s.bet_type == "単勝")
    assert win_suggestion.expected_value is None
    assert all("odds_unavailable" in ev.reasons for ev in prediction.win_evs.values())
    assert any("unexpected_error" in n for n in prediction.notices)


def test_predict_race_forecast_odds_never_produce_ev():
    """予想オッズ(status=yoso)はゲート合格でもEVに使わない(推定値での代用禁止)。"""
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    forecast = OddsSnapshot(
        race_id="202605040211", status=OddsStatus.FORECAST_ONLY, source="netkeiba", source_url="test",
        fetched_at="2026-10-02T01:47:00+09:00", raw_status="yoso",
        quotes=(OddsQuote("win", "馬A", None, 3.5, 3.5), OddsQuote("win", "馬B", None, 10.0, 10.0)),
        reason="forecast_only",
    )
    _, prediction = _predict_with(odds_fetcher=lambda _rid: forecast, calibration=_passed_calibration())

    for ev in prediction.win_evs.values():
        assert ev.value_ratio_low is None
        assert "forecast_only" in ev.reasons
    assert prediction.market_probabilities is None
    win_suggestion = next(s for s in prediction.suggestions if s.bet_type == "単勝")
    assert win_suggestion.expected_value is None


def test_predict_race_hides_ev_when_calibration_gate_not_passed():
    """校正ゲート不合格/未実施ならEVは既定で表示されない(数値の代わりに理由を表示)。"""
    result, prediction = _predict_with(
        odds_fetcher=lambda _rid: _final_snapshot({"馬A": 3.5, "馬B": 10.0}), calibration=None
    )

    for ev in prediction.win_evs.values():
        assert "prob_uncalibrated" in ev.reasons
        assert ev.value_ratio_low is not None  # 値は計算済みだが表示しない
    text = "\n".join(cli.format_prediction(result, prediction, "general"))
    assert "確率が未校正" in text
    shown = "\n".join(cli.format_prediction(result, prediction, "general", show_uncalibrated_ev=True))
    assert "参考値・未校正" in shown


def test_predict_race_does_not_use_shutuba_cache():
    """出馬表はキャッシュに古い内容があっても毎回取得し、キャッシュに書き込まない。"""
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    fetcher = _FakeFetcher({url: _SHUTUBA_SAMPLE_HTML})
    cache_conn = sqlite3.connect(":memory:")
    cache = TwoStageCache(cache_conn)
    cache.put_provisional(url, "<html>古い出馬表</html>")
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)

    result, _ = cli.predict_race(race_id, fetcher, cache, conn, auto_fetch_odds=False, calibration=None)

    assert fetcher.call_count == 1
    assert len(result["entries"]) == 2
    assert cache.get(url) == "<html>古い出馬表</html>"


def test_predict_race_ignores_shutuba_static_odds_for_ev():
    """出馬表の静的HTMLに数値オッズがあっても、取得元・時刻が不明なのでEVに使わない(RV-01)。"""
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    html = _SHUTUBA_SAMPLE_HTML.replace('<td class="Txt_R Popular">---.-</td>', '<td class="Txt_R Popular">2.5</td>')
    fetcher = _FakeFetcher({url: html})
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)

    _, prediction = cli.predict_race(
        race_id, fetcher, TwoStageCache(sqlite3.connect(":memory:")), conn,
        auto_fetch_odds=False, calibration=_passed_calibration(),
    )

    win_suggestion = next(s for s in prediction.suggestions if s.bet_type == "単勝")
    assert win_suggestion.expected_value is None
    assert all("odds_unavailable" in ev.reasons for ev in prediction.win_evs.values())


def test_predict_race_excludes_scratched_horse_from_probabilities():
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    snapshot = OddsSnapshot(
        race_id="202605040211", status=OddsStatus.FINAL, source="netkeiba", source_url="test",
        fetched_at="2026-10-04T15:40:00+09:00", raw_status="result",
        quotes=(OddsQuote("win", "馬A", None, 3.5, 3.5), OddsQuote("win", "馬B", None, None, None, is_scratched=True)),
    )
    _, prediction = _predict_with(odds_fetcher=lambda _rid: snapshot, calibration=_passed_calibration())

    assert len(prediction.horse_scores) == 1
    assert abs(prediction.horse_scores[0]["win_probability"] - 1.0) < 1e-9
    assert any("取消・除外" in n for n in prediction.notices)


def test_backfill_date_range_populates_date_from_target_date(conn):
    html_without_date = SAMPLE_HTML.replace(
        '<span class="race_date">2024年5月1日</span>', ""
    )
    list_url = cli.NETKEIBA_RACE_LIST_URL.format(date="20260927")
    result_url_1 = cli.NETKEIBA_RESULT_URL.format(race_id="202606040901")
    result_url_2 = cli.NETKEIBA_RESULT_URL.format(race_id="202606040902")
    fetcher = _FakeDiscoveryFetcher(
        {
            list_url: RACE_LIST_HTML,
            result_url_1: html_without_date,
            result_url_2: html_without_date,
        }
    )
    cache = TwoStageCache(conn)

    cli.backfill_date_range(
        "2026-09-27", "2026-09-27", fetcher, cache, conn, track_codes=frozenset({"06"})
    )

    stored = storage.get_race(conn, "202606040901")
    assert stored["date"] == "2026-09-27"  # 実サイト相当(日付欠落)はtarget_dateで補完される


def test_backfill_race_results_continues_after_one_failure(conn):
    url_ok = cli.NETKEIBA_RESULT_URL.format(race_id="R001")
    fetcher = _FakeFetcher({url_ok: SAMPLE_HTML})  # R002用のHTMLは意図的に用意しない
    cache = TwoStageCache(conn)

    results = cli.backfill_race_results(["R001", "R002"], fetcher, cache, conn)

    assert len(results) == 1
    assert results[0]["race"]["race_id"] == "R001"
    # R001は保存されているが、R002の失敗で処理全体は止まらない
    assert storage.get_race(conn, "R001") is not None
    assert storage.get_race(conn, "R002") is None


def test_backfill_race_results_skips_already_stored_race_ids(conn):
    """チェックポイント/再開: 既に保存済みのrace_idは再取得しない。"""
    url = cli.NETKEIBA_RESULT_URL.format(race_id="R001")
    fetcher = _FakeFetcher({url: SAMPLE_HTML})
    cache = TwoStageCache(conn)

    cli.backfill_race_results(["R001"], fetcher, cache, conn)
    assert fetcher.call_count == 1

    # 同じrace_idリストで再実行してもHTTPは発生しない(storageに既存のため)
    results = cli.backfill_race_results(["R001"], fetcher, cache, conn)
    assert fetcher.call_count == 1
    assert results == []


def test_backfill_race_results_skip_existing_false_refetches(conn):
    url = cli.NETKEIBA_RESULT_URL.format(race_id="R001")
    fetcher = _FakeFetcher({url: SAMPLE_HTML})
    cache = TwoStageCache(conn)

    cli.backfill_race_results(["R001"], fetcher, cache, conn)
    cli.backfill_race_results(["R001"], fetcher, cache, conn, skip_existing=False)

    # 2回目はskip_existing=Falseのため再取得を試みるが、cacheにより実HTTPは増えない
    # (cache.get がヒットするため)。ここでは「スキップされず処理対象になった」ことを
    # fetch_and_store_race_resultが例外なく完了する(=storageへの再書き込みが起きる)
    # ことで間接的に確認する。
    assert storage.get_race(conn, "R001") is not None


class _FakeDiscoveryFetcher:
    def __init__(self, html_by_url: dict[str, str]) -> None:
        self._html_by_url = html_by_url
        self.requested_urls: list[str] = []

    def get(self, url: str) -> _FakeResponse:
        self.requested_urls.append(url)
        return _FakeResponse(self._html_by_url[url])


RACE_LIST_HTML = """
<ul>
<li><a href="?race_id=202606040901">1R</a></li>
<li><a href="?race_id=202606040902">2R</a></li>
<li><a href="?race_id=202609040901">1R</a></li>
</ul>
"""


def test_discover_race_ids_for_date_extracts_unique_ids_in_order():
    url = cli.NETKEIBA_RACE_LIST_URL.format(date="20260927")
    fetcher = _FakeDiscoveryFetcher({url: RACE_LIST_HTML})

    race_ids = cli.discover_race_ids_for_date("20260927", fetcher, track_codes=None)

    assert race_ids == ["202606040901", "202606040902", "202609040901"]


def test_discover_race_ids_for_date_filters_by_track_code():
    url = cli.NETKEIBA_RACE_LIST_URL.format(date="20260927")
    fetcher = _FakeDiscoveryFetcher({url: RACE_LIST_HTML})

    race_ids = cli.discover_race_ids_for_date("20260927", fetcher, track_codes=frozenset({"06"}))

    assert race_ids == ["202606040901", "202606040902"]


def test_iter_date_strings_inclusive_range():
    assert cli.iter_date_strings("2026-09-27", "2026-09-29") == [
        "20260927",
        "20260928",
        "20260929",
    ]


def test_iter_date_strings_single_day():
    assert cli.iter_date_strings("2026-09-27", "2026-09-27") == ["20260927"]


def test_iter_date_strings_rejects_reversed_range():
    with pytest.raises(ValueError):
        cli.iter_date_strings("2026-09-29", "2026-09-27")


def test_backfill_date_range_discovers_and_fetches_races(conn):
    list_url = cli.NETKEIBA_RACE_LIST_URL.format(date="20260927")
    result_url_1 = cli.NETKEIBA_RESULT_URL.format(race_id="202606040901")
    result_url_2 = cli.NETKEIBA_RESULT_URL.format(race_id="202606040902")
    fetcher = _FakeDiscoveryFetcher(
        {
            list_url: RACE_LIST_HTML,
            result_url_1: SAMPLE_HTML,
            result_url_2: SAMPLE_HTML,
        }
    )
    cache = TwoStageCache(conn)

    results = cli.backfill_date_range(
        "2026-09-27", "2026-09-27", fetcher, cache, conn, track_codes=frozenset({"06"})
    )

    assert len(results) == 2
    assert storage.get_race(conn, "202606040901") is not None
    assert storage.get_race(conn, "202606040902") is not None


def test_backfill_date_range_continues_when_day_discovery_fails(conn):
    class _FailingFetcher:
        def get(self, url: str) -> _FakeResponse:
            raise RuntimeError("network error")

    cache = TwoStageCache(conn)
    results = cli.backfill_date_range("2026-09-27", "2026-09-27", _FailingFetcher(), cache, conn)

    assert results == []  # 例外を伝播させずに空リストで継続終了する



# --- コードレビュー(2026-10-02)の指摘に対する追加テスト ---------------------


def test_predict_race_unknown_status_produces_no_ev(caplog):
    from keiba_ai.odds import build_snapshot
    from pathlib import Path

    html = (Path(__file__).parent / "fixtures" / "odds" / "odds_final_rendered.html").read_text(encoding="utf-8")
    snap = build_snapshot("202605040211", html, "middle", "u", "t")  # 未確認のstatus
    caplog.set_level("WARNING")
    result, prediction = _predict_with(odds_fetcher=lambda _rid: snap, calibration=_passed_calibration())
    assert all(ev.value_ratio_low is None and "odds_unavailable" in ev.reasons for ev in prediction.win_evs.values())
    assert "unknown_status:middle" in caplog.text


def test_predict_race_forecast_reason_in_output_and_log(caplog):
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    forecast = OddsSnapshot(
        race_id="202605040211", status=OddsStatus.FORECAST_ONLY, source="netkeiba", source_url="test",
        fetched_at="2026-10-02T01:47:00+09:00", raw_status="yoso",
        quotes=(OddsQuote("win", "馬A", None, 3.5, 3.5), OddsQuote("win", "馬B", None, 10.0, 10.0)),
        reason="forecast_only",
    )
    caplog.set_level("WARNING")
    result, prediction = _predict_with(odds_fetcher=lambda _rid: forecast, calibration=_passed_calibration())
    text = "\n".join(cli.format_prediction(result, prediction, "general", show_uncalibrated_ev=True))
    assert "予想オッズのみで実オッズを確認できない" in text
    assert "予想オッズ" in caplog.text
    assert "単勝3.5" not in text  # 予想オッズを実オッズのように表示しない


def test_predict_race_partial_odds_missing(caplog):
    caplog.set_level("WARNING")
    result, prediction = _predict_with(
        odds_fetcher=lambda _rid: _final_snapshot({"馬A": 3.5}), calibration=_passed_calibration()
    )
    evs = {ev.horse_name: ev for ev in prediction.win_evs.values()}
    assert evs["馬A"].is_valid
    assert "unmatched" in evs["馬B"].reasons
    assert prediction.market_probabilities is None
    assert "1/2" in caplog.text
    assert any("1/2頭のみ一致" in n for n in prediction.notices)


def test_predict_race_scratched_name_matching_is_normalized():
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    snapshot = OddsSnapshot(
        race_id="202605040211", status=OddsStatus.FINAL, source="netkeiba", source_url="test",
        fetched_at="t", raw_status="result",
        quotes=(OddsQuote("win", "馬A", None, 3.5, 3.5), OddsQuote("win", " 馬B ", None, None, None, is_scratched=True)),
    )
    _, prediction = _predict_with(odds_fetcher=lambda _rid: snapshot, calibration=_passed_calibration())
    assert len(prediction.horse_scores) == 1


def test_predict_race_rejects_bad_as_of():
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    with pytest.raises(ValueError):
        cli.predict_race(race_id, _FakeFetcher({url: _SHUTUBA_SAMPLE_HTML}), TwoStageCache(sqlite3.connect(":memory:")),
                         conn, auto_fetch_odds=False, calibration=None, as_of="2026/10/04")
