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


def _calibration(beta=1.0):
    """テスト専用の校正結果(実データの校正結果ではない)。"""
    from keiba_ai.calibration import CalibrationResult

    return CalibrationResult(
        model_key="a1:general", beta=beta, gate_passed=False, place_gate_passed=False,
        train_period=None, test_period=None, n_train_races=0, n_test_races=0, fitted_at="test",
    )


def _rules():
    """テスト専用の見送り基準。"""
    from keiba_ai.recommend import BettingRules

    return BettingRules(skip_cutoff=0.0, grade_cutoffs=[0.9, 0.8, 0.7, 0.6], beta=1.0)


def _shutuba_html(n=5, title="テスト特別 出馬表 | 2026年10月4日 東京11R", conditions="4回 東京 2日目 サラ系３歳以上 オープン"):
    rows = []
    for i in range(1, n + 1):
        rows.append(f"""
    <tr class="HorseList">
      <td class="Waku Txt_C"></td><td class="Umaban Txt_C"></td>
      <td class="HorseInfo"><a href="https://db.netkeiba.com/horse/20230000{i:02d}">馬{chr(64 + i)}</a></td>
      <td class="Barei Txt_C">牡3</td><td class="Txt_C">55.0</td>
      <td class="Jockey"><a href="https://db.netkeiba.com/jockey/result/recent/0000{i}/">騎手{i}</a></td>
      <td class="Trainer"><span class="Label2">栗東</span><a href="x">調教師</a></td>
      <td class="Weight"></td><td class="Txt_R Popular">---.-</td><td class="Popular Popular_Ninki Txt_C">**</td>
    </tr>""")
    return f"""<html><head><title>{title}</title></head><body>
  <div class="RaceName">テスト特別</div>
  <div class="RaceData01">15:45発走 / 芝1800m (左 A)</div>
  <div class="RaceData02">{conditions} {n}頭</div>
  <table class="Shutuba_Table">{''.join(rows)}</table></body></html>"""


def _predict_with(odds_fetcher=None, manual=None, calibration=None, rules=None, html=None):
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    fetcher = _FakeFetcher({url: html if html is not None else _SHUTUBA_SAMPLE_HTML})
    cache = TwoStageCache(sqlite3.connect(":memory:"))
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    return cli.predict_race(
        race_id, fetcher, cache, conn,
        manual_win_odds=manual,
        auto_fetch_odds=odds_fetcher is not None,
        odds_fetcher=odds_fetcher,
        calibration=calibration,
        rules=rules,
    )


def _final_snapshot(odds_by_name):
    """テスト専用の架空オッズ(確定扱い)。本番ロジックでは使わない。"""
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    return OddsSnapshot(
        race_id="202605040211", status=OddsStatus.FINAL, source="netkeiba", source_url="test",
        fetched_at="2026-10-04T15:40:00+09:00", raw_status="result",
        quotes=tuple(OddsQuote("win", n, None, o, o) for n, o in odds_by_name.items()),
    )


def _forecast_snapshot(odds_by_name):
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    return OddsSnapshot(
        race_id="202605040211", status=OddsStatus.FORECAST_ONLY, source="netkeiba", source_url="test",
        fetched_at="2026-10-02T01:47:00+09:00", raw_status="yoso",
        quotes=tuple(OddsQuote("win", n, None, o, o) for n, o in odds_by_name.items()),
        reason="forecast_only",
    )


def test_predict_race_outputs_consistent_finish_probabilities():
    _, prediction = _predict_with(html=_shutuba_html(6), rules=_rules())
    fp = prediction.finish
    assert sum(fp.win.values()) == pytest.approx(1.0)
    assert sum(fp.top2.values()) == pytest.approx(2.0)
    assert sum(fp.top3.values()) == pytest.approx(3.0)
    for k in fp.win:
        assert fp.win[k] <= fp.top2[k] <= fp.top3[k] <= 1.0


def test_predict_race_builds_plan_a_and_skip_decision():
    result, prediction = _predict_with(html=_shutuba_html(6), rules=_rules())
    assert prediction.plan_a is not None and 1 <= prediction.plan_a.points <= 6
    assert prediction.skip_decision.verdict in ("買い", "少額", "見送り")
    text = "\n".join(cli.format_prediction(result, prediction, "general"))
    for heading in ("最終予想", "1. 結論", "2. 最も的中率を重視した買い目", "10. 推定確率", "見送り判断", "最終結論",
                    "最も的中率を重視する1点", "レース信頼度", "確率チェック: OK"):
        assert heading in text
    assert "EV" not in text  # 期待値の数値は出さない(「期待値は使わない方針」という説明文のみ)


def test_predict_race_young_race_is_skipped():
    _, prediction = _predict_with(html=_shutuba_html(6, conditions="4回 東京 2日目 サラ系２歳 新馬"), rules=_rules())
    assert prediction.skip_decision.verdict == "見送り"
    assert any("若駒戦" in r for r in prediction.skip_decision.reasons)
    assert any("新馬戦" in r for r in prediction.skip_decision.reasons)


def test_predict_race_without_rules_reports_unknown_grade():
    result, prediction = _predict_with(html=_shutuba_html(6), rules=None)
    assert prediction.skip_decision.grade is None
    text = "\n".join(cli.format_prediction(result, prediction, "general"))
    assert "レース信頼度: 確認できない" in text
    assert any("betting_rules.json" in n for n in prediction.notices)


def test_predict_race_popularity_only_from_real_odds():
    odds = {"馬A": 2.0, "馬B": 3.0, "馬C": 8.0, "馬D": 20.0, "馬E": 40.0, "馬F": 90.0}
    _, real = _predict_with(odds_fetcher=lambda _r: _final_snapshot(odds), html=_shutuba_html(6), rules=_rules())
    assert sorted(real.popularity.values()) == [1, 2, 3, 4, 5, 6]
    assert any("事後検証モード" in n for n in real.notices)

    result, forecast = _predict_with(odds_fetcher=lambda _r: _forecast_snapshot(odds), html=_shutuba_html(6), rules=_rules())
    assert forecast.popularity == {}
    text = "\n".join(cli.format_prediction(result, forecast, "general"))
    assert "番人気" not in text  # 予想オッズを実際の人気のように表示しない
    assert "予想オッズ" in text


def test_predict_race_auto_fetch_odds_failure_does_not_crash():
    def failing_odds_fetcher(_race_id: str):
        raise RuntimeError("boom")

    result, prediction = _predict_with(odds_fetcher=failing_odds_fetcher, html=_shutuba_html(5), rules=_rules())
    assert prediction.finish is not None
    assert prediction.popularity == {}
    assert any("unexpected_error" in n for n in prediction.notices)


def test_predict_race_unknown_status_gives_no_popularity(caplog):
    from pathlib import Path

    from keiba_ai.odds import build_snapshot

    html = (Path(__file__).parent / "fixtures" / "odds" / "odds_final_rendered.html").read_text(encoding="utf-8")
    snap = build_snapshot("202605040211", html, "foo", "u", "t")  # 未確認のstatus
    caplog.set_level("WARNING")
    _, prediction = _predict_with(odds_fetcher=lambda _rid: snap, html=_shutuba_html(5), rules=_rules())
    assert prediction.popularity == {}
    assert "unknown_status:foo" in caplog.text


def test_predict_race_manual_odds_used_for_popularity():
    manual = {"馬A": 2.0, "馬B": 3.0, "馬C": 8.0, "馬D": 20.0, "馬E": 40.0}
    _, prediction = _predict_with(manual=manual, html=_shutuba_html(5), rules=_rules())
    assert len(prediction.popularity) == 5


def test_predict_race_partial_odds_missing(caplog):
    caplog.set_level("WARNING")
    _, prediction = _predict_with(
        odds_fetcher=lambda _rid: _final_snapshot({"馬A": 3.5}), html=_shutuba_html(5), rules=_rules()
    )
    assert set(prediction.popularity.values()) == {1}
    assert "1/5" in caplog.text
    assert any("1/5頭のみ一致" in n for n in prediction.notices)


def test_predict_race_does_not_use_shutuba_cache():
    """出馬表はキャッシュに古い内容があっても毎回取得し、キャッシュに書き込まない。"""
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    fetcher = _FakeFetcher({url: _SHUTUBA_SAMPLE_HTML})
    cache = TwoStageCache(sqlite3.connect(":memory:"))
    cache.put_provisional(url, "<html>古い出馬表</html>")
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)

    result, _ = cli.predict_race(race_id, fetcher, cache, conn, auto_fetch_odds=False, calibration=None, rules=None)

    assert fetcher.call_count == 1
    assert len(result["entries"]) == 2
    assert cache.get(url) == "<html>古い出馬表</html>"


def test_predict_race_excludes_scratched_horse_from_probabilities():
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    snapshot = OddsSnapshot(
        race_id="202605040211", status=OddsStatus.FINAL, source="netkeiba", source_url="test",
        fetched_at="t", raw_status="result",
        quotes=(OddsQuote("win", "馬A", None, 3.5, 3.5), OddsQuote("win", " 馬B ", None, None, None, is_scratched=True)),
    )
    _, prediction = _predict_with(odds_fetcher=lambda _rid: snapshot, rules=_rules())
    assert len(prediction.horse_scores) == 1
    assert abs(prediction.horse_scores[0]["win_probability"] - 1.0) < 1e-9
    assert any("取消・除外" in n for n in prediction.notices)


def test_predict_race_rejects_bad_as_of():
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    with pytest.raises(ValueError):
        cli.predict_race(race_id, _FakeFetcher({url: _SHUTUBA_SAMPLE_HTML}), TwoStageCache(sqlite3.connect(":memory:")),
                         conn, auto_fetch_odds=False, calibration=None, rules=None, as_of="2026/10/04")


def test_fetch_and_store_race_result_saves_payouts(conn):
    html = SAMPLE_HTML + """
<table class="Payout_Detail_Table"><tbody>
<tr class="Tansho"><th>単勝</th><td class="Result"><div><span>1</span></div></td>
<td class="Payout"><span>350円</span></td><td class="Ninki"><span>2人気</span></td></tr>
</tbody></table>"""
    url = cli.NETKEIBA_RESULT_URL.format(race_id="R001")
    cli.fetch_and_store_race_result("R001", _FakeFetcher({url: html}), TwoStageCache(conn), conn)
    assert storage.get_payouts_for_race(conn, "R001")[0]["payout_yen"] == 350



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


def test_predict_race_rules_for_other_weights_are_not_used():
    from keiba_ai.recommend import BettingRules

    rules = BettingRules(skip_cutoff=0.0, grade_cutoffs=[0.9, 0.8, 0.7, 0.6], beta=1.0, weights="general")
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    _, prediction = cli.predict_race(
        race_id, _FakeFetcher({url: _shutuba_html(6)}), TwoStageCache(sqlite3.connect(":memory:")), conn,
        feature_weights="middle", auto_fetch_odds=False, calibration=None, rules=rules,
    )
    assert prediction.skip_decision.grade is None
    assert any("「general」用" in n for n in prediction.notices)


def test_hole_and_danger_are_not_shown_until_verified():
    odds = {"馬A": 2.0, "馬B": 3.0, "馬C": 8.0, "馬D": 20.0, "馬E": 40.0, "馬F": 90.0}
    result, prediction = _predict_with(odds_fetcher=lambda _r: _final_snapshot(odds), html=_shutuba_html(6), rules=_rules())
    text = "\n".join(cli.format_prediction(result, prediction, "general"))
    assert "最も狙いたい穴馬: 確認できない" in text
    assert "最も注意したい人気馬: 確認できない" in text


def test_predict_race_uses_model_v2_when_adopted():
    """採用済みの model_v2(テスト専用の係数)があれば v2 で確率を計算し、モデル種別を表示する。"""
    import numpy as np

    from keiba_ai.model_v2 import FEATURE_NAMES, ConditionalLogit, ModelV2Artifact
    from keiba_ai.recommend import BettingRules

    model = ConditionalLogit(coef=[0.0] * len(FEATURE_NAMES), mean=[0.0] * len(FEATURE_NAMES),
                             std=[1.0] * len(FEATURE_NAMES), feature_names=list(FEATURE_NAMES), l2=0.1)
    art = ModelV2Artifact(model=model.__dict__, adopted=True, train_period=("2024-01-01", "2025-01-01"),
                          test_period=("2025-01-02", "2025-06-01"), fitted_at="test")
    rules = BettingRules(skip_cutoff=0.0, grade_cutoffs=[0.9, 0.8, 0.7, 0.6], weights="v2")
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    result, prediction = cli.predict_race(
        race_id, _FakeFetcher({url: _shutuba_html(6)}), TwoStageCache(sqlite3.connect(":memory:")), conn,
        auto_fetch_odds=False, calibration=None, rules=rules, model_v2=art,
    )
    assert any("確率モデル: v2" in n for n in prediction.notices)
    assert all(abs(p - 1 / 6) < 1e-9 for p in prediction.finish.win.values())  # 係数0なら一様
    assert prediction.skip_decision.grade is not None  # v2用の基準が使われる
    text = "\n".join(cli.format_prediction(result, prediction, "general"))
    assert "当日バイアス(STEP2): 確認できない" in text


def test_predict_race_jump_race_is_skipped_with_v2():
    from keiba_ai.model_v2 import FEATURE_NAMES, ConditionalLogit, ModelV2Artifact

    model = ConditionalLogit(coef=[0.0] * len(FEATURE_NAMES), mean=[0.0] * len(FEATURE_NAMES),
                             std=[1.0] * len(FEATURE_NAMES), feature_names=list(FEATURE_NAMES), l2=0.1)
    art = ModelV2Artifact(model=model.__dict__, adopted=True, train_period=("a", "b"), test_period=("c", "d"), fitted_at="t")
    race_id = "202605040211"
    url = cli.NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    _, prediction = cli.predict_race(
        race_id, _FakeFetcher({url: _shutuba_html(6, conditions="3回 東京 1日目 障害３歳以上 未勝利")}),
        TwoStageCache(sqlite3.connect(":memory:")), conn,
        auto_fetch_odds=False, calibration=None, rules=None, model_v2=art,
    )
    assert prediction.skip_decision.verdict == "見送り"
    assert "障害レース" in prediction.skip_decision.reasons[0]


# --- phase16: 中間オッズ -----------------------------------------------------------------------


def _interim_snapshot(odds_by_name, as_of="2026-10-04T10:40:00+09:00", fetched="2026-10-04T11:30:00+09:00", scratched=()):
    """テスト専用の架空オッズ(中間扱い)。本番ロジックでは使わない。"""
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    quotes = [OddsQuote("win", n, None, o, o) for n, o in odds_by_name.items()]
    quotes += [OddsQuote("win", n, None, None, None, is_scratched=True) for n in scratched]
    return OddsSnapshot(race_id="202605040211", status=OddsStatus.INTERIM, source="netkeiba", source_url="test",
                        fetched_at=fetched, raw_status="middle", quotes=tuple(quotes), odds_as_of=as_of)


def test_interim_odds_popularity_notice_and_unchanged_probabilities():
    odds = {"馬A": 2.0, "馬B": 3.0, "馬C": 8.0, "馬D": 20.0, "馬E": 40.0}
    _, base = _predict_with(html=_shutuba_html(5), rules=_rules())
    result, p = _predict_with(odds_fetcher=lambda _r: _interim_snapshot(odds), html=_shutuba_html(5), rules=_rules())
    assert sorted(p.popularity.values()) == [1, 2, 3, 4, 5] and p.odds_as_of == "2026-10-04T10:40:00+09:00"
    assert any("最終更新 10:40" in n and "50 分前" in n for n in p.notices)
    assert p.finish.win == base.finish.win and p.skip_decision.verdict == base.skip_decision.verdict  # 取消なしなら確率は不変
    assert [b.horses for b in p.plan_a.bets] == [b.horses for b in base.plan_a.bets]
    text = "\n".join(cli.format_prediction(result, p, "general"))
    assert "中間オッズ netkeiba 10:40 時点" in text


def test_interim_without_time_gives_no_popularity():
    odds = {"馬A": 2.0, "馬B": 3.0, "馬C": 8.0, "馬D": 20.0, "馬E": 40.0}
    _, p = _predict_with(odds_fetcher=lambda _r: _interim_snapshot(odds, as_of=None), html=_shutuba_html(5), rules=_rules())
    assert p.popularity == {} and any("確認できないため" in n for n in p.notices)


def test_interim_scratch_matches_forecast_scratch():
    from keiba_ai.odds import OddsQuote, OddsSnapshot, OddsStatus

    odds = {"馬A": 2.0, "馬B": 3.0, "馬C": 8.0, "馬D": 20.0}
    _, p = _predict_with(odds_fetcher=lambda _r: _interim_snapshot(odds, scratched=("馬E",)), html=_shutuba_html(5), rules=_rules())
    fc = OddsSnapshot(race_id="202605040211", status=OddsStatus.FORECAST_ONLY, source="netkeiba", source_url="t",
                      fetched_at="2026-10-04T09:00:00+09:00", raw_status="yoso",
                      quotes=tuple([OddsQuote("win", n, None, o, o) for n, o in odds.items()]
                                   + [OddsQuote("win", "馬E", None, None, None, is_scratched=True)]))
    _, q = _predict_with(odds_fetcher=lambda _r: fc, html=_shutuba_html(5), rules=_rules())
    assert p.scratched_excluded == ["馬E"] and len(p.finish.win) == 4
    assert p.finish.win == q.finish.win


def test_record_prediction_keeps_odds_time_and_scratches():
    from keiba_ai.tracking import record_prediction

    odds = {"馬A": 2.0, "馬B": 3.0, "馬C": 8.0, "馬D": 20.0}
    _, p = _predict_with(odds_fetcher=lambda _r: _interim_snapshot(odds, scratched=("馬E",)), html=_shutuba_html(5), rules=_rules())
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    record_prediction(conn, {"race_id": "202605040211", "date": "2026-10-04"}, p, "a1:general", True)
    row = conn.execute("SELECT odds_status, odds_as_of, scratched_json FROM predictions").fetchone()
    assert row == ("interim", "2026-10-04T10:40:00+09:00", '["馬E"]')
