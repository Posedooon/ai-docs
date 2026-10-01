"""オッズのデータ型と、オッズページ(JS描画後HTML)の純粋なパース関数。

設計: reports/phase2_design.md 3章(v1.1)。

- 取得結果は辞書ではなく OddsSnapshot で表し、「取得できなかった」ことを
  空の辞書ではなく status=UNAVAILABLE + reason で明示する。
- netkeibaのオッズページは発売前は netkeiba独自AIの「予想オッズ」を表示する
  (API応答 status="yoso"、2026-10-02 実ページで確認)。これは実際の市場オッズでは
  ないため FORECAST_ONLY とし、期待値(EV)計算には絶対に使わない。
- 未知の status(発売中の値は未確認)は安全側に倒して UNAVAILABLE とする。
- 本モジュールはネットワークアクセスを行わない(取得は odds_fetcher.py)。
"""

from __future__ import annotations

import enum
import json
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup, Tag

JST = timezone(timedelta(hours=9))

# netkeibaの表示上限。これ以上のオッズも999.9と表示されるため、実値は確認できない。
ODDS_DISPLAY_CAP = 999.9

SOURCE_NETKEIBA = "netkeiba"
SOURCE_MANUAL = "manual"

BET_TYPE_WIN = "win"
BET_TYPE_PLACE = "place"


class OddsStatus(str, enum.Enum):
    FINAL = "final"  # 確定オッズ(API status=result)
    FORECAST_ONLY = "forecast"  # netkeiba予想オッズのみ(status=yoso)。実オッズではない
    USER_SUPPLIED = "user_supplied"  # --odds で利用者が手動入力した値
    UNAVAILABLE = "unavailable"  # 取得できない(reasonに理由)


# EV計算に使ってよい状態(reports/phase2_design.md 7-1)。
EV_ALLOWED_STATUSES: frozenset[OddsStatus] = frozenset({OddsStatus.FINAL, OddsStatus.USER_SUPPLIED})

STATUS_LABELS: dict[OddsStatus, str] = {
    OddsStatus.FINAL: "確定オッズ",
    OddsStatus.FORECAST_ONLY: "netkeiba予想オッズ(実際のオッズではないため人気判定に使用しない)",
    OddsStatus.USER_SUPPLIED: "手動入力オッズ",
    OddsStatus.UNAVAILABLE: "確認できない",
}

SOURCE_LABELS: dict[str, str] = {
    SOURCE_NETKEIBA: "netkeiba(非公式・補助情報源)",
    SOURCE_MANUAL: "手動入力(--odds)",
}

_MISSING_TEXTS = frozenset({"", "---.-", "--", "**", "-", "----"})
_SCRATCH_MARKERS = ("取消", "取り消し", "除外", "中止")
_RANGE_PATTERN = re.compile(r"^(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)$")
_JSONP_PATTERN = re.compile(r"^[^(]*\((.*)\)\s*;?\s*$", re.S)
_BOT_BLOCK_MARKERS = ("アクセスが制限", "Access Denied", "captcha", "CAPTCHA", "Too Many Requests")


@dataclass(frozen=True)
class OddsQuote:
    """1頭・1券種分のオッズ。単勝は odds_low == odds_high、複勝は下限〜上限。"""

    bet_type: str
    horse_name: str
    horse_number: int | None
    odds_low: float | None
    odds_high: float | None
    is_scratched: bool = False
    capped: bool = False
    invalid_reason: str | None = None

    @property
    def usable(self) -> bool:
        return (
            self.odds_low is not None
            and self.odds_high is not None
            and not self.is_scratched
            and not self.capped
            and self.invalid_reason is None
        )


@dataclass(frozen=True)
class OddsSnapshot:
    race_id: str
    status: OddsStatus
    source: str
    source_url: str
    fetched_at: str  # JSTのISO8601(秒まで)
    raw_status: str | None
    quotes: tuple[OddsQuote, ...] = ()
    reason: str | None = None

    def quotes_by_name(self, bet_type: str) -> dict[str, OddsQuote]:
        return {
            normalize_horse_name(q.horse_name): q for q in self.quotes if q.bet_type == bet_type
        }

    @property
    def status_label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source)


def now_jst_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def normalize_horse_name(name: str | None) -> str:
    """照合用の馬名正規化(NFKC + 空白除去)。"""
    if not name:
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name))


def map_api_status(raw_status: str | None) -> tuple[OddsStatus, str | None]:
    """netkeiba api_get_jra_odds の status 値を OddsStatus に変換する。

    確認済みの値は "result"(確定)と "yoso"(予想オッズ)のみ。それ以外
    (発売中の値を含む)は未確認のため安全側に倒して UNAVAILABLE とする(RV-03)。
    """
    if raw_status is None:
        return OddsStatus.UNAVAILABLE, "api_response_missing"
    if raw_status == "result":
        return OddsStatus.FINAL, None
    if raw_status == "yoso":
        return OddsStatus.FORECAST_ONLY, "forecast_only"
    if raw_status in ("", "NG"):
        return OddsStatus.UNAVAILABLE, "api_status_ng"
    return OddsStatus.UNAVAILABLE, f"unknown_status:{raw_status}"


def parse_jsonp_status(body: str) -> str | None:
    """JSONP/JSON応答から status 文字列を取り出す。解釈できなければ None。"""
    text = body.strip()
    match = _JSONP_PATTERN.match(text)
    payload = match.group(1) if match else text
    try:
        data = json.loads(payload)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    status = data.get("status")
    return status if isinstance(status, str) else None


def parse_odds_text(text: str | None) -> tuple[float | None, float | None, bool, bool, str | None]:
    """オッズ表示文字列を (low, high, is_scratched, capped, invalid_reason) に変換する。"""
    value = (text or "").strip()
    if any(marker in value for marker in _SCRATCH_MARKERS):
        return None, None, True, False, None
    if value in _MISSING_TEXTS:
        return None, None, False, False, "missing"

    range_match = _RANGE_PATTERN.match(value)
    try:
        if range_match:
            low, high = float(range_match.group(1)), float(range_match.group(2))
        else:
            low = high = float(value)
    except ValueError:
        return None, None, False, False, "invalid_value"

    if not (math.isfinite(low) and math.isfinite(high)) or low < 1.0 or high < low:
        return None, None, False, False, "invalid_value"
    capped = high >= ODDS_DISPLAY_CAP
    return low, high, False, capped, None


def _row_horse_number(row: Tag) -> int | None:
    cells = row.find_all("td", recursive=False)
    if len(cells) < 2:
        return None
    text = cells[1].get_text(strip=True)
    return int(text) if text.isdigit() else None


def parse_odds_tables(html: str) -> tuple[list[OddsQuote], bool, bool]:
    """描画後HTMLから (quotes, 予想オッズ表示の有無, オッズ表の有無) を返す。

    RaceOdds_HorseList_Table の1つ目を単勝、2つ目(確定後などに存在)を複勝とみなす。
    馬名が空の行(JSで非表示にされた行)は無視する。
    """
    soup = BeautifulSoup(html, "lxml")
    tables = soup.find_all("table", class_="RaceOdds_HorseList_Table")
    has_forecast_label = any("予想オッズ" in th.get_text() for th in soup.find_all("th"))
    quotes: list[OddsQuote] = []
    for index, table in enumerate(tables[:2]):
        bet_type = BET_TYPE_WIN if index == 0 else BET_TYPE_PLACE
        for row in table.find_all("tr"):
            if row.find("th") is not None:
                continue
            name_cell = row.find(class_="Horse_Name")
            odds_cell = row.find(class_="Odds")
            if name_cell is None or odds_cell is None:
                continue
            name = name_cell.get_text(strip=True)
            if not name:
                continue
            low, high, scratched, capped, invalid = parse_odds_text(odds_cell.get_text(strip=True))
            quotes.append(
                OddsQuote(
                    bet_type=bet_type,
                    horse_name=name,
                    horse_number=_row_horse_number(row),
                    odds_low=low,
                    odds_high=high,
                    is_scratched=scratched,
                    capped=capped,
                    invalid_reason=invalid,
                )
            )
    return quotes, has_forecast_label, bool(tables)


def detect_bot_block(html: str, http_status: int | None) -> str | None:
    """Bot対策・アクセス制限ページの疑いがあれば理由を返す(回避はしない)。"""
    if http_status in (403, 429, 503):
        return f"http_{http_status}"
    if "RaceOdds_HorseList_Table" in html:
        return None  # オッズ表がある通常ページ(本文中の語句による誤検知を避ける)
    for marker in _BOT_BLOCK_MARKERS:
        if marker in html:
            return "bot_block_suspected"
    return None


def build_snapshot(
    race_id: str,
    html: str,
    raw_api_status: str | None,
    source_url: str,
    fetched_at: str,
    source: str = SOURCE_NETKEIBA,
) -> OddsSnapshot:
    """描画後HTMLとAPIのstatusから OddsSnapshot を組み立てる(純粋関数)。"""
    quotes, has_forecast_label, table_found = parse_odds_tables(html)
    status, reason = map_api_status(raw_api_status)

    if has_forecast_label:
        # API応答と食い違っても、画面が「予想オッズ」なら安全側に倒す(RV-03)。
        status, reason = OddsStatus.FORECAST_ONLY, "forecast_only"
    if not table_found:
        status, reason = OddsStatus.UNAVAILABLE, "odds_table_not_found"
    elif status == OddsStatus.FINAL and not any(
        q.usable for q in quotes if q.bet_type == BET_TYPE_WIN
    ):
        status, reason = OddsStatus.UNAVAILABLE, "no_odds_values"

    return OddsSnapshot(
        race_id=race_id,
        status=status,
        source=source,
        source_url=source_url,
        fetched_at=fetched_at,
        raw_status=raw_api_status,
        quotes=tuple(quotes),
        reason=reason,
    )


def unavailable_snapshot(
    race_id: str, reason: str, source: str = SOURCE_NETKEIBA, source_url: str = ""
) -> OddsSnapshot:
    return OddsSnapshot(
        race_id=race_id,
        status=OddsStatus.UNAVAILABLE,
        source=source,
        source_url=source_url,
        fetched_at=now_jst_iso(),
        raw_status=None,
        reason=reason,
    )


def manual_snapshot(race_id: str, odds_by_name: dict[str, float]) -> OddsSnapshot:
    """--odds で手動入力された単勝オッズを OddsSnapshot にする(RV-08)。

    手動入力の値にも自動取得と同じ不正値チェックを適用する。
    """
    quotes = []
    for name, value in odds_by_name.items():
        low, high, scratched, capped, invalid = parse_odds_text(str(value))
        quotes.append(
            OddsQuote(
                bet_type=BET_TYPE_WIN,
                horse_name=name,
                horse_number=None,
                odds_low=low,
                odds_high=high,
                is_scratched=scratched,
                capped=capped,
                invalid_reason=invalid,
            )
        )
    return OddsSnapshot(
        race_id=race_id,
        status=OddsStatus.USER_SUPPLIED,
        source=SOURCE_MANUAL,
        source_url="",
        fetched_at=now_jst_iso(),
        raw_status=None,
        quotes=tuple(quotes),
    )
