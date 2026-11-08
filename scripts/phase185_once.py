"""phase185 の試しを当日 1 回だけ自動で起こす包み(2026-11-08、ユーザー「自動で起動するようにして」)。

タスク keiba_phase185_once(当日 08:30 に 1 回、終わったら消える)から呼ぶ。中身は設計 reports/phase185_rt_odds_probe_design.md の
手順そのもの: plan → stage0(0B31 が lock などで呼べなかったときだけ 10 分おきに 3 回まで)→ run(昼の窓まで待つ)→ report。
守り(段 0 の時刻・上限・STOP・lock・失敗の扱い)は phase185_rt_probe.py 側にあり、ここでは足さない。
記録: reports/phase185_logs/auto_<日>.log(子の出力をそのまま)。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

PY = ROOT / ".venv" / "Scripts" / "python.exe"
PROBE = ROOT / "scripts" / "phase185_rt_probe.py"
LOGS = ROOT / "reports" / "phase185_logs"
STAGE0_TRIES, STAGE0_WAIT_SEC = 3, 600


def step(cmd: str, day: str, log, run=subprocess.run) -> int:
    log.write(f"\n== {cmd} {datetime.now().isoformat(timespec='seconds')}\n")
    log.flush()
    r = run([str(PY), str(PROBE), cmd, "--date", day], cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT)
    log.write(f"== {cmd} rc={r.returncode}\n")
    log.flush()
    return r.returncode


def stage0_done(day: str) -> bool:
    """0B31 の段 0 の行があるか(JRA は stage0 の中で 3 回まで面倒を見る)。"""
    p = LOGS / f"calls_{day}.jsonl"
    if not p.exists():
        return False
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("stage") == "0" and r.get("source") == "0B31":
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--dry", action="store_true", help="呼ぶ物を書くだけ")
    a = ap.parse_args(argv)
    LOGS.mkdir(parents=True, exist_ok=True)
    if a.dry:
        print(PY, PROBE, "plan/stage0/run/report", a.date, "->", LOGS / f"auto_{a.date}.log")
        return 0
    with open(LOGS / f"auto_{a.date}.log", "a", encoding="utf-8") as log:
        if step("plan", a.date, log) != 0:
            return 1
        for i in range(STAGE0_TRIES):
            step("stage0", a.date, log)
            if stage0_done(a.date) or i == STAGE0_TRIES - 1:
                break
            time.sleep(STAGE0_WAIT_SEC)
        rc = step("run", a.date, log)
        step("report", a.date, log)
        return rc


if __name__ == "__main__":
    import no_window  # 子の python.exe に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main())
