"""phase197 段 2 の最初の試し(設計 D5): JV-Link 蓄積系 RACE option 1 を CountOnly で 1 回(件数だけ、読まない)。

使い方(実行の直前にユーザーの明示の承認が要る。11/03 承認「1,2許可」):
  uv run python scripts/phase197_race_probe.py [--fromtime 20261004000000]

守り: TARGET(TFJV.EXE)が動いていれば始めない・火 21:30〜水 01:00(時系列オッズの週次)と土日の 09:00〜17:30 は始めない・
JV-Link の lock(0B41・0B42・調教と共有)・調教の枠の直後は待つ。JV-Link の設定は変えない(保存先は読むだけで記録)。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from jvhist.fetch import race_day_noon  # noqa: E402
from jvodds.fetch import PS32, Lock, wait_for_training_slot  # noqa: E402
from phase197_build_jv_db import target_running  # noqa: E402

RACE_PS = ROOT / "scripts" / "jvhist" / "fetch_race.ps1"
PROPS_PS = ROOT / "scripts" / "phase197_jv_props.ps1"
LOG = ROOT / "reports" / "phase197_logs"


def weekly_window(now: datetime) -> bool:
    """火 21:30〜水 01:00(時系列オッズの週次のタスク)。"""
    h = now.hour + now.minute / 60
    return (now.weekday() == 1 and h >= 21.5) or (now.weekday() == 2 and h < 1)


def ps(script: Path, *args: str, timeout: int = 600) -> None:
    subprocess.run([PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                   capture_output=True, timeout=timeout)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fromtime", default="20261004000000", help="提供された時刻の始まり(TARGET の手元の最後の日の後)")
    a = ap.parse_args(argv)
    now = datetime.now()
    if weekly_window(now) or race_day_noon(now):
        raise SystemExit("時系列オッズの週次(火 21:30〜水 01:00)か開催日の昼なので始めない")
    if target_running() is not False:
        raise SystemExit("TARGET(TFJV.EXE)が動いている、または確かめられない")
    stamp = now.strftime("%Y%m%d%H%M%S")
    LOG.mkdir(parents=True, exist_ok=True)
    race_sum, props_sum = LOG / f"probe_race_{stamp}.json", LOG / f"probe_props_{stamp}.json"
    with Lock():
        waited = wait_for_training_slot()
        ps(RACE_PS, "-FromTime", a.fromtime, "-RawPath", str(LOG / f"probe_unused_{stamp}.txt"), "-SummaryPath", str(race_sum),
           "-Option", "1", "-CountOnly")
        ps(PROPS_PS, "-SummaryPath", str(props_sum), timeout=120)
    out = {"waited_sec": waited,
           "race": json.loads(race_sum.read_text(encoding="utf-8-sig")) if race_sum.exists() else "summary が無い",
           "props": json.loads(props_sum.read_text(encoding="utf-8-sig")) if props_sum.exists() else "summary が無い"}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
