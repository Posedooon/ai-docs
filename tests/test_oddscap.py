"""phase48 odds_capture の T0 のテスト(ネットワークなし。設計 14章)。"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]

from oddscap import OPERATION_NOTE, capture, db, evaluate, gate, snapshot, state  # noqa: E402

JST = timezone(timedelta(hours=9))
DAY = "2099-01-03"


def resp(status=200, text="<html>doAction('/JRADB/accessO.html','x')</html>", headers=None):
    r = requests.Response()
    r.status_code = status
    r._content = text.encode("cp932")
    r.headers.update(headers or {"Date": "Sat, 03 Jan 2099 01:00:00 GMT"})
    r.url = "https://www.jra.go.jp/"
    return r


class Clock:
    def __init__(self):
        self.t = datetime(2099, 1, 3, 9, 0, 0, tzinfo=JST)
        self.slept = []

    def now(self):
        return self.t.isoformat(timespec="milliseconds")

    def sleep(self, s):
        self.slept.append(s)
        self.t += timedelta(seconds=s)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "LOGS", tmp_path / "logs")
    conn = db.connect(tmp_path / "odds.db")
    clk = Clock()
    monkeypatch.setattr(state, "now_iso", clk.now)
    monkeypatch.setattr(gate, "now_iso", clk.now)
    calls = []

    def fake_send(self, request, **kw):
        calls.append((request.url, request.body, kw))
        return env.responses.pop(0) if env.responses else resp()

    monkeypatch.setattr(requests.Session, "send", fake_send)

    class E:
        pass
    e = E()
    e.conn, e.clk, e.calls, e.responses = conn, clk, calls, []

    def session():
        s = gate.GatedSession(conn, DAY, "host", "ua", sleep=clk.sleep, now=clk.now)
        return s
    e.session = session
    env = e
    return e


def start(e, robots=True):
    state.add_event(e.conn, DAY, "start", {}, "host")
    if robots:
        e.responses.append(resp(200, "User-agent: *\nDisallow:\n"))
        assert gate.fetch_robots(e.session()) == "allow"


TOP = ("https://www.jra.go.jp/JRADB/accessO.html", {"cname": "pw15oli00/6D"})


# ---- 関門 ----
def test_classify():
    assert gate.classify("https://www.jra.go.jp/robots.txt", None) == "robots"
    assert gate.classify(TOP[0], "cname=pw15oli00%2F6D") == "top"
    assert gate.classify(TOP[0], "cname=pw15orl0005202604010120261003%2F1A") == "day_list"
    assert gate.classify(TOP[0], "cname=pw151ouS30520260401012026100Z%2F99") == "tanpuku"
    assert gate.classify("https://www.jra.go.jp/JRADB/accessS.html", "cname=pw01skl00999999%2FB3") == "prev_day_list"
    with pytest.raises(gate.GateError):
        gate.classify("https://race.netkeiba.com/x", None)
    with pytest.raises(gate.GateError):
        gate.classify(TOP[0], "cname=zzz")
    with pytest.raises(gate.GateError):
        gate.classify("http://www.jra.go.jp/robots.txt", None)


def test_non_robots_blocked_before_decision(env):
    state.add_event(env.conn, DAY, "start", {}, "host")
    with pytest.raises(gate.GateError):
        env.session().post(*TOP)
    assert env.calls == []


def test_robots_once_and_reservation_before_send(env, monkeypatch):
    start(env)
    seen = []

    def check_send(self, request, **kw):
        seen.append(env.conn.execute("SELECT received_at FROM odds_capture_requests ORDER BY seq DESC LIMIT 1").fetchone())
        return resp()
    monkeypatch.setattr(requests.Session, "send", check_send)
    env.session().post(*TOP)
    assert seen == [(None,)]  # 予約の行は送信の前にコミット済み
    with pytest.raises(gate.GateError):
        env.session().get("https://www.jra.go.jp/robots.txt")


def test_send_exception_recorded_and_counted(env, monkeypatch):
    start(env)

    def boom(self, request, **kw):
        raise requests.ConnectionError("x")
    monkeypatch.setattr(requests.Session, "send", boom)
    with pytest.raises(requests.ConnectionError):
        env.session().post(*TOP)
    row = env.conn.execute("SELECT failed_at, exception FROM odds_capture_requests WHERE kind='top'").fetchone()
    assert row[0] is not None and row[1] == "ConnectionError"
    assert state.request_count(env.conn, DAY) == 2


def test_interval_from_db_across_restart(env):
    start(env)
    env.session().post(*TOP)
    env.clk.slept.clear()
    env.session().post(*TOP)  # 新しいセッション(再起動を模す)でも DB の最後の時刻から待つ
    assert env.clk.slept and abs(env.clk.slept[0] - 3.0) < 1e-6


def test_redirect_forced_false_and_timeout(env):
    start(env)
    env.session().post(*TOP, allow_redirects=True)
    kw = env.calls[-1][2]
    assert kw["allow_redirects"] is False and kw["timeout"] == 15.0
    s = env.session()
    assert s.trust_env is False and s.get_adapter("https://www.jra.go.jp").max_retries.total == 0


@pytest.mark.parametrize("code,stops", [(403, True), (429, True), (503, True), (401, True), (451, True), (400, True),
                                        (404, False), (500, False)])
def test_reject_stops_and_persists(env, code, stops):
    start(env)
    env.responses.append(resp(code))
    env.session().post(*TOP)
    reason = state.stop_reason(env.conn, DAY)
    assert (reason is not None) == stops
    if stops:
        state.stop_file(DAY).unlink(missing_ok=True)  # ファイルを消しても DB の記録から復元
        assert state.stop_reason(env.conn, DAY) is not None
        with pytest.raises(gate.StoppedError):
            env.session().post(*TOP)


def test_bot_page_stops(env):
    start(env)
    env.responses.append(resp(200, "<html>アクセスが制限されています</html>"))
    env.session().post(*TOP)
    assert state.stop_reason(env.conn, DAY).startswith("reject")


def test_budget_and_warning(env, monkeypatch):
    monkeypatch.setattr(state, "BUDGET", 150)  # 上限を入れた場合の動作(既定は上限なし)
    start(env)
    warned = []
    for _ in range(state.BUDGET - 2):
        env.conn.execute("INSERT INTO odds_capture_requests (date, kind, sent_at, received_at, status_code) VALUES (?,?,?,?,?)",
                         (DAY, "top", "2099-01-03T08:00:00.000+09:00", "2099-01-03T08:00:00.000+09:00", 200))
    s = env.session()
    s.on_warn = warned.append
    s.post(*TOP)
    with pytest.raises(gate.StoppedError):
        env.session().post(*TOP)
    assert state.stop_reason(env.conn, DAY).startswith("budget")


def test_warning_at_120(env, monkeypatch):
    monkeypatch.setattr(state, "BUDGET_WARN", 120)
    start(env)
    for _ in range(state.BUDGET_WARN - 2):
        env.conn.execute("INSERT INTO odds_capture_requests (date, kind, sent_at, received_at, status_code) VALUES (?,?,?,?,?)",
                         (DAY, "top", "2099-01-03T08:00:00.000+09:00", "2099-01-03T08:00:00.000+09:00", 200))
    warned = []
    s = env.session()
    s.on_warn = warned.append
    s.post(*TOP)
    assert warned == [state.BUDGET_WARN] and state.events(env.conn, DAY, "budget_warning")


def test_triggers_block_tampering(env):
    start(env)
    env.session().post(*TOP)
    with pytest.raises(sqlite3.DatabaseError):
        env.conn.execute("UPDATE odds_capture_requests SET status_code=200 WHERE kind='top'")
    with pytest.raises(sqlite3.DatabaseError):
        env.conn.execute("DELETE FROM odds_capture_requests")
    with pytest.raises(sqlite3.DatabaseError):
        env.conn.execute("DELETE FROM odds_capture_events")


def test_tamper_requests_without_start(env):
    env.conn.execute("INSERT INTO odds_capture_requests (date, kind, sent_at) VALUES (?,?,?)", (DAY, "top", "2099-01-03T08:00:00+09:00"))
    assert state.stop_reason(env.conn, DAY) == "tamper_no_start"


def test_robots_row_without_decision_stops(env):
    state.add_event(env.conn, DAY, "start", {}, "host")
    env.conn.execute("INSERT INTO odds_capture_requests (date, kind, sent_at) VALUES (?,?,?)", (DAY, "robots", "2099-01-03T08:00:00+09:00"))
    assert state.stop_reason(env.conn, DAY) == "robots:no_decision"


def test_robots_unavailable_stops(env):
    state.add_event(env.conn, DAY, "start", {}, "host")
    env.responses.append(resp(500, "err"))
    assert gate.fetch_robots(env.session()) == "unavailable"
    assert state.stop_reason(env.conn, DAY).startswith("robots")


# ---- 連続の失敗 ----
def add_run(conn, rid, at, status, reason):
    conn.execute("INSERT INTO odds_capture_runs (race_id, date, request_started_at, capture_status, capture_reason) VALUES (?,?,?,?,?)",
                 (rid, DAY, at, status, reason))


def test_failure_streak_across_restart_and_resume(env):
    state.add_event(env.conn, DAY, "start", {}, "host")
    add_run(env.conn, "r1", "2099-01-03T10:00:00+09:00", "failed", "timeout")
    add_run(env.conn, "r2", "2099-01-03T10:30:00+09:00", "failed", "http_5xx")
    env.conn.execute("INSERT INTO odds_capture_runs (race_id, date, capture_status, capture_reason) VALUES ('r2b', ?, 'not_attempted', 'late')", (DAY,))
    assert state.stop_reason(env.conn, DAY) is None
    add_run(env.conn, "r3", "2099-01-03T11:00:00+09:00", "failed", "connection")  # 再起動の後の1回で 3 回目
    add_run(env.conn, "r3b", "2099-01-03T11:10:00+09:00", "failed", "timeout")
    # 通信の揺れの連続では止めない(phase225 v1.1。前は 3 で failure_streak:transient)。数は gate の status に出すだけ
    assert state.stop_reason(env.conn, DAY) is None and state.failure_streak(env.conn, DAY) == (4, 0) and state.TRANSIENT_LIMIT is None
    state.ensure_streak_stop(env.conn, DAY, "host")
    assert not state.events(env.conn, DAY, "stop") and not state.stop_file(DAY).exists()
    add_run(env.conn, "r4", "2099-01-03T11:30:00+09:00", "failed", "parse_error")
    add_run(env.conn, "r5", "2099-01-03T12:00:00+09:00", "failed", "unexpected_page")
    assert state.stop_reason(env.conn, DAY) == "failure_streak:parse"  # 読み取りの失敗の連続は今までどおり止める
    env.clk.t = datetime(2099, 1, 3, 12, 5, tzinfo=JST)
    assert state.resume_after_failure(env.conn, DAY, "host", "原因を確認") == "再開しました"
    assert state.stop_reason(env.conn, DAY) is None
    add_run(env.conn, "r6", "2099-01-03T12:30:00+09:00", "failed", "parse_error")
    add_run(env.conn, "r7", "2099-01-03T13:00:00+09:00", "failed", "unexpected_page")
    assert state.stop_reason(env.conn, DAY) == "failure_streak:parse"
    assert "1回まで" in state.resume_after_failure(env.conn, DAY, "host", "x")


def test_orphan_and_sent_only_requests_count(env):
    state.add_event(env.conn, DAY, "start", {}, "host")
    add_run(env.conn, "r1", "2099-01-03T10:00:00+09:00", "failed", "timeout")
    env.conn.execute("INSERT INTO odds_capture_requests (date, kind, race_id, sent_at, failed_at) VALUES (?,?,?,?,?)",
                     (DAY, "tanpuku", "r2", "2099-01-03T10:30:00+09:00", "2099-01-03T10:30:05+09:00"))
    env.conn.execute("INSERT INTO odds_capture_requests (date, kind, race_id, sent_at) VALUES (?,?,?,?)",
                     (DAY, "tanpuku", "r3", "2099-01-03T11:00:00+09:00"))
    assert state.failure_streak(env.conn, DAY)[0] == 3


# ---- 時刻・窓・D ----
POST = datetime(2099, 1, 3, 12, 0, tzinfo=JST)


def jd(received, as_of="2099-01-03T11:50:00+09:00", post_fetch=None, header=None):
    return capture.judge(POST, post_fetch, received, header, as_of, DAY, "ok", "ok", None, None)


@pytest.mark.parametrize("sec,inside", [(-630, True), (-360, True), (-631, False), (-359, False)])
def test_window_bounds(sec, inside):
    r = jd((POST + timedelta(seconds=sec)).isoformat(), as_of=(POST + timedelta(seconds=sec)).isoformat())
    assert r["window"] == ("in" if inside else "out")
    assert (r["cat"] is None) == inside


@pytest.mark.parametrize("ahead,future", [(59, False), (61, True), (660, True)])
def test_as_of_future(ahead, future):
    recv = POST - timedelta(minutes=8)
    as_of = (recv + timedelta(seconds=ahead)).replace(second=0)
    r = jd(recv.isoformat(), as_of=as_of.isoformat())
    d = r["d_sec"]
    assert (r["reason"] == "as_of_future") == (d < -60)
    if ahead == 660:
        assert r["as_of"].date().isoformat() == DAY and r["reason"] == "as_of_future"  # 前の日に戻さない


def test_post_time_fallback_and_missing():
    r = jd((POST - timedelta(minutes=8)).isoformat())
    assert r["src"] == "morning"
    r2 = capture.judge(None, None, (POST - timedelta(minutes=8)).isoformat(), None, None, DAY, "ok", "ok", None, None)
    assert r2["reason"] == "no_post_time" and r2["cat"] == 2


def test_date_header_used():
    recv = POST - timedelta(minutes=8)
    hdr = "Sat, 03 Jan 2099 02:52:00 GMT"  # = 11:52 JST
    r = jd(recv.isoformat(), header=hdr)
    assert r["judged"].hour == 11 and r["judged"].minute == 52 and abs(r["offset"]) < 1


def test_reason_mapping():
    assert capture.reason_of("jra_http_403", 403) == ("blocked", 1)
    assert capture.reason_of("jra_error:ReadTimeout", None) == ("timeout", 1)
    assert capture.reason_of("jra_error:HTTPError", 502) == ("http_5xx", 1)
    assert capture.reason_of("jra_error:HTTPError", 404) == ("unexpected_page", 2)
    assert capture.reason_of("jra_no_link", 200) == ("unexpected_page", 2)
    assert capture.reason_of("jra_time_not_found", 200) == ("no_as_of", 2)
    assert capture.reason_of("jra_error:StoppedError", None) == ("blocked", 1)
    assert capture.reason_of("weird", None) == ("unclassified", 1)
    assert capture.reason_of("jra_error:dns", None) == ("dns", 1) and "dns" not in state.TRANSIENT  # phase225


def test_dns_failures_do_not_count_in_failure_streak(env):
    # 名前解決の失敗(要求は届いていない)は連続の失敗に数えない(phase225)
    state.add_event(env.conn, DAY, "start", {}, "host")
    add_run(env.conn, "r1", "2099-01-03T10:00:00+09:00", "failed", "timeout")
    add_run(env.conn, "r2", "2099-01-03T10:30:00+09:00", "failed", "dns")
    add_run(env.conn, "r3", "2099-01-03T11:00:00+09:00", "failed", "dns")
    add_run(env.conn, "r4", "2099-01-03T11:30:00+09:00", "failed", "dns")
    add_run(env.conn, "r5", "2099-01-03T12:00:00+09:00", "failed", "connection")
    assert state.stop_reason(env.conn, DAY) is None and state.failure_streak(env.conn, DAY) == (1, 0)


def test_pick_morning(env):
    c = env.conn
    def add(pat, **kw):
        row = {"status": "ok", "recompute_ok": "true", "freeze_ok": 1, "module_baseline_ok": 1, "dirty": 0, "completeness_ok": 1,
               "as_of": DAY}
        row.update(kw)
        c.execute("INSERT INTO morning_predictions (race_id, predicted_at, status, recompute_ok, freeze_ok, module_baseline_ok, dirty,"
                  " completeness_ok, as_of) VALUES (?,?,?,?,?,?,?,?,?)",
                  ("R", pat, row["status"], row["recompute_ok"], row["freeze_ok"], row["module_baseline_ok"], row["dirty"],
                   row["completeness_ok"], row["as_of"]))
    judged = POST - timedelta(minutes=8)
    assert capture.pick_morning(c, "R", judged, POST, DAY) == (None, "no_prediction")
    add("2099-01-03T08:00:00+09:00", completeness_ok=0)
    assert capture.pick_morning(c, "R", judged, POST, DAY)[1] == "stale_history"
    add("2099-01-03T08:30:00+09:00")
    assert capture.pick_morning(c, "R", judged, POST, DAY)[1] is None
    add("2099-01-03T11:55:00+09:00")  # 取得より後の予想
    assert capture.pick_morning(c, "R", judged, POST, DAY)[1] == "predicted_after_fetch"


# ---- 完全性 ----
LOG_OK = """2099-01-02 17:00:00,000 INFO weekend_batch 実行の開始: 2099-01-02
2099-01-02 17:00:01,000 INFO weekend_batch 2099-01-02: 2 レース
2099-01-02 17:05:00,000 INFO weekend_batch 完了: {"pending": [], "failed": [], "no_prediction": []}
"""


@pytest.mark.parametrize("text,ok,reason", [
    (LOG_OK, True, None),
    (LOG_OK.replace('"failed": []', '"failed": ["x"]'), False, "log_summary_failed"),
    (LOG_OK.replace("完了", "x"), False, "log_no_done"),
    (LOG_OK.replace("2099-01-02 17:05:00,000 INFO", "2099-01-02 17:04:00,000 ERROR weekend_batch boom\n2099-01-02 17:05:00,000 INFO"),
     False, "log_error"),
    (LOG_OK.replace("2099-01-02 17:05:00,000 INFO weekend_batch 完了",
                    "2099-01-02 17:04:00,000 INFO weekend_batch 実行の開始: 2099-01-09\n2099-01-02 17:05:00,000 INFO weekend_batch 完了"),
     False, "log_new_run_before_done"),
    (LOG_OK.replace("2099-01-02 17:05:00,000 INFO weekend_batch 完了",
                    "2099-01-02 17:04:00,000 INFO weekend_batch 2098-12-27: 3 レース\n2099-01-02 17:05:00,000 INFO weekend_batch 完了"),
     False, "log_other_run"),
    ("", False, "log_no_day_line"),
])
def test_read_batch_log(text, ok, reason):
    r = snapshot.read_batch_log("2099-01-02", text)
    assert r["ok"] == ok and r["reason"] == reason


def mk_snap(races=("209905010101", "209905010102"), batch=None, confirmed=None, d="2099-01-02"):
    s = sqlite3.connect(":memory:")
    s.executescript("""CREATE TABLE races (race_id TEXT, date TEXT); CREATE TABLE entries (race_id TEXT, horse_number INT,
        finish_position INT, passing_order TEXT); CREATE TABLE payouts (race_id TEXT, bet_type TEXT);
        CREATE TABLE predictions (race_id TEXT, race_date TEXT, model_kind TEXT, pre_race_flag TEXT);""")
    for rid in races:
        s.execute("INSERT INTO races VALUES (?,?)", (rid, d))
    for rid in (batch if batch is not None else races):
        s.execute("INSERT INTO predictions VALUES (?,?,?,?)", (rid, d, "a1:general", "batch"))
    for rid in (confirmed if confirmed is not None else races):
        for n in (1, 2, 3):
            s.execute("INSERT INTO entries VALUES (?,?,?,?)", (rid, n, n, "1-1"))
        s.execute("INSERT INTO payouts VALUES (?,?)", (rid, "単勝"))
        s.execute("INSERT INTO payouts VALUES (?,?)", (rid, "複勝"))
    return s


PREV = {"status": "ok", "d_prev": "2099-01-02",
        "tracks": {"05": [{"race_id": "209905010101", "track": "05", "r": 1}, {"race_id": "209905010102", "track": "05", "r": 2}]}}


def test_completeness_ok():
    assert snapshot.completeness(mk_snap(), PREV, LOG_OK)["ok"] is True


@pytest.mark.parametrize("kw,prev,reason_part", [
    ({"races": ("209905010101",)}, PREV, "count_races"),             # track_bias_live の一部だけ・取得の例外で races に無い
    ({"batch": ("209905010101",)}, PREV, "count_batch"),
    ({"confirmed": ("209905010101",)}, PREV, "count_confirmed"),
    ({}, {**PREV, "status": "unavailable"}, "prev_list_unconfirmed"),
    ({}, {**PREV, "tracks": {"05": [{"race_id": "209905010101", "track": "05", "r": 1},
                                    {"race_id": "209905010103", "track": "05", "r": 3}]}}, "external_r_gap"),
    ({"d": "2098-12-27"}, PREV, "count_races"),                       # 前の日の取り込みが丸ごと無い
])
def test_completeness_false(kw, prev, reason_part):
    r = snapshot.completeness(mk_snap(**kw), prev, LOG_OK)
    assert r["ok"] is False and reason_part in r["reason"]


def test_completeness_set_mismatch():
    snap = mk_snap(races=("209905010101", "209905010103"), batch=("209905010101", "209905010103"),
                   confirmed=("209905010101", "209905010103"))
    r = snapshot.completeness(snap, PREV, LOG_OK)
    assert r["ok"] is False and r["reason"] == "race_id_sets_differ"


def test_completeness_no_log():
    assert snapshot.completeness(mk_snap(), PREV, None)["reason"] == "log_missing"


def test_snapshot_excludes_as_of_day(tmp_path):
    src = tmp_path / "k.db"
    c = sqlite3.connect(src)
    c.executescript("""CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT); CREATE TABLE entries (race_id TEXT, horse_number INT);
        CREATE TABLE payouts (race_id TEXT, bet_type TEXT); CREATE TABLE predictions (prediction_id INTEGER PRIMARY KEY, race_id TEXT,
        race_date TEXT); CREATE INDEX idx_e ON entries(race_id);""")
    c.execute("INSERT INTO races VALUES ('209905010101','2099-01-02'),('209905020101','2099-01-03')")
    c.execute("INSERT INTO entries VALUES ('209905010101',1),('209905020101',1)")
    c.execute("INSERT INTO predictions (race_id, race_date) VALUES ('209905020101','2099-01-03')")
    c.commit()
    snap, info = snapshot.make_snapshot("2099-01-03", src)
    assert [r[0] for r in snap.execute("SELECT race_id FROM races")] == ["209905010101"]
    assert snap.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 1
    assert snap.execute("SELECT COUNT(*) FROM predictions").fetchone()[0] == 0
    assert info["through"] == "2099-01-02" and len(info["sha256"]) == 64


# ---- 事後の判定 ----
def test_evaluate_missing_odds_mixed_and_mismatch(env, tmp_path):
    kdb = tmp_path / "k.db"
    k = sqlite3.connect(kdb)
    k.execute("CREATE TABLE entries (race_id TEXT, horse_number INT, horse_name TEXT, finish_position INT, win_odds REAL)")
    for rid in ("A", "B", "C"):
        k.executemany("INSERT INTO entries VALUES (?,?,?,?,?)",
                      [(rid, 1, "アー", 1, 2.0), (rid, 2, "イー", 2, 3.0), (rid, 3, "ウー", 3, 4.0), (rid, 4, "エー", 4, 5.0),
                       (rid, 5, "オー", 5, 6.0), (rid, 6, "カー", None, None)])
    k.commit()
    c = env.conn
    entries = json.dumps([{"horse_number": n, "horse_name": nm} for n, nm in
                          [(1, "アー"), (2, "イー"), (3, "ウー"), (4, "エー"), (5, "オー"), (6, "カー")]], ensure_ascii=False)
    c.execute("INSERT INTO morning_predictions (morning_prediction_id, race_id, predicted_at, entries_json) VALUES (1,'A','t',?)", (entries,))
    c.execute("INSERT INTO morning_predictions (morning_prediction_id, race_id, predicted_at, entries_json) VALUES (2,'B','t',?)",
              (entries.replace("オー", "ゾー"),))
    for rid, mid in (("A", 1), ("B", 2), ("C", None)):
        c.execute("INSERT INTO odds_capture_runs (race_id, date, capture_status, capture_reason, link_status, morning_prediction_id,"
                  " no_odds_at_t10) VALUES (?,?,?,?,?,?,?)", (rid, DAY, "ok", "ok", "pending_runners", mid, json.dumps([6])))
        for n, nm in [(1, "アー"), (2, "イー"), (3, "ウー"), (4, "エー"), (5, "オー")]:
            if rid == "C" and n == 5:
                continue  # 出走した馬のオッズの欠け
            c.execute("INSERT INTO odds_capture_quotes VALUES (?,?,?,?,?,?,?,?,?)", (rid, "T-10", n, nm, "win", 2.0, 2.0, 0, None))
            c.execute("INSERT INTO odds_capture_quotes VALUES (?,?,?,?,?,?,?,?,?)", (rid, "T-10", n, nm, "place", 1.1, 1.3, 0, None))
    out = {r["race_id"]: r for r in evaluate.evaluate_day(c, DAY, kdb)}
    assert out["A"]["link"] == "linked" and out["A"]["mixed_info"] == 1 and out["A"]["category"] is None
    assert out["B"]["category"] == 3 and out["B"]["link_fail"] == "runner_mismatch"
    assert out["C"]["category"] == 2 and "missing_odds" in out["C"]["reasons"]
    rep = evaluate.report(c, [DAY])
    assert rep["categories"]["2"]["n"] == 1 and rep["categories"]["3"]["n"] == 1 and rep["mixed_info"] == 1


def test_report_quantile_rank():
    assert evaluate._q(list(range(1, 101)), 0.99) == 99
    assert evaluate._q([5.0], 0.99) == 5.0


# ---- P2(odds_fetcher の停止ファイル) ----
def test_p2_stop_file(tmp_path, monkeypatch):
    from keiba_ai import odds_fetcher
    now = datetime(2099, 1, 1, 10, 0, tzinfo=JST)
    f = ROOT / "logs" / "odds_capture_stop_20990101.json"
    f.parent.mkdir(exist_ok=True)
    called = []

    def jra():
        called.append(1)
        from keiba_ai.jra_odds import _unavailable
        return _unavailable("209905010101", "x")

    def nk(rid):
        from keiba_ai.odds import unavailable_snapshot
        return unavailable_snapshot(rid, "nk")
    try:
        f.write_text("{}", encoding="utf-8")
        monkeypatch.chdir(tmp_path)  # 別のフォルダから起動しても止まる
        snap = odds_fetcher.fetch_best_odds("209905010101", "2099-01-01", [], "ua", now=now, jra_fetch=jra, netkeiba_fetch=nk)
        assert called == [] and "jra:skipped:stop_file" in snap.attempts
        snap2 = odds_fetcher.fetch_best_odds("209905010101", "2099-01-02", [], "ua", now=now, jra_fetch=jra, netkeiba_fetch=nk)
        assert called == [] and "jra:skipped:stop_file" in snap2.attempts  # 翌日のレースでもアクセスする当日の日付で判定
        later = datetime(2099, 1, 2, 0, 0, tzinfo=JST)  # 日付が変わったら前の日のファイルでは止まらない
        odds_fetcher.fetch_best_odds("209905010101", "2099-01-02", [], "ua", now=later, jra_fetch=jra, netkeiba_fetch=nk)
        assert called == [1]
    finally:
        f.unlink(missing_ok=True)
    odds_fetcher.fetch_best_odds("209905010101", "2099-01-01", [], "ua", now=now, jra_fetch=jra, netkeiba_fetch=nk)
    assert called == [1, 1]  # ファイルが無ければ既存の動作


def test_weekend_batch_has_start_log():
    text = (ROOT / "scripts" / "weekend_batch.py").read_text(encoding="utf-8")
    assert 'log.info("実行の開始: %s"' in text


def test_morning_does_not_touch_jra():
    text = (ROOT / "scripts" / "oddscap" / "morning.py").read_text(encoding="utf-8")
    assert "jra_odds" not in text and "auto_fetch_odds=False" in text


def test_module_baseline_matches():
    from oddscap import modules
    b = modules.load_baseline()
    assert b is not None and "keiba_ai.cli" in b["modules"]
    assert modules.module_digest(b)[1] is True


def test_classify_changes():
    from oddscap import modules
    out = modules.classify_changes(" M src/keiba_ai/model.py\n?? reports/x.md\n?? data/zz.bin\n", {"modules": {}})
    assert out == {"dirty": ["src/keiba_ai/model.py"], "dirty_other": ["reports/x.md", "data/zz.bin"], "unknown": []}


def test_classify_changes_untracked_outside_predict_path_continues(monkeypatch):
    """10/18・10/24 に T3 を止めた未追跡のファイルは記録して続ける。名前を隠しうる .py だけ止める。"""
    import functools
    import importlib.metadata
    from oddscap import modules
    # _may_shadow が .py ごとに呼ぶ一覧(1 回 0.25〜0.6 秒)を、このテストの中だけ 1 回の計算で使い回す(中身は同じ)
    monkeypatch.setattr(importlib.metadata, "packages_distributions",
                        functools.cache(importlib.metadata.packages_distributions))
    porcelain = ("?? scripts/phase78_k5_power.py\n?? data/graded_races.json\n?? file\n M .gitignore\n M scripts/build_site.py\n"
                 "?? scripts/json.py\n?? sqlite3.py\n?? scripts/oddscap/x.py\n?? config/new.json\n")
    out = modules.classify_changes(porcelain, {"modules": {}})
    assert out["dirty"] == ["scripts/oddscap/x.py", "config/new.json"]
    assert out["unknown"] == ["scripts/json.py", "sqlite3.py"]
    assert out["dirty_other"] == ["scripts/phase78_k5_power.py", "data/graded_races.json", "file", ".gitignore",
                                  "scripts/build_site.py"]


def test_git_status_reads_utf8_paths(monkeypatch):
    """日本語名のファイル(使い方.md)が変更中でも、cp932 ではなく UTF-8 で読んで落ちない(2026-10-26)。"""
    import subprocess as sp
    from oddscap import modules
    seen = {}

    def fake_run(args, **kw):
        seen.update(kw)
        assert kw.get("encoding") == "utf-8" and kw.get("errors") == "replace"
        assert kw.get("creationflags") == getattr(sp, "CREATE_NO_WINDOW", 0)  # 黒い画面を出さない(11/03)
        return sp.CompletedProcess(args, 0, stdout=" M 使い方.md\n", stderr="")

    monkeypatch.setattr(modules.subprocess, "run", fake_run)
    assert modules.git_status() == " M 使い方.md\n"
    out = modules.classify_changes(modules.git_status(), {"modules": {}})
    assert out == {"dirty": [], "dirty_other": ["使い方.md"], "unknown": []}


# ---- T1: 保存した JRA のページ(UTF-8 で保存。本物は cp932)の解析と D ----
FX = ROOT / "tests" / "fixtures" / "odds_candidates" / "20261003_1134"
RID, RDAY = "202605040111", "2026-10-03"


def fx(name):
    return (FX / name).read_text(encoding="utf-8")


def test_t1_parse_saved_tanpuku_and_d():
    from keiba_ai.jra_odds import find_day_cname, find_tanpuku_cname, parse_tanpuku
    assert find_day_cname(fx("jra_odds_top.html"), RID, "20261003")[0] == "pw15orl00052026040120261003/66"
    assert find_tanpuku_cname(fx("jra_pw15orl00052026040120261003_66.html"), RID, "20261003")[0] == "pw151ouS305202604011120261003Z/38"
    snap = parse_tanpuku(fx("jra_tanpuku_tokyo11R.html"), RID, "2026-10-03T11:43:00+09:00", RDAY)
    assert snap.status.value == "interim" and snap.post_time == "2026-10-03T15:45:00+09:00"
    assert sum(1 for q in snap.quotes if q.bet_type == "win" and q.usable) == 15
    post = datetime(2026, 10, 3, 15, 45, tzinfo=JST)
    jd = capture.judge(post, snap.post_time, "2026-10-03T15:35:29.000+09:00", "Sat, 03 Oct 2026 06:35:30 GMT", snap.odds_as_of,
                       RDAY, "ok", "ok", None, None)
    assert jd["window"] == "in" and jd["cat"] is None and jd["offset"] == 1.0
    assert jd["d_sec"] == (datetime(2026, 10, 3, 15, 35, 30, tzinfo=JST) - datetime(2026, 10, 3, 11, 42, tzinfo=JST)).total_seconds()


# ---- T2: 合成の取得の流れ(保存したページを cp932 にした偽の応答・偽の時計。実アクセスなし) ----
def cp932_resp(body, date_hdr, status=200):
    r = requests.Response()
    r.status_code = status
    r._content = body.encode("cp932", errors="replace")
    r.headers.update({"Date": date_hdr})
    r.url = "https://www.jra.go.jp/"
    return r


def t2_setup(env, monkeypatch):
    env.clk.t = datetime(2026, 10, 3, 15, 35, 20, tzinfo=JST)
    monkeypatch.setattr(capture, "now_iso", env.clk.now)
    monkeypatch.setattr(capture, "worktree_summary", lambda: None)
    from keiba_ai import jra_odds
    monkeypatch.setattr(jra_odds, "now_jst_iso", lambda: env.clk.t.isoformat(timespec="seconds"))  # 発走後の判定も偽の時計で
    c = env.conn
    s = gate.GatedSession(c, RDAY, "host", "ua", sleep=env.clk.sleep, now=env.clk.now)
    state.add_event(c, RDAY, "start", {}, "host")
    env.responses.append(cp932_resp("User-agent: *\nDisallow:\n", "Sat, 03 Oct 2026 06:35:20 GMT"))
    assert gate.fetch_robots(s) == "allow"
    c.execute("INSERT INTO morning_predictions (race_id, predicted_at, as_of, post_time, status, recompute_ok, freeze_ok,"
              " module_baseline_ok, dirty, completeness_ok) VALUES (?,?,?,?,?,?,?,?,?,?)",
              (RID, "2026-10-03T08:30:00.000+09:00", RDAY, "2026-10-03T15:45:00+09:00", "ok", "true", 1, 1, 0, 1))
    cap = capture.Capture(c, RDAY, "ua", sleep=env.clk.sleep, clock=lambda: env.clk.t.timestamp(), session=s)
    item = {"race_id": RID, "post": datetime(2026, 10, 3, 15, 45, tzinfo=JST), "usable": True}
    return c, cap, item


def test_t2_capture_flow_ok(env, monkeypatch):
    c, cap, item = t2_setup(env, monkeypatch)
    date_hdr = "Sat, 03 Oct 2026 06:35:30 GMT"
    for name in ("jra_odds_top.html", "jra_pw15orl00052026040120261003_66.html", "jra_tanpuku_tokyo11R.html"):
        env.responses.append(cp932_resp(fx(name), date_hdr))
    cap.capture_one(item)
    row = c.execute("SELECT capture_status, capture_reason, window_status, primary_category, link_status, d_seconds, post_time_source,"
                    " n_horses, operation_note FROM odds_capture_runs WHERE race_id=?", (RID,)).fetchone()
    assert row[:5] == ("ok", "ok", "in", None, "pending_runners")
    assert row[5] == (datetime(2026, 10, 3, 15, 35, 30, tzinfo=JST) - datetime(2026, 10, 3, 11, 42, tzinfo=JST)).total_seconds()
    assert row[6] == "fetch" and row[7] >= 15 and row[8] == OPERATION_NOTE
    assert c.execute("SELECT COUNT(*) FROM odds_capture_quotes WHERE race_id=? AND bet_type='win'", (RID,)).fetchone()[0] >= 15
    reqs = c.execute("SELECT kind, status_code FROM odds_capture_requests WHERE date=? ORDER BY seq", (RDAY,)).fetchall()
    assert [k for k, _ in reqs] == ["robots", "top", "day_list", "tanpuku"] and all(sc == 200 for _, sc in reqs)
    assert all(s >= 0 for s in env.clk.slept) and state.stop_reason(c, RDAY) is None
    assert len(env.calls) == 4  # 1レースで最大3件 + robots


def test_t2_capture_flow_403_stops(env, monkeypatch):
    c, cap, item = t2_setup(env, monkeypatch)
    date_hdr = "Sat, 03 Oct 2026 06:35:30 GMT"
    env.responses += [cp932_resp(fx("jra_odds_top.html"), date_hdr),
                      cp932_resp(fx("jra_pw15orl00052026040120261003_66.html"), date_hdr),
                      cp932_resp("Forbidden", date_hdr, status=403)]
    cap.capture_one(item)
    row = c.execute("SELECT capture_status, capture_reason, primary_category FROM odds_capture_runs WHERE race_id=?", (RID,)).fetchone()
    assert row == ("failed", "blocked", 1)
    assert state.stop_reason(c, RDAY).startswith("reject")
    assert state.stop_file(RDAY).exists()
    n = len(env.calls)
    cap2 = capture.Capture(c, RDAY, "ua", sleep=env.clk.sleep, clock=lambda: env.clk.t.timestamp(), session=cap.session)
    cap2.capture_one({**item, "race_id": "202605040112"})  # 止まった後は送らない
    assert len(env.calls) == n


# ---- レビューの指摘の修正の確認 ----
@pytest.mark.parametrize("bad", ["no_link", "404"])
def test_s1_parse_streak_via_capture_one(env, monkeypatch, bad):
    """読み取りの失敗・予期しないページ(区分2、capture_status='ok')も連続2レースで停止する(S1)。"""
    c, cap, item = t2_setup(env, monkeypatch)
    date_hdr = "Sat, 03 Oct 2026 06:35:30 GMT"
    for rid in (RID, "202605040112"):
        if bad == "404":
            env.responses.append(cp932_resp("Not Found", date_hdr, status=404))
        else:
            env.responses.append(cp932_resp("<html>doAction('/JRADB/accessO.html','pw15oli00/6D')</html>", date_hdr))
        cap.capture_one({**item, "race_id": rid})
    reasons = [r[0] for r in c.execute("SELECT capture_reason FROM odds_capture_runs ORDER BY rowid")]
    assert all(r in state.PARSE for r in reasons)
    assert state.stop_reason(c, RDAY) == "failure_streak:parse" and state.stop_file(RDAY).exists()


def test_s2_run_only_today_and_m4_db_recreated(tmp_path, monkeypatch):
    import odds_capture as oc
    monkeypatch.setattr(oc, "LOG", tmp_path / "odds_capture.log")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "keiba_odds.db")
    monkeypatch.setattr(state, "LOGS", tmp_path / "logs")
    assert "当日" in oc.start_refusal("run", "2026-10-10", "2026-10-11")
    assert oc.start_refusal("morning-only", "2026-10-10", "2026-10-11") is None
    assert oc.start_refusal("run", "2026-10-11", "2026-10-11") is None
    oc.LOG.write_text("2026-10-11 09:00:00,000 INFO odds_capture 開始 run 2026-10-11(x)\n", encoding="utf-8")
    assert "keiba_odds.db が無い" in oc.start_refusal("run", "2026-10-11", "2026-10-11")  # DB を消した
    db.connect(db.DB_PATH).close()
    assert "作り直された" in oc.start_refusal("run", "2026-10-11", "2026-10-11")      # 空の DB を作り直した
    c = db.connect(db.DB_PATH)
    state.add_event(c, "2026-10-11", "start", {}, "h")
    c.close()
    assert oc.start_refusal("run", "2026-10-11", "2026-10-11") is None


def test_display_commands_do_not_create_db(tmp_path, monkeypatch):
    import odds_capture as oc
    monkeypatch.setattr(oc, "LOG", tmp_path / "odds_capture.log")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "keiba_odds.db")
    for cmd in ("status", "evaluate", "report"):
        assert oc.main([cmd, "--date", "2026-10-11"]) == 1
    assert not db.DB_PATH.exists()


def test_m1_partial_race_not_refetched(env, monkeypatch):
    c, cap, item = t2_setup(env, monkeypatch)
    c.execute("INSERT INTO odds_capture_requests (date, kind, race_id, url, sent_at, received_at, status_code, host) "
              "VALUES (?,?,?,?,?,?,?,?)", (RDAY, "top", RID, "https://www.jra.go.jp/JRADB/accessO.html",
                                            "2026-10-03T15:35:00.000+09:00", "2026-10-03T15:35:01.000+09:00", 200, "host"))
    items = cap.plan()
    assert items[0]["partial"] is True
    n = len(env.calls)
    cap.run()
    assert all("accessS" in u for u, _b, _k in env.calls[n:])  # JRA のオッズには送らない(前の開催日の一覧の取得だけ)
    assert c.execute("SELECT capture_reason FROM odds_capture_runs WHERE race_id=?", (RID,)).fetchone()[0] == "restarted_partial"


def test_m2_stop_file_restored_from_db(env, monkeypatch):
    c, cap, item = t2_setup(env, monkeypatch)
    c.execute("INSERT INTO odds_capture_requests (date, kind, race_id, url, sent_at, received_at, status_code, host) "
              "VALUES (?,?,?,?,?,?,?,?)", (RDAY, "top", "X", "u", "2026-10-03T15:35:00.000+09:00",
                                            "2026-10-03T15:35:01.000+09:00", 403, "host"))
    assert not state.stop_file(RDAY).exists()  # 403 の記録の後、ファイルを書く前に落ちた
    assert cap.start().startswith("reject")
    assert state.stop_file(RDAY).exists()


def test_m3_tamper_detected_by_start(env, monkeypatch):
    c = env.conn
    c.execute("INSERT INTO odds_capture_requests (date, kind, url, sent_at, received_at, status_code, host) VALUES (?,?,?,?,?,?,?)",
              (DAY, "robots", "https://www.jra.go.jp/robots.txt", "2099-01-03T09:00:00.000+09:00",
               "2099-01-03T09:00:01.000+09:00", 200, "host"))  # events を消された状態(start が無い)
    monkeypatch.setattr(capture, "worktree_summary", lambda: None)
    cap = capture.Capture(c, DAY, "ua", sleep=env.clk.sleep, session=env.session())
    assert cap.start() == "tamper_no_start"
    assert not state.events(c, DAY, "start") and state.stop_file(DAY).exists()


def test_phase102_morning_skipped_recorded_as_gaps(env, monkeypatch, tmp_path):
    """朝の予想が理由つきで 0 件の日: ローカルの一覧の全レースを no_prediction の欠けにする。外部には送らない。"""
    c = env.conn
    jl = tmp_path / "jl"
    jl.mkdir()
    (jl / f"races_{DAY}.json").write_text(json.dumps(["R3", "R1", "R2"]), encoding="utf-8")
    monkeypatch.setattr(capture, "JRA_LIVE_LOGS", jl)
    cap = capture.Capture(c, DAY, "ua", sleep=env.clk.sleep, session=env.session())
    n = len(env.calls)
    assert cap.record_morning_skipped({"reason": None}) == 0  # 理由なし(普通の日)は何もしない
    assert cap.record_morning_skipped({"reason": "worktree:{...}"}) == 3
    assert len(env.calls) == n
    rows = c.execute("SELECT race_id, capture_status, capture_reason, primary_category, worktree_summary FROM odds_capture_runs "
                     "WHERE date=? ORDER BY race_id", (DAY,)).fetchall()
    assert [r[:4] for r in rows] == [(f"R{i}", "not_attempted", "no_prediction", 1) for i in (1, 2, 3)]
    assert json.loads(rows[0][4])["morning_skipped_event"] == state.events(c, DAY, "morning_skipped")[0][0]
    assert cap.record_morning_skipped({"reason": "worktree:{...}"}) == 0  # 2 回目は書かない
    assert cap.plan() == []  # 同じ日にやり直しても取り直さない(1レース1回)
    c.executescript(evaluate.EVAL_SCHEMA)
    assert evaluate.report(c, [DAY])["morning_skipped"][0]["recorded"] == 3


def test_phase102_morning_skipped_without_list_still_logs_day(env, monkeypatch, tmp_path):
    monkeypatch.setattr(capture, "JRA_LIVE_LOGS", tmp_path / "none")
    cap = capture.Capture(env.conn, DAY, "ua", sleep=env.clk.sleep, session=env.session())
    assert cap.record_morning_skipped({"reason": "freeze:x"}) == 0
    ev = state.events(env.conn, DAY, "morning_skipped")
    assert len(ev) == 1 and json.loads(ev[0][3])["races"] == 0  # 一覧が無くても日の記録は残る(report に出る)


def test_phase102_backfill_guards_and_write(env, tmp_path):
    import phase102_backfill_missing as bf
    c = env.conn
    jl = tmp_path / "jl"
    jl.mkdir()
    (jl / f"races_{DAY}.json").write_text(json.dumps(["R1", "R2"]), encoding="utf-8")
    (jl / f"{DAY}.jsonl").write_text("\n".join(json.dumps({"race_id": r, "version": "morning", "result": "recorded"})
                                               for r in ("R1",)), encoding="utf-8")
    log = tmp_path / "odds_capture.log"
    log.write_text(f'x 朝の予想: {{"day": "{DAY}", "races": 0, "reason": "worktree:a"}}\n', encoding="utf-8")
    with pytest.raises(bf.Stop, match="一致しない"):
        bf.check(c, DAY, jl, log)
    (jl / f"{DAY}.jsonl").write_text("\n".join(json.dumps({"race_id": r, "version": "morning", "result": "recorded"})
                                               for r in ("R1", "R2")), encoding="utf-8")
    info = bf.check(c, DAY, jl, log)
    assert info["races"] == 2 and info["reason"] == "worktree:a"
    assert bf.backfill(c, DAY, info) == 2
    assert json.loads(c.execute("SELECT worktree_summary FROM odds_capture_runs LIMIT 1").fetchone()[0])["backfill_event"]
    with pytest.raises(bf.Stop, match="すでに"):
        bf.check(c, DAY, jl, log)  # 2 回目は止める


def test_m9_gap_from_done_to_next_sent(env):
    c = env.conn
    c.executescript(evaluate.EVAL_SCHEMA)
    for sent, rec in (("2099-01-03T09:00:00.000+09:00", "2099-01-03T09:00:02.000+09:00"),
                      ("2099-01-03T09:00:04.000+09:00", "2099-01-03T09:00:05.000+09:00")):
        c.execute("INSERT INTO odds_capture_requests (date, kind, url, sent_at, received_at, status_code, host) VALUES (?,?,?,?,?,?,?)",
                  (DAY, "top", "u", sent, rec, 200, "h"))
    assert evaluate.report(c, [DAY])["requests"][DAY]["min_gap_done_to_sent"] == 2.0


def test_n1_internal_error_stops_day(env, monkeypatch):
    """capture_one の内部の例外で、その日の取得を止める(再レビュー N1)。"""
    c, cap, item = t2_setup(env, monkeypatch)
    c.execute("INSERT INTO morning_predictions (race_id, predicted_at, as_of, post_time, status, recompute_ok) VALUES (?,?,?,?,?,?)",
              ("202605040112", "2026-10-03T08:30:00.000+09:00", RDAY, "2026-10-03T16:25:00+09:00", "ok", "true"))
    state.add_event(c, RDAY, "dummy", {}, "host")
    c.execute("INSERT INTO prev_day_lists (date, fetched_at, for_date, source, status) VALUES (?,?,?,?,?)",
              (RDAY, "2026-10-03T08:00:00.000+09:00", RDAY, "jra", "unavailable"))

    def boom(_item):
        raise TypeError("x")
    monkeypatch.setattr(cap, "capture_one", boom)
    summary = cap.run()
    assert summary["stopped"] == "internal_error:TypeError"
    rows = dict(c.execute("SELECT race_id, capture_status || ':' || capture_reason FROM odds_capture_runs"))
    assert rows[RID] == "failed:unclassified" and rows["202605040112"].startswith("not_attempted")
    assert state.stop_reason(c, RDAY).startswith("internal_error") and state.stop_file(RDAY).exists()


def test_n2_start_log_after_start_event(env, monkeypatch, caplog):
    c, cap, item = t2_setup(env, monkeypatch)
    with caplog.at_level("INFO", logger="oddscap.capture"):
        cap.start()
    assert f"開始 run {RDAY}" in caplog.text and state.events(c, RDAY, "start")


def test_no_budget_by_default(env):
    assert state.BUDGET is None and state.BUDGET_WARN is None
    start(env)
    for _ in range(200):
        env.conn.execute("INSERT INTO odds_capture_requests (date, kind, sent_at, received_at, status_code) VALUES (?,?,?,?,?)",
                         (DAY, "top", "2099-01-03T08:00:00.000+09:00", "2099-01-03T08:00:00.000+09:00", 200))
    env.session().post(*TOP)
    assert state.stop_reason(env.conn, DAY) is None


# ---- M7: b1・X2・精算(設計 5章) ----
def test_b1_decisions():
    win = {n: 3.0 for n in range(1, 11)}
    place = {n: 1.2 for n in range(1, 11)}
    plan = lambda *bets: {"bets": [{"type": t, "numbers": ns} for t, ns in bets]}  # noqa: E731
    assert evaluate.decide_b1(plan(("単勝", [1]), ("ワイド", [1, 2])), win, place)[0] == "buy"
    d, kept, detail = evaluate.decide_b1(plan(("単勝", [1]), ("馬連", [2, 3])), {**win, 3: None}, place)
    assert d == "skip_target_unavailable" and kept == [] and '"horses": [3]' in detail   # 繰り上げない
    assert evaluate.decide_b1(plan(("複勝", [4])), win, {**place, 4: None})[0] == "skip_target_unavailable"  # 複勝は複勝の下限で
    assert evaluate.decide_b1(plan(("複勝", [4])), {**win, 4: None}, place)[0] == "buy"                   # 複勝の買い目は単勝を見ない
    few = {n: (3.0 if n <= 7 else None) for n in range(1, 11)}
    assert evaluate.decide_b1(plan(("複勝", [1])), few, place)[:2] == ("no_bet", [])                    # 使える単勝7頭 → 複勝は外す
    d, kept, _ = evaluate.decide_b1(plan(("複勝", [1]), ("単勝", [2])), few, place)
    assert d == "buy" and [b["type"] for b in kept] == ["単勝"]
    assert evaluate.decide_b1(plan(("単勝", [None])), win, place)[0] == "plan_unmapped"   # 記録の不具合は見送りに数えない
    assert evaluate.decide_b1(None, win, place) == ("no_bet", [], "plan_null")
    assert evaluate.decide_b1({"bets": []}, win, place)[0] == "no_bet"
    assert evaluate.decide_b1("unreadable", win, place)[0] == "plan_unreadable"


def test_settle_refund_and_combination():
    pays = [("単勝", "5", 420), ("ワイド", "1-4", 380), ("馬単", "5-4", 1200), ("複勝", "4", 120)]
    bets = [{"type": "単勝", "numbers": [5]}, {"type": "ワイド", "numbers": [4, 1]}, {"type": "馬単", "numbers": [4, 5]},
            {"type": "複勝", "numbers": [7]}]
    assert evaluate.settle(bets, pays, scratched={7}) == {"stake": 300, "payout": 420 + 380, "refund": 100}


def test_plan_record_maps_keys_to_numbers():
    from keiba_ai.recommend import Bet, BetPlan
    from oddscap.morning import plan_record
    plan = BetPlan("A", "r", [Bet("単勝", ("2019100001",), 0.3), Bet("馬連", ("2019100001", "7"), 0.1), Bet("単勝", ("x",), 0.1)],
                   0.4, "rule1")
    entries = [{"horse_id": "2019100001", "horse_number": 3}, {"horse_id": None, "horse_number": 7}]
    rec = json.loads(plan_record(plan, entries))
    assert [b["numbers"] for b in rec["bets"]] == [[3], [3, 7], [None]] and rec["rule"] == "rule1"
    assert plan_record(None, entries) is None


def test_evaluate_b1_and_x2(env, tmp_path):
    kdb = tmp_path / "k.db"
    k = sqlite3.connect(kdb)
    k.execute("CREATE TABLE entries (race_id TEXT, horse_number INT, horse_name TEXT, finish_position INT, win_odds REAL)")
    for rid in ("A", "B"):
        k.executemany("INSERT INTO entries VALUES (?,?,?,?,?)",
                      [(rid, n, nm, n, 2.0) for n, nm in [(1, "アー"), (2, "イー"), (3, "ウー"), (4, "エー"), (5, "オー")]]
                      + [(rid, 6, "カー", None, None)])
    k.commit()
    c = env.conn
    entries = json.dumps([{"horse_number": n, "horse_name": nm} for n, nm in
                          [(1, "アー"), (2, "イー"), (3, "ウー"), (4, "エー"), (5, "オー"), (6, "カー")]], ensure_ascii=False)
    plans = {"A": {"bets": [{"type": "単勝", "numbers": [1]}]},            # 買える → buy、取消の馬(6)のオッズ無し → mixed_info
             "B": {"bets": [{"type": "単勝", "numbers": [6]}]}}            # 買い対象の 6 にオッズ無し → 見送り、mixed_info は付けない
    for i, rid in enumerate(("A", "B"), 1):
        c.execute("INSERT INTO morning_predictions (morning_prediction_id, race_id, predicted_at, entries_json, plan_json) "
                  "VALUES (?,?,?,?,?)", (i, rid, "t", entries, json.dumps(plans[rid], ensure_ascii=False)))
        c.execute("INSERT INTO odds_capture_runs (race_id, date, capture_status, capture_reason, link_status, morning_prediction_id,"
                  " no_odds_at_t10) VALUES (?,?,?,?,?,?,?)", (rid, DAY, "ok", "ok", "pending_runners", i, json.dumps([6])))
        for n, nm in [(1, "アー"), (2, "イー"), (3, "ウー"), (4, "エー"), (5, "オー")]:
            c.execute("INSERT INTO odds_capture_quotes VALUES (?,?,?,?,?,?,?,?,?)", (rid, "T-10", n, nm, "win", 2.0, 2.0, 0, None))
            c.execute("INSERT INTO odds_capture_quotes VALUES (?,?,?,?,?,?,?,?,?)", (rid, "T-10", n, nm, "place", 1.1, 1.3, 0, None))
        c.execute("INSERT INTO odds_capture_quotes VALUES (?,?,?,?,?,?,?,?,?)", (rid, "T-10", 6, "カー", "win", None, None, 1, "x"))
    out = {r["race_id"]: r for r in evaluate.evaluate_day(c, DAY, kdb)}
    assert out["A"]["category"] is None and out["A"]["decision"] == "buy" and out["A"]["mixed_info"] == 1
    assert out["B"]["category"] is None and out["B"]["decision"] == "skip_target_unavailable" and out["B"]["mixed_info"] is None
    rep = evaluate.report(c, [DAY])
    assert rep["decision"]["skip_target_unavailable"] == 1 and rep["decision"]["buy"] == 1 and rep["overall"]["n"] == 0  # 見送りは欠けではない


def test_b1_headcount_before_lacking_and_missing_row():
    win5 = {n: 3.0 for n in range(1, 6)}                       # 5頭: 複勝の売りが無く複勝のオッズも無い
    plan = {"bets": [{"type": "複勝", "numbers": [1]}, {"type": "ワイド", "numbers": [1, 2]}]}
    d, kept, _ = evaluate.decide_b1(plan, win5, {})
    assert d == "buy" and [b["type"] for b in kept] == ["ワイド"]    # 頭数の条件を先にかけるので複勝の欠けで見送らない
    assert evaluate.decide_b1({"bets": [{"type": "単勝", "numbers": [9]}]}, win5, {})[0] == "skip_target_unavailable"  # 行が無い馬
    assert evaluate.decide_b1({"bets": [{"type": "枠連", "numbers": [1, 2]}]}, win5, {})[0] == "plan_unmapped"


def test_combination_digits_and_order():
    assert evaluate.combination("馬連", [10, 2]) == "2-10" and evaluate.combination("3連複", [11, 8, 10]) == "8-10-11"
    assert evaluate.combination("3連単", [9, 10, 4]) == "9-10-4" and evaluate.combination("馬単", [10, 2]) == "10-2"
    with pytest.raises(ValueError):
        evaluate.combination("枠連", [1, 2])


def test_evaluate_old_table_and_old_plan(env, tmp_path):
    """M7 より前の表(decision の列なし)に列を足す。旧版の repr の plan は plan_unreadable、朝の予想の id が NULL でも通る。"""
    kdb = tmp_path / "k.db"
    k = sqlite3.connect(kdb)
    k.execute("CREATE TABLE entries (race_id TEXT, horse_number INT, horse_name TEXT, finish_position INT, win_odds REAL)")
    for rid in ("A", "B"):
        k.executemany("INSERT INTO entries VALUES (?,?,?,?,?)", [(rid, n, nm, n, 2.0) for n, nm in [(1, "アー"), (2, "イー"), (3, "ウー")]])
    k.commit()
    c = env.conn
    c.executescript("""CREATE TABLE odds_capture_eval (race_id TEXT NOT NULL, evaluated_at TEXT NOT NULL, date TEXT NOT NULL,
        primary_category INTEGER, reasons_json TEXT, link_status TEXT, link_fail_reason TEXT, mixed_info INTEGER,
        no_odds_scratched TEXT, no_odds_running TEXT, PRIMARY KEY (race_id, evaluated_at));""")
    c.execute("INSERT INTO odds_capture_eval (race_id, evaluated_at, date) VALUES ('Z','t0',?)", (DAY,))
    entries = json.dumps([{"horse_number": n, "horse_name": nm} for n, nm in [(1, "アー"), (2, "イー"), (3, "ウー")]], ensure_ascii=False)
    c.execute("INSERT INTO morning_predictions (morning_prediction_id, race_id, predicted_at, entries_json, plan_json) VALUES (1,'A','t',?,?)",
              (entries, json.dumps("BetPlan(label='A', ...)")))
    for rid, mid in (("A", 1), ("B", None)):
        c.execute("INSERT INTO odds_capture_runs (race_id, date, capture_status, capture_reason, link_status, morning_prediction_id,"
                  " no_odds_at_t10) VALUES (?,?,?,?,?,?,?)", (rid, DAY, "ok", "ok", "pending_runners", mid, "[]"))
        for n, nm in [(1, "アー"), (2, "イー"), (3, "ウー")]:
            c.execute("INSERT INTO odds_capture_quotes VALUES (?,?,?,?,?,?,?,?,?)", (rid, "T-10", n, nm, "win", 2.0, 2.0, 0, None))
    for _ in range(2):
        out = {r["race_id"]: r for r in evaluate.evaluate_day(c, DAY, kdb)}
        env.clk.sleep(1)  # 評価の時刻を進める(実際の時計ではミリ秒の差がある)
    assert out["A"]["decision"] == "plan_unreadable"
    assert out["B"]["category"] == 3 or out["B"]["decision"] is not None or out["B"]["link"] != "linked"
    assert {"decision", "decision_detail"} <= {r[1] for r in c.execute("PRAGMA table_info(odds_capture_eval)")}
    rep = evaluate.report(c, [DAY])
    assert rep["decision"]["plan_unreadable"] == 1 and rep["decision"]["record_problems"] >= 1

def test_connection_close_and_pool_dropped(env, monkeypatch):
    """接続を使い回さない(phase48 19.8): Connection: close を付け、応答ごと・失敗ごとに置き場を空にする。"""
    start(env)
    seen, closed = [], []

    def fake_send(self, request, **kw):
        seen.append(request.headers.get("Connection"))
        if env.responses and env.responses[0] == "boom":
            env.responses.pop(0)
            raise requests.exceptions.ReadTimeout("x")
        return resp()

    monkeypatch.setattr(requests.Session, "send", fake_send)
    monkeypatch.setattr(gate.HTTPAdapter, "close", lambda self: closed.append(1))
    s = env.session()
    s.post(*TOP)
    assert seen == ["close"] and len(closed) == 1
    env.responses.append("boom")
    with pytest.raises(requests.exceptions.ReadTimeout):
        s.post(*TOP)
    assert seen == ["close", "close"] and len(closed) == 2


def test_real_adapter_close_then_new_pool():
    """本物の HTTPAdapter: close の後も同じ adapter で置き場が作り直される(送信はしない)。"""
    ad = gate.HTTPAdapter(max_retries=0)
    ad.poolmanager.connection_from_url("https://www.jra.go.jp/")
    assert len(ad.poolmanager.pools) == 1
    ad.close()
    assert len(ad.poolmanager.pools) == 0
    ad.poolmanager.connection_from_url("https://www.jra.go.jp/")
    assert len(ad.poolmanager.pools) == 1 and ad.max_retries.total == 0
