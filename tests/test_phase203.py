"""phase203 v1: JV-Link の窓口の部品(reports/phase203_jvlink_broker_design.md 7・8 章)。

本物の data/raw/jravan/jvlink.lock・jvlink.mutex には触れない(場所は全部 tmp_path。reviewer 4)。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import jvlink_lock as JL  # noqa: E402
import live_launcher as ll  # noqa: E402

NOW = datetime(2026, 11, 9, 21, 0)


@pytest.fixture(autouse=True)
def real_lock_untouched():
    def snap():
        return [(p.exists(), p.stat().st_mtime_ns if p.exists() else None) for p in (JL.LOCK, JL.MUTEX)]
    before = snap()
    yield
    assert snap() == before


@pytest.fixture
def paths(tmp_path):
    return {"lock": tmp_path / "jvlink.lock", "mutex": tmp_path / "jvlink.mutex"}


class Clock:
    def __init__(self, t=NOW):
        self.t, self.slept = t, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += timedelta(seconds=s)


def _hold(paths, clock=None, **kw):
    clock = clock or Clock()
    kw.setdefault("blocked", lambda now: None)
    kw.setdefault("until", NOW + timedelta(minutes=5))
    return JL.hold("test", lock=paths["lock"], mutex=paths["mutex"], now=clock.now, sleep=clock.sleep, **kw)


def test_hold_writes_json_and_releases(paths):
    with _hold(paths) as h:
        kind, d = JL.read_lock(paths["lock"])
        assert kind == "json" and d["pid"] == os.getpid() and d["who"] == "test" and d["child_pid"] is None
        h.note_child(12345)
        assert json.loads(paths["lock"].read_text(encoding="utf-8"))["child_pid"] == 12345
        assert JL._Mutex(paths["mutex"]).try_take() is False  # 同じプロセスでも別のハンドルは取れない
    assert not paths["lock"].exists() and paths["mutex"].exists()
    m = JL._Mutex(paths["mutex"])
    assert m.try_take() is True
    m.release()


def test_reentrant_in_same_process(paths):
    with _hold(paths, wait=False) as a:
        with _hold(paths, wait=False) as b:  # 自分に阻まれない(reviewer 2)
            assert a is b
        assert paths["lock"].exists()  # 内側を出ても外側の間は持つ
    assert not paths["lock"].exists()


def test_legacy_lock_waits_until_deadline_and_is_never_touched(paths):
    paths["lock"].write_text("jvodds 999 2026-11-09T20:00", encoding="utf-8")
    c = Clock()
    with pytest.raises(JL.LockBusy, match="旧の形"):
        with _hold(paths, clock=c):
            pass
    assert sum(c.slept) == 300 and all(s <= JL.POLL_SEC for s in c.slept)
    assert paths["lock"].read_text(encoding="utf-8") == "jvodds 999 2026-11-09T20:00"  # 奪わない・消さない
    with pytest.raises(JL.LockBusy, match="待たない"):
        with _hold(paths, wait=False):
            pass


def test_empty_or_broken_lock_is_treated_as_legacy(paths):
    for raw in (b"", b"{not json", json.dumps({"pid": 1}).encode()):
        paths["lock"].write_bytes(raw)
        assert JL.read_lock(paths["lock"])[0] == "legacy"
        assert JL.sweep(paths["lock"], paths["mutex"], alive=lambda p: False) == "legacy"
        assert paths["lock"].read_bytes() == raw


def _json_lock(paths, pid=111, child=222):
    paths["lock"].write_text(json.dumps({"format": "phase203", "who": "x", "pid": pid, "child_pid": child}), encoding="utf-8")


def test_dead_json_lock_moves_to_stale_only_if_parent_and_child_dead(paths):
    _json_lock(paths)
    with pytest.raises(JL.LockBusy, match="生きている"):
        with _hold(paths, wait=False, alive=lambda p: p == 222):  # 親は死に子が生きている(reviewer 1)
            pass
    assert JL.read_lock(paths["lock"])[1]["pid"] == 111
    with _hold(paths, wait=False, alive=lambda p: False):
        assert JL.read_lock(paths["lock"])[1]["pid"] == os.getpid()
    stale = list(paths["lock"].parent.glob("jvlink.lock.stale-*"))
    assert len(stale) == 1 and json.loads(stale[0].read_text(encoding="utf-8"))["pid"] == 111


def test_blocked_slot_never_tries(paths):
    c = Clock()
    with pytest.raises(JL.LockBusy, match="時間割"):
        with _hold(paths, clock=c, blocked=lambda now: "調教の取得の前後"):
            pass
    assert not paths["lock"].exists() and not paths["mutex"].exists()


def test_sweep(paths):
    assert JL.sweep(paths["lock"], paths["mutex"]) == "none"
    _json_lock(paths)
    assert JL.sweep(paths["lock"], paths["mutex"], alive=lambda p: True) == "alive"
    assert JL.sweep(paths["lock"], paths["mutex"], alive=lambda p: False).startswith("moved:jvlink.lock.stale-")
    assert not paths["lock"].exists()
    with _hold(paths, wait=False):
        assert JL.sweep(paths["lock"], paths["mutex"], alive=lambda p: False) == "held_here"


HOLDER = """
import msvcrt, os, sys, time
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)
msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
open(sys.argv[2], "w").close()
time.sleep(60)
"""


def test_mutex_is_released_by_os_when_holder_dies(paths, tmp_path):
    ready = tmp_path / "ready"
    p = subprocess.Popen([sys.executable, "-c", HOLDER, str(paths["mutex"]), str(ready)])
    try:
        for _ in range(100):
            if ready.exists():
                break
            time.sleep(0.1)
        assert ready.exists()
        assert JL.sweep(paths["lock"], paths["mutex"]) == "busy"
        assert JL.status(paths["lock"], paths["mutex"])["mutex_held"] is True
        assert JL.pid_alive(p.pid) is True
    finally:
        p.kill()
        p.wait()
    assert JL.pid_alive(p.pid) is False
    assert JL.status(paths["lock"], paths["mutex"])["mutex_held"] is False  # 死ねば OS が外す
    with _hold(paths, wait=False):
        pass


def test_pid_alive_unknown_pid():
    assert JL.pid_alive(os.getpid()) is True and JL.pid_alive(None) is False and JL.pid_alive(0) is False


def test_status_reads_only(paths):
    _json_lock(paths)
    before = paths["lock"].read_bytes()
    s = JL.status(paths["lock"], paths["mutex"], alive=lambda p: False)
    assert s["lock"] == "json" and s["pid_alive"] is False and s["child_alive"] is False and s["mutex_held"] is False
    assert paths["lock"].read_bytes() == before


# ---- launcher の片付け(8 章 3) -------------------------------------------------------------------------------
def test_launcher_sweeps_every_5_minutes_only_when_given(tmp_path, monkeypatch):
    for k, v in {"DIR": tmp_path / "ll", "STATUS": tmp_path / "status.json", "BLOCKED": tmp_path / "blocked",
                 "BATCH_LOCK": tmp_path / "wb.lock", "LOGS": tmp_path}.items():
        monkeypatch.setattr(ll, k, v)
    t, calls = [0.0], []
    kw = dict(clock=lambda: datetime(2026, 11, 5, 18, 0, tzinfo=ll.JST), spawn=lambda *a: None, cmdlines=lambda: [],
              build_site=False, mono=lambda: t[0], port_check=lambda: False, worktree_check=lambda: [], pin_check=lambda: [])
    la = ll.Launcher(**kw)
    la.check_jvlink_stale()  # 渡されなければ何もしない(テストが本物の場所に触れない)
    la = ll.Launcher(**kw, jv_sweep=lambda: calls.append(t[0]) or "moved:jvlink.lock.stale-1")
    la.check_jvlink_stale()
    t[0] = 100.0
    la.check_jvlink_stale()
    t[0] = ll.JV_SWEEP_SEC + 1
    la.check_jvlink_stale()
    assert calls == [0.0, ll.JV_SWEEP_SEC + 1]
    assert "stale-1 へ移した" in (tmp_path / "ll" / "2026-11-05.log").read_text(encoding="utf-8")
