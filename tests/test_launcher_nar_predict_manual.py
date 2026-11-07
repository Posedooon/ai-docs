"""nar_predict をその日は止めた後、手で通した予想を launcher が DB で見つけて nar_pre・nar_bias を再開する(2026-11-07)。ネットワークなし。"""
from datetime import datetime, timedelta

import pytest

import live_launcher as ll
from keiba_ai.odds import JST


class _P:
    def __init__(self, name, args, logfile, rc=0):
        self.name, self.rc, self.pid = name, rc, 99999

    def poll(self):
        return self.rc


@pytest.fixture
def la(tmp_path, monkeypatch):
    for k, v in {"DIR": tmp_path / "ll", "STATUS": tmp_path / "status.json", "BLOCKED": tmp_path / "blocked",
                 "STOP": tmp_path / "stop", "LOGS": tmp_path, "BATCH_LOCK": tmp_path / "wb.lock",
                 "CHILD_LOCKS": [], "TRAINING_DIR": tmp_path / "training",
                 "NET_STOP_DAYS": tmp_path / "ll" / "net_stop_days.json", "NAR_NET_MARK": tmp_path / "nar_net"}.items():  # 本物の logs に書かない
        monkeypatch.setattr(ll, k, v)
    clock = {"t": datetime(2026, 11, 7, 11, 20, tzinfo=JST)}
    la = ll.Launcher(clock=lambda: clock["t"], spawn=_P, cmdlines=lambda: [], build_site=False,
                     port_check=lambda: False, worktree_check=lambda: [], pin_check=lambda: [])
    la.clock_box = clock
    return la


def _stopped_state(tmp_path):
    return ll.DayState("2026-11-07", tmp_path / "ll" / "state_2026-11-07.json",
                       {"jra_races": 36, "day_stopped": ["nar_predict"], "tries:nar_predict": 4,
                        "warnings": ["09:01 nar_predict をその日は止めた(4 回失敗した)"]})


def _names(now, st):
    return [j[0] for j in ll.due_jobs(now, st)]


def test_manual_nar_predict_resumes_nar_children(la, tmp_path, monkeypatch):
    st = _stopped_state(tmp_path)
    la.st = st
    rows = {"n": 0}
    monkeypatch.setattr(ll, "nar_ok_rows", lambda day, db=None: rows["n"])
    now = la.clock_box["t"]
    la.check_nar_predict_manual(now)
    # 予想が無い間は止めたまま。地方の子は due にならない
    assert not st.get("nar_predict_ok") and "nar_predict" in st.get("day_stopped")
    assert not {"nar_pre", "nar_bias", "nar_predict"} & set(_names(now, st))
    rows["n"] = 23
    la.check_nar_predict_manual(now + timedelta(minutes=5))  # 10 分は DB を読み直さない
    assert not st.get("nar_predict_ok")
    la.check_nar_predict_manual(now + timedelta(minutes=10))
    assert st.get("nar_predict_ok") is True and st.get("day_stopped") == []
    names = _names(now + timedelta(minutes=10), st)  # 11:30 は nar_pre(10 分刻み)と nar_bias(00/15/30/45)の刻み
    assert "nar_pre" in names and "nar_bias" in names and "nar_predict" not in names
    assert any("手で通した予想を見つけた(23 レース)" in w for w in st.get("warnings"))
    # もう一度呼んでも何もしない
    la.check_nar_predict_manual(now + timedelta(minutes=30))
    assert sum("手で通した" in w for w in st.get("warnings")) == 1


def test_manual_check_only_when_stopped(la, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(ll, "nar_ok_rows", lambda day, db=None: calls.append(day) or 23)
    now = la.clock_box["t"]
    # 止めていない(朝の試行の途中)なら DB を読まない。launcher 自身の成功が nar_predict_ok を立てる
    st = ll.DayState("2026-11-07", tmp_path / "ll" / "a.json", {"tries:nar_predict": 2})
    la.st = st
    la.check_nar_predict_manual(now)
    assert not calls and not st.get("nar_predict_ok")
    # 既に ok なら読まない
    la.st = ll.DayState("2026-11-07", tmp_path / "ll" / "b.json", {"nar_predict_ok": True, "day_stopped": ["nar_predict"]})
    la.check_nar_predict_manual(now)
    assert not calls
    # 他の子を止めた印は残す
    st3 = ll.DayState("2026-11-07", tmp_path / "ll" / "c.json", {"day_stopped": ["jra_pre", "nar_predict"]})
    la.st = st3
    la.check_nar_predict_manual(now)
    assert calls == ["2026-11-07"] and st3.get("day_stopped") == ["jra_pre"] and st3.get("nar_predict_ok") is True


def test_tick_calls_manual_check(la, tmp_path, monkeypatch):
    monkeypatch.setattr(ll, "nar_ok_rows", lambda day, db=None: 23)
    st = _stopped_state(tmp_path)
    st.save()
    la.tick()
    assert la.st.get("nar_predict_ok") is True and la.st.get("day_stopped") == []
