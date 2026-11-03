import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import nightly  # noqa: E402


class Done:
    def __init__(self, rc):
        self.returncode = rc


def test_runs_all_steps_in_order_even_after_a_stop(tmp_path):
    calls = []

    def run(args, **kw):
        calls.append(args[2:4])
        assert kw["stdin"] is subprocess.DEVNULL
        return Done(1 if args[3] == "fetch" else 0)  # 取得が止まっても関節と数値は動かす

    log = tmp_path / "n.log"
    rc = nightly.run_steps(run=run, log=log)
    assert calls == [["scripts/paddock/fetch.py", "fetch"], ["scripts/paddock/features.py", "pose"],
                     ["scripts/paddock/features.py", "feat"]]
    assert rc == 1
    assert log.read_text(encoding="utf-8").count("== 終わり") == 3


def test_steps_use_both_environments():
    assert nightly.STEPS[0][0].endswith(str(Path(".venv") / "Scripts" / "python.exe"))
    assert "paddock_env" in nightly.STEPS[1][0] and "paddock_env" in nightly.STEPS[2][0]
