"""JavaScriptによる後差し込み表示のオッズを取得するためのヘッドレスブラウザ
フェッチャー (Playwright使用)。

netkeibaの出馬表(shutuba.html)・オッズページ(odds/index.html)はいずれも
単勝オッズ等を静的HTMLには含めず、JavaScript/API経由で後から描画する
(2026-10-02、実ページ検証済み: 両ページとも馬番・オッズのセルが空欄/
プレースホルダだった)。requestsベースのPoliteFetcher(fetcher.py)では
取得できないため、本モジュールはPlaywrightで実際にページをレンダリングし、
JS実行後のDOMから単勝オッズを抽出する(同じく実ページで動作検証済み:
`race.netkeiba.com/odds/index.html?race_id=...&type=b1`をレンダリングすると
RaceOdds_HorseList_Tableに実際の予想オッズが描画されることを確認した)。

礼儀正しさの方針(docs/scraping_design.md)は本モジュールにも適用する:
レート制限(最低min_interval_seconds秒間隔)・User-Agent明示・1回の呼び出しで
1ページのみ描画、という最小限のアクセスに留める。
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

NETKEIBA_ODDS_URL = "https://race.netkeiba.com/odds/index.html?race_id={race_id}&type=b1"


def fetch_win_odds(
    race_id: str,
    user_agent: str,
    min_interval_seconds: float = 3.0,
    render_wait_seconds: float = 5.0,
    navigation_timeout_ms: float = 20000,
) -> dict[str, float]:
    """単勝(予想)オッズを馬名をキーにした辞書で返す。

    ヘッドレスChromium(Playwright)でオッズページを描画し、JS実行後のDOMから
    RaceOdds_HorseList_Tableの内容を読み取る。取得・解析に失敗した場合
    (Playwright未インストール、ネットワークエラー、ページ構造変化等)は
    例外を投げず空の辞書を返す(呼び出し側は--odds等への手動フォールバックが
    できるようにするため)。

    **既知の制約**: 枠番・馬番はこのページでも未確定のことがある
    (2026-10-02検証、発走2日以上前のレースで空欄だった)。本関数は馬名を
    キーにするため、この制約の影響は受けない。
    """
    time.sleep(min_interval_seconds)  # 同一ドメインへの直前アクセスからの間隔を確保

    url = NETKEIBA_ODDS_URL.format(race_id=race_id)
    odds_by_name: dict[str, float] = {}
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(user_agent=user_agent)
                page.goto(url, wait_until="load", timeout=navigation_timeout_ms)
                page.wait_for_timeout(int(render_wait_seconds * 1000))
                html = page.content()
            finally:
                browser.close()
    except Exception:
        logger.warning(
            "race_id=%s: オッズページの自動描画取得に失敗しました"
            "(Playwright未インストール・ネットワークエラー・ページ構造変化等の可能性)。"
            "--oddsで手動指定してください。",
            race_id,
            exc_info=True,
        )
        return odds_by_name

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", class_="RaceOdds_HorseList_Table")
    if table is None:
        return odds_by_name

    for row in table.find_all("tr"):
        name_cell = row.find(class_="Horse_Name")
        odds_cell = row.find(class_="Odds")
        if name_cell is None or odds_cell is None:
            continue
        name = name_cell.get_text(strip=True)
        odds_text = odds_cell.get_text(strip=True)
        if not name or not odds_text:
            continue
        try:
            odds_by_name[name] = float(odds_text)
        except ValueError:
            continue

    return odds_by_name
