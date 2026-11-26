"""Windows のタスク keiba_paddock_3b(毎晩 21:30、火曜の夜だけ水曜 01:00)の入口(設計 reports/phase201_stage3b_design.md 3 章)。

  .venv\\Scripts\\pythonw.exe scripts\\paddock\\nightly3b.py --auto-login

流れ: GPU の段を裏で順に起こす(見た目 = 前の晩までに関節が済んだ動画の分、spec の looks のときだけ → 関節の推定。どちらも
GPU の lock と時間帯を見る)→ 0:30 まで待って取得(毎晩 0:10 ごろの期限切れの後。直近 24 時間で 4,000 本、phase330)→ GPU の段を待つ →
時間帯が 30 分以上残り、済んでいない動画があればもう一度 GPU の段 → 数値 → 済んだ動画を消す段。
取得を休む晩: 数値(見た目を使うならその行も)まで済んでいない動画が 4,000 本を超える・FETCH_STOP か STOP がある・途中の
入り直しが 2 晩続いた(続いたら FETCH_STOP を立てて止め、ユーザーに聞く)。ログは logs/paddock/nightly3b.log。
500・502・503・504 だけで止まった晩は印が立たないので、次の晩はそのまま取る(3 晩続けば取得の側が FETCH_STOP を立てる。
残った fetch.lock も持ち主が死んでいれば取得の側が移す。phase250 R9)。
--auto-login は取得に渡すだけ。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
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
CAP = 4000  # phase330(11/22 夜 ユーザー「A でやろーぜ」): 2,000 → 4,000。config の cap_per_24h 4,000(11/06 に許した上限)の中
MAX_BACKLOG = 4000
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GPU_STEPS = ("looks", "pose")  # 見た目を先に(前の晩に関節が済んだ動画を、消す段の前に見た目まで済ませる)


def open_log(log: Path):
    """ログを末尾にだけ書ける形で開く(設計 reports/phase201_stage3b_log_design.md)。

    "ab" は Windows では末尾へ移るのを Python の中だけで行うので、子に渡すと子は自分の位置から書き、裏の段と取得が
    同じログに書く間に足した区切りの行を上から書いて消していた。FILE_APPEND_DATA だけで開くと、子に引き継いでも
    誰の書き込みも末尾に足される。開けないとき(Windows でない・作れない)は今までの "ab" で続ける(夜の回は止めない)。
    """
    log.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        try:
            import ctypes
            import msvcrt
            from ctypes import wintypes

            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateFileW.restype = wintypes.HANDLE
            k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            # FILE_APPEND_DATA | SYNCHRONIZE、読み・書き・消すの共有、OPEN_ALWAYS、FILE_ATTRIBUTE_NORMAL
            h = k.CreateFileW(str(log), 0x0004 | 0x00100000, 0x1 | 0x2 | 0x4, None, 4, 0x80, None)
            if h and h != wintypes.HANDLE(-1).value:
                try:
                    return os.fdopen(msvcrt.open_osfhandle(h, 0), "wb", buffering=0)
                except (OSError, ValueError):
                    k.CloseHandle(h)
        except (OSError, AttributeError, ValueError):
            pass
    return log.open("ab")


def stamp(log: Path, text: str) -> None:
    with open_log(log) as out:
        out.write(f"\n== {datetime.now():%Y-%m-%d %H:%M:%S} {text}\n".encode("utf-8"))


def run(args: list[str], log: Path = LOG) -> int:
    stamp(log, " ".join(args[2:]))
    with open_log(log) as out:
        r = subprocess.run(args, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=FLAGS)
    stamp(log, f"終わり 終了コード {r.returncode}")
    return r.returncode


def gpu_round(runner=None) -> None:
    """GPU の段を 1 つずつ順に(lock は各段が取る。2 つが同時に GPU を使うことはない)。"""
    runner = runner or run
    for step in GPU_STEPS:
        runner([PY_POSE, "-u", "scripts/paddock/stage3b.py", step])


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
    gpu = threading.Thread(target=gpu_round)
    gpu.start()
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
    gpu.join()
    stamp(LOG, "GPU の段(見た目 → 関節)の 1 回目が終わった")
    if guard.minutes_left(datetime.now(), ops["window"]) > 30 and backlog() > 0:
        gpu_round()
    run([PY_POSE, "-u", "scripts/paddock/stage3b.py", "feat"])
    run([PY, "-u", "scripts/paddock/stage3b.py", "prune"])
    return 0


if __name__ == "__main__":
    import no_window  # 画面なし(pythonw)のこのプロセスから起こす子に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main(sys.argv[1:]))
