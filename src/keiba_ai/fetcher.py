"""礼儀正しいスクレイパー基盤 (docs/scraping_design.md 3.1節 fetcher モジュール)。

実ネットワークアクセスは本モジュールの利用者(CLI等)が明示的に行う場合のみで、
本モジュール自体はテスト時に requests_mock でHTTP層をモックして検証する。
"""

from __future__ import annotations

import json
import logging
import os
import socket
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

logger = logging.getLogger(__name__)


class RobotsDisallowedError(Exception):
    """robots.txt によりアクセスが禁止されているパスへのリクエストを示す例外。"""


class BotBlockedError(Exception):
    """Bot対策ページ(Cloudflareチャレンジ等)を検知したことを示す例外。

    scraping_design.md 3.6節: 通常のHTTPエラーとは区別し、より長い休止・
    人間へのアラートが必要な状況として扱う。
    """


# ---- 通信の不調(名前解決の失敗・接続断・タイムアウト)の扱い(phase225、ユーザー 2026-11-06「DNS 障害なら制限なく取り直す」「接続断も広げて」) ----
NET_WAIT = 60.0  # 通信の不調の最初の待ち(秒)。続けば 120 → 240 → 300 秒に伸ばす(止めない。reviewer v1.1 3)
NET_WAIT_MAX = 300.0  # 1 回の待ちの上限(秒)
LIVE_NET_MAX_WAIT = 300.0  # 常駐の子の 1 回の実行の中の待ちの合計の上限(秒)。越えたら諦めて次の刻みで取り直す(launcher は回数に数えない)
NET_FAIL_ENV = "KEIBA_NET_FAIL_FILE"  # live_launcher が子ごとに渡す、通信の不調の種類を書く場所(phase147 N-1・N-6)
_NET_TEXT_NO = ("ERR_CERT_", "ERR_SSL_")  # Playwright の証明書・SSL の失敗は取り直しても治らない
_JST = timezone(timedelta(hours=9))
_DNS_TEXT = ("getaddrinfo failed", "[Errno 11001]", "Name or service not known", "nodename nor servname",
             "Temporary failure in name resolution", "No address associated with hostname",
             "ERR_NAME_NOT_RESOLVED")  # 最後は Playwright(パドック映像・netkeiba のオッズの描画)


def is_dns_failure(exc: BaseException) -> bool:
    """名前解決の失敗か。応答のある例外(HTTPError・response 付き・Bot 対策・robots)は、cause に DNS の例外が残っていても
    先に「違う」とする(403・429 を DNS と取り違えて取り直さない、phase225 reviewer 4)。
    urllib3 2.x は NameResolutionError、1.x の Windows は NewConnectionError の「getaddrinfo failed」で出るので、
    例外の入れ子(reason・__cause__・__context__・args)をたどって名前と文で見る。文字の「dns」だけでは判定しない。"""
    if isinstance(exc, (requests.HTTPError, BotBlockedError, RobotsDisallowedError)) or getattr(exc, "response", None) is not None:
        return False
    seen: set[int] = set()
    stack: list[BaseException | None] = [exc]
    while stack:
        e = stack.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        if isinstance(e, socket.gaierror) or type(e).__name__ == "NameResolutionError" or any(t in str(e) for t in _DNS_TEXT):
            return True
        stack += [getattr(e, "reason", None), e.__cause__, e.__context__,
                  *(a for a in getattr(e, "args", ()) if isinstance(a, BaseException))]
    return False


def is_net_failure(exc: BaseException) -> bool:
    """通信の不調(名前解決の失敗・接続断・タイムアウト)か。失敗に数えず取り直す対象(phase225 v1.1)。
    許可リストで判定する(reviewer v1.1 1): 応答のある例外・SSL・プロキシ・JSON・ディスクの OSError・sqlite3 は入れない。
    Playwright は型の名前 TimeoutError と文の `net::ERR_*`(証明書・SSL を除く)。"""
    if is_dns_failure(exc):
        return True
    if isinstance(exc, (requests.HTTPError, BotBlockedError, RobotsDisallowedError)) or getattr(exc, "response", None) is not None:
        return False
    if isinstance(exc, (requests.exceptions.SSLError, requests.exceptions.ProxyError)):
        return False
    if isinstance(exc, (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError)):
        return True
    if isinstance(exc, (ConnectionError, TimeoutError)):  # 組み込み(ConnectionResetError など、socket.timeout)
        return True
    text = str(exc)
    if type(exc).__name__ == "TimeoutError":  # Playwright
        return True
    return "net::ERR_" in text and not any(t in text for t in _NET_TEXT_NO)


def net_wait_for(n: int) -> float:
    """n 回目(1 から)の取り直しの前の待ち(秒)。60 → 120 → 240 → 300 → 300…"""
    return min(NET_WAIT * (2 ** (n - 1)), NET_WAIT_MAX)


def write_net_fail(kind: str, kinds: list[str] | None = None) -> None:
    """launcher から場所を渡された子だけ、通信の不調の種類(dns / conn / timeout)を書く(launcher の外の取得は書かない。失敗しても止めない)。"""
    path = os.environ.get(NET_FAIL_ENV)
    if not path:
        return
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"at": datetime.now(_JST).isoformat(timespec="seconds"), "kind": kind, "kinds": kinds or [kind],
                                 "pid": os.getpid()}), encoding="utf-8")
    except OSError as exc:
        logger.warning("通信の不調の種類を書けなかった: %s", exc)


def _domain_group(hostname: str) -> str:
    """ドメイングループを判定する。

    scraping_design.md 3.1節: www.netkeiba.com / race.netkeiba.com / db.netkeiba.com は
    別ドメイン扱いだと実質的なリクエスト頻度が合算で倍増するため、netkeiba.com
    サブドメイン全体で単一のレート制限を共有する。
    """
    hostname = hostname.lower()
    if hostname == "netkeiba.com" or hostname.endswith(".netkeiba.com"):
        return "netkeiba.com"
    return hostname


class RateLimiter:
    """ドメイングループ単位で最小アクセス間隔を強制する。"""

    def __init__(
        self,
        min_interval: float = 3.0,
        clock=time.monotonic,
        sleep=time.sleep,
    ) -> None:
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._last_access: dict[str, float] = {}

    def wait(self, domain: str) -> None:
        group = _domain_group(domain)
        now = self._clock()
        last = self._last_access.get(group)
        next_access_time = now
        if last is not None:
            earliest_allowed = last + self._min_interval
            if now < earliest_allowed:
                self._sleep(earliest_allowed - now)
                next_access_time = earliest_allowed
        self._last_access[group] = next_access_time


class RobotsChecker:
    """robots.txt を取得・キャッシュし、パスの許可判定を行う。

    未設置(404等)の場合はデフォルトで許可する(netkeibaのケース。
    保守的なレート制限は PoliteFetcher / RateLimiter 側の責務とする)。
    """

    def __init__(
        self,
        session: requests.Session,
        ttl: float = 3600.0,
        clock=time.monotonic,
        timeout: float = 10.0,
    ) -> None:
        self._session = session
        self._ttl = ttl
        self._clock = clock
        self._timeout = timeout
        self._cache: dict[str, tuple[float, list[str]]] = {}

    def _fetch_disallow_paths(self, origin: str) -> list[str]:
        cached = self._cache.get(origin)
        if cached is not None:
            fetched_at, paths = cached
            if self._clock() - fetched_at < self._ttl:
                return paths

        try:
            response = self._session.get(f"{origin}/robots.txt", timeout=self._timeout)
            paths = self._parse(response.text) if response.status_code == 200 else []
        except requests.RequestException:
            # robots.txt自体が取得できない場合は保守的に「制限なし」として扱い、
            # 呼び出し側のレート制限に判断を委ねる。
            paths = []

        self._cache[origin] = (self._clock(), paths)
        return paths

    @staticmethod
    def _parse(text: str) -> list[str]:
        disallow: list[str] = []
        applies_to_us = False
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, _, value = line.partition(":")
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                applies_to_us = value == "*"
            elif key == "disallow" and applies_to_us and value:
                disallow.append(value)
        return disallow

    def is_allowed(self, url: str) -> bool:
        parsed = urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        disallow_paths = self._fetch_disallow_paths(origin)
        path = parsed.path or "/"
        return not any(path.startswith(prefix) for prefix in disallow_paths)


class PoliteFetcher:
    """礼儀正しいHTTPフェッチャー (scraping_design.md 3.1節)。

    - User-Agent明示(連絡先込み)
    - robots.txt遵守
    - ドメイングループ単位のレート制限(同時接続数は常に1)
    - 429/503時はRetry-Afterを尊重し、なければ指数バックオフ(上限max_retries回)
    - 1日あたりの総リクエスト数上限
    - Bot対策ページ(403)の検知
    - 通信の不調(名前解決の失敗・接続断・タイムアウト、is_net_failure)は失敗に数えず、net_wait 秒(60 → 120 → 240 → 300)
      あけて取り直す(待ちの合計の上限 net_max_wait 秒、None = なし。待ちの間は 10 秒ごとに net_stop を見る。phase225)。
      名前解決の失敗は要求が届いていないので要求数に数えず、接続断・タイムアウトは届いた恐れがあるので数える
    """

    def __init__(
        self,
        user_agent: str,
        rate_limiter: RateLimiter,
        robots_checker,
        timeout: float = 10.0,
        max_retries: int = 3,
        sleep=time.sleep,
        backoff_base: float = 1.0,
        max_requests_per_day: int | None = None,
        session: requests.Session | None = None,
        net_wait: float = NET_WAIT,
        net_max_wait: float | None = None,
        net_stop=None,
    ) -> None:
        self._user_agent = user_agent
        self._rate_limiter = rate_limiter
        self._robots_checker = robots_checker
        self._timeout = timeout
        self._max_retries = max_retries
        self._sleep = sleep
        self._backoff_base = backoff_base
        self._max_requests_per_day = max_requests_per_day
        self._session = session or requests.Session()
        self._request_count = 0
        self.net_wait = net_wait  # 最初の待ち。以後は net_wait_for で伸ばす
        self.net_max_wait = net_max_wait  # 常駐の子は LIVE_NET_MAX_WAIT を入れる(構築の後に属性で変えてよい)。0 = 取り直さない
        self.net_stop = net_stop  # 真を返したら待ちをやめて元の例外を投げる(停止ファイル)
        self.net_retried = 0  # 通信の不調で取り直した回数(記録用)

    def get(self, url: str) -> requests.Response:
        return self._request("GET", url)

    def post(self, url: str, data: dict) -> requests.Response:
        """フォームの POST(JRA 公式のオッズのページ用、phase17)。robots・間隔・上限・403 の検知は GET と同じ経路。"""
        return self._request("POST", url, data=data)

    def _request(self, method: str, url: str, data: dict | None = None) -> requests.Response:
        if not self._robots_checker.is_allowed(url):
            raise RobotsDisallowedError(f"robots.txt disallows fetching: {url}")

        if (
            self._max_requests_per_day is not None
            and self._request_count >= self._max_requests_per_day
        ):
            raise RuntimeError("daily request limit exceeded")

        hostname = urlsplit(url).hostname or ""
        self._rate_limiter.wait(_domain_group(hostname))

        headers = {"User-Agent": self._user_agent}
        for attempt in range(self._max_retries + 1):
            response = self._send(method, url, data, headers)
            self._request_count += 1  # 届いた要求だけ数える(名前解決の失敗は届いていない)

            if response.status_code == 403:
                raise BotBlockedError(f"possible bot-block page detected: {url}")

            if response.status_code in (429, 503):
                if attempt >= self._max_retries:
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After")
                wait_seconds = (
                    float(retry_after)
                    if retry_after is not None
                    else self._backoff_base * (2**attempt)
                )
                self._sleep(wait_seconds)
                continue

            response.raise_for_status()
            return response

        raise RuntimeError(f"unreachable: retries exhausted for {url}")

    def _send(self, method: str, url: str, data: dict | None, headers: dict) -> requests.Response:
        """1 回の送信。通信の不調(is_net_failure)だけ、待ってから取り直す(待ちの合計の上限 net_max_wait、net_stop で中断)。
        他の例外(SSL・プロキシ・応答のある物)はそのまま。"""
        waited, n = 0.0, 0
        while True:
            try:
                if method == "POST":
                    return self._session.post(url, data=data, headers=headers, timeout=self._timeout)
                return self._session.get(url, headers=headers, timeout=self._timeout)
            except requests.RequestException as exc:
                if not is_net_failure(exc):
                    raise
                dns = is_dns_failure(exc)
                if not dns:
                    self._request_count += 1  # 接続断・タイムアウトは届いた恐れがあるので要求数に数える(reviewer v1.1 3)
                if self.net_max_wait is not None and waited >= self.net_max_wait:
                    logger.warning("通信の不調が %d 秒続いたので諦める(%s: %s)", int(waited), urlsplit(url).hostname, type(exc).__name__)
                    raise
                if self._net_stop_requested():
                    raise
                n += 1
                self.net_retried += 1
                wait = net_wait_for(n) if n > 1 else float(self.net_wait)
                if self.net_max_wait is not None:
                    wait = min(wait, self.net_max_wait - waited)
                logger.warning("通信の不調(%s: %s%s)。%d 秒後に取り直す(%d 回目、累計 %d 秒。失敗に数えない)",
                               urlsplit(url).hostname, type(exc).__name__, "・名前解決" if dns else "", int(wait), n, int(waited))
                remaining = float(wait)
                while remaining > 0:
                    step = min(10.0, remaining)
                    self._sleep(step)
                    remaining -= step
                    if self._net_stop_requested():
                        raise
                waited += wait

    def _net_stop_requested(self) -> bool:
        try:
            return bool(self.net_stop is not None and self.net_stop())
        except OSError:
            return False
