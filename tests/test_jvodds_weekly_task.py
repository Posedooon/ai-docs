"""keiba_jv_odds_weekly の入口(scripts/jvodds/weekly_task.py、11/03)。"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jvodds import weekly_task  # noqa: E402


def test_runs_both_hidden_even_if_first_fails(tmp_path):
    seen = []

    def fake_run(cmd, **kw):
        seen.append((cmd, kw))
        kw["stdout"].write(b"out\n")
        return subprocess.CompletedProcess(cmd, 3 if len(seen) == 1 else 0)

    steps = [(["a.py", "weekly"], tmp_path / "x" / "a.log"), (["b.py", "weekly"], tmp_path / "b.log")]
    assert weekly_task.run_steps(steps, run=fake_run) == 3
    assert [c[2:] for c, _ in seen] == [["a.py", "weekly"], ["b.py", "weekly"]]
    assert all(kw["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0) for _, kw in seen)
    assert (tmp_path / "x" / "a.log").read_bytes() == b"out\n" and (tmp_path / "b.log").read_bytes() == b"out\n"
