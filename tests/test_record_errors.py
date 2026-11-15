"""記録の書き込みの失敗を数える(scripts/record_errors.py、2026-11-03 の夜間の点検)と、launcher の警告・固定の毎時の点検。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import live_launcher as ll
import record_errors as re_
import site_nar

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 7, 12, 0, tzinfo=JST)


def test_counts_only_today_and_once_per_race(tmp_path):
    assert re_.note("平場の影", "r1", "2026-11-07", ValueError("x"), tmp_path, NOW)
    assert not re_.note("平場の影", "r1", "2026-11-07", ValueError("x"), tmp_path, NOW)  # 同じレースは 1 回
    assert not re_.note("平場の影", "r0", "2026-11-01", ValueError("x"), tmp_path, NOW)  # ほかの日のレースは数えない
    re_.note("中央の印", "r2", "2026-11-07", KeyError("k"), tmp_path, NOW)
    c = re_.counts("2026-11-07", tmp_path)
    assert c["平場の影"]["n"] == 1 and c["中央の印"]["n"] == 1 and "KeyError" in c["中央の印"]["last"]
    assert re_.counts("2026-11-08", tmp_path) == {}


def test_place_trial_failure_is_counted(monkeypatch):
    seen = []
    monkeypatch.setattr(site_nar, "_record_error", lambda kind, r, exc: seen.append((kind, r["race_id"], type(exc).__name__)))

    def boom(r):
        raise RuntimeError("judgement")
    monkeypatch.setattr(site_nar, "judgement", boom)
    site_nar.record_place_trial({"race_id": "x1", "race_date": "2026-11-07", "status": "ok", "horses": []})
    assert seen == [("地方の ◎ の複勝(phase183)", "x1", "RuntimeError")]
    seen.clear()
    site_nar.record_place_trial({"race_id": "x2", "race_date": "2026-11-07", "status": "ok", "post_hoc": True, "horses": []})
    assert seen == []  # 発走後に作った予想は前と同じく記録しない(数えもしない)


def test_outside_problems(tmp_path):
    stop = tmp_path / "STOP"
    assert ll.outside_problems({stop: "止まっている"}, free_gb=100.0) == []
    stop.write_text("x", encoding="utf-8")
    out = ll.outside_problems({stop: "止まっている"}, free_gb=9.5)
    assert len(out) == 2 and out[0].startswith("止まっている") and "9.5GB" in out[1]
    assert stop.exists()  # 消さない


def test_place_trial_zero_is_missing(tmp_path):
    (tmp_path / "pl").mkdir()
    (tmp_path / "pl" / "2026-11.jsonl").write_text('{"date": "2026-11-06"}\n', encoding="utf-8")
    c = ll.record_counts("2026-11-07", tmp_path / "sig", tmp_path / "sh", tmp_path / "pl")
    assert c["nar_place"] == 0
    st = ll.DayState("2026-11-07", tmp_path / "s.json", {"nar_predict_ok": True, "done:nar_pre:10:00": True})
    assert "地方の ◎ の複勝(data/place_trial)" in ll.missing_records(st, {**c, "nar": 3}, None)
    (tmp_path / "pl" / "2026-11.jsonl").write_text('{"date": "2026-11-07"}\n', encoding="utf-8")
    c2 = ll.record_counts("2026-11-07", tmp_path / "sig", tmp_path / "sh", tmp_path / "pl")
    assert c2["nar_place"] == 1 and ll.missing_records(st, {**c2, "nar": 3}, None) == []
    assert "nar_place" not in ll.record_counts("2026-11-07", tmp_path / "sig", tmp_path / "sh")  # 渡さなければ数えない


def test_write_atomic(tmp_path):
    p = tmp_path / "s.json"
    ll.write_atomic(p, '{"a": 1}')
    ll.write_atomic(p, '{"a": 2}')
    assert p.read_text(encoding="utf-8") == '{"a": 2}' and not (tmp_path / "s.json.tmp").exists()


def test_launcher_warns_and_checks_pins_hourly(tmp_path, monkeypatch):
    monkeypatch.setattr(ll, "SIGNALS_DIR", tmp_path / "sig")
    monkeypatch.setattr(ll, "SHADOW_DIR", tmp_path / "sh")
    monkeypatch.setattr(ll, "SHADOW_FIXED", tmp_path / "fixed.json")
    monkeypatch.setattr(ll, "NAR_DB", tmp_path / "no_nar.db")
    monkeypatch.setattr(ll, "LOGS", tmp_path)
    monkeypatch.setattr(ll, "DIR", tmp_path / "ll")  # 警告の行を本物の logs/live_launcher/<日>.log に書かない
    monkeypatch.setattr(ll, "record_error_counts", lambda day: {"平場の影": {"n": 2, "last": "11:50 r9: ValueError: x"}})
    calls = []
    la = ll.Launcher(clock=lambda: NOW, spawn=None, cmdlines=lambda: None, build_site=False, port_check=lambda: False,
                     worktree_check=lambda: [], pin_check=lambda: calls.append(1) or [])
    la.st = ll.DayState("2026-11-07", tmp_path / "s.json", {})
    la.check_records(NOW)
    assert any(w.startswith(ll.RECORD_ERR_WARN) and "平場の影 2 レース" in w for w in la.warnings)
    la.check_pins(NOW)
    la.check_pins(NOW + timedelta(minutes=30))
    la.check_pins(NOW + timedelta(hours=1))
    assert len(calls) == 2  # 1 時間に 1 回


def test_pin_problems_reads_pin_guard_edited_after_start(tmp_path, monkeypatch):
    """pin_problems の読み直し(importlib.reload)を外すと、launcher の起動の後に pin_guard.py へ足した固定を古い一覧のまま
    「未知の固定」と数える空振り(11/15 の phase242 の表)が戻り、落ちる。"""
    import importlib.util
    import sys

    monkeypatch.setattr(sys, "dont_write_bytecode", True)  # 読み直しを pyc ではなくソースから
    src = tmp_path / "pin_guard.py"
    src.write_text("def check_lines():\n    return ['(どの点検か決まっていない): reports/x/registration.json']\n",
                   encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    spec = importlib.util.spec_from_file_location("pin_guard", src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setitem(sys.modules, "pin_guard", mod)  # 起動のときに読んだ一覧
    src.write_text("def check_lines():\n    return []\n", encoding="utf-8")  # 起動の後に一覧へ足した
    assert ll.pin_problems() == []
