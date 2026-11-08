"""Windows のタスク keiba_paddock_3b(毎晩 21:30、火曜の夜だけ水曜 01:00)の入口(設計 reports/phase201_stage3b_design.md 3 章)。

  .venv\\Scripts\\pythonw.exe scripts\\paddock\\nightly3b.py --auto-login

流れ: 関節の推定を子で起こす(GPU の lock、時間帯を見る)→ 0:30 まで待って取得(毎晩 0:10 ごろの期限切れの後。直近 24 時間で
2,000 本)→ 関節の子を待つ → 時間帯が 30 分以上残り、関節の済んでいない動画があればもう一度関節 → 数値 → 済んだ動画を消す段。
取得を休む晩: 数値まで済んでいない動画が 4,000 本を超える・FETCH_STOP か STOP がある・途中の入り直しが 2 晩続いた(続いたら
FETCH_STOP を立てて止め、ユーザーに聞く)。ログは logs/paddock/nightly3b.log。--auto-login は取得に渡すだけ。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import guard  # noqa: E402

PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
PY_POSE = str(ROOT / "tools" / "paddock_env" / ".venv" / "Scripts" / "python.exe")
TARGETS = "reports/phase201_logs/targets_3b.json"
DATA = ROOT / "data" / "paddock"
LOG = ROOT / "logs" / "paddock" / "nightly3b.log"
FETCH_AFTER = "00:30"
CAP = 2000
MAX_BACKLOG = 4000
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def stamp(log: Path, text: str) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        out.write(f"\n== {datetime.now():%Y-%m-%d %H:%M:%S} {text}\n".encode("utf-8"))


def run(args: list[str], log: Path = LOG) -> int:
    stamp(log, " ".join(args[2:]))
    with log.open("ab") as out:
        r = subprocess.run(args, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=FLAGS)
    stamp(log, f"終わり 終了コード {r.returncode}")
    return r.returncode


def start(args: list[str], log: Path = LOG) -> subprocess.Popen:
    stamp(log, "(子)" + " ".join(args[2:]))
    out = log.open("ab")
    return subprocess.Popen(args, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=FLAGS)


def relogin_two_nights(runs: Path, name: str = "targets_3b.json") -> bool:
    """段 3b の取得の直近 2 回が、どちらも途中で入り直したか(0:30 から取るので毎晩の期限切れでは入り直さない)。"""
    if not runs.exists():
        return False
    rows = [json.loads(x) for x in runs.read_text(encoding="utf-8").splitlines() if x.strip()]
    mine = [r for r in rows if r.get("targets") == name]
    return len(mine) >= 2 and all(r.get("relogins") for r in mine[-2:])


def next_time(now: datetime, hhmm: str) -> datetime:
    t = datetime.combine(now.date(), datetime.strptime(hhmm, "%H:%M").time())
    return t if t >= now else t + timedelta(days=1)


def fetch_hold_reason(data: Path, backlog: int) -> str | None:
    if (data / "FETCH_STOP").exists():
        return "FETCH_STOP がある"
    if (data / "STOP").exists():
        return "STOP がある"
    if relogin_two_nights(data / "runs.jsonl"):
        return "途中の入り直しが 2 晩続いた"
    if backlog > MAX_BACKLOG:
        return f"数値まで済んでいない動画が {backlog} 本(> {MAX_BACKLOG})"
    return None


def backlog() -> int:
    r = subprocess.run([PY, "scripts/paddock/stage3b.py", "backlog"], cwd=ROOT, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, creationflags=FLAGS)
    try:
        return int(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return MAX_BACKLOG + 1  # 数えられなければ取らない側


def main(argv: list[str]) -> int:
    ops = guard.ops()
    if not (ROOT / TARGETS).exists():
        stamp(LOG, f"{TARGETS} が無いので何もしない")
        return 0
    pose = start([PY_POSE, "-u", "scripts/paddock/stage3b.py", "pose"])
    until = next_time(datetime.now(), FETCH_AFTER)
    while datetime.now() < until and guard.in_window(datetime.now(), ops["window"]) and not (DATA / "STOP").exists():
        if until - datetime.now() > timedelta(hours=4):  # 0:30 を過ぎて起きた(水曜 01:00 の回)
            break
        time.sleep(60)
    why = fetch_hold_reason(DATA, backlog())
    if why == "途中の入り直しが 2 晩続いた":
        sys.path.insert(0, str(ROOT / "src"))
        from paddock import fetch

        fetch.hold_fetch(DATA, f"段 3b: {why}(ユーザーに聞く)")
    if why:
        stamp(LOG, f"今夜は取得しない: {why}")
    elif guard.in_window(datetime.now(), ops["window"]):
        run([PY, "-u", "scripts/paddock/fetch.py", "fetch", "--targets", TARGETS, "--cap", str(CAP),
             *(["--auto-login"] if "--auto-login" in argv else [])])
    pose.wait()
    stamp(LOG, f"関節の子 終了コード {pose.returncode}")
    if guard.minutes_left(datetime.now(), ops["window"]) > 30 and backlog() > 0:
        run([PY_POSE, "-u", "scripts/paddock/stage3b.py", "pose"])
    run([PY_POSE, "-u", "scripts/paddock/stage3b.py", "feat"])
    run([PY, "-u", "scripts/paddock/stage3b.py", "prune"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
