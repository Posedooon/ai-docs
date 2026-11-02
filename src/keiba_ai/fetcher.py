"""礼儀正しいスクレイパー基盤 (docs/scraping_design.md 3.1節 fetcher モジュール)。

実ネットワークアクセスは本モジュールの利用者(CLI等)が明示的に行う場合のみで、
本モジュール自体はテスト時に requests_mock でHTTP層をモックして検証する。
"""

from __future__ import annotations

import time
from urllib.parse import urlsplit

import requests


class RobotsDisallowedError(Exception):
    """robots.txt によりアクセスが禁止されているパスへのリクエストを示す例外。"""


class BotBlockedError(Exception):
    """Bot対策ページ(Cloudflareチャレンジ等)を検知したことを示す例外。

    scraping_design.md 3.6節: 通常のHTTPエラーとは区別し、より長い休止・
    人間へのアラートが必要な状況として扱う。
    """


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
            self._request_count += 1
            if method == "POST":
                response = self._session.post(url, data=data, headers=headers, timeout=self._timeout)
            else:
                response = self._session.get(url, headers=headers, timeout=self._timeout)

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
