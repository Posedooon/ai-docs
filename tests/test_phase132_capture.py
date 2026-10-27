"""phase132 O-1a・O-1b・O-1c・O-2: T3 の記録の欠けを減らす変更。合成の DB と偽の時計だけ(ネットワークなし)。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from oddscap import capture, db, modules, state  # noqa: E402

JST = timezone(timedelta(hours=9))
DAY = "2099-01-03"


class Clock:
    def __init__(self, t):
        self.t = t

    def sleep(self, s):
        self.t += timedelta(seconds=s)

    def ts(self):
        return self.t.timestamp()


@pytest.fixture
def cap_env(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "LOGS", tmp_path / "logs")
    conn = db.connect(tmp_path / "odds.db")
    clk = Clock(datetime(2099, 1, 3, 9, 0, tzinfo=JST))
    jl = tmp_path / "jl"
    jl.mkdir()
    monkeypatch.setattr(capture, "JRA_LIVE_LOGS", jl)
    monkeypatch.setattr(capture, "worktree_summary", lambda: None)
    cap = capture.Capture(conn, DAY, "ua", sleep=clk.sleep, clock=clk.ts, mono=clk.ts, session=object())
    cap.start = lambda: None
    calls = []
    cap.capture_one = lambda item: calls.append((item["race_id"], item.get("post_source"), clk.t.strftime("%H:%M")))
    return conn, clk, jl, cap, calls


def _morning(conn, rid, post, status="ok"):
    conn.execute("INSERT INTO morning_predictions (race_id, predicted_at, as_of, post_time, status, recompute_ok) VALUES (?,?,?,?,?,?)",
                 (rid, "2099-01-03T07:00:00.000+09:00", DAY, post, status, "true" if status == "ok" else None))


def test_o1a_failed_morning_still_captured_with_jra_live_post(cap_env):
    conn, clk, jl, cap, calls = cap_env
    _morning(conn, "R1", "2099-01-03T10:00:00+09:00")
    _morning(conn, "R2", None, status="failed")  # netkeiba の失敗で朝の予想が無い(10/17 の形)
    _morning(conn, "R3", None, status="failed")  # 発走時刻がどこにも無い
    # jra_live の朝の版が後で書いた発走時刻(R2 は R1 より前)。最初は無く、9:30 に現れる
    s = cap.sleep

    def sleep_and_write(sec):
        s(sec)
        if clk.t >= datetime(2099, 1, 3, 9, 30, tzinfo=JST) and not (jl / f"{DAY}.jsonl").exists():
            (jl / f"{DAY}.jsonl").write_text(json.dumps({"race_id": "R2", "post_time": "2099-01-03T09:55:00+09:00"}) + "\n", encoding="utf-8")
    cap.sleep = sleep_and_write
    summary = cap.run()
    assert calls == [("R2", "jra_live", "09:45"), ("R1", None, "09:50")]  # 後で分かった R2 が前に入る
    assert summary["captured"] == 2 and summary["without_prediction"] == 1
    row = conn.execute("SELECT capture_status, capture_reason FROM odds_capture_runs WHERE race_id='R3'").fetchone()
    assert row == ("not_attempted", "no_prediction")  # 17:00 まで分からなければ欠けとして記録
    assert clk.t.hour == 17


def test_o1b_auto_pause_and_single_resume(cap_env, monkeypatch):
    conn, clk, jl, cap, calls = cap_env
    _morning(conn, "R1", "2099-01-03T10:00:00+09:00")
    _morning(conn, "R2", "2099-01-03T11:00:00+09:00")
    stop = {"v": "failure_streak:transient"}

    def ensure(c, d, h):
        return stop["v"]

    def resume(c, d, h, note):
        state.add_event(c, d, "resume", {"note": note}, h)
        stop["v"] = None
        return "再開しました"
    monkeypatch.setattr(state, "ensure_stop_file", ensure)
    monkeypatch.setattr(state, "resume_after_failure", resume)
    summary = cap.run()
    assert summary["auto_resumed"] and len(state.events(conn, DAY, "auto_pause")) == 1
    # R1 は 30 分の休止で窓を過ぎて late、R2 は取れる
    assert [c[0] for c in calls] == ["R2"]
    assert conn.execute("SELECT capture_reason FROM odds_capture_runs WHERE race_id='R1'").fetchone()[0] in ("late", "resume_late")
    # 2 回目の連続の失敗では休止しない(再開は 1 日 1 回)
    stop["v"] = "failure_streak:transient"
    _morning(conn, "R3", "2099-01-03T12:00:00+09:00")
    cap2 = capture.Capture(conn, DAY, "ua", sleep=clk.sleep, clock=clk.ts, mono=clk.ts, session=object())
    cap2.start = lambda: None
    s2 = cap2.run()
    assert s2["stopped"] == "failure_streak:transient" and len(state.events(conn, DAY, "auto_pause")) == 1


def test_o1c_blocking_changes_only_for_predict_freeze_and_t3_code():
    baseline = {"modules": {"keiba_ai.model": {"file": "src/keiba_ai/model.py"}}}
    ch = {"dirty": ["config/nar_plan_trial.json", "src/keiba_ai/user_bets.py", "tests/fixtures/regression/x.html",
                    "config/model_v2.json", "src/keiba_ai/model.py", "scripts/oddscap/capture.py", "reports/model_freeze.json",
                    "config/track_bias_live.json"],
          "dirty_other": [], "unknown": []}
    block = modules.blocking_changes(ch, baseline)
    assert set(block) == {"config/model_v2.json", "src/keiba_ai/model.py", "scripts/oddscap/capture.py", "reports/model_freeze.json",
                          "config/track_bias_live.json"}  # 予測が読み込む・凍結(main・display)・T3 自身
    assert "config/nar_plan_trial.json" not in block and "src/keiba_ai/user_bets.py" not in block


def test_o2_exit_code_when_stopped(tmp_path, monkeypatch):
    import odds_capture as oc
    monkeypatch.setattr(oc, "LOG", tmp_path / "odds_capture.log")
    monkeypatch.setattr(oc, "LOCK", tmp_path / "odds_capture.lock")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "keiba_odds.db")
    monkeypatch.setattr(oc, "start_refusal", lambda *a: None)

    class FakeCap:
        def __init__(self, *a, **k):
            pass

        def run(self, before_plan=None):
            return {"stopped": FakeCap.stopped}
    monkeypatch.setattr(capture, "Capture", FakeCap)
    import keiba_ai.cli as cli
    monkeypatch.setattr(cli, "build_default_fetcher", lambda **k: None)
    FakeCap.stopped = "failure_streak:transient"
    assert oc.main(["run"]) == oc.EXIT_STOPPED == 4
    FakeCap.stopped = None
    assert oc.main(["run"]) == 0
