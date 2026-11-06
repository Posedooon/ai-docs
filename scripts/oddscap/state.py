"""停止の状態(設計 2.2・2.3)。正は DB(events・requests・runs)。ファイル・daystate は写し。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOGS = ROOT / "logs"
JST = timezone(timedelta(hours=9))

BUDGET = None         # 1日の上限なし(2026-10-10 ユーザーの判断。件数は記録する)。数を入れれば上限として働く
BUDGET_WARN = None    # 上限なしのため警告もなし
INTERVAL_SEC = 3.0    # 最低の間隔(ユーザーの決定)
TRANSIENT_LIMIT = None  # タイムアウト等の連続では止めない(phase225 v1.1、ユーザー 11/06「接続断も広げて」。前は 3 で止め 30 分後に 1 回だけ自動で再開)
PARSE_LIMIT = 2       # 読み取りの失敗の連続(レース)。暫定(ページの形の変化の疑いなので今までどおり止める)
REJECT_STATUS = (401, 403, 429, 451, 503)
TRANSIENT = {"timeout", "http_5xx", "connection", "time_budget"}  # 数えるだけ(gate の status に出す)。"dns" は入れない
PARSE = {"parse_error", "unexpected_page", "no_as_of"}  # no_as_of もページの形の変化の症状になり得る(再レビュー)


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="milliseconds")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)


def stop_file(day: str) -> Path:
    return LOGS / f"odds_capture_stop_{day.replace('-', '')}.json"


def add_event(conn: sqlite3.Connection, day: str, kind: str, detail: str | dict | None = None, host: str | None = None,
              at: str | None = None) -> int:
    if isinstance(detail, dict):
        detail = json.dumps(detail, ensure_ascii=False)
    return conn.execute("INSERT INTO odds_capture_events (date, at, kind, detail, host) VALUES (?,?,?,?,?)",
                        (day, at or now_iso(), kind, detail, host)).lastrowid


def events(conn, day: str, kind: str | None = None) -> list[tuple]:
    q = "SELECT seq, at, kind, detail FROM odds_capture_events WHERE date=?"
    args: list = [day]
    if kind:
        q += " AND kind=?"
        args.append(kind)
    return conn.execute(q + " ORDER BY seq", args).fetchall()


def robots_decision(conn, day: str) -> str | None:
    rows = events(conn, day, "robots_decision")
    return json.loads(rows[-1][3])["decision"] if rows else None


def request_count(conn, day: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM odds_capture_requests WHERE date=?", (day,)).fetchone()[0]


def last_activity(conn, day: str) -> datetime | None:
    """当日の最後の行の COALESCE(received_at, failed_at, sent_at) の最大(間隔の起点。設計 2.1 の 4)。"""
    best = None
    for r, f, s in conn.execute("SELECT received_at, failed_at, sent_at FROM odds_capture_requests WHERE date=?", (day,)):
        t = parse_iso(r or f or s)
        best = t if best is None or t > best else best
    return best


def _last_resume_at(conn, day: str) -> str | None:
    rows = events(conn, day, "resume")
    return rows[-1][1] if rows else None


def race_outcomes(conn, day: str) -> list[tuple[str, str]]:
    """リクエストを送ったレースの (時刻, 理由) を時刻の順に。runs の行が無い失敗のリクエストも数える(設計 2.3)。"""
    out = []
    seen = set()
    for rid, started, status, reason in conn.execute(
            "SELECT race_id, request_started_at, capture_status, capture_reason FROM odds_capture_runs "
            "WHERE date=? AND capture_status IN ('ok','failed') AND request_started_at IS NOT NULL", (day,)):
        # 読み取りの失敗・予期しないページは区分2 で capture_status='ok' と記録されるので、理由で数える(レビュー S1)。
        # 使い回したページだけで jra_no_link になったレース(新しい送信なし)も読み取りの失敗として数える
        if status == "ok":
            out.append((started, reason if reason in PARSE else "ok"))
        else:
            out.append((started, reason or "unclassified"))
        seen.add(rid)
    for rid, sent, rec, fail, exc in conn.execute(
            "SELECT race_id, sent_at, received_at, failed_at, exception FROM odds_capture_requests "
            "WHERE date=? AND race_id IS NOT NULL AND kind IN ('top','day_list','tanpuku')", (day,)):
        if rid in seen:
            continue
        if fail is not None or rec is None:
            out.append((sent, "connection"))
            seen.add(rid)
    out.sort(key=lambda x: x[0])
    resume = _last_resume_at(conn, day)
    if resume:
        out = [o for o in out if o[0] > resume]
    return out


def failure_streak(conn, day: str) -> tuple[int, int]:
    """(タイムアウト等の連続の数, 読み取りの失敗の連続の数)。直近から見て数える。"""
    outs = race_outcomes(conn, day)

    def trailing(group: set) -> int:
        n = 0
        for _t, reason in reversed(outs):
            if reason in group:
                n += 1
            else:
                break
        return n

    return trailing(TRANSIENT), trailing(PARSE)


def stop_reason(conn, day: str) -> str | None:
    """停止しているなら理由。DB の記録から復元する(ファイル・daystate は見ない)。"""
    reqs = conn.execute("SELECT kind, status_code, bot_detected FROM odds_capture_requests WHERE date=?", (day,)).fetchall()
    if reqs and not events(conn, day, "start"):
        return "tamper_no_start"
    for kind, status, bot in reqs:
        if status in REJECT_STATUS or bot:
            return f"reject:{status if status in REJECT_STATUS else 'bot'}"
    for _seq, _at, _k, detail in events(conn, day, "stop"):
        d = json.loads(detail or "{}")
        if d.get("stop_kind") in ("reject", "robots", "budget", "internal_error"):
            return f"{d['stop_kind']}:{d.get('reason')}"
    if any(k == "robots" for k, _s, _b in reqs) and robots_decision(conn, day) is None:
        return "robots:no_decision"
    dec = robots_decision(conn, day)
    if dec in ("disallow", "unavailable"):
        return f"robots:{dec}"
    if BUDGET is not None and len(reqs) >= BUDGET:
        return "budget:limit"
    t, p = failure_streak(conn, day)
    if _transient_stop(t) or p >= PARSE_LIMIT:
        return f"failure_streak:{'transient' if _transient_stop(t) else 'parse'}"
    return None


def _transient_stop(t: int) -> bool:
    return TRANSIENT_LIMIT is not None and t >= TRANSIENT_LIMIT


def write_stop(conn, day: str, stop_kind: str, reason: str, host: str | None, last: dict | None = None) -> None:
    """停止のイベントを DB に書き、その直後に停止ファイル(phase17 への写し)を書く(設計 8.2)。"""
    add_event(conn, day, "stop", {"stop_kind": stop_kind, "reason": reason}, host)
    LOGS.mkdir(exist_ok=True)
    stop_file(day).write_text(json.dumps({"stop_kind": stop_kind, "reason": reason, "at": now_iso(), "host": host,
                                          "last": last}, ensure_ascii=False), encoding="utf-8")


def ensure_stop_file(conn, day: str, host: str | None) -> str | None:
    """DB の記録で停止しているのに停止ファイルが無ければ作る(DB → ファイルの間で落ちた場合。レビュー M2)。停止の理由を返す。"""
    reason = stop_reason(conn, day)
    if reason and not stop_file(day).exists():
        LOGS.mkdir(exist_ok=True)
        stop_file(day).write_text(json.dumps({"stop_kind": reason.split(":")[0], "reason": reason, "at": now_iso(), "host": host,
                                              "restored_from_db": True}, ensure_ascii=False), encoding="utf-8")
    return reason


def resume_after_failure(conn, day: str, host: str | None, note: str) -> str:
    """failure_streak の停止だけを、1回まで再開する(専用のコマンド。設計 2.3)。"""
    reason = stop_reason(conn, day)
    if reason is None or not reason.startswith("failure_streak"):
        return f"再開できません(停止の理由: {reason})"
    if events(conn, day, "resume"):
        return "再開は1日1回までです(既に再開済み)"
    add_event(conn, day, "resume", {"note": note}, host)
    if stop_file(day).exists():
        stop_file(day).unlink()
    return "再開しました"


def ensure_streak_stop(conn, day: str, host: str | None) -> None:
    """連続の失敗が基準に達していて、最後の再開の後にまだ停止のイベントが無ければ書く(停止ファイルも)。"""
    t, p = failure_streak(conn, day)
    if not _transient_stop(t) and p < PARSE_LIMIT:
        return
    resume = _last_resume_at(conn, day) or ""
    for _seq, at, _k, detail in events(conn, day, "stop"):
        if at > resume and json.loads(detail or "{}").get("stop_kind") == "failure_streak":
            return
    write_stop(conn, day, "failure_streak", "transient" if _transient_stop(t) else "parse", host)
