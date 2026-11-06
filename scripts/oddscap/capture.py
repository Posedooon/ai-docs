"""発走約10分前の1回の取得と記録(設計 2〜5章・7.7)。判定は事後の evaluate(結果の DB を使うのは完全性の確認だけ)。"""
from __future__ import annotations

import json
import logging
import socket
import time
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

from . import OPERATION_NOTE, prevday, state
from .gate import GatedFetcher, GatedSession, fetch_robots
from .state import JST, now_iso, parse_iso

log = logging.getLogger("oddscap.capture")

LEAD = timedelta(minutes=10)
WIN_LO = timedelta(minutes=10, seconds=30)   # 窓 [T − 10分30秒, T − 6分00秒](両端を含む)
WIN_HI = timedelta(minutes=6)
LINK_MAX = timedelta(hours=12)               # 紐付けの上限(暫定)
FUTURE_TOL = 60.0                            # 未来の表示の時刻のしきい値(秒、暫定)
JRA_LIVE_LOGS = Path(__file__).resolve().parents[2] / "logs" / "jra_live"
AUTO_PAUSE_SEC = 30 * 60                     # failure_streak:transient の自動の休止(phase132 O-1b)。再開は 1 日 1 回(state.resume_after_failure)
POST_GIVE_UP = (17, 0)                       # 発走時刻が分からないレースを諦める時刻(phase132 O-1a)
POST_WAIT_SEC = 60.0


def jra_live_posts(day: str, d: Path | None = None) -> dict[str, str]:
    """中央の自動予想(jra_live)が手元に残した発走時刻(posts_<日>.json と <日>.jsonl の post_time)。外部には問い合わせない。
    朝の予想が失敗したレースの発走時刻に使う(phase132 O-1a)。読めなければ空。"""
    d = d or JRA_LIVE_LOGS
    out: dict[str, str] = {}
    try:
        p = d / f"posts_{day}.json"
        if p.exists():
            out.update({k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if v})
        j = d / f"{day}.jsonl"
        if j.exists():
            for line in j.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    if r.get("post_time"):
                        out[r["race_id"]] = r["post_time"]
    except (OSError, ValueError):
        return out
    return out


def local_race_ids(day: str, d: Path | None = None) -> list[str]:
    """その日の中央の race_id の一覧(起動スクリプトの jra_live races が当日に作る races_<日>.json)。無い・読めなければ空。"""
    try:
        ids = json.loads(((d or JRA_LIVE_LOGS) / f"races_{day}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return sorted({str(x) for x in ids})


def reason_of(snap_reason: str | None, status_code: int | None) -> tuple[str, int]:
    """jra_odds の理由 + 関門の記録 → (capture_reason, 区分)。分類は関門の記録(ステータス)を優先する。"""
    r = snap_reason or ""
    if status_code in (401, 403, 429, 451, 503) or r in ("jra_http_403", "jra_bot_block") or r.startswith("jra_breaker"):
        return "blocked", 1
    if r.startswith("jra_http_429") or r.startswith("jra_http_503"):
        return "blocked", 1
    if r == "jra_time_budget":
        return "time_budget", 1
    if r.startswith("jra_error:"):
        name = r.split(":", 1)[1]
        if name == "dns":
            return "dns", 1  # 名前解決の失敗(要求は届いていない)。state.TRANSIENT に入れず連続の失敗に数えない(phase225)
        if name in ("StoppedError", "GateError"):
            return "blocked", 1
        if "Timeout" in name:
            return "timeout", 1
        if name in ("ConnectionError", "SSLError", "ProxyError", "ChunkedEncodingError"):
            return "connection", 1
        if name == "HTTPError":
            if status_code is not None and 500 <= status_code < 600:
                return "http_5xx", 1
            return "unexpected_page", 2
        return "unclassified", 1
    if r in ("jra_no_link", "jra_ambiguous_link", "jra_table_not_found"):
        return "unexpected_page" if r != "jra_table_not_found" else "parse_error", 2
    if r == "jra_no_odds_values":
        return "parse_error", 2
    if r == "jra_time_not_found":
        return "no_as_of", 2
    if r == "jra_after_post_time":
        return "out_of_window", 4
    return "unclassified", 1


def hhmm_on_day(hhmm_iso: str | None, day: str) -> datetime | None:
    """odds_as_of の時と分を開催日と組み合わせる(hhmm_to_iso の日付の戻しを使わない。設計 3章)。"""
    if not hhmm_iso:
        return None
    t = parse_iso(hhmm_iso)
    return datetime.fromisoformat(f"{day}T{t.hour:02d}:{t.minute:02d}:00+09:00")


def pick_morning(conn, race_id: str, judged: datetime, post: datetime | None, day: str) -> tuple[int | None, str | None]:
    """紐付けの条件 1・2・3・5・6・7・8(4 は事後)。最も新しい朝の予想を選ぶ。"""
    rows = conn.execute("SELECT morning_prediction_id, predicted_at, status, recompute_ok, freeze_ok, module_baseline_ok, dirty, "
                        "completeness_ok, as_of FROM morning_predictions WHERE race_id=? ORDER BY predicted_at DESC", (race_id,)).fetchall()
    if not rows:
        return None, "no_prediction"
    for mid, pat, st, rec, fz, mb, dirty, comp, as_of in rows:
        if st != "ok" or rec != "true":
            continue
        pt = parse_iso(pat)
        if not (pt < judged and (post is None or judged < post)):
            return mid, "predicted_after_fetch"
        if not (fz and mb and not dirty):
            return mid, "model_mismatch"
        if not comp:
            return mid, "stale_history"
        if judged - pt > LINK_MAX or pt.astimezone(JST).date().isoformat() != day or as_of != day:
            return mid, "too_old"
        return mid, None
    return rows[0][0], "prediction_failed"


def judge(post: datetime | None, post_time_fetch: str | None, received_at: str | None, date_header: str | None,
          as_of_hhmm: str | None, day: str, capture_status: str, reason: str, cat: int | None, quality: str | None) -> dict:
    """時刻・窓・表示のずれ D の判定(設計 3章)。純粋な関数。"""
    server = offset = None
    if date_header and received_at:
        try:
            server = parsedate_to_datetime(date_header).astimezone(JST)
            offset = (server - parse_iso(received_at)).total_seconds()
        except (TypeError, ValueError):
            server = None
    judged = server or (parse_iso(received_at) if received_at else None)
    post_fetch = parse_iso(post_time_fetch) if post_time_fetch else None
    T = post_fetch or post
    src = "fetch" if post_fetch else ("morning" if post else None)
    as_of = hhmm_on_day(as_of_hhmm, day)
    d_sec = (judged - as_of).total_seconds() if (judged and as_of) else None
    window = None
    if capture_status == "ok" and cat != 2:
        if T is None:
            reason, cat, quality = "no_post_time", 2, "no_post_time"
        elif judged is None:
            reason, cat = "unclassified", 1
        else:
            inside = T - WIN_LO <= judged <= T - WIN_HI
            window = "in" if inside else "out"
            if d_sec is not None and d_sec < -FUTURE_TOL:
                reason, cat, quality = "as_of_future", 2, "as_of_future"
            elif not inside and cat is None:
                reason, cat = "out_of_window", 4
    return {"server": server, "offset": offset, "judged": judged, "post_fetch": post_fetch, "T": T, "src": src, "as_of": as_of,
            "d_sec": d_sec, "window": window, "reason": reason, "cat": cat, "quality": quality}


def worktree_summary() -> str | None:
    try:
        from .modules import classify_changes, git_status, load_baseline
        ch = classify_changes(git_status(), load_baseline())
        return json.dumps({k: len(v) for k, v in ch.items()})
    except Exception:  # noqa: BLE001
        return None


class Capture:
    def __init__(self, conn, day: str, user_agent: str, sleep=time.sleep, clock=time.time, mono=time.monotonic,
                 session: GatedSession | None = None, on_warn=None):
        from keiba_ai.tracking import code_commit
        self.conn, self.day = conn, day
        self.host = socket.gethostname()
        self.sleep, self.clock, self.mono = sleep, clock, mono
        self.session = session or GatedSession(conn, day, self.host, user_agent, on_warn=on_warn)
        self.commit = code_commit()

    # ---- 起動の時の準備 ----
    def start(self) -> str | None:
        # 改ざんの検知は start のイベントを書く前に(書いた後では events を消されても気づかない。レビュー M3)
        reason = state.ensure_stop_file(self.conn, self.day, self.host)
        if reason and reason.startswith("tamper"):
            return reason
        state.add_event(self.conn, self.day, "start", {"note": OPERATION_NOTE}, self.host)
        # 「開始 run」のログは start のイベントの後に書く(起動の途中で落ちた日に再起動を拒まないため。再レビュー N2)
        log.info("開始 run %s(%s)", self.day, OPERATION_NOTE)
        reason = state.ensure_stop_file(self.conn, self.day, self.host)
        if reason:
            return reason
        if state.robots_decision(self.conn, self.day) is None:
            fetch_robots(self.session)
        reason = state.stop_reason(self.conn, self.day)
        if reason:
            return reason
        if prevday.latest_record(self.conn, self.day) is None:
            prevday.fetch_prev_day_list(self.session, self.day)
        return state.stop_reason(self.conn, self.day)

    # ---- 予定 ----
    def plan(self) -> list[dict]:
        out = []
        done = {r[0] for r in self.conn.execute("SELECT race_id FROM odds_capture_runs WHERE date=?", (self.day,))}
        # 送信の記録があるのに runs が無いレース(記録の前に落ちた)は取り直さない(1レース1回。レビュー M1)
        partial = {r[0] for r in self.conn.execute(
            "SELECT DISTINCT race_id FROM odds_capture_requests WHERE date=? AND race_id IS NOT NULL", (self.day,))} - done
        rows = self.conn.execute(
            "SELECT race_id, MAX(post_time), MAX(CASE WHEN status='ok' AND recompute_ok='true' THEN 1 ELSE 0 END) "
            "FROM morning_predictions WHERE as_of=? GROUP BY race_id", (self.day,)).fetchall()
        for rid, post, usable in rows:
            if rid in done:
                continue
            out.append({"race_id": rid, "post": parse_iso(post) if post else None, "usable": bool(usable), "partial": rid in partial})
        out.sort(key=lambda x: (x["post"] or datetime.max.replace(tzinfo=JST), x["race_id"]))
        return out

    def record_not_attempted(self, rid: str, reason: str, post: datetime | None, wt: str | None = None) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO odds_capture_runs (race_id, date, scheduled_at, post_time_morning, capture_status, capture_reason,"
            " primary_category, link_status, host, code_commit, worktree_summary, operation_note, recorded_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, self.day, (post - LEAD).isoformat() if post else None, post.isoformat() if post else None, "not_attempted",
             reason, 1, "not_evaluated", self.host, self.commit, wt, OPERATION_NOTE, now_iso()))

    def record_morning_skipped(self, morning_summary: dict | None) -> int:
        """朝の予想が理由つきで 1 件も無い日(phase102): ローカルの一覧の全レースを no_prediction の欠けとして記録する。
        外部には問い合わせない。一覧が無くても日の event は必ず書く。既存の行は変えない(1レース1回)。"""
        has_pred = self.conn.execute("SELECT 1 FROM morning_predictions WHERE as_of=? LIMIT 1", (self.day,)).fetchone()
        if has_pred or not (morning_summary or {}).get("reason") or state.events(self.conn, self.day, "morning_skipped"):
            return 0
        rids = local_race_ids(self.day)
        done = {r[0] for r in self.conn.execute("SELECT race_id FROM odds_capture_runs WHERE date=?", (self.day,))}
        todo = [r for r in rids if r not in done]
        seq = state.add_event(self.conn, self.day, "morning_skipped",
                              {"reason": morning_summary["reason"][:2000], "races": len(rids), "recorded": len(todo),
                               "source": "logs/jra_live/races_<日>.json" if rids else None}, self.host)
        wt = json.dumps({"morning_skipped_event": seq, "reason": morning_summary["reason"][:500]}, ensure_ascii=False)
        for rid in todo:
            self.record_not_attempted(rid, "no_prediction", None, wt)
        return len(todo)

    # ---- 1レースの取得 ----
    def capture_one(self, item: dict) -> None:
        from keiba_ai.jra_odds import JraBreaker, fetch_jra_snapshot
        rid, post = item["race_id"], item["post"]
        started = now_iso()
        self.session.current_race_id = rid
        breaker = getattr(self, "_breaker", None) or JraBreaker()
        self._breaker = breaker
        snap = fetch_jra_snapshot(rid, self.day, GatedFetcher(self.session), breaker=breaker,
                                  now=datetime.fromtimestamp(self.clock(), JST))  # 発走後の判定は Capture の時計で
        req = self.conn.execute("SELECT sent_at, received_at, status_code, date_header FROM odds_capture_requests "
                                "WHERE date=? AND race_id=? ORDER BY seq DESC LIMIT 1", (self.day, rid)).fetchone()
        sent_at, received_at, status_code, date_header = req if req else (None, None, None, None)
        ok = snap.status.value == "interim"
        reason, cat = ("ok", None) if ok else reason_of(snap.reason, status_code)
        capture_status = "ok" if ok or cat in (2, 4) else "failed"
        quality = reason if cat == 2 else None
        # 時刻
        jd = judge(post, snap.post_time, received_at, date_header, snap.odds_as_of, self.day, capture_status, reason, cat, quality)
        reason, cat, quality = jd["reason"], jd["cat"], jd["quality"]
        server, offset, judged, post_fetch, T, src, as_of, d_sec, window = (
            jd["server"], jd["offset"], jd["judged"], jd["post_fetch"], jd["T"], jd["src"], jd["as_of"], jd["d_sec"], jd["window"])
        if src == "morning" and item.get("post_source") == "jra_live":
            src = "jra_live"  # 朝の予想が無く、発走時刻を jra_live の記録から取った(phase132 O-1a)
        mid, link_fail = (None, None)
        link = "not_evaluated"
        if cat is None and judged is not None:
            mid, link_fail = pick_morning(self.conn, rid, judged, T, self.day)
            link = "pending_runners" if link_fail is None else "unlinked"
            if link_fail:
                cat = 3
        no_odds = sorted(q.horse_number for q in snap.quotes if q.bet_type == "win" and not q.usable and q.horse_number)
        self.conn.execute(
            "INSERT INTO odds_capture_runs (race_id, target_label, date, scheduled_at, request_started_at, sent_at, received_at,"
            " snapshot_fetched_at, odds_as_of, post_time_morning, post_time_at_fetch, post_time_source, server_received_at, clock_offset,"
            " d_seconds, source, capture_status, capture_reason, quality_reason, window_status, primary_category, link_status,"
            " link_fail_reason, morning_prediction_id, no_odds_at_t10, n_horses, host, code_commit, worktree_summary, operation_note,"
            " recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, "T-10", self.day, (post - LEAD).isoformat() if post else None, started, sent_at, received_at, snap.fetched_at,
             as_of.isoformat() if as_of else None, post.isoformat() if post else None, post_fetch.isoformat() if post_fetch else None,
             src, server.isoformat() if server else None, offset, d_sec, "jra", capture_status, reason, quality, window, cat, link,
             link_fail, mid, json.dumps(no_odds), len({q.horse_number for q in snap.quotes}), self.host, self.commit, worktree_summary(),
             OPERATION_NOTE, now_iso()))
        self.conn.executemany(
            "INSERT OR REPLACE INTO odds_capture_quotes VALUES (?,?,?,?,?,?,?,?,?)",
            [(rid, "T-10", q.horse_number, q.horse_name, q.bet_type, q.odds_low, q.odds_high, int(q.is_scratched), q.invalid_reason)
             for q in snap.quotes])
        state.ensure_streak_stop(self.conn, self.day, self.host)

    # ---- 1日の流れ ----
    def run(self, before_plan=None) -> dict:
        restarted = bool(state.events(self.conn, self.day, "start"))
        reason = self.start()
        ms = None
        if before_plan is not None:
            try:
                ms = before_plan()  # 朝の予想(前の開催日の一覧の記録の後。設計 7.7 の 5c)
            except Exception as exc:  # noqa: BLE001 - 朝の予想の失敗で記録の流れを止めない(レビュー M8)
                log.exception("朝の予想に失敗")
                state.add_event(self.conn, self.day, "morning_failed", {"error": type(exc).__name__}, self.host)
                ms = {"reason": f"morning_failed:{type(exc).__name__}"}
        skipped = self.record_morning_skipped(ms)
        items = self.plan()
        summary = {"planned": len(items), "captured": 0, "not_attempted": skipped, "stopped": reason, "without_prediction": 0,
                   "auto_resumed": False}
        last_mono, last_wall = self.mono(), self.clock()
        pending = []
        for item in items:
            if item.get("partial"):
                self.record_not_attempted(item["race_id"], "restarted_partial", item["post"])
                summary["not_attempted"] += 1
            else:
                pending.append(item)
        # 発走の早い順に 1 レースずつ。朝の予想が無い・失敗したレースも、発走時刻が分かればオッズを記録する(区分 3、紐付けなし。
        # phase132 O-1a)。発走時刻は朝の予想 → jra_live の手元の記録の順。分からないレースは待つ間に読み直し、POST_GIVE_UP で諦める
        while pending:
            if any(i["post"] is None for i in pending):
                posts = jra_live_posts(self.day)
                for i in pending:
                    if i["post"] is None and posts.get(i["race_id"]):
                        i["post"], i["post_source"] = parse_iso(posts[i["race_id"]]), "jra_live"
            known = sorted((i for i in pending if i["post"] is not None), key=lambda i: (i["post"], i["race_id"]))
            now_dt = datetime.fromtimestamp(self.clock(), JST)
            if not known:
                if (now_dt.hour, now_dt.minute) >= POST_GIVE_UP or state.ensure_stop_file(self.conn, self.day, self.host):
                    for i in pending:
                        self.record_not_attempted(i["race_id"], "no_prediction" if not i["usable"] else "no_morning_time", None)
                        summary["not_attempted"] += 1
                    break
                self.sleep(POST_WAIT_SEC)
                continue
            item = known[0]
            rid, post = item["race_id"], item["post"]
            target = (post - LEAD).timestamp()
            if self.clock() < target:
                self.sleep(min(30.0, target - self.clock()))  # 待つ間に新しい発走時刻が分かったレースが前に入りうる
                continue
            pending.remove(item)
            stop = state.ensure_stop_file(self.conn, self.day, self.host)
            if stop == "failure_streak:transient" and not state.events(self.conn, self.day, "resume"):
                # 通信の揺れによる連続の失敗は 30 分休んで 1 回だけ自動で再開(phase132 O-1b)。2 回目の連続の失敗で止まる
                state.add_event(self.conn, self.day, "auto_pause", {"seconds": AUTO_PAUSE_SEC}, self.host)
                self.sleep(AUTO_PAUSE_SEC)
                state.resume_after_failure(self.conn, self.day, self.host, "自動の再開(30 分の休止の後。phase132 O-1b)")
                summary["auto_resumed"] = True
                stop = state.ensure_stop_file(self.conn, self.day, self.host)
            if stop:
                self.record_not_attempted(rid, "blocked" if stop.startswith(("reject", "tamper")) else stop.split(":")[0], post)
                summary["not_attempted"] += 1
                summary["stopped"] = stop
                continue
            if not item["usable"]:
                summary["without_prediction"] += 1
            now_wall, now_mono = self.clock(), self.mono()
            jumped = abs((now_wall - last_wall) - (now_mono - last_mono)) > 60
            last_mono, last_wall = now_mono, now_wall
            if datetime.fromtimestamp(now_wall, JST) > post - WIN_HI:
                self.record_not_attempted(rid, "resume_late" if jumped else ("restarted_late" if restarted else "late"), post)
                summary["not_attempted"] += 1
                continue
            try:
                self.capture_one(item)
                summary["captured"] += 1
            except Exception as exc:  # noqa: BLE001 - 内部の例外は記録して、その日の取得を止める(再レビュー N1)
                log.exception("%s の取得の記録に失敗", rid)
                self.conn.execute(
                    "INSERT OR IGNORE INTO odds_capture_runs (race_id, date, scheduled_at, post_time_morning, capture_status,"
                    " capture_reason, primary_category, link_status, host, code_commit, operation_note, recorded_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, self.day, (post - LEAD).isoformat(), post.isoformat(), "failed", "unclassified", 1, "not_evaluated",
                     self.host, self.commit, OPERATION_NOTE, now_iso()))
                state.write_stop(self.conn, self.day, "internal_error", type(exc).__name__, self.host)
                summary["stopped"] = f"internal_error:{type(exc).__name__}"
        summary["requests"] = state.request_count(self.conn, self.day)
        state.add_event(self.conn, self.day, "end", summary, self.host)
        return summary
