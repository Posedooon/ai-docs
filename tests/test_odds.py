"""オッズ取得(odds.py / odds_fetcher.py)と期待値(ev.py)のテスト。

fixture(tests/fixtures/odds/)は 2026-10-02 に実ページを描画したHTMLを、
オッズ表の先頭3頭だけに切り詰めた最小限のもの(テスト専用・再配布禁止)。
- odds_forecast_rendered.html: 毎日王冠(発売前、netkeiba予想オッズ表示、API status=yoso)
- odds_final_rendered.html: スプリンターズS(確定後、単勝表+複勝表、API status=result)
ネットワークアクセスは行わない。
"""

from pathlib import Path

import pytest

from keiba_ai import odds_fetcher
from keiba_ai.ev import compute_ev, market_implied_win_probabilities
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
        ("middle", OddsStatus.UNAVAILABLE),  # 未確認の値は安全側
    ],
)
def test_map_api_status(raw, expected):
    assert map_api_status(raw)[0] == expected


def test_unknown_status_reason_is_explicit():
    assert map_api_status("middle")[1] == "unknown_status:middle"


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
        raise TimeoutError("timeout")

    snap = odds_fetcher.fetch_odds_snapshot(
        "r", "ua", sleep=sleeps.append, renderer=boom, retry_waits=(5.0, 15.0)
    )
    assert len(calls) == 3
    assert 5.0 in sleeps and 15.0 in sleeps
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "render_failed"
    assert "失敗" in caplog.text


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


# --- 期待値 ---------------------------------------------------------------


def _snap(status, quotes):
    return OddsSnapshot(
        race_id="r", status=status, source="netkeiba", source_url="u",
        fetched_at="2026-10-04T15:00:00+09:00", raw_status=None, quotes=tuple(quotes),
    )


def test_ev_hand_calculation_win():
    """手計算: 推定確率0.25 × オッズ4.0 = 1.00(損益分岐)。"""
    snap = _snap(OddsStatus.FINAL, [OddsQuote("win", "馬A", 1, 4.0, 4.0)])
    ev = compute_ev("win", "馬A", 0.25, [snap], gate_passed=True)
    assert ev.is_valid
    assert ev.value_ratio_low == pytest.approx(1.0)
    assert ev.odds_fetched_at == "2026-10-04T15:00:00+09:00"
    assert ev.odds_source == "netkeiba"


def test_ev_place_range():
    """複勝: 3着内確率0.4 × [2.0, 3.5] = [0.80, 1.40]。"""
    snap = _snap(OddsStatus.FINAL, [OddsQuote("place", "馬A", 1, 2.0, 3.5)])
    ev = compute_ev("place", "馬A", 0.4, [snap], gate_passed=True)
    assert (ev.value_ratio_low, ev.value_ratio_high) == (pytest.approx(0.8), pytest.approx(1.4))


@pytest.mark.parametrize(
    "status, quote, prob, gate, reason",
    [
        (OddsStatus.UNAVAILABLE, None, 0.2, True, "odds_unavailable"),
        (OddsStatus.FORECAST_ONLY, OddsQuote("win", "馬A", None, 3.5, 3.5), 0.2, True, "forecast_only"),
        (OddsStatus.FINAL, OddsQuote("win", "別の馬", None, 3.5, 3.5), 0.2, True, "unmatched"),
        (OddsStatus.FINAL, OddsQuote("win", "馬A", None, None, None, is_scratched=True), 0.2, True, "scratched"),
        (OddsStatus.FINAL, OddsQuote("win", "馬A", None, 999.9, 999.9, capped=True), 0.2, True, "odds_capped"),
        (OddsStatus.FINAL, OddsQuote("win", "馬A", None, None, None, invalid_reason="missing"), 0.2, True, "invalid_odds"),
        (OddsStatus.FINAL, OddsQuote("win", "馬A", None, 3.5, 3.5), float("nan"), True, "invalid_probability"),
        (OddsStatus.FINAL, OddsQuote("win", "馬A", None, 3.5, 3.5), 0.0, True, "invalid_probability"),
        (OddsStatus.FINAL, OddsQuote("win", "馬A", None, 3.5, 3.5), 0.2, False, "prob_uncalibrated"),
    ],
)
def test_ev_invalid_cases_have_reasons(status, quote, prob, gate, reason):
    snap = _snap(status, [quote] if quote else [])
    ev = compute_ev("win", "馬A", prob, [snap], gate_passed=gate)
    assert not ev.is_valid
    assert reason in ev.reasons
    assert ev.reason_text()


def test_ev_forecast_never_computes_value():
    snap = _snap(OddsStatus.FORECAST_ONLY, [OddsQuote("win", "馬A", None, 3.5, 3.5)])
    ev = compute_ev("win", "馬A", 0.5, [snap], gate_passed=True)
    assert ev.value_ratio_low is None and ev.odds_low is None


def test_ev_none_snapshot_list():
    ev = compute_ev("win", "馬A", 0.5, [], gate_passed=True)
    assert ev.reasons[0] == "odds_unavailable"


def test_ev_multiple_reasons_ordered():
    snap = _snap(OddsStatus.FORECAST_ONLY, [OddsQuote("win", "馬A", None, 3.5, 3.5)])
    ev = compute_ev("win", "馬A", 0.5, [snap], gate_passed=False)
    assert ev.reasons == ("forecast_only", "prob_uncalibrated")


def test_ev_manual_snapshot_takes_priority():
    manual = manual_snapshot("r", {"馬A": 5.0})
    auto = _snap(OddsStatus.FINAL, [OddsQuote("win", "馬A", None, 4.0, 4.0), OddsQuote("win", "馬B", None, 8.0, 8.0)])
    ev_a = compute_ev("win", "馬A", 0.2, [manual, auto], gate_passed=True)
    ev_b = compute_ev("win", "馬B", 0.2, [manual, auto], gate_passed=True)
    assert ev_a.odds_low == 5.0 and ev_a.odds_source == "manual"
    assert ev_b.odds_low == 8.0 and ev_b.odds_source == "netkeiba"


def test_market_probabilities_require_all_horses():
    snap = _snap(OddsStatus.FINAL, [OddsQuote("win", "A", None, 2.0, 2.0), OddsQuote("win", "B", None, 2.0, 2.0)])
    assert market_implied_win_probabilities(snap, ["A", "B"]) == {"A": 0.5, "B": 0.5}
    assert market_implied_win_probabilities(snap, ["A", "B", "C"]) is None
    forecast = _snap(OddsStatus.FORECAST_ONLY, snap.quotes)
    assert market_implied_win_probabilities(forecast, ["A", "B"]) is None


# --- コードレビュー(2026-10-02)の指摘に対する追加テスト ---------------------


def test_bot_marker_in_normal_odds_page_is_not_blocked():
    assert detect_bot_block(FINAL_HTML.replace("</body>", "captcha</body>"), 200) is None


def test_fetch_odds_snapshot_playwright_missing():
    def no_playwright(url, ua, wait, timeout):
        raise ImportError("No module named 'playwright'")

    snap = odds_fetcher.fetch_odds_snapshot("r", "ua", sleep=lambda s: None, renderer=no_playwright)
    assert snap.status == OddsStatus.UNAVAILABLE and snap.reason == "playwright_unavailable"


def test_place_ev_never_shown_even_with_show_uncalibrated():
    snap = _snap(OddsStatus.FINAL, [OddsQuote("place", "馬A", 1, 2.0, 3.0)])
    ev = compute_ev("place", "馬A", 0.4, [snap], gate_passed=False, market_comparable=False)
    assert "market_comparison_unavailable" in ev.reasons
    assert not ev.only_uncalibrated
