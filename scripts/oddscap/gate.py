"""唯一の制御経路 GatedSession(設計 2.1)。odds_capture の JRA へのリクエストはすべて send() を通る。

順序: 送り先の制限 → 停止の確認 → robots の確認 → 間隔の待ち → 上限の確認と予約(BEGIN IMMEDIATE)→ 送信 → 記録 → 拒否の判定。
"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Callable
from urllib.parse import parse_qs, urlsplit

import requests
from requests.adapters import HTTPAdapter

from . import state
from .state import INTERVAL_SEC, REJECT_STATUS, now_iso, parse_iso

JRA_HOST = "www.jra.go.jp"
TOP_CNAME = "pw15oli00/6D"
BOT_MARKERS = ("アクセスが制限", "Access Denied", "captcha", "CAPTCHA", "Too Many Requests")
TIMEOUT = 15.0


class GateError(Exception):
    """関門が送信を拒んだ(送っていない)。"""


class StoppedError(GateError):
    pass


def classify(url: str, body) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != JRA_HOST:
        raise GateError(f"送り先が {JRA_HOST} ではない: {url}")
    if parts.path == "/robots.txt":
        return "robots"
    if isinstance(body, bytes):
        body = body.decode("ascii", errors="replace")
    cname = (parse_qs(body or "").get("cname") or [""])[0]
    if parts.path == "/JRADB/accessO.html":
        if cname == TOP_CNAME:
            return "top"
        if cname.startswith("pw15orl00"):
            return "day_list"
        if cname.startswith("pw151ou"):
            return "tanpuku"
    if parts.path == "/JRADB/accessS.html" and (cname.startswith("pw01skl") or cname.startswith("pw01srl")):
        return "prev_day_list"
    raise GateError(f"kind を決められない: {parts.path} {cname!r}")


def looks_blocked(kind: str, text: str) -> bool:
    if kind == "robots":
        return False
    return "doAction" not in text and any(m in text for m in BOT_MARKERS)


class GatedSession(requests.Session):
    """send() を唯一の関門にする Session。race_id は呼び出し側が current_race_id に入れる(記録用)。"""

    def __init__(self, conn: sqlite3.Connection, day: str, host: str, user_agent: str,
                 sleep: Callable[[float], None] = time.sleep, now: Callable[[], str] = now_iso,
                 on_warn: Callable[[int], None] | None = None):
        super().__init__()
        self.conn, self.day, self.host = conn, day, host
        self.sleep, self.now = sleep, now
        self.on_warn = on_warn
        self.current_race_id: str | None = None
        self.trust_env = False
        self.headers["User-Agent"] = user_agent
        # 接続を使い回さない(T3 初日: 成功の 15 分後の要求が、残っていた接続で応答を待ち続けてタイムアウトした疑い。phase48 19.8)
        self.headers["Connection"] = "close"
        adapter = HTTPAdapter(max_retries=0)
        self.mount("https://", adapter)
        self.mount("http://", adapter)

    def _drop_pool(self, url: str) -> None:
        """接続の使い回しの置き場を空にする(次の要求は新しい接続で送る)。送信はしない。"""
        try:
            self.get_adapter(url).close()
        except Exception:  # noqa: BLE001 - 空にできなくても関門の動作には影響しない
            pass

    # ---- 関門 ----
    def send(self, request, **kwargs):
        kind = classify(request.url, request.body)                       # 1 送り先
        reason = state.stop_reason(self.conn, self.day)                  # 2 停止
        if reason:
            raise StoppedError(f"停止中: {reason}")
        if kind == "robots":                                             # 3 robots
            if self.conn.execute("SELECT 1 FROM odds_capture_requests WHERE date=? AND kind='robots'", (self.day,)).fetchone():
                raise GateError("robots.txt は当日1回まで")
        elif state.robots_decision(self.conn, self.day) != "allow":
            raise GateError("当日の robots の判定が「許可」ではない")
        last = state.last_activity(self.conn, self.day)                  # 4 間隔(DB の最後の時刻から)
        if last is not None:
            wait = INTERVAL_SEC - (parse_iso(self.now()) - last).total_seconds()
            if wait > 0:
                self.sleep(wait)
        self.conn.execute("BEGIN IMMEDIATE")                             # 5 上限の確認と予約
        try:
            n = state.request_count(self.conn, self.day)
            if state.BUDGET is not None and n >= state.BUDGET:
                self.conn.execute("ROLLBACK")
                state.write_stop(self.conn, self.day, "budget", "limit", self.host)
                raise StoppedError("1日の上限に達した")
            cur = self.conn.execute(
                "INSERT INTO odds_capture_requests (date, kind, race_id, url, sent_at, host) VALUES (?,?,?,?,?,?)",
                (self.day, kind, self.current_race_id, request.url, self.now(), self.host))
            seq = cur.lastrowid
            self.conn.execute("COMMIT")
        except StoppedError:
            raise
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        if state.BUDGET_WARN is not None and n + 1 == state.BUDGET_WARN:
            state.add_event(self.conn, self.day, "budget_warning", {"count": n + 1}, self.host)
            if self.on_warn:
                self.on_warn(n + 1)
        kwargs["allow_redirects"] = False                                # 6 送信
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = TIMEOUT
        try:
            resp = super().send(request, **kwargs)
        except Exception as exc:                                          # 7 記録(失敗)
            self.conn.execute("UPDATE odds_capture_requests SET failed_at=?, exception=? WHERE seq=?",
                              (self.now(), type(exc).__name__, seq))
            self._drop_pool(request.url)
            raise
        text = resp.content.decode("cp932", errors="replace") if kind != "robots" else resp.text
        self._drop_pool(request.url)                                      # 本文を読んだ後、手元の接続の置き場を空にする
        bot = looks_blocked(kind, text) and resp.status_code == 200
        self.conn.execute("UPDATE odds_capture_requests SET received_at=?, status_code=?, date_header=?, body_len=?, "
                          "bot_detected=? WHERE seq=?",
                          (self.now(), resp.status_code, resp.headers.get("Date"), len(resp.content), int(bot), seq))
        if resp.status_code in REJECT_STATUS or bot:                     # 8 拒否・制限
            state.write_stop(self.conn, self.day, "reject", f"http_{resp.status_code}" if not bot else "bot",
                             self.host, {"url": request.url, "status": resp.status_code})
        elif 400 <= resp.status_code < 500 and resp.status_code != 404:
            state.write_stop(self.conn, self.day, "reject", f"http_{resp.status_code}", self.host,
                             {"url": request.url, "status": resp.status_code})
        return resp


class GatedFetcher:
    """jra_odds.fetch_jra_snapshot に渡す fetcher(post(url, data))。PoliteFetcher の代わり(関門は GatedSession)。
    403 は BotBlockedError、429・503 などは HTTPError(response 付き)として jra_odds に返す(再送しない)。"""

    def __init__(self, session: GatedSession):
        self.session = session

    def post(self, url: str, data: dict):
        from keiba_ai.fetcher import BotBlockedError
        resp = self.session.post(url, data=data)
        if resp.status_code == 403:
            raise BotBlockedError(f"http 403: {url}")
        resp.raise_for_status()
        if 300 <= resp.status_code < 400:
            raise requests.HTTPError(f"redirect {resp.status_code}", response=resp)
        return resp

    def get(self, url: str):
        resp = self.session.get(url)
        if resp.status_code == 403:
            from keiba_ai.fetcher import BotBlockedError
            raise BotBlockedError(f"http 403: {url}")
        return resp


def fetch_robots(session: GatedSession) -> str:
    """robots.txt を関門を通して1回だけ取得し、判定を events に保存する(設計 2.1)。戻り値は allow / disallow / unavailable。"""
    from urllib.robotparser import RobotFileParser
    try:
        resp = session.get(f"https://{JRA_HOST}/robots.txt")
        ok = resp.status_code == 200
        text = resp.text if ok else ""
    except GateError:
        raise
    except Exception:  # noqa: BLE001
        ok, text = False, ""
    if not ok:
        decision = "unavailable"
    else:
        rp = RobotFileParser()
        rp.parse(text.splitlines())
        allowed = all(rp.can_fetch(session.headers["User-Agent"], f"https://{JRA_HOST}{p}")
                      for p in ("/JRADB/accessO.html", "/JRADB/accessS.html"))
        decision = "allow" if allowed else "disallow"
    state.add_event(session.conn, session.day, "robots_decision", {"decision": decision}, session.host)
    if decision != "allow":
        state.write_stop(session.conn, session.day, "robots", decision, session.host)
    return decision


def daystate_snapshot(conn, day: str) -> dict:
    """表示用の写し(判定の正ではない)。"""
    return {"stop_reason": state.stop_reason(conn, day), "requests": state.request_count(conn, day),
            "robots": state.robots_decision(conn, day), "failure_streak": state.failure_streak(conn, day),
            "resumes": len(state.events(conn, day, "resume"))}


def as_json(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False)
