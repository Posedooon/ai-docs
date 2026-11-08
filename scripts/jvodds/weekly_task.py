"""Windows のタスク keiba_jv_odds_weekly(火 22:00)の入口。黒い画面を出さずに 0B41 → 0B42 の週次を続けて動かす(11/03)。

タスクからは .venv\\Scripts\\pythonw.exe scripts\\jvodds\\weekly_task.py で起こす。前は cmd.exe /c で起こしていて、取得の間ずっと
画面が開き、前の画面が後ろに回っていた。中身は前と同じ(1 つ目が失敗しても 2 つ目を動かす。出力は前と同じログへ追記)。
子は CREATE_NO_WINDOW で起こすので、子が 1 レースごとに呼ぶ 32 bit の PowerShell も画面の無いコンソールを引き継ぐ。
終了コードは失敗した最初の子のもの(全部 0 なら 0)。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
LOGS = ROOT / "logs" / "jvodds"
STEPS = [
    (["scripts/jvodds/fetch.py", "weekly"], LOGS / "odds_weekly_task.log"),
    (["scripts/jvodds/fetch_o2.py", "weekly"], LOGS / "umaren_weekly_task.log"),
]


def run_steps(steps=STEPS, run=subprocess.run) -> int:
    rc = 0
    for args, log in steps:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as out:
            r = run([PY, "-u", *args], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rc = rc or r.returncode
    return rc


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "scripts"))
    import no_window  # 子は上で CREATE_NO_WINDOW 済み。入口をそろえる(11/08、tests/test_no_window.py)
    no_window.install()
    sys.exit(run_steps())
