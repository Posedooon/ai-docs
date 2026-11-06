"""JavaScriptによる後差し込み表示のオッズを取得するためのヘッドレスブラウザ
フェッチャー (Playwright使用)。

netkeibaの出馬表(shutuba.html)・オッズページ(odds/index.html)はいずれも
単勝オッズ等を静的HTMLには含めず、JavaScript/API経由で後から描画する
(2026-10-02、実ページ検証済み)。requestsベースのPoliteFetcher(fetcher.py)では
取得できないため、本モジュールはPlaywrightで実際にページをレンダリングし、
JS実行後のDOMとページ自身が呼ぶAPI(api_get_jra_odds)の応答statusから
OddsSnapshot(odds.py)を組み立てる。APIを当方から直接呼ぶことはしない。

2026-10-02 改修(reports/phase2_design.md 3章 v1.1):
- 戻り値を dict から OddsSnapshot に変更し、取得失敗・予想オッズ(status=yoso)・
  未知のstatusを区別する(予想オッズを実オッズとしてEVに使っていた不具合の修正)。
- 失敗は黙って握りつぶさず、必ず理由付きでWARNINGログを出す。
- 画像・フォント・メディア・外部(広告/計測)ドメインへの通信を遮断して負荷を抑える。
- PoliteFetcherとRateLimiterを共有できるようにし、Bot対策ページを検知したら
  即中止する(回避・リトライはしない)。

礼儀正しさの方針(docs/scraping_design.md)は本モジュールにも適用する。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from urllib.parse import urlsplit

from keiba_ai.odds import (
    OddsSnapshot,
    OddsStatus,
    build_snapshot,
    detect_bot_block,
    now_jst_iso,
    parse_jsonp_status,
    unavailable_snapshot,
)

logger = logging.getLogger(__name__)

NETKEIBA_ODDS_URL = "https://race.netkeiba.com/odds/index.html?race_id={race_id}&type=b1"
_ODDS_API_MARKER = "api_get_jra_odds"
_BLOCKED_RESOURCE_TYPES = frozenset({"image", "font", "media"})
# ページの描画に必要なドメインのみ許可(jQueryはgoogleapis経由で読み込まれる)
_ALLOWED_HOST_SUFFIXES = ("netkeiba.com", "ajax.googleapis.com")


class _RenderResult:
    def __init__(self, html: str, http_status: int | None, api_status: str | None) -> None:
        self.html = html
        self.http_status = http_status
        self.api_status = api_status


def _host_allowed(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == suffix or host.endswith("." + suffix) for suffix in _ALLOWED_HOST_SUFFIXES)


def _render_with_playwright(
    url: str, user_agent: str, render_wait_seconds: float, navigation_timeout_ms: float
) -> _RenderResult:
    from playwright.sync_api import sync_playwright

    api_statuses: list[str | None] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(user_agent=user_agent)

            def _route(route) -> None:
                request = route.request
                if request.resource_type in _BLOCKED_RESOURCE_TYPES or not _host_allowed(request.url):
                    route.abort()
                else:
                    route.continue_()

            def _on_response(response) -> None:
                if _ODDS_API_MARKER in response.url:
                    try:
                        api_statuses.append(parse_jsonp_status(response.text()))
                    except Exception:  # noqa: BLE001 - 応答本文が読めない場合はstatus不明扱い
                        logger.debug("オッズAPI応答の本文を読めませんでした: %s", response.url, exc_info=True)
                        api_statuses.append(None)

            page.route("**/*", _route)
            page.on("response", _on_response)
            # 外部リソースを遮断すると "load" イベントが発火しないことがある
            # (2026-10-02 実測: 20秒タイムアウト)ため、DOM構築完了で待ち、
            # その後はオッズAPIの応答を待つ(最大 render_wait_seconds)。
            response = page.goto(url, wait_until="domcontentloaded", timeout=navigation_timeout_ms)
            deadline = time.monotonic() + render_wait_seconds
            while not api_statuses and time.monotonic() < deadline:
                page.wait_for_timeout(250)
            page.wait_for_timeout(1000)  # API応答後のDOM反映待ち
            html = page.content()
            http_status = response.status if response is not None else None
        finally:
            browser.close()

    # init呼び出し後に更新呼び出しが続く場合は最後の応答を採用する
    api_status = api_statuses[-1] if api_statuses else None
    return _RenderResult(html, http_status, api_status)


def fetch_odds_snapshot(
    race_id: str,
    user_agent: str,
    rate_limiter=None,
    min_interval_seconds: float = 3.0,
    render_wait_seconds: float = 5.0,
    navigation_timeout_ms: float = 20000,
    retry_waits: Sequence[float] = (5.0, 15.0),
    sleep: Callable[[float], None] = time.sleep,
    renderer: Callable[[str, str, float, float], _RenderResult] | None = None,
    net_wait: float | None = None,
    net_max_wait: float | None = None,
) -> OddsSnapshot:
    """オッズページを描画し、単勝(と、あれば複勝)の OddsSnapshot を返す。

    例外は投げない。取得できない場合は status=UNAVAILABLE と reason を持つ
    Snapshotを返し、理由をWARNINGログに出す。

    rate_limiter: fetcher.RateLimiter。指定するとPoliteFetcherと同じドメイン
        グループ単位の間隔制御を共有する。未指定時は min_interval_seconds 待機する。
    retry_waits: 例外(タイムアウト・ネットワークエラー等)時の再試行前の待機秒数。
        要素数が再試行回数になる。Bot対策ページ検知時は再試行しない。
    renderer: テスト用の差し替えフック。
    net_wait / net_max_wait: 通信の不調(名前解決の失敗・接続断・タイムアウト、fetcher.is_net_failure)は試行の数に数えず
        net_wait 秒あけて取り直す(待ちの合計の上限 net_max_wait 秒。既定は fetcher.NET_WAIT・LIVE_NET_MAX_WAIT = 60 秒・300 秒。
        常駐の予想の中で使うので上限あり。phase225)。描画そのものの失敗は今までどおり retry_waits の回数。
    """
    from keiba_ai.fetcher import LIVE_NET_MAX_WAIT, NET_WAIT, is_net_failure

    url = NETKEIBA_ODDS_URL.format(race_id=race_id)
    render = renderer or _render_with_playwright
    attempts = 1 + len(retry_waits)
    net_wait = NET_WAIT if net_wait is None else net_wait
    net_max_wait = LIVE_NET_MAX_WAIT if net_max_wait is None else net_max_wait
    attempt, net_waited, wait_before = 0, 0.0, 0.0

    while attempt < attempts:
        if wait_before:
            sleep(wait_before)
            wait_before = 0.0
        if rate_limiter is not None:
            rate_limiter.wait(urlsplit(url).hostname or "")
        else:
            sleep(min_interval_seconds)

        started = time.monotonic()
        try:
            rendered = render(url, user_agent, render_wait_seconds, navigation_timeout_ms)
        except ImportError:
            logger.warning(
                "race_id=%s: Playwrightが利用できないためオッズを取得できません(確認できない)。", race_id
            )
            return unavailable_snapshot(race_id, "playwright_unavailable", source_url=url)
        except Exception as exc:  # noqa: BLE001 - 理由をログに残し再試行/UNAVAILABLEにする
            if is_net_failure(exc):
                if net_waited >= net_max_wait:
                    logger.warning("race_id=%s: 通信の不調が %d 秒続いたのでオッズは取れない(確認できない): %s", race_id, int(net_waited), exc)
                    return unavailable_snapshot(race_id, "net_failed", source_url=url)
                logger.warning("race_id=%s: 通信の不調。%d 秒後に取り直す(試行に数えない、累計 %d 秒): %s",
                               race_id, int(net_wait), int(net_waited), exc)
                sleep(net_wait)
                net_waited += net_wait
                continue
            logger.warning(
                "race_id=%s: オッズページの描画に失敗しました(試行%d/%d): %s",
                race_id, attempt + 1, attempts, exc, exc_info=True,
            )
            attempt += 1
            if attempt < attempts:
                wait_before = retry_waits[attempt - 1]
            continue

        fetched_at = now_jst_iso()
        block_reason = detect_bot_block(rendered.html, rendered.http_status)
        if block_reason is not None:
            logger.warning(
                "race_id=%s: アクセス制限/Bot対策ページの疑い(%s)。回避はせず取得を中止します。",
                race_id, block_reason,
            )
            return unavailable_snapshot(race_id, block_reason, source_url=url)

        snapshot = build_snapshot(race_id, rendered.html, rendered.api_status, url, fetched_at)
        win_count = sum(1 for q in snapshot.quotes if q.bet_type == "win")
        usable_win = sum(1 for q in snapshot.quotes if q.bet_type == "win" and q.usable)
        log = logger.info if snapshot.status.value in ("final", "interim") else logger.warning
        log(
            "race_id=%s: オッズ取得 status=%s(api=%r) reason=%s 単勝%d行(有効%d) 取得時刻=%s 所要%.1fs url=%s",
            race_id, snapshot.status.value, rendered.api_status, snapshot.reason,
            win_count, usable_win, fetched_at, time.monotonic() - started, url,
        )
        return snapshot

    logger.warning("race_id=%s: オッズ取得を%d回試行しましたが失敗しました(確認できない)。", race_id, attempts)
    return unavailable_snapshot(race_id, "render_failed", source_url=url)


# --- phase17: JRA 公式 → netkeiba の順に試す ------------------------------------------------------


def _jra_matches_entries(snapshot: OddsSnapshot, entries: Sequence[dict]) -> bool:
    """JRA の単勝の表が、出馬表の全頭と馬番・馬名の両方で一致するか(設計 6.2 中7)。"""
    from keiba_ai.odds import BET_TYPE_WIN, normalize_horse_name

    table = {(q.horse_number, normalize_horse_name(q.horse_name)) for q in snapshot.quotes if q.bet_type == BET_TYPE_WIN}
    names_only = {n for _, n in table}
    for e in entries:
        name = normalize_horse_name(e.get("horse_name"))
        num = e.get("horse_number")
        if (num is not None and (num, name) not in table) or (num is None and name not in names_only):
            return False
    return True


def odds_capture_stopped(current) -> bool:
    """phase48 P2: アクセスする当日(JST)の odds_capture の停止ファイルがあるか。存在の確認だけ(中身は読まない)。
    場所は作業フォルダに依らないプロジェクトの根の logs/。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    return (root / "logs" / f"odds_capture_stop_{current.strftime('%Y%m%d')}.json").exists()


def fetch_best_odds(race_id: str, race_date: str | None, entries: Sequence[dict], user_agent: str,
                    rate_limiter=None, now=None, jra_fetch=None, netkeiba_fetch=None, breaker=None) -> OddsSnapshot:
    """発売中のオッズを、JRA 公式 → netkeiba の順に取る(reports/phase17_jra_odds_design.md)。例外は投げない。

    JRA を試すのは、JRA の競馬場で、開催日が今日か翌日(前日発売)のときだけ。JRA が使えなければ netkeiba。
    試した結果は snapshot.attempts に残す(両方だめなら netkeiba の結果に、両方の理由を付けて返す)。
    """
    from dataclasses import replace
    from datetime import date as _date
    from datetime import datetime, timedelta

    from keiba_ai import jra_odds
    from keiba_ai.odds import JST

    breaker = breaker or jra_odds.DEFAULT_BREAKER
    current = now or datetime.now(JST)
    attempts: list[str] = []
    skip = None
    if race_id[4:6] not in jra_odds.JRA_TRACK_CODES:
        skip = "not_jra_track"
    elif not race_date:
        skip = "date_unknown"
    else:
        try:
            d = _date.fromisoformat(race_date)
        except ValueError:
            d = None
        today = current.date()
        if d is None or d not in (today, today + timedelta(days=1)):
            skip = "not_today_or_tomorrow"
        elif odds_capture_stopped(current):
            skip = "stop_file"  # phase48 P2: odds_capture がその日の JRA の取得を止めていれば、JRA を試さない
        elif breaker.tripped:
            skip = f"breaker:{breaker.reason}"
    if skip is None:
        if jra_fetch is None:
            def jra_fetch():
                import requests

                from keiba_ai.fetcher import PoliteFetcher, RateLimiter, RobotsChecker

                session = requests.Session()
                pf = PoliteFetcher(user_agent=user_agent, rate_limiter=rate_limiter or RateLimiter(min_interval=3.0),
                                   robots_checker=RobotsChecker(session=session), session=session, timeout=15.0)
                return jra_odds.fetch_jra_snapshot(race_id, race_date, pf, breaker=breaker, now=current)
        try:
            jra = jra_fetch()
        except Exception as exc:  # noqa: BLE001 - JRA の失敗で予想を止めない
            from keiba_ai.fetcher import is_dns_failure
            jra = jra_odds._unavailable(race_id, "jra_error:dns" if is_dns_failure(exc) else f"jra_error:{type(exc).__name__}")
        if jra.status == OddsStatus.INTERIM and not _jra_matches_entries(jra, entries):
            jra = replace(jra, status=OddsStatus.UNAVAILABLE, reason="jra_mismatch")
        attempts.append(f"jra:{jra.status.value if jra.status == OddsStatus.INTERIM else jra.reason}")
        if jra.status == OddsStatus.INTERIM:
            return replace(jra, attempts=tuple(attempts))
    else:
        attempts.append(f"jra:skipped:{skip}")
    if netkeiba_fetch is None:
        def netkeiba_fetch(rid):
            return fetch_odds_snapshot(rid, user_agent=user_agent, rate_limiter=rate_limiter)
    try:
        nk = netkeiba_fetch(race_id)
    except Exception as exc:  # noqa: BLE001
        nk = unavailable_snapshot(race_id, f"unexpected_error:{type(exc).__name__}")
    attempts.append(f"netkeiba:{nk.status.value}" + (f"({nk.reason})" if nk.reason else ""))
    return replace(nk, attempts=tuple(attempts))
