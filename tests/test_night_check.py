"""phase249 夜の点検(scripts/night_check.py)。子のプロセスは差し込み(本物の pytest・pin_guard は起こさない)。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import night_check  # noqa: E402

PASS = "....\n2526 passed, 3 skipped in 84.12s (0:01:24)\n"
FAIL = ("..F.E\n=========================== short test summary info ============================\n"
        "FAILED tests/test_a.py::test_x - AssertionError: 1 != 2\n"
        "ERROR tests/test_b.py::test_y - FileNotFoundError\n"
        "======= 1 failed, 2524 passed, 1 error in 85.00s =======\n")


def test_parse_pytest():
    assert night_check.parse_pytest(PASS) == {"passed": 2526, "failed": 0, "errors": 0, "skipped": 3, "names": []}
    r = night_check.parse_pytest(FAIL)
    assert (r["failed"], r["errors"], r["passed"]) == (1, 1, 2524)
    assert r["names"] == ["tests/test_a.py::test_x", "tests/test_b.py::test_y"]
    assert night_check.parse_pytest("")["passed"] == 0


def test_judge():
    ok = {"rc": 0, "failed": 0, "errors": 0}
    assert night_check.judge(ok, {"rc": 0}) is True
    assert night_check.judge(ok, {"rc": 1}) is False
    assert night_check.judge({"rc": None}, {"rc": 0}) is False  # 時間切れ
    assert night_check.judge({"rc": 1, "failed": 0, "errors": 0}, {"rc": 0}) is False  # 集めの失敗など
    flaky = {"rc": 1, "failed": 1, "errors": 0, "rerun": {"rc": 0}, "flaky": ["t::x"]}
    assert night_check.judge(flaky, {"rc": 0}) is True
    assert night_check.judge(flaky, {"rc": 1}) is False
    assert night_check.judge({**flaky, "rerun": {"rc": 1}, "flaky": []}, {"rc": 0}) is False


def test_rerun_only_failed_names(monkeypatch):
    seen = []

    def fake_run(cmd, timeout):
        seen.append(cmd)
        return 0, "2 passed in 1.00s\n", 1.0

    monkeypatch.setattr(night_check, "run", fake_run)
    t = {"rc": 1, **night_check.parse_pytest(FAIL)}
    night_check.rerun_failed("py", t)
    assert seen[0][-2:] == ["tests/test_a.py::test_x", "tests/test_b.py::test_y"]
    assert t["flaky"] == ["tests/test_a.py::test_x", "tests/test_b.py::test_y"] and t["rerun"]["rc"] == 0
    seen.clear()
    t = {"rc": 2, "failed": 0, "errors": 0, "names": []}  # 集めの失敗は名前が無い → もう 1 回はしない
    night_check.rerun_failed("py", t)
    assert seen == [] and "rerun" not in t


def test_main_writes_day_and_latest(tmp_path, monkeypatch):
    calls = []

    def fake_run(cmd, timeout):
        calls.append(cmd)
        if "pytest" in cmd:
            return (1, FAIL, 85.0) if len(calls) == 1 else (1, "1 failed, 1 passed in 1.00s\n", 1.0)
        return 0, "pin_guard: ok\n", 1.0

    monkeypatch.setattr(night_check, "run", fake_run)
    monkeypatch.setattr(night_check, "OUT", tmp_path / "nc")
    assert night_check.main(["x"]) == 1
    latest = json.loads((tmp_path / "nc" / "latest.json").read_text(encoding="utf-8"))
    assert latest["ok"] is False and latest["tests"]["failed"] == 1 and latest["pin"]["rc"] == 0
    day = tmp_path / "nc" / f"{latest['date']}.json"
    assert json.loads(day.read_text(encoding="utf-8")) == latest
    assert (tmp_path / "nc" / f"{latest['date']}.log").read_text(encoding="utf-8").count("==") >= 2
    assert latest["tests"]["rerun"]["failed"] == 1 and "flaky" not in latest["tests"]
    assert calls[0][1:] == ["-m", "pytest", "-q", "-p", "no:cacheprovider"]
    assert calls[1][-2:] == ["tests/test_a.py::test_x", "tests/test_b.py::test_y"]
    assert calls[2][1:] == ["scripts/pin_guard.py", "check"]
