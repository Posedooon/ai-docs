"""Windows のタスク keiba_jv_race_weekly(月 21:00)・keiba_jv_race_trial(11/04 01:30 の 1 回)の入口(phase200 設計 A4)。

タスクからは .venv\\Scripts\\pythonw.exe scripts\\phase200_task.py で起こす(黒い画面を出さない。scripts/jvodds/weekly_task.py と同じ作り)。
中身は scripts/phase200_race_update.py。時間割の外でなければ更新の側が始めずに終わる。出力は logs/jvrace/race_weekly_task.log に追記。
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
LOG = ROOT / "logs" / "jvrace" / "race_weekly_task.log"


def main(run=subprocess.run) -> int:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("ab") as out:
        out.write(f"\n=== {datetime.now().isoformat(timespec='seconds')} phase200_task\n".encode("utf-8"))
        out.flush()
        r = run([PY, "-u", "scripts/phase200_race_update.py"], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env={**os.environ, "PYTHONIOENCODING": "utf-8"})  # ログを UTF-8 にそろえる
    return r.returncode


if __name__ == "__main__":
    import no_window  # 子は上で CREATE_NO_WINDOW 済み。入口をそろえる(11/08、tests/test_no_window.py)
    no_window.install()
    sys.exit(main())
