"""fetcher モジュールのテスト。

実ネットワークには一切アクセスせず、requests_mock でHTTP層をモックする
(docs/scraping_design.md 6節の方針)。
"""

from __future__ import annotations

import time

import pytest
import requests
import requests_mock

from keiba_ai.fetcher import (
    BotBlockedError,
    PoliteFetcher,
    RateLimiter,
    RobotsChecker,
    RobotsDisallowedError,
)


# --- RateLimiter -----------------------------------------------------------


def test_rate_limiter_does_not_wait_on_first_access():
    clock = _FakeClock()
    sleeps: list[float] = []
    limiter = RateLimiter(min_interval=3.0, clock=clock.now, sleep=sleeps.append)

    limiter.wait("netkeiba.com")

    assert sleeps == []


def test_rate_limiter_waits_min_interval_between_same_domain_requests():
    clock = _FakeClock()
    sleeps: list[float] = []
    limiter = RateLimiter(min_interval=3.0, clock=clock.now, sleep=sleeps.append)

    limiter.wait("netkeiba.com")
    clock.advance(1.0)
    limiter.wait("netkeiba.com")

    assert sleeps == [2.0]


def test_rate_limiter_shares_limit_across_domain_group():
    """netkeiba.com系のサブドメインは同一グループとして扱う(scraping_design.md 3.1)。"""
    clock = _FakeClock()
    sleeps: list[float] = []
    limiter = RateLimiter(min_interval=3.0, clock=clock.now, sleep=sleeps.append)

    limiter.wait("www.netkeiba.com")
    clock.advance(1.0)
    limiter.wait("db.netkeiba.com")

    assert sleeps == [2.0]


def test_rate_limiter_does_not_wait_if_interval_already_elapsed():
    clock = _FakeClock()
    sleeps: list[float] = []
    limiter = RateLimiter(min_interval=3.0, clock=clock.now, sleep=sleeps.append)

    limiter.wait("netkeiba.com")
    clock.advance(5.0)
    limiter.wait("netkeiba.com")

    assert sleeps == []


def test_rate_limiter_treats_unrelated_domains_independently():
    clock = _FakeClock()
    sleeps: list[float] = []
    limiter = RateLimiter(min_interval=3.0, clock=clock.now, sleep=sleeps.append)

    limiter.wait("netkeiba.com")
    clock.advance(0.1)
    limiter.wait("jra.go.jp")

    assert sleeps == []


class _FakeClock:
    def __init__(self) -> None:
        self._now = 0.0

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


# --- RobotsChecker -----------------------------------------------------------


def test_robots_checker_allows_when_disallow_empty():
    with requests_mock.Mocker() as m:
        m.get("https://jra.go.jp/robots.txt", text="User-agent: *\nDisallow:\n")
        checker = RobotsChecker(session=requests.Session())
        assert checker.is_allowed("https://jra.go.jp/some/page.html") is True


def test_robots_checker_disallows_matching_path():
    with requests_mock.Mocker() as m:
        m.get(
            "https://example.com/robots.txt",
            text="User-agent: *\nDisallow: /private/\n",
        )
        checker = RobotsChecker(session=requests.Session())
        assert checker.is_allowed("https://example.com/private/page.html") is False
        assert checker.is_allowed("https://example.com/public/page.html") is True


def test_robots_checker_defaults_to_allowed_when_robots_txt_missing():
    """netkeibaのようにrobots.txt未設置(404)の場合はデフォルト許可
    (ただし保守的なレート制限は呼び出し側=PoliteFetcherが別途適用する)。
    """
    with requests_mock.Mocker() as m:
        m.get("https://db.netkeiba.com/robots.txt", status_code=404)
        checker = RobotsChecker(session=requests.Session())
        assert checker.is_allowed("https://db.netkeiba.com/race/202405010101/") is True


def test_robots_checker_caches_robots_txt_per_domain():
    with requests_mock.Mocker() as m:
        m.get("https://jra.go.jp/robots.txt", text="User-agent: *\nDisallow:\n")
        checker = RobotsChecker(session=requests.Session())
        checker.is_allowed("https://jra.go.jp/a.html")
        checker.is_allowed("https://jra.go.jp/b.html")
        assert m.call_count == 1


def test_robots_checker_refetches_after_ttl_expires():
    clock = _FakeClock()
    with requests_mock.Mocker() as m:
        m.get("https://jra.go.jp/robots.txt", text="User-agent: *\nDisallow:\n")
        checker = RobotsChecker(session=requests.Session(), ttl=100.0, clock=clock.now)
        checker.is_allowed("https://jra.go.jp/a.html")
        clock.advance(200.0)
        checker.is_allowed("https://jra.go.jp/a.html")
        assert m.call_count == 2


# --- PoliteFetcher -----------------------------------------------------------


def _make_fetcher(**kwargs) -> PoliteFetcher:
    defaults = dict(
        user_agent="keiba-ai-research/0.1 (personal, non-commercial; contact: test@example.com)",
        rate_limiter=RateLimiter(min_interval=0.0, sleep=lambda _s: None),
        robots_checker=_AllowAllRobotsChecker(),
        timeout=10.0,
        max_retries=3,
        sleep=lambda _s: None,
    )
    defaults.update(kwargs)
    return PoliteFetcher(**defaults)


class _AllowAllRobotsChecker:
    def is_allowed(self, url: str) -> bool:
        return True


def test_fetcher_sends_explicit_user_agent_with_contact():
    fetcher = _make_fetcher()
    with requests_mock.Mocker() as m:
        m.get("https://db.netkeiba.com/race/1/", text="ok")
        fetcher.get("https://db.netkeiba.com/race/1/")
        assert "contact:" in m.last_request.headers["User-Agent"]


def test_fetcher_raises_when_robots_disallows():
    class DenyAllRobotsChecker:
        def is_allowed(self, url: str) -> bool:
            return False

    fetcher = _make_fetcher(robots_checker=DenyAllRobotsChecker())
    with pytest.raises(RobotsDisallowedError):
        fetcher.get("https://db.netkeiba.com/race/1/")


def test_fetcher_retries_on_503_and_respects_retry_after():
    sleeps: list[float] = []
    fetcher = _make_fetcher(sleep=sleeps.append)
    with requests_mock.Mocker() as m:
        m.get(
            "https://db.netkeiba.com/race/1/",
            [
                {"status_code": 503, "headers": {"Retry-After": "2"}},
                {"status_code": 200, "text": "ok"},
            ],
        )
        response = fetcher.get("https://db.netkeiba.com/race/1/")
        assert response.text == "ok"
        assert sleeps == [2.0]


def test_fetcher_uses_exponential_backoff_without_retry_after():
    sleeps: list[float] = []
    fetcher = _make_fetcher(sleep=sleeps.append, backoff_base=1.0)
    with requests_mock.Mocker() as m:
        m.get(
            "https://db.netkeiba.com/race/1/",
            [
                {"status_code": 503},
                {"status_code": 503},
                {"status_code": 200, "text": "ok"},
            ],
        )
        response = fetcher.get("https://db.netkeiba.com/race/1/")
        assert response.text == "ok"
        assert sleeps == [1.0, 2.0]


def test_fetcher_gives_up_after_max_retries():
    fetcher = _make_fetcher(max_retries=2, sleep=lambda _s: None)
    with requests_mock.Mocker() as m:
        m.get("https://db.netkeiba.com/race/1/", status_code=503)
        with pytest.raises(requests.HTTPError):
            fetcher.get("https://db.netkeiba.com/race/1/")
        # 初回 + リトライ2回 = 最大3回試行
        assert m.call_count == 3


# ---- 名前解決の失敗(DNS)は失敗に数えず取り直す(phase225) ----
_URL = "https://db.netkeiba.com/race/1/"


def _dns_exc():
    from urllib3.exceptions import MaxRetryError, NameResolutionError
    return requests.ConnectionError(MaxRetryError(None, "/race/1/", reason=NameResolutionError(
        "db.netkeiba.com", None, OSError(11001, "getaddrinfo failed"))))


def test_fetcher_retries_dns_failure_without_counting():
    sleeps: list[float] = []
    fetcher = _make_fetcher(sleep=sleeps.append, net_wait=60.0)
    with requests_mock.Mocker() as m:
        m.get(_URL, [{"exc": _dns_exc()}, {"exc": _dns_exc()}, {"text": "ok"}])
        assert fetcher.get(_URL).text == "ok"
        assert m.call_count == 3
    assert sum(sleeps) == 180 and max(sleeps) == 10  # 60 秒 → 120 秒を 10 秒刻みで(reviewer v1.1 3)
    assert fetcher._request_count == 1 and fetcher.net_retried == 2  # 名前解決の失敗は届いていないので数えない


def test_fetcher_connection_error_and_timeout_are_retried_and_counted():
    # 接続断・タイムアウトも失敗に数えず取り直す(phase225 v1.1)。届いた恐れがあるので要求数には数える
    sleeps: list[float] = []
    fetcher = _make_fetcher(sleep=sleeps.append, net_wait=60.0)
    with requests_mock.Mocker() as m:
        m.get(_URL, [{"exc": requests.ConnectionError("[WinError 10061] 接続できませんでした")}, {"exc": requests.ReadTimeout("read timed out")},
                     {"text": "ok"}])
        assert fetcher.get(_URL).text == "ok"
        assert m.call_count == 3
    assert sum(sleeps) == 180 and fetcher._request_count == 3 and fetcher.net_retried == 2


def test_fetcher_net_max_wait_then_raises():
    fetcher = _make_fetcher(sleep=lambda _s: None, net_wait=60.0, net_max_wait=120.0)
    with requests_mock.Mocker() as m:
        m.get(_URL, exc=_dns_exc())
        with pytest.raises(requests.ConnectionError):
            fetcher.get(_URL)
        assert m.call_count == 3  # 最初 + 60 秒 + 60 秒(120 − 60 に詰める)で上限
    assert fetcher._request_count == 0
    fetcher = _make_fetcher(sleep=lambda _s: None, net_max_wait=0)  # 0 = 取り直さない(phase185 の試し)
    with requests_mock.Mocker() as m:
        m.get(_URL, exc=requests.ReadTimeout("t"))
        with pytest.raises(requests.ReadTimeout):
            fetcher.get(_URL)
        assert m.call_count == 1


def test_fetcher_net_unlimited_by_default_and_stop_breaks_wait():
    flags = {"stop": False}
    sleeps: list[float] = []

    def sleep(s):
        sleeps.append(s)
        flags["stop"] = len(sleeps) >= 25  # 3 回目の待ち(240 秒)の途中で停止ファイル

    fetcher = _make_fetcher(sleep=sleep, net_wait=60.0, net_stop=lambda: flags["stop"])
    assert fetcher.net_max_wait is None
    with requests_mock.Mocker() as m:
        m.get(_URL, exc=_dns_exc())
        with pytest.raises(requests.ConnectionError):
            fetcher.get(_URL)
        assert m.call_count == 3 and len(sleeps) == 25  # 60(6 刻み)+ 120(12 刻み)+ 240 の 7 刻み目で止まる


def test_fetcher_ssl_error_is_not_retried():
    fetcher = _make_fetcher(sleep=lambda _s: None)
    with requests_mock.Mocker() as m:
        m.get(_URL, exc=requests.exceptions.SSLError("certificate verify failed"))
        with pytest.raises(requests.exceptions.SSLError):
            fetcher.get(_URL)
        assert m.call_count == 1


def test_net_wait_sequence():
    from keiba_ai.fetcher import net_wait_for
    assert [net_wait_for(n) for n in range(1, 7)] == [60, 120, 240, 300, 300, 300]


def test_is_dns_failure_prefers_response_errors():
    import socket

    from keiba_ai.fetcher import BotBlockedError, is_dns_failure

    dns = _dns_exc()
    assert is_dns_failure(dns)
    resp = requests.Response()
    resp.status_code = 403
    err = requests.HTTPError("403", response=resp)
    err.__cause__ = dns
    assert not is_dns_failure(err)  # 応答のある例外は cause に dns が残っていても dns ではない
    blocked = BotBlockedError("403")
    blocked.__context__ = dns
    assert not is_dns_failure(blocked)
    assert not is_dns_failure(requests.ConnectionError("dns"))  # 文字の「dns」だけでは判定しない
    assert not is_dns_failure(requests.ConnectionError("[WinError 10061] 接続できませんでした"))
    assert is_dns_failure(Exception("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://race.netkeiba.com/"))  # Playwright
    assert is_dns_failure(socket.gaierror(11001, "getaddrinfo failed"))


def test_is_net_failure_allowlist():
    # 通信の不調だけ(reviewer v1.1 1): SSL・プロキシ・JSON・ディスク・sqlite3・応答のある物は入れない
    import sqlite3

    from keiba_ai.fetcher import BotBlockedError, is_net_failure

    yes = [_dns_exc(), requests.ConnectionError("[WinError 10061] 接続できませんでした"), requests.ReadTimeout("t"), requests.ConnectTimeout("t"),
           requests.exceptions.ChunkedEncodingError("Connection broken"), ConnectionResetError(10054, "reset"), TimeoutError("timed out"),
           Exception("Page.goto: net::ERR_CONNECTION_RESET at https://x/"), type("TimeoutError", (Exception,), {})("Timeout 60000ms exceeded")]
    for e in yes:
        assert is_net_failure(e), e
    resp = requests.Response()
    resp.status_code = 429
    no = [requests.HTTPError("429", response=resp), BotBlockedError("403"), requests.exceptions.SSLError("certificate verify failed"),
          requests.exceptions.ProxyError("proxy"), requests.exceptions.JSONDecodeError("Expecting value", "", 0),
          OSError(28, "No space left on device"), sqlite3.OperationalError("database is locked"), ValueError("x"),
          Exception("net::ERR_CERT_AUTHORITY_INVALID"), Exception("timeout")]
    for e in no:
        assert not is_net_failure(e), e


def test_fetcher_detects_bot_block_page_via_403():
    fetcher = _make_fetcher()
    with requests_mock.Mocker() as m:
        m.get("https://db.netkeiba.com/race/1/", status_code=403)
        with pytest.raises(BotBlockedError):
            fetcher.get("https://db.netkeiba.com/race/1/")


def test_fetcher_enforces_daily_request_limit():
    fetcher = _make_fetcher(max_requests_per_day=1)
    with requests_mock.Mocker() as m:
        m.get("https://db.netkeiba.com/race/1/", text="ok")
        m.get("https://db.netkeiba.com/race/2/", text="ok")
        fetcher.get("https://db.netkeiba.com/race/1/")
        with pytest.raises(RuntimeError, match="daily request limit"):
            fetcher.get("https://db.netkeiba.com/race/2/")


def test_fetcher_applies_rate_limiter_per_request():
    calls: list[str] = []

    class RecordingRateLimiter:
        def wait(self, domain_group: str) -> None:
            calls.append(domain_group)

    fetcher = _make_fetcher(rate_limiter=RecordingRateLimiter())
    with requests_mock.Mocker() as m:
        m.get("https://db.netkeiba.com/race/1/", text="ok")
        fetcher.get("https://db.netkeiba.com/race/1/")
        assert calls == ["netkeiba.com"]


def test_post_goes_through_robots_ua_and_403_detection():
    # phase17: JRA 公式のオッズは POST。GET と同じ経路(robots・UA・403 の検知・回数の上限)を通る
    fetcher = _make_fetcher()
    with requests_mock.Mocker() as m:
        m.post("https://www.jra.go.jp/JRADB/accessO.html", text="ok")
        fetcher.post("https://www.jra.go.jp/JRADB/accessO.html", {"cname": "pw15oli00/6D"})
        assert m.last_request.text == "cname=pw15oli00%2F6D" and "contact:" in m.last_request.headers["User-Agent"]
        m.post("https://www.jra.go.jp/JRADB/accessO.html", status_code=403)
        with pytest.raises(BotBlockedError):
            fetcher.post("https://www.jra.go.jp/JRADB/accessO.html", {"cname": "x"})

    class DenyAllRobotsChecker:
        def is_allowed(self, url: str) -> bool:
            return False

    with pytest.raises(RobotsDisallowedError):
        _make_fetcher(robots_checker=DenyAllRobotsChecker()).post("https://www.jra.go.jp/JRADB/accessO.html", {"cname": "x"})
