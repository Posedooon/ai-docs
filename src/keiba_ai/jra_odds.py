"""JRA 公式の単勝・複勝オッズ(発売中)の取得とパース (reports/phase17_jra_odds_design.md v2)。

- すべて https://www.jra.go.jp/JRADB/accessO.html への POST(フォームの値 cname)。文字コードは cp932 と決めて読む。
- 3段: オッズのトップ(pw15oli00/6D)→ 開催日の一覧(pw15orl00{場}{年}{回}{日}{年月日}/XX)
  → 単勝・複勝(pw151ou??{場}{年}{回}{日}{R}{年月日}Z/XX)。末尾の2文字は計算できないので上の段から拾う。
- 値の時点は「HH時MM分現在オッズ」。状態は INTERIM(確定の判定は表示が未確認のためしない)。
- 取得は例外を投げず、失敗は理由つきの UNAVAILABLE で返す。403・429・503・Bot 対策の文言を検知したら、
  その実行の間は JRA を止める(遮断器)。全体の上限時間は30秒。
- JRA の取消の表示は未確認のため、取消と読んだ馬を確率から外すかどうかは呼び出し側(cli)で扱う(外さない)。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from bs4 import BeautifulSoup

from keiba_ai.odds import (
    BET_TYPE_PLACE,
    BET_TYPE_WIN,
    JST,
    SOURCE_JRA,
    OddsQuote,
    OddsSnapshot,
    OddsStatus,
    hhmm_to_iso,
    now_jst_iso,
    parse_odds_text,
)

logger = logging.getLogger(__name__)

JRA_ODDS_URL = "https://www.jra.go.jp/JRADB/accessO.html"
TOP_CNAME = "pw15oli00/6D"
JRA_TRACK_CODES = frozenset(f"{i:02d}" for i in range(1, 11))
TIME_BUDGET_SECONDS = 30.0
PAGE_REUSE_SECONDS = 600.0  # 1回の実行の中で、トップ・開催日の一覧を使い回す時間

_DOACTION = re.compile(r"doAction\('/JRADB/accessO\.html',\s*'([^']+)'\)")
_AS_OF = re.compile(r"(\d{1,2})時(\d{2})分現在オッズ")
_POST_TIME = re.compile(r"発走時刻[：:]\s*(\d{1,2})時(\d{2})分")
_BOT_MARKERS = ("アクセスが制限", "Access Denied", "captcha", "CAPTCHA", "Too Many Requests")


@dataclass
class JraBreaker:
    """遮断器: 403・429・503・Bot 対策を検知したら、その実行の間は JRA にアクセスしない。"""

    tripped: bool = False
    reason: str | None = None
    pages: dict = field(default_factory=dict)  # cname → (取得した時刻 monotonic, html)。トップ・一覧の使い回し

    def trip(self, reason: str) -> None:
        self.tripped, self.reason = True, reason
        logger.warning("JRA 公式のオッズ取得を、この実行の間は止めます(%s)", reason)


DEFAULT_BREAKER = JraBreaker()


def _parts(race_id: str) -> dict:
    return {"year": race_id[:4], "track": race_id[4:6], "kai": race_id[6:8], "day": race_id[8:10], "r": race_id[10:12]}


def _unique(cnames: list[str], pattern: re.Pattern) -> tuple[str | None, str | None]:
    hits = sorted({c for c in cnames if pattern.fullmatch(c)})
    if not hits:
        return None, "jra_no_link"
    if len(hits) > 1:
        return None, "jra_ambiguous_link"
    return hits[0], None


def cnames_in(html: str) -> list[str]:
    """ページ内の doAction('/JRADB/accessO.html', '...') の引数(重複なし、出現順)。"""
    return list(dict.fromkeys(_DOACTION.findall(html)))


def find_day_cname(top_html: str, race_id: str, ymd: str) -> tuple[str | None, str | None]:
    p = _parts(race_id)
    pat = re.compile(rf"pw15orl00{p['track']}{p['year']}{p['kai']}{p['day']}{ymd}/[0-9A-F]{{2}}")
    return _unique(cnames_in(top_html), pat)


def find_tanpuku_cname(html: str, race_id: str, ymd: str) -> tuple[str | None, str | None]:
    p = _parts(race_id)
    pat = re.compile(rf"pw151ou[A-Z0-9]{{2}}{p['track']}{p['year']}{p['kai']}{p['day']}{p['r']}{ymd}Z/[0-9A-F]{{2}}")
    return _unique(cnames_in(html), pat)


def parse_tanpuku(html: str, race_id: str, fetched_at: str, race_date: str | None) -> OddsSnapshot:
    """単勝・複勝のページ → OddsSnapshot(INTERIM か UNAVAILABLE)。ネットワークなし。"""
    soup = BeautifulSoup(html, "lxml")
    table = next((t for t in soup.find_all("table") if "tanpuku" in (t.get("class") or [])), None)
    quotes: list[OddsQuote] = []
    if table is not None:
        for tr in table.find_all("tr"):
            num_td, horse_td = tr.find("td", class_="num"), tr.find("td", class_="horse")
            if num_td is None or horse_td is None:
                continue
            num_text = num_td.get_text(strip=True)
            number = int(num_text) if num_text.isdigit() else None
            name = horse_td.get_text(strip=True)
            tan = tr.find("td", class_="odds_tan")
            low, high, scr, _cap, inv = parse_odds_text(tan.get_text(strip=True) if tan else None)
            # JRA の表示上限は未確認のため、上限に達したかの判定はしない(capped=False)
            quotes.append(OddsQuote(BET_TYPE_WIN, name, number, low, high, is_scratched=scr, capped=False, invalid_reason=inv))
            fuku = tr.find("td", class_="odds_fuku")
            if fuku is not None:
                mn, mx = fuku.find(class_="min"), fuku.find(class_="max")
                text = f"{mn.get_text(strip=True)}-{mx.get_text(strip=True)}" if mn and mx else fuku.get_text(strip=True)
                pl, ph, pscr, _pc, pinv = parse_odds_text(text)
                quotes.append(OddsQuote(BET_TYPE_PLACE, name, number, pl, ph, is_scratched=pscr, capped=False, invalid_reason=pinv))
    text = soup.get_text(" ", strip=True)
    m = _AS_OF.search(text)
    as_of = hhmm_to_iso(int(m.group(1)), int(m.group(2)), fetched_at) if m else None
    pm = _POST_TIME.search(text)
    post_time = None
    if pm and race_date:
        post_time = f"{race_date}T{int(pm.group(1)):02d}:{pm.group(2)}:00+09:00"
    status, reason = OddsStatus.INTERIM, None
    if table is None:
        status, reason = OddsStatus.UNAVAILABLE, "jra_table_not_found"
    elif as_of is None:
        status, reason = OddsStatus.UNAVAILABLE, "jra_time_not_found"
    elif not any(q.usable for q in quotes if q.bet_type == BET_TYPE_WIN):
        status, reason = OddsStatus.UNAVAILABLE, "jra_no_odds_values"
    return OddsSnapshot(race_id=race_id, status=status, source=SOURCE_JRA, source_url=JRA_ODDS_URL, fetched_at=fetched_at,
                        raw_status=None, quotes=tuple(quotes), reason=reason, odds_as_of=as_of, post_time=post_time)


def _unavailable(race_id: str, reason: str) -> OddsSnapshot:
    return OddsSnapshot(race_id=race_id, status=OddsStatus.UNAVAILABLE, source=SOURCE_JRA, source_url=JRA_ODDS_URL,
                        fetched_at=now_jst_iso(), raw_status=None, reason=reason)


def fetch_jra_snapshot(race_id: str, race_date: str, fetcher, breaker: JraBreaker = DEFAULT_BREAKER,
                       now: datetime | None = None, clock=time.monotonic) -> OddsSnapshot:
    """3段の POST で単勝・複勝を取る。例外は投げない(失敗は理由つきの UNAVAILABLE)。race_date は YYYY-MM-DD。"""
    from keiba_ai.fetcher import BotBlockedError

    if breaker.tripped:
        return _unavailable(race_id, f"jra_breaker:{breaker.reason}")
    start = clock()
    ymd = race_date.replace("-", "")

    def post(cname: str, reuse: bool) -> str:
        if clock() - start > TIME_BUDGET_SECONDS:
            raise TimeoutError("jra_time_budget")
        if reuse and cname in breaker.pages and clock() - breaker.pages[cname][0] < PAGE_REUSE_SECONDS:
            return breaker.pages[cname][1]
        html = fetcher.post(JRA_ODDS_URL, {"cname": cname}).content.decode("cp932", errors="replace")
        if "doAction" not in html and any(mk in html for mk in _BOT_MARKERS):
            breaker.trip("bot_block_suspected")
            raise PermissionError("jra_bot_block")
        if reuse:
            breaker.pages[cname] = (clock(), html)
        return html

    try:
        top = post(TOP_CNAME, reuse=True)
        day_cname, why = find_day_cname(top, race_id, ymd)
        if day_cname is None:
            return _unavailable(race_id, why)
        day = post(day_cname, reuse=True)
        tp_cname, why = find_tanpuku_cname(day, race_id, ymd)
        if tp_cname is None:
            return _unavailable(race_id, why)
        fetched_at = now_jst_iso()
        snap = parse_tanpuku(post(tp_cname, reuse=False), race_id, fetched_at, race_date)
    except BotBlockedError:
        breaker.trip("http_403")
        return _unavailable(race_id, "jra_http_403")
    except PermissionError:
        return _unavailable(race_id, "jra_bot_block")
    except TimeoutError:
        return _unavailable(race_id, "jra_time_budget")
    except Exception as exc:  # noqa: BLE001 - 失敗は理由つきで返し、netkeiba に切り替える
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (429, 503):
            breaker.trip(f"http_{status}")
            return _unavailable(race_id, f"jra_http_{status}")
        from keiba_ai.fetcher import is_dns_failure
        if is_dns_failure(exc):
            return _unavailable(race_id, "jra_error:dns")  # 名前解決の失敗(要求は届いていない。T3 は連続の失敗に数えない、phase225)
        return _unavailable(race_id, f"jra_error:{type(exc).__name__}")
    current = (now or datetime.now(JST))
    if snap.post_time and current >= datetime.fromisoformat(snap.post_time):
        return _unavailable(race_id, "jra_after_post_time")  # 発走後は netkeiba(確定オッズ)に回す
    return snap
