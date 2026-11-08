"""phase250: 止まった子を自動で起こし直す条件(R1〜R7)。本物のプロセス・ネットワーク・DB・logs には触れない(差し込みと一時フォルダ)。"""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace

import pytest
import requests

import backfill_nar as bf
import jra_live as jl
import live_launcher as ll
import nar_predict as npd
from keiba_ai.odds import JST, OddsStatus
from notify import texts

DAY = "2026-11-09"
T0 = datetime(2026, 11, 9, 10, 5, tzinfo=JST)
BAD_WORDS = ("/", "\\", "http", ".json", ".py", "logs", "jra_", "nar_", "T3", "phase")


def _http(status, headers=None, url="https://nar.netkeiba.com/race/shutuba.html?race_id=202644110901"):
    r = requests.Response()
    r.status_code = status
    r.headers.update(headers or {})
    r.url = url
    return requests.HTTPError(f"{status} Server Error", response=r)


def _raise(exc):
    def f(*a, **k):
        raise exc
    return f


def _rows(d):
    return [json.loads(x) for p in sorted(d.glob("*.jsonl")) for x in p.read_text(encoding="utf-8").splitlines()]


def _plain_ok(msg):
    t = texts.plain(msg)
    assert t, msg
    assert not any(b in t for b in BAD_WORDS), t
    return t


@pytest.fixture
def trouble_dir(tmp_path, monkeypatch):
    d = tmp_path / "site_trouble"
    monkeypatch.setattr(bf, "SITE_TROUBLE_DIR", d)
    return d


# ---- R1・R2: backfill_nar の HTTP の状態 → Stop の番号 -----------------------------------------------
class _Fetcher:
    net_wait = net_max_wait = None

    def __init__(self, exc):
        self.exc = exc

    def get(self, url):
        raise self.exc


class _R(bf.Runner):
    def __init__(self, exc):  # 本物の取得の部品・DB を作らない
        self.fetcher = _Fetcher(exc)
        self.net_wait, self.net_max_wait = bf.NET_WAIT, bf.LIVE_NET_MAX_WAIT


@pytest.mark.parametrize("status, code", [(500, 7), (502, 7), (503, 7), (504, 7), (404, 6), (429, 5), (400, 5), (501, 5)])
def test_runner_http_status_to_stop(trouble_dir, monkeypatch, status, code):
    monkeypatch.setenv(bf.NET_FAIL_ENV, str(trouble_dir.parent / "nf" / "nar_pre.json"))  # launcher の子の名前
    with pytest.raises(bf.Stop) as ei:
        _R(_http(status, {"Retry-After": "120"})).get("https://nar.netkeiba.com/race/shutuba.html?race_id=1", cache=False, check_pause=False)
    assert ei.value.code == code
    if code == 7:  # 5xx だけ 1 行足す
        (row,) = _rows(trouble_dir)
        assert set(row) == {"at", "job", "host", "status", "retry_after"}
        assert (row["job"], row["host"], row["status"], row["retry_after"]) == ("nar_pre", "nar.netkeiba.com", status, 120)
        assert datetime.fromisoformat(row["at"]).tzinfo is not None
    else:
        assert not trouble_dir.exists()


def test_children_exit_codes_are_20_plus_n():
    assert npd.EXIT_STOP_BASE + 7 == ll.EXIT_SITE == jl.EXIT_SITE == 27 and npd.EXIT_STOP_BASE + 6 == ll.EXIT_NOT_FOUND == 26
    assert ll.LOGS / "site_trouble" == bf.SITE_TROUBLE_DIR and jl.SERVER_TROUBLE == bf.SERVER_TROUBLE == (500, 502, 503, 504)


def test_retry_after_seconds():
    mk = lambda h: SimpleNamespace(headers=h)  # noqa: E731
    assert bf.retry_after_seconds(mk({"Retry-After": "90"})) == 90
    assert bf.retry_after_seconds(mk({})) is None and bf.retry_after_seconds(None) is None
    assert bf.retry_after_seconds(mk({"Retry-After": "あとで"})) is None
    later = format_datetime(datetime.now(timezone.utc) + timedelta(minutes=30), usegmt=True)
    assert 1700 <= bf.retry_after_seconds(mk({"Retry-After": later})) <= 1800


def test_site_trouble_job_without_launcher(monkeypatch, trouble_dir):
    monkeypatch.delenv(bf.NET_FAIL_ENV, raising=False)
    monkeypatch.setattr(bf.sys, "argv", ["scripts/backfill_hist.py"])
    bf.write_site_trouble("https://db.netkeiba.com/race/1", 502, None)
    assert [(r["job"], r["host"], r["retry_after"]) for r in _rows(trouble_dir)] == [("backfill_hist", "db.netkeiba.com", None)]


# ---- R1・R4: nar_predict は 27・26 を返し、通信の待ちの上限は 300 秒 -----------------------------------
@pytest.mark.parametrize("n, rc", [(7, 27), (6, 26), (8, 28)])
def test_nar_predict_stop_codes_and_net_cap(tmp_path, monkeypatch, n, rc):
    db = tmp_path / "nar.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT)")
    c.execute("INSERT INTO races VALUES ('r', '2026-11-09')")
    c.commit()
    c.close()
    monkeypatch.setattr(npd, "model_info", lambda: {"status": "provisional", "kind": "x", "sha256": "s", "fitted_at": None, "artifact": None})
    seen = {}

    class R:
        net_max_wait = None

        def get(self, url, cache):
            seen["cap"] = self.net_max_wait
            raise bf.Stop(n, "x")
    code, out = npd.run("2026-11-10", None, True, False, db_path=db, runner_factory=lambda conn: R(), today="2026-11-09",
                        now=datetime(2026, 11, 9, 23, 30, tzinfo=JST))
    assert code == rc and seen["cap"] == bf.LIVE_NET_MAX_WAIT == 300 and "取得の停止" in out["error"]


# ---- R1: jra_live は最初の 5xx でその起動を終えて 27 ------------------------------------------------
def _jl(tmp_path, monkeypatch):
    from keiba_ai import cli

    d = tmp_path / "jl"
    real = jl.Budget
    monkeypatch.setattr(jl, "LOG_DIR", d)
    monkeypatch.setattr(jl, "LOCK", d / "jra_live.lock")
    monkeypatch.setattr(jl, "ROOT", tmp_path)  # keiba.db は一時フォルダに
    monkeypatch.setattr(jl, "Budget", lambda day, limit=jl.DAILY_PAGES, log_dir=None: real(day, limit, d))

    class F:
        net_max_wait = None
    monkeypatch.setattr(cli, "build_default_fetcher", lambda **kw: F())
    return d


def test_jra_live_races_5xx_exits_27_and_gives_back_budget(tmp_path, monkeypatch, trouble_dir):
    from keiba_ai import cli

    d = _jl(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "discover_race_ids_for_date",
                        _raise(_http(503, {"Retry-After": "600"}, url="https://race.netkeiba.com/top/race_list.html?kaisai_date=20261109")))
    code, out = jl.run("races", DAY, now_fn=lambda: T0)
    assert code == jl.EXIT_SITE == 27 and "HTTP 503" in out["error"] and not jl.LOCK.exists()
    assert json.loads((d / f"budget_{DAY}.json").read_text(encoding="utf-8")) == {"pages": 0}  # 取れなかったページは数えない
    assert not list(d.glob("*.tmp")) and not (d / f"races_{DAY}.json").exists()
    (row,) = _rows(trouble_dir)
    assert (row["host"], row["status"], row["retry_after"]) == ("race.netkeiba.com", 503, 600)


@pytest.mark.parametrize("ago, retry_after, host, skipped", [
    (timedelta(minutes=3), None, "race.netkeiba.com", True),
    (timedelta(minutes=11), None, "race.netkeiba.com", False),
    (timedelta(minutes=15), 1800, "nar.netkeiba.com", True),   # Retry-After が長ければそちら
    (timedelta(minutes=3), None, "example.com", False),
])
def test_jra_live_does_not_fetch_right_after_5xx(tmp_path, monkeypatch, trouble_dir, ago, retry_after, host, skipped):
    # 待ちを持たない起動(前の launcher は 30 分前の版を 15 秒後に起こし直す・手の起動)でも、直前の 5xx から間をあけるまで叩かない
    _jl(tmp_path, monkeypatch)
    bf.write_site_trouble(f"https://{host}/x", 503, retry_after, job="nar_pre", now=T0 - ago)
    calls = []
    monkeypatch.setattr(jl, "race_ids_for", lambda day, fetcher, budget: calls.append(1) or [])
    code, out = jl.run("races", DAY, now_fn=lambda: T0)
    assert (code, bool(calls)) == ((27, False) if skipped else (0, True)) and not jl.LOCK.exists()
    assert len(_rows(trouble_dir)) == 1  # 行は足さない(launcher の回数は子が本当に 5xx を受けたときだけ)


@pytest.mark.parametrize("exc", [jl.SiteTrouble(502, "https://race.netkeiba.com/race/shutuba.html?race_id=r1"),
                                 _http(504, url="https://race.netkeiba.com/race/shutuba.html?race_id=r1")])
def test_jra_live_pre_first_5xx_ends_run_without_failure(tmp_path, monkeypatch, trouble_dir, exc):
    _jl(tmp_path, monkeypatch)
    monkeypatch.setattr(jl, "race_ids_for", lambda day, fetcher, budget: ["r1", "r2", "r3"])
    monkeypatch.setattr(jl, "fill_post_times", lambda rids, day, fetcher, budget: {})
    monkeypatch.setattr(jl, "due_for_pre", lambda rids, posts, already, now: list(rids))
    monkeypatch.setattr(jl, "missed_pre_window", lambda *a: [])
    journal = []
    monkeypatch.setattr(jl, "write_journal", lambda day, rec, log_dir=None: journal.append(rec))
    monkeypatch.setattr(jl, "fail_streak", lambda day, log_dir=None: 4)  # 連続の失敗が 4 でも 15 にしない
    monkeypatch.setattr(jl, "done", lambda day, version, log_dir=None: set())
    calls = []

    def par(rid, *a, **k):
        calls.append(rid)
        raise exc
    monkeypatch.setattr(jl, "predict_and_record", par)
    code, out = jl.run("pre", DAY, now_fn=lambda: T0)
    status = 502 if isinstance(exc, jl.SiteTrouble) else 504
    assert code == 27 and calls == ["r1"] and out["failed"] == 0 and out["skipped"] == 1  # 残りのレースは叩かない
    assert journal == [{"race_id": "r1", "version": "pre30", "result": "skipped", "why": f"サイトの一時的な不調(HTTP {status})"}]
    assert [r["status"] for r in _rows(trouble_dir)] == [status] and not jl.LOCK.exists()


def test_predict_and_record_gives_back_pages(tmp_path, monkeypatch):
    b = jl.Budget(DAY, log_dir=tmp_path)
    with pytest.raises(jl.SiteTrouble) as ei:  # 出馬表が 5xx → 2 ページとも戻す
        jl.predict_and_record("202605040101", DAY, "pre30", None, None, None, None, b,
                              predict=_raise(_http(500, url="https://race.netkeiba.com/race/shutuba.html?race_id=x")), record=lambda *a, **k: 1)
    assert ei.value.status == 500 and b.used == 0 and json.loads(b.path.read_text(encoding="utf-8")) == {"pages": 0}

    def pred(reason):
        snap = SimpleNamespace(status=OddsStatus.UNAVAILABLE, source="netkeiba", reason=reason, odds_as_of=None,
                               source_url="https://race.netkeiba.com/odds/index.html?race_id=x")
        return lambda *a, **k: ({"race": {"date": DAY}}, SimpleNamespace(shutuba_html="<div>15:00発走</div>", odds_snapshots=[snap],
                                                                          finish=object(), notices=[]))
    with pytest.raises(jl.SiteTrouble) as ei:  # オッズのページが 503 → 取れなかった 1 ページだけ戻す(ユーザー 11/09「503 は取り直す側」)
        jl.predict_and_record("202605040101", DAY, "pre30", None, None, None, None, b, predict=pred("http_503"), record=lambda *a, **k: 1)
    assert ei.value.status == 503 and b.used == 1
    with pytest.raises(jl.Blocked):  # 429・403・Bot 対策は今のまま全体の停止
        jl.predict_and_record("202605040101", DAY, "pre30", None, None, None, None, b, predict=pred("http_429"), record=lambda *a, **k: 1)


def test_fill_post_times_5xx_gives_back(tmp_path):
    class F:
        def get(self, url):
            raise _http(503, url=url)
    b = jl.Budget(DAY, log_dir=tmp_path)
    with pytest.raises(jl.SiteTrouble):
        jl.fill_post_times(["r1", "r2"], DAY, F(), b, log_dir=tmp_path)
    assert b.used == 0 and not (tmp_path / f"post_tries_{DAY}.json").exists()


def test_budget_atomic_and_give_back(tmp_path):
    b = jl.Budget(DAY, limit=5, log_dir=tmp_path)
    b.take(2)
    b.give_back(5)
    assert b.used == 0 and json.loads(b.path.read_text(encoding="utf-8")) == {"pages": 0} and not list(tmp_path.glob("*.tmp"))
    b.take(3)
    assert jl.Budget(DAY, limit=5, log_dir=tmp_path).used == 3


def test_journal_skips_broken_line(tmp_path):
    jl.journal_path(DAY, tmp_path).write_text('{"race_id": "a", "result": "failed"}\n{"race_id": "b", "res\n', encoding="utf-8")
    assert jl.journal(DAY, tmp_path) == [{"race_id": "a", "result": "failed"}] and jl.fail_streak(DAY, tmp_path) == 1


# ---- launcher ---------------------------------------------------------------------------------
class _P:
    def __init__(self, name, rc=None, pid=4100):
        self.name, self.rc, self.pid = name, rc, pid

    def poll(self):
        return self.rc


@pytest.fixture
def la(tmp_path, monkeypatch):
    for k, v in {"DIR": tmp_path / "ll", "STATUS": tmp_path / "status.json", "BLOCKED": tmp_path / "blocked",
                 "STOP": tmp_path / "stop", "LOGS": tmp_path, "BATCH_LOCK": tmp_path / "wb.lock", "CHILD_LOCKS": [],
                 "TRAINING_DIR": tmp_path / "training", "NET_STOP_DAYS": tmp_path / "ll" / "nsd.json",
                 "NAR_NET_MARK": tmp_path / "nar_net", "VIZ": tmp_path / "viz", "KEIBA_DB": tmp_path / "keiba.db"}.items():
        monkeypatch.setattr(ll, k, v)  # 本物の logs・viz に書かない
    monkeypatch.setattr(ll, "nar_ok_rows", lambda day, db=None: 10)
    monkeypatch.setattr(ll.time, "sleep", lambda s: None)
    clock = {"t": T0}
    spawned = []

    def spawn(name, args, logfile):
        p = _P(name, pid=5000 + len(spawned))
        spawned.append(p)
        return p
    la = ll.Launcher(clock=lambda: clock["t"], spawn=spawn, cmdlines=lambda: [], build_site=False, port_check=lambda: True,
                     worktree_check=lambda: [], pin_check=lambda: [])
    la.box, la.spawned = clock, spawned
    return la


def _st(tmp_path, **data):
    base = {"nar_predict_ok": True, "jra_races": 24, "training_checked": True, "odds_capture_checked": True}
    return ll.DayState(DAY, tmp_path / "ll" / f"state_{DAY}.json", {**base, **data})


def _fin(la, st, name, rc, key="10:00", started=None, proc=None):
    la.seq = (name, key, proc or _P(name, rc=rc), started or la.box["t"], st)
    la.finish_seq(rc)


@pytest.mark.parametrize("job", ll.NETKEIBA_JOBS)
def test_action_27_is_site_wait_for_netkeiba_children(job):
    assert ll.action(job, 27) == ll.SITE_WAIT


def test_action_table_phase250():
    assert set(ll.NETKEIBA_JOBS) == set(ll.NAR_JOBS + ll.JRA_JOBS + ll.BANEI_JOBS) and "weekend_batch" not in ll.NETKEIBA_JOBS
    assert ll.action("weekend_batch", 27) == ll.DAY_STOP and ll.action("batch_catchup", 27) == ll.DAY_STOP  # 今のまま
    for job in ("nar_predict", "nar_pre", "nar_bias"):
        assert ll.action(job, 26) == ll.RETRY  # 404 は普通の取り直し(R2)
        assert all(ll.action(job, rc) == ll.ALL_STOP for rc in (20, 22, 25))  # 停止ファイル・Bot 対策・429 は今のまま
    for job in ll.BANEI_JOBS:
        assert ll.action(job, 26) == ll.action(job, 1) == ll.OK and ll.action(job, 25) == ll.ALL_STOP


def test_404_counts_tries_and_never_blocks(la, tmp_path):
    st = _st(tmp_path)
    for i in range(3):
        _fin(la, st, "nar_pre", 26, key=f"10:{i}0")
    assert st.get("done:nar_pre:10:20") and st.get("tries:nar_pre") == 0  # 3 回でその刻みを諦める(今の上限)
    for _ in range(4):
        _fin(la, st, "nar_predict", 26, key="once")
    assert "nar_predict" in st.get("day_stopped") and not (tmp_path / "blocked").exists()


def test_site_wait_shared_doubling_and_day_limit(la, tmp_path):
    st = _st(tmp_path)
    plan = [("nar_pre", "10:00", 10), ("jra_pre", "10:05", 20), ("nar_bias", "10:00", 40), ("banei_snap", "10:10", 60),
            ("jra_morning", "once", 60), ("nar_predict", "once", 60)]
    for i, (job, key, w) in enumerate(plan):  # どの子の 27 でも同じ回数・待ちを使う
        la.box["t"] = T0 + timedelta(hours=i)
        _fin(la, st, job, 27, key=key)
        until = datetime.fromisoformat(st.get("site_wait_until:netkeiba"))
        assert until - la.box["t"] == timedelta(minutes=w)
        assert not st.get(f"tries:{job}") and not st.get("day_stopped") and not (tmp_path / "blocked").exists()
        if key == "once":
            assert st.get(f"retry_at:{job}") == until.isoformat()
        else:
            assert st.get(f"done:{job}:{key}")
    la.box["t"] = T0 + timedelta(hours=7)
    _fin(la, st, "nar_pre", 27, key="17:00")  # 7 回目(6 回を超えた)
    assert set(st.get("day_stopped")) == set(ll.NETKEIBA_JOBS) and st.get("site27:netkeiba") == 7
    (w,) = [w for w in st.get("warnings") if "一時的な不調がその日 7 回" in w]
    _plain_ok(w)
    assert not (tmp_path / "blocked").exists()
    assert not {j[0] for j in ll.due_jobs(T0 + timedelta(hours=8), st)} & set(ll.NETKEIBA_JOBS)


def test_site_wait_blocks_only_netkeiba_children(la, tmp_path, monkeypatch):
    monkeypatch.setattr(ll, "odds_capture_morning_done", lambda day, now, st: True)
    st = _st(tmp_path)
    _fin(la, st, "nar_pre", 27, key="10:00")
    assert not {j[0] for j in ll.due_jobs(datetime(2026, 11, 9, 10, 12, tzinfo=JST), st)} & set(ll.NETKEIBA_JOBS)
    st.set("site_wait_until:netkeiba", datetime(2026, 11, 9, 11, 0, tzinfo=JST).isoformat())
    assert [j[0] for j in ll.due_jobs(datetime(2026, 11, 9, 10, 25, tzinfo=JST), st)] == ["bets_settle"]  # netkeiba を取らない子は動く
    after = {j[0] for j in ll.due_jobs(datetime(2026, 11, 9, 11, 8, tzinfo=JST), st)}
    assert {"jra_pre", "nar_pre", "jra_morning", "nar_bias", "jra_bias"} <= after


def _trouble(day, at, status, retry_after=None, host="nar.netkeiba.com"):
    p = ll.site_trouble_path(day)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": at.isoformat(timespec="seconds"), "job": "nar_pre", "host": host, "status": status,
                            "retry_after": retry_after}) + "\n")


def test_site_wait_uses_longer_retry_after_of_this_run(la, tmp_path):
    st = _st(tmp_path)
    _trouble(DAY, T0 - timedelta(minutes=5), 503, 7200)  # 前の起動の行は見ない
    _trouble(DAY, T0 + timedelta(seconds=30), 503, 1800)
    la.box["t"] = T0 + timedelta(minutes=1)
    _fin(la, st, "nar_pre", 27, started=T0)
    assert datetime.fromisoformat(st.get("site_wait_until:netkeiba")) - la.box["t"] == timedelta(seconds=1800)
    _trouble(DAY, T0 + timedelta(minutes=50, seconds=30), 503, 60)  # 短い Retry-After は使わない(2 回目は 20 分)
    la.box["t"] = T0 + timedelta(minutes=51)
    _fin(la, st, "nar_pre", 27, key="10:50", started=T0 + timedelta(minutes=50))
    assert datetime.fromisoformat(st.get("site_wait_until:netkeiba")) - la.box["t"] == timedelta(minutes=20)


@pytest.mark.parametrize("prev, today, blocked", [
    ((503, "nar.netkeiba.com"), (503, "race.netkeiba.com"), True),
    ((500, "nar.netkeiba.com"), (503, "nar.netkeiba.com"), False),
    ((503, "nar.netkeiba.com"), (502, "nar.netkeiba.com"), False),
    (None, (503, "nar.netkeiba.com"), False),
    ((503, "example.com"), (503, "nar.netkeiba.com"), False),  # netkeiba でない行は数えない
])
def test_503_on_two_days_blocks(la, tmp_path, prev, today, blocked):
    st = _st(tmp_path)
    if prev:
        _trouble("2026-11-08", datetime(2026, 11, 8, 15, 0, tzinfo=JST), prev[0], host=prev[1])
    _trouble(DAY, T0, today[0], host=today[1])
    _fin(la, st, "jra_pre", 27, key="10:05")
    assert (tmp_path / "blocked").exists() == blocked
    if blocked:
        (w,) = [w for w in st.get("warnings") if "503 が 2 日続いた" in w]
        _plain_ok(w)
        assert not st.get("site_wait_until:netkeiba")
    else:
        assert st.get("site_wait_until:netkeiba")


# ---- R3: 中央の30分前の版の取り直しは次の 5 分の刻み ---------------------------------------------------
@pytest.mark.parametrize("now, want", [
    (datetime(2026, 11, 9, 10, 5, 0), datetime(2026, 11, 9, 10, 10)),
    (datetime(2026, 11, 9, 10, 7, 59), datetime(2026, 11, 9, 10, 10)),
    (datetime(2026, 11, 9, 10, 8, 30), datetime(2026, 11, 9, 10, 15)),  # 10:10 は 2 分より近い
    (datetime(2026, 11, 9, 23, 58, 30), datetime(2026, 11, 10, 0, 5)),
])
def test_next_tick(now, want):
    assert ll.next_tick(now.replace(tzinfo=JST)) == want.replace(tzinfo=JST)


@pytest.mark.parametrize("rc", [1, 28])
def test_jra_pre_retry_waits_for_next_tick(la, tmp_path, rc):
    st = _st(tmp_path)
    la.box["t"] = datetime(2026, 11, 9, 10, 8, 30, tzinfo=JST)
    _fin(la, st, "jra_pre", rc, key="10:05")
    assert st.get("retry_at:jra_pre") == "2026-11-09T10:15:00+09:00" and not st.get("tries:jra_pre")
    assert "jra_pre" not in [j[0] for j in ll.due_jobs(datetime(2026, 11, 9, 10, 14, 50, tzinfo=JST), st)]
    assert "jra_pre" in [j[0] for j in ll.due_jobs(datetime(2026, 11, 9, 10, 15, 5, tzinfo=JST), st)]


# ---- R5: 固まった子の打ち切りと後始末 ---------------------------------------------------------------
def _killer(procs, killed):
    def k(pid):
        killed.append(pid)
        procs[pid].rc = 1
        return {pid, pid + 1}  # 木: venv の python.exe(pid)と本物の python(pid + 1)
    return k


def _seq(la, st, name, key, started, pid=4100):
    p = _P(name, pid=pid)
    la.seq = (name, key, p, started, st)
    return {pid: p}


@pytest.mark.parametrize("lock_pid, removed", [(4101, True), (9999, False)])
def test_kill_jra_pre_after_30_min_cleans_only_own_lock(la, tmp_path, lock_pid, removed):
    st = _st(tmp_path)
    la.st = st
    lock = tmp_path / "jra_live" / "jra_live.lock"
    lock.parent.mkdir()
    lock.write_text(json.dumps({"pid": lock_pid, "at": "x"}), encoding="utf-8")
    killed = []
    la.killer = _killer(_seq(la, st, "jra_pre", "10:05", T0), killed)
    la.box["t"] = T0 + timedelta(minutes=29)
    la.tick()
    assert la.seq is not None and not killed
    (w,) = [w for w in la.warnings if "10 分を超えて動いている" in w]
    assert "30 分で打ち切る" in w and _plain_ok(w)
    la.box["t"] = T0 + timedelta(minutes=31)
    la.tick()
    assert killed == [4100] and la.seq is None and lock.exists() != removed
    assert st.get("killed:jra_pre") == 1 and st.get("retry_at:jra_pre") == "2026-11-09T10:40:00+09:00"  # 普通の失敗(次の刻み)
    (w,) = [w for w in st.get("warnings") if "打ち切った" in w]
    assert w.startswith("10:36 jra_pre が 30 分を超えたので打ち切った") and ("jra_live.lock" in w) == removed
    assert _plain_ok(w).startswith("中央の30分前の版が") and not any("10 分を超えて" in x for x in la.warnings)


@pytest.mark.parametrize("mtime_offset, removed", [(60, True), (-600, False)])
def test_kill_nar_predict_after_90_min_lock_without_pid(la, tmp_path, mtime_offset, removed):
    st = _st(tmp_path, nar_predict_ok=False)
    la.st = st
    lock = tmp_path / "nar_predict.lock"
    lock.write_text("", encoding="utf-8")  # nar_predict の lock は空(PID なし)。子の起動より後に作られた物だけ消す
    t = T0.timestamp() + mtime_offset
    os.utime(lock, (t, t))
    killed = []
    la.killer = _killer(_seq(la, st, "nar_predict", "once", T0), killed)
    la.box["t"] = T0 + timedelta(minutes=89)
    la.tick()
    assert not killed
    la.box["t"] = T0 + timedelta(minutes=91)
    la.tick()
    assert killed == [4100] and lock.exists() != removed
    assert st.get("tries:nar_predict") == 1 and st.get("retry_at:nar_predict") and "nar_predict" not in st.get("day_stopped", [])


def test_no_kill_without_killer_or_for_other_children(la, tmp_path):
    st = _st(tmp_path)
    la.st = st
    started = datetime(2026, 11, 9, 7, 0, tzinfo=JST)
    _seq(la, st, "jra_morning", "once", started)
    la.tick()  # 3 時間たっても、打ち切りの部品が無ければ今のまま(警告だけ)
    assert la.seq is not None and any("kill しない" in w for w in la.warnings)
    killed = []
    procs = _seq(la, st, "weekend_batch", "once", started, pid=4200)
    la.killer = _killer(procs, killed)
    la.tick()  # 夜の一括などは打ち切らない
    assert la.seq is not None and not killed


def test_kill_build_after_20_min_cleans_site_new(la, tmp_path):
    la.st = _st(tmp_path)
    viz = tmp_path / "viz"
    for n in ("site_new_4301", "site_old_4301", "site_new_777"):
        (viz / n).mkdir(parents=True)
    killed = []
    p = _P("build_site", pid=4300)
    la.killer = _killer({4300: p}, killed)
    la.build, la.build_started, la.built_stamp = p, T0, ("x",)
    la.box["t"] = T0 + timedelta(minutes=19)
    la.maybe_build()
    assert not killed and la.build is p
    la.box["t"] = T0 + timedelta(minutes=21)
    la.maybe_build()
    assert killed == [4300] and la.build is None and la.built_stamp is None
    assert not (viz / "site_new_4301").exists() and not (viz / "site_old_4301").exists()
    assert (viz / "site").is_dir() and (viz / "site_new_777").is_dir()  # 入れ替えの途中なら前の版を戻す・他の作り直しの物は触らない
    assert la.jobs_status["サイトの作り直し"]["last_result"].endswith("(retry)")
    (w,) = [w for w in la.st.get("warnings") if "打ち切った" in w]
    assert w.startswith("10:26 build_site が 20 分を超えたので打ち切った") and _plain_ok(w).startswith("サイトの作り直しが")


# ---- R6: 空きメモリと MemoryError -----------------------------------------------------------------
def test_heavy_child_waits_for_memory_then_starts_after_60_min(la, tmp_path):
    free = {"gb": 1.0}
    la.mem_free = lambda: free["gb"]
    st = _st(tmp_path, nar_predict_ok=False, jra_races=0)
    la.st = st
    la.box["t"] = datetime(2026, 11, 9, 8, 31, tzinfo=JST)
    la.tick()
    assert not la.spawned and st.get("retry_at:nar_predict") == "2026-11-09T08:36:00+09:00" and st.get("mem_wait_since:nar_predict")
    assert not st.get("tries:nar_predict")
    la.box["t"] = datetime(2026, 11, 9, 8, 36, tzinfo=JST)
    la.tick()
    assert not la.spawned and st.get("mem_wait_since:nar_predict") == "2026-11-09T08:31:00+09:00"
    la.box["t"] = datetime(2026, 11, 9, 9, 31, tzinfo=JST)
    la.tick()  # 60 分続いた: 起こして警告 1 回
    assert [p.name for p in la.spawned] == ["nar_predict"] and "mem_wait_since:nar_predict" not in st.data
    (w,) = [w for w in st.get("warnings") if "空きメモリ" in w]
    assert "nar_predict を起こした" in w and _plain_ok(w).startswith("空きメモリが少ないまま")


def test_memory_ok_starts_at_once_and_light_children_never_wait(la, tmp_path):
    la.mem_free = lambda: 0.5
    st = _st(tmp_path)
    la.st = st
    la.tick()  # 先頭は中央の30分前(重くない子)。空きメモリが少なくても起こす
    assert [p.name for p in la.spawned] == ["jra_pre"]
    la.seq = None
    la.mem_free = lambda: 4.0
    st2 = _st(tmp_path, nar_predict_ok=False, jra_races=0, **{"mem_wait_since:nar_predict": "2026-11-09T08:00:00+09:00"})
    la.st = st2
    la.box["t"] = datetime(2026, 11, 9, 8, 40, tzinfo=JST)
    la.tick()
    assert [p.name for p in la.spawned][-1] == "nar_predict" and "mem_wait_since:nar_predict" not in st2.data


def test_build_waits_for_memory(la, tmp_path):
    la.st = _st(tmp_path)
    la.build_site_enabled, la.need_build = True, True
    la.mem_free = lambda: 0.8
    la.maybe_build()
    assert la.build is None and la.need_build and la.build_not_before == T0 + timedelta(minutes=5)
    la.mem_free = lambda: 3.0
    la.box["t"] = T0 + timedelta(minutes=4)
    la.maybe_build()
    assert la.build is None  # 5 分たつまで見直さない
    la.box["t"] = T0 + timedelta(minutes=6)
    la.maybe_build()
    assert la.build is not None and la.build_started == la.box["t"] and la.build_not_before is None


def _mem_log(tmp_path, before="", this="Traceback (most recent call last):\nMemoryError\n"):
    log = tmp_path / "child.log"
    log.write_text(before, encoding="utf-8")
    start = log.stat().st_size
    with log.open("a", encoding="utf-8") as f:
        f.write(this)
    return log, start


def test_mem_error_in_log_reads_only_this_run_tail(tmp_path):
    log, start = _mem_log(tmp_path, before="MemoryError\n", this="ValueError\n")
    assert not ll.mem_error_in_log(SimpleNamespace(log_path=log, log_start=start))  # 前の回の出力と取り違えない
    assert ll.mem_error_in_log(SimpleNamespace(log_path=log, log_start=0))
    d = tmp_path / "x"
    d.mkdir()
    log2, start2 = _mem_log(d, this="MemoryError\n" + "y" * 5000)
    assert not ll.mem_error_in_log(SimpleNamespace(log_path=log2, log_start=start2))  # 最後の 4KB の外
    assert not ll.mem_error_in_log(_P("x"))  # ログの場所が分からない子


def test_memory_error_retry_uncounted_three_times_then_normal(la, tmp_path):
    st = _st(tmp_path)
    log, start = _mem_log(tmp_path)

    def fin():
        p = _P("weekend_batch", rc=1)
        p.log_path, p.log_start = log, start
        _fin(la, st, "weekend_batch", 1, key="once", proc=p)
    for i in range(3):
        la.box["t"] = T0 + timedelta(minutes=20 * i)
        fin()
        assert st.get("retry_at:weekend_batch") == (la.box["t"] + timedelta(minutes=10)).isoformat()
        assert not st.get("day_stopped") and not st.get("weekend_batch_done")
    fin()  # 4 回目からは普通の扱い(夜の一括はその日の停止)
    assert "weekend_batch" in st.get("day_stopped") and st.get("weekend_batch_done")


def test_memory_error_for_nar_predict_partial_and_build(la, tmp_path):
    st = _st(tmp_path, nar_predict_ok=False)
    log, start = _mem_log(tmp_path)
    p = _P("nar_predict", rc=1)
    p.log_path, p.log_start = log, start
    _fin(la, st, "nar_predict", 1, key="once", proc=p)  # 1(一部の失敗)でも MemoryError なら取り直す
    assert not st.get("nar_predict_ok") and not st.get("tries:nar_predict") and st.get("mem_retry:nar_predict") == 1
    la.st = st
    la.build_site_enabled = True
    b = _P("build_site", rc=1)
    b.log_path, b.log_start = log, start
    la.build, la.build_started = b, T0
    la.maybe_build()
    assert la.build is None and la.need_build and la.build_not_before == T0 + timedelta(minutes=10)
    assert la.jobs_status["サイトの作り直し"]["last_result"].endswith("(mem_retry)")
    la.box["t"] = T0 + timedelta(minutes=11)
    la.maybe_build()
    assert la.build is not None


def test_proc_records_log_start(tmp_path, monkeypatch):
    monkeypatch.setattr(ll, "DIR", tmp_path / "ll")

    class FakePopen:
        def __init__(self, cmd, **kw):
            self.pid = 1
    monkeypatch.setattr(ll.subprocess, "Popen", FakePopen)
    p = ll.Proc("nar_predict", ["scripts/nar_predict.py"], tmp_path / "nar_predict.log")
    p.out.close()
    assert p.log_path.exists() and p.log_start == p.log_path.stat().st_size > 0


# ---- R7: 持ち主の死んだ lock -------------------------------------------------------------------
@pytest.fixture
def locks(tmp_path, monkeypatch):
    jlock = tmp_path / "jra_live" / "jra_live.lock"
    jlock.parent.mkdir()
    jlock.write_text(json.dumps({"pid": 4242, "at": "x"}), encoding="utf-8")
    nlock = tmp_path / "nar_predict.lock"
    nlock.write_text("", encoding="utf-8")
    wb = tmp_path / "weekend_batch.lock"
    wb.write_text("", encoding="utf-8")
    pause = tmp_path / "backfill_nar.pause"
    pause.write_text(json.dumps({"pid": 1}), encoding="utf-8")  # pause は PID があっても対象外
    monkeypatch.setattr(ll, "CHILD_LOCKS", [jlock, nlock, wb, pause])
    monkeypatch.setattr(ll, "pid_alive", lambda pid: False)
    return jlock, nlock, wb, pause


def test_dead_pid_lock_moved_after_30_min(la, tmp_path, locks):
    jlock, nlock, wb, pause = locks
    la.move_dead_locks, la.st = True, _st(tmp_path)
    la.warnings.append("残っている lock: jra_live.lock(PID 4242 は終わっている)(自動では消さない。確かめてから消す)")
    la.check_dead_locks(T0)
    la.check_dead_locks(T0 + timedelta(minutes=29))
    assert jlock.exists()
    la.check_dead_locks(T0 + timedelta(minutes=31))  # 5 分ごとにしか見ない(29 分の次は 34 分)
    assert jlock.exists()
    la.check_dead_locks(T0 + timedelta(minutes=35))
    assert not jlock.exists() and (jlock.parent / "jra_live.lock.stale.20261109104000").exists()
    assert nlock.exists() and wb.exists() and pause.exists()  # PID の無い lock・pause は今のまま(警告だけ)
    assert not any(w.startswith("残っている lock: jra_live.lock") for w in la.warnings)
    (w,) = [w for w in la.st.get("warnings") if "片づけた" in w]
    _plain_ok(w)


def test_dead_lock_needs_flag_and_resets_when_rewritten(la, tmp_path, locks):
    jlock = locks[0]
    la.st = _st(tmp_path)
    la.check_dead_locks(T0)
    la.check_dead_locks(T0 + timedelta(hours=2))
    assert jlock.exists()  # 本番の main だけが移す(テストの既定は移さない)
    la.move_dead_locks = True
    la.check_dead_locks(T0)
    t = jlock.stat().st_mtime + 10
    os.utime(jlock, (t, t))  # 書き直された → 数え直し
    la.check_dead_locks(T0 + timedelta(minutes=31))
    assert jlock.exists()
    la.check_dead_locks(T0 + timedelta(minutes=62))
    assert not jlock.exists()


@pytest.mark.parametrize("started_delta, moved", [(60.0, True), (-60.0, False), (None, False)])
def test_pid_reused_counts_as_dead(la, tmp_path, locks, monkeypatch, started_delta, moved):
    jlock = locks[0]
    monkeypatch.setattr(ll, "pid_alive", lambda pid: True)
    m = jlock.stat().st_mtime
    monkeypatch.setattr(ll, "pid_started_at", lambda pid: None if started_delta is None else m + started_delta)
    la.move_dead_locks, la.st = True, _st(tmp_path)
    la.check_dead_locks(T0)
    la.check_dead_locks(T0 + timedelta(minutes=31))
    assert jlock.exists() != moved  # 生きていても lock より後に始まったプロセスなら別物。確かめられなければ移さない


def test_stale_lock_warning_still_listed(tmp_path, locks):
    assert len(ll.stale_locks(False)) >= 2  # 今の警告(PID の終わった lock・古い lock)は残す


# ---- 通知の文 -------------------------------------------------------------------------------------
@pytest.mark.parametrize("msg", [
    "10:36 jra_pre が 30 分を超えたので打ち切った(10:05 開始。後始末: jra_live.lock)",
    "11:36 nar_predict が 90 分を超えたので打ち切った(10:05 開始。後始末: なし)",
    "10:26 build_site が 20 分を超えたので打ち切った(10:05 開始。後始末: site_new_4301)",
    "09:31 空きメモリが 1.5GB 未満のまま 60 分たったので weekend_batch を起こした(空き 1.0GB)",
    "17:05 netkeiba の一時的な不調がその日 7 回(6 回を超えた)。netkeiba を取る子をその日は全部止めた(明日は自動で再開)",
    "10:05 netkeiba の 503 が 2 日続いたので全体を止めた(混雑か制限の合図。サイトが開けるか確かめてから止めの印を消す)",
    "10:36 持ち主の終わった lock を片づけた: nar_bias_live.lock(PID 4242。30 分たったので nar_bias_live.lock.stale.20261109103600 へ移した)",
    "jra_morning が 10 分を超えて動いている(10:05 開始。30 分で打ち切る。他の処理は待つ)",
])
def test_new_warnings_have_plain_words(msg):
    _plain_ok(msg)
