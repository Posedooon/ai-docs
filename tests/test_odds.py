"""オッズ取得(odds.py / odds_fetcher.py)のテスト(期待値は廃止、2026-10-02 ユーザー決定)。

fixture(tests/fixtures/odds/)は 2026-10-02 に実ページを描画したHTMLを、
オッズ表の先頭3頭だけに切り詰めた最小限のもの(テスト専用・再配布禁止)。
- odds_forecast_rendered.html: 毎日王冠(発売前、netkeiba予想オッズ表示、API status=yoso)
- odds_final_rendered.html: スプリンターズS(確定後、単勝表+複勝表、API status=result)
ネットワークアクセスは行わない。
"""

from pathlib import Path

import pytest

from keiba_ai import odds_fetcher
from keiba_ai.odds import (
    OddsQuote,
    OddsSnapshot,
    OddsStatus,
    build_snapshot,
    detect_bot_block,
    manual_snapshot,
    map_api_status,
    normalize_horse_name,
    parse_jsonp_status,
    parse_odds_tables,
    parse_odds_text,
)

FIXTURES = Path(__file__).parent / "fixtures" / "odds"
FORECAST_HTML = (FIXTURES / "odds_forecast_rendered.html").read_text(encoding="utf-8")
FINAL_HTML = (FIXTURES / "odds_final_rendered.html").read_text(encoding="utf-8")


# --- パース ---------------------------------------------------------------


def test_parse_final_fixture_reads_win_and_place_with_numbers():
    quotes, has_forecast, table_found = parse_odds_tables(FINAL_HTML)
    assert table_found and not has_forecast
    win = {q.horse_name: q for q in quotes if q.bet_type == "win"}
    place = {q.horse_name: q for q in quotes if q.bet_type == "place"}
    # keiba.db の確定単勝オッズ(result.html由来)と一致する値
    assert win["レッドモンレーヴ"].odds_low == 52.3
    assert win["アイサンサン"].odds_low == 56.1
    assert win["ママコチャ"].odds_low == 16.1
    assert win["レッドモンレーヴ"].horse_number == 1
    assert (place["レッドモンレーヴ"].odds_low, place["レッドモンレーヴ"].odds_high) == (9.2, 13.8)


def test_build_snapshot_final_fixture():
    snap = build_snapshot("202606040911", FINAL_HTML, "result", "u", "2026-10-02T01:47:00+09:00")
    assert snap.status == OddsStatus.FINAL
    assert snap.source == "netkeiba"
    assert snap.fetched_at == "2026-10-02T01:47:00+09:00"


def test_build_snapshot_forecast_fixture_is_forecast_only():
    snap = build_snapshot("202605040211", FORECAST_HTML, "yoso", "u", "t")
    assert snap.status == OddsStatus.FORECAST_ONLY
    assert snap.reason == "forecast_only"
    assert snap.quotes_by_name("win")["リアライズシリウス"].odds_low == 3.5


def test_forecast_label_overrides_unexpected_api_status():
    """APIが確定を示してもページ表示が「予想オッズ」なら安全側(FORECAST_ONLY)に倒す。"""
    snap = build_snapshot("r", FORECAST_HTML, "result", "u", "t")
    assert snap.status == OddsStatus.FORECAST_ONLY


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("result", OddsStatus.FINAL),
        ("yoso", OddsStatus.FORECAST_ONLY),
        ("NG", OddsStatus.UNAVAILABLE),
        ("", OddsStatus.UNAVAILABLE),
        (None, OddsStatus.UNAVAILABLE),
        ("middle", OddsStatus.INTERIM),  # 中間オッズ(2026-10-03 の発売中に確認、phase16)
        ("foo", OddsStatus.UNAVAILABLE),  # 未確認の値は安全側
    ],
)
def test_map_api_status(raw, expected):
    assert map_api_status(raw)[0] == expected


def test_unknown_status_reason_is_explicit():
    assert map_api_status("foo")[1] == "unknown_status:foo"


def test_empty_table_is_unavailable():
    html = FINAL_HTML.replace("52.3", "").replace("56.1", "").replace("16.1", "")
    snap = build_snapshot("r", html, "result", "u", "t")
    assert snap.status == OddsStatus.UNAVAILABLE
    assert snap.reason == "no_odds_values"


def test_missing_table_is_unavailable():
    snap = build_snapshot("r", "<html><body>メンテナンス中</body></html>", "result", "u", "t")
    assert snap.status == OddsStatus.UNAVAILABLE
    assert snap.reason == "odds_table_not_found"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("3.5", (3.5, 3.5, False, False, None)),
        ("9.2 - 13.8", (9.2, 13.8, False, False, None)),
        ("取り消し", (None, None, True, False, None)),
        ("除外", (None, None, True, False, None)),
        ("---.-", (None, None, False, False, "missing")),
        ("", (None, None, False, False, "missing")),
        ("0", (None, None, False, False, "invalid_value")),
        ("0.9", (None, None, False, False, "invalid_value")),
        ("abc", (None, None, False, False, "invalid_value")),
        ("nan", (None, None, False, False, "invalid_value")),
        ("13.8 - 9.2", (None, None, False, False, "invalid_value")),
        ("999.9", (999.9, 999.9, False, True, None)),
    ],
)
def test_parse_odds_text(text, expected):
    assert parse_odds_text(text) == expected


def test_parse_jsonp_status():
    assert parse_jsonp_status('jQuery123_456({"status":"yoso","data":"x","reason":"r"})') == "yoso"
    assert parse_jsonp_status('{"status":"result"}') == "result"
    assert parse_jsonp_status("not json") is None


def test_normalize_horse_name():
    assert normalize_horse_name(" リアライズ　シリウス ") == "リアライズシリウス"
    assert normalize_horse_name("ﾘｱﾗｲｽﾞ") == normalize_horse_name("リアライズ")


def test_detect_bot_block():
    assert detect_bot_block("<html>ok</html>", 403) == "http_403"
    assert detect_bot_block("<html>アクセスが制限されています</html>", 200) == "bot_block_suspected"
    assert detect_bot_block(FINAL_HTML, 200) is None


def test_manual_snapshot_applies_validation():
    snap = manual_snapshot("r", {"馬A": 3.5, "馬B": 0.5})
    assert snap.status == OddsStatus.USER_SUPPLIED and snap.source == "manual"
    quotes = snap.quotes_by_name("win")
    assert quotes["馬A"].usable
    assert quotes["馬B"].invalid_reason == "invalid_value"


# --- 取得(描画は差し替え) ---------------------------------------------------


def _renderer(html, api_status, http_status=200):
    def render(url, ua, wait, timeout):
        return odds_fetcher._RenderResult(html, http_status, api_status)

    return render


def test_fetch_odds_snapshot_final(caplog):
    snap = odds_fetcher.fetch_odds_snapshot(
        "202606040911", "ua", sleep=lambda s: None, renderer=_renderer(FINAL_HTML, "result")
    )
    assert snap.status == OddsStatus.FINAL
    assert snap.source_url.endswith("race_id=202606040911&type=b1")


def test_fetch_odds_snapshot_forecast_logs_warning(caplog):
    caplog.set_level("WARNING")
    snap = odds_fetcher.fetch_odds_snapshot(
        "202605040211", "ua", sleep=lambda s: None, renderer=_renderer(FORECAST_HTML, "yoso")
    )
    assert snap.status == OddsStatus.FORECAST_ONLY
    assert "forecast" in caplog.text


def test_fetch_odds_snapshot_retries_then_unavailable(caplog):
    caplog.set_level("WARNING")
    calls = []
    sleeps = []

    def boom(url, ua, wait, timeout):
        calls.append(url)
        raise RuntimeError("render failed")  # 描画そのものの失敗(通信の不調ではない)は今までどおり 3 回

    snap = odds_fetcher.fetch_odds_snapshot(
        "r", "ua", sleep=sleeps.append, renderer=boom, retry_waits=(5.0, 15.0)
    )
    assert len(calls) == 3
    assert 5.0 in sleeps and 15.0 in sleeps
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "render_failed"
    assert "失敗" in caplog.text


def test_fetch_odds_snapshot_net_retries_without_counting():
    # 通信の不調(名前解決・接続断・タイムアウト)は試行に数えず 60 秒あけて取り直し、上限で net_failed(phase225)
    calls, sleeps = [], []

    def boom(url, ua, wait, timeout):
        calls.append(url)
        if len(calls) == 1:
            raise Exception("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://race.netkeiba.com/")  # noqa: TRY002
        if len(calls) == 2:
            raise TimeoutError("Timeout 20000ms exceeded")
        raise RuntimeError("render failed")

    snap = odds_fetcher.fetch_odds_snapshot("r", "ua", sleep=sleeps.append, renderer=boom, retry_waits=(5.0, 15.0),
                                            net_wait=60.0, net_max_wait=600.0)
    assert len(calls) == 5 and sleeps.count(60.0) == 2 and 5.0 in sleeps and 15.0 in sleeps
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "render_failed"

    calls.clear()

    def reset(url, ua, wait, timeout):
        calls.append(url)
        raise Exception("net::ERR_CONNECTION_RESET")  # noqa: TRY002

    snap = odds_fetcher.fetch_odds_snapshot("r", "ua", sleep=lambda s: None, renderer=reset, net_wait=60.0, net_max_wait=120.0)
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "net_failed" and len(calls) == 3


def test_fetch_odds_snapshot_bot_block_stops_without_retry():
    calls = []

    def blocked(url, ua, wait, timeout):
        calls.append(url)
        return odds_fetcher._RenderResult("<html>Access Denied</html>", 403, None)

    snap = odds_fetcher.fetch_odds_snapshot("r", "ua", sleep=lambda s: None, renderer=blocked)
    assert len(calls) == 1
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "http_403"


def test_fetch_odds_snapshot_uses_shared_rate_limiter():
    class Limiter:
        def __init__(self):
            self.hosts = []

        def wait(self, host):
            self.hosts.append(host)

    limiter = Limiter()
    odds_fetcher.fetch_odds_snapshot(
        "r", "ua", rate_limiter=limiter, sleep=lambda s: None, renderer=_renderer(FINAL_HTML, "result")
    )
    assert limiter.hosts == ["race.netkeiba.com"]


def test_host_allowlist_blocks_ad_domains():
    assert odds_fetcher._host_allowed("https://race.netkeiba.com/odds/index.html")
    assert odds_fetcher._host_allowed("https://cdnv2.netkeiba.com/x.js")
    assert odds_fetcher._host_allowed("https://ajax.googleapis.com/ajax/libs/jquery/1.12.0/jquery.min.js")
    assert not odds_fetcher._host_allowed("https://securepubads.g.doubleclick.net/tag/js/gpt.js")
    assert not odds_fetcher._host_allowed("https://evilnetkeiba.com/x")


# --- コードレビュー(2026-10-02)の指摘に対する追加テスト ---------------------


def test_bot_marker_in_normal_odds_page_is_not_blocked():
    assert detect_bot_block(FINAL_HTML.replace("</body>", "captcha</body>"), 200) is None


def test_fetch_odds_snapshot_playwright_missing():
    def no_playwright(url, ua, wait, timeout):
        raise ImportError("No module named 'playwright'")

    snap = odds_fetcher.fetch_odds_snapshot("r", "ua", sleep=lambda s: None, renderer=no_playwright)
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "playwright_unavailable"


# --- phase16: 中間オッズ(status=middle) -------------------------------------------------------

from pathlib import Path as _Path  # noqa: E402

from keiba_ai.odds import STATUS_LABELS, parse_official_time  # noqa: E402

_CAPTURE = _Path(__file__).parent / "fixtures" / "odds_candidates" / "20261003_1134"


@pytest.mark.parametrize("race_id, n_win, as_of", [("202605040111", 15, "2026-10-03T10:42:00+09:00"),
                                                   ("202605040211", 17, "2026-10-03T10:40:00+09:00")])
def test_real_interim_pages(race_id, n_win, as_of):
    html = (_CAPTURE / f"netkeiba_{race_id}.html").read_text(encoding="utf-8")
    snap = build_snapshot(race_id, html, "middle", "u", "2026-10-03T11:34:57+09:00")
    wins = [q for q in snap.quotes if q.bet_type == "win"]
    assert snap.status == OddsStatus.INTERIM and len(wins) == n_win and all(q.usable for q in wins)
    assert snap.odds_as_of == as_of  # 取得時刻ではなく「オッズ最終更新」の時刻


def test_every_status_has_label():
    assert set(STATUS_LABELS) == set(OddsStatus)


def test_interim_without_values_is_unavailable():
    html = FINAL_HTML.replace("52.3", "").replace("56.1", "").replace("16.1", "")
    assert build_snapshot("r", html, "middle", "u", "2026-10-03T11:00:00+09:00").status == OddsStatus.UNAVAILABLE


def test_official_time_rolls_back_a_day_and_handles_missing():
    assert parse_official_time('<span id="official_time">23:50(20分前)</span>', "2026-10-04T00:10:00+09:00") == "2026-10-03T23:50:00+09:00"
    assert parse_official_time("<p>no time</p>", "2026-10-04T00:10:00+09:00") is None
