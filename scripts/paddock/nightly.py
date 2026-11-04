"""Windows のタスク keiba_paddock_nightly(毎晩 21:30)の入口(phase201 段 3a、設計 reports/phase201_stage3a_design.md 3 章)。

取得 → 関節の位置 → 数値 を順に動かす(GPU の重い処理を並べない)。どの段も時間帯(config/paddock.json、21:30〜07:30)・
確約と空き・D の有無で自分で止まる(取得は直近 24 時間で 1,000 本まで、data/paddock/FETCH_STOP でも止まる)。
前の段が止まっても次の段は動かす(取れた分の関節と数値を進める)。
タスクからは .venv\\Scripts\\pythonw.exe scripts\\paddock\\nightly.py --auto-login で起こす。ログは logs/paddock/nightly.log。
--auto-login はタスクの引数だけに付ける(取得に渡し、登録の ID とパスワードで、起動のときと途中で切れたと確かめたときに
入り直す。設計 reports/phase201_autologin_design.md・phase201_nocap_design.md)。Claude は付けて動かさない。
段 3a が終わったらタスクは消す。
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
PY_POSE = str(ROOT / "tools" / "paddock_env" / ".venv" / "Scripts" / "python.exe")
TARGETS = "reports/phase201_logs/targets_3a.json"
LOG = ROOT / "logs" / "paddock" / "nightly.log"
STEPS = [
    [PY, "-u", "scripts/paddock/fetch.py", "fetch", "--targets", TARGETS],
    [PY_POSE, "-u", "scripts/paddock/features.py", "pose", "--targets", TARGETS],
    [PY_POSE, "-u", "scripts/paddock/features.py", "feat", "--targets", TARGETS],
]


def steps_for(auto_login: bool) -> list[list[str]]:
    return [STEPS[0] + ["--auto-login"], *STEPS[1:]] if auto_login else STEPS


def run_steps(steps=STEPS, run=subprocess.run, log: Path = LOG) -> int:
    rc = 0
    log.parent.mkdir(parents=True, exist_ok=True)
    for args in steps:
        with log.open("ab") as out:
            out.write(f"\n== {datetime.now():%Y-%m-%d %H:%M:%S} {' '.join(args[2:])}\n".encode("utf-8"))
            out.flush()
            r = run(args, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out.write(f"== 終わり {datetime.now():%H:%M:%S} 終了コード {r.returncode}\n".encode("utf-8"))
        rc = rc or r.returncode
    return rc


if __name__ == "__main__":
    sys.exit(run_steps(steps_for("--auto-login" in sys.argv[1:])))
