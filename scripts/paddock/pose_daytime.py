"""phase330 パドック段 3b の昼の回(設計 reports/phase330_paddock_speedup_design.md)。タスク keiba_paddock_day(毎日 07:45、pythonw)。

stage3b.py の looks → pose をそのまま子の処理で動かし、終わったら feat(数値。GPU の鍵は使わない)。コードと config/paddock.json は
変えない。子の処理の中だけ:
- 時間帯を DAY_WINDOW にする(config の時間帯は取得の方針も兼ねるので変えない。取得は夜の回の 0:30 からだけ)。
- 物理メモリの使える分が MIN_AVAIL_GB 未満、または data/paddock/DAY_STOP があれば止める(live の予想と画面の作り直しは 1.5GB 未満で
  待つので、その前に関節の方を外す。DAY_STOP は昼の回だけを止める。data/paddock/STOP は夜の取得まで休みにするので使わない)。
STOP・C/D の空き・確約・GPU の鍵・優先度「通常以下」は stage3b のまま。
親の順(確認役 Fable の指摘 2・3 の手当て): 中央の開催日は最後の発走 + AFTER_LAST_POST_MIN 分まで待つ(開催日の昼は live を先に。
発走時刻は待つ間も読み直す) →
夜の回のタスクが動いている間と GPU の鍵を生きた処理が持っている間は最長 LOCK_WAIT_MIN 分待つ(夜の回の数値・消す段と重ねない) →
見た目 → 関節(メモリで止まったら空くのを待って続きから、POSE_TRIES 回まで) → FEAT_UNTIL より前なら数値(夜の回の関節と重ねない)。

  <本体の pythonw> scripts/paddock/pose_daytime.py            親(タスクの入口)
  <パドックの環境> scripts/paddock/pose_daytime.py looks|pose  子
ログは logs/paddock/day_<日>.log。
"""
from __future__ import annotations

import ctypes
import os
import runpy
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import guard  # noqa: E402  stage3b.py の import と同じ物(子では sys.modules のこれを差し替える)

PY_POSE = ROOT / "tools" / "paddock_env" / ".venv" / "Scripts" / "python.exe"
STAGE3B = ROOT / "scripts" / "paddock" / "stage3b.py"
DATA = ROOT / "data" / "paddock"
OFF = DATA / "DAY_STOP"
CARD_DIR = ROOT / "data" / "today_card"
LOG_DIR = ROOT / "logs" / "paddock"
NIGHT_TASK = "keiba_paddock_3b"
DAY_WINDOW = ("07:45", "20:45")  # 夜の回(21:30〜07:30)と重ねない。数値の段を 21:30 より前に終える
FEAT_UNTIL = "21:15"
DETECT_UNTIL = "08:15"  # ここまでに発走時刻の記録も出馬表の写しも無ければ、中央の開催が無い日
POSTS_WAIT_UNTIL = "10:00"  # 出馬表の写しだけあって発走時刻がまだなら、ここまで待つ
CARD_ONLY_START = (17, 0)  # 出馬表の写しはあるのに発走時刻が読めない開催日は、この時刻から
AFTER_LAST_POST_MIN = 15
MIN_AVAIL_GB = 2.0
LOCK_WAIT_MIN = 60
POSE_TRIES = 6
MEM_WAIT_SEC = 600
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def stamp(log: Path, text: str) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        out.write(f"\n== {datetime.now():%Y-%m-%d %H:%M:%S} {text}\n".encode("utf-8"))


def avail_phys_gb() -> float:
    """live_launcher.free_memory_gb と同じ物差し(GlobalMemoryStatusEx の ullAvailPhys)。読めなければ 0 = 止める側。"""

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                              "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]

    m = MS()
    m.dwLength = ctypes.sizeof(MS)
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return 0.0
    except (AttributeError, OSError):
        return 0.0
    return m.ullAvailPhys / 2 ** 30


# ---- 子の守り・待ち・始める時刻(テストあり) -----------------------------------------------------------
def patch_guard(g, window=DAY_WINDOW, min_avail: float = MIN_AVAIL_GB, off: Path = OFF, avail=avail_phys_gb) -> None:
    """子の処理の中だけ: g.ops の時間帯を window に、g.check に物理メモリと off のファイルを足す(config のファイルは読むだけ)。"""
    orig_ops, orig_check = g.ops, g.check

    def ops(path: Path = g.CONFIG) -> dict:
        o = orig_ops(path)
        o["window"] = list(window)
        return o

    def check(cfg: dict, *a, **k) -> None:
        orig_check(cfg, *a, **k)
        if Path(off).exists():
            raise g.Stop(f"{Path(off).name} がある(昼の回だけ止める)")
        free = avail()
        if free < min_avail:
            raise g.Stop(f"昼の回: 物理メモリの使える分が {free:.1f}GB(< {min_avail}GB)。live を先にする")

    g.ops, g.check = ops, check


def lock_holder(data: Path = DATA, alive=guard.pid_alive) -> int | None:
    """GPU の鍵(guard.gpu_lock)を持っている生きた処理の pid。鍵が無い・読めない・持ち主が死んでいれば None。"""
    try:
        pid = int((Path(data) / guard.GPU_LOCK).read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return pid if alive(pid) else None


def nightly_running(task: str = NIGHT_TASK) -> bool:
    """夜の回のタスクが動いているか(Get-ScheduledTask の State。言葉は英語の列挙名)。呼べなければ動いている側(待つ)。"""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", f"(Get-ScheduledTask -TaskName '{task}').State"],
                           capture_output=True, text=True, timeout=60, creationflags=FLAGS)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return r.stdout.strip() in ("Running", "Queued")


def wait_free(data: Path = DATA, alive=guard.pid_alive, night=nightly_running, sleep=time.sleep, max_min: int = LOCK_WAIT_MIN) -> bool:
    """夜の回のタスクが動いている間と、GPU の鍵を生きた処理が持っている間は始めない。1 分おきに最長 max_min 分待ち、空けば True。"""
    for i in range(int(max_min) + 1):
        if lock_holder(data, alive) is None and not night():
            return True
        if i < int(max_min):
            sleep(60)
    return False


def start_time(day: str, posts_fn, card_fn, now_fn, sleep=time.sleep, off: Path | None = None, note=None) -> datetime | None:
    """関節を始めてよい時刻まで待って、その時刻を返す(off のファイルが置かれたら None)。中央の開催日(発走時刻の記録か出馬表の
    写しがある日)は最後の発走 + AFTER_LAST_POST_MIN 分。発走時刻は朝の予想とともに 07:30〜07:45 ごろに書かれるので、待つ間も
    5 分おきに読み直し、後から増えたら始める時刻を後ろへずらす。DETECT_UNTIL までにどちらも無ければ開催の無い日として今。
    写しだけあって発走時刻が POSTS_WAIT_UNTIL までに読めなければ CARD_ONLY_START から(開催日の昼に回さない側)。
    note(st) は始める時刻を決めた・ずらしたときに呼ぶ(ログ)。"""
    told = None
    while True:
        now = now_fn()
        if off is not None and Path(off).exists():
            return None
        posts = posts_fn(day) or {}
        card = card_fn(day)
        hhmm = now.strftime("%H:%M")
        if posts:
            st = max(posts.values()) + timedelta(minutes=AFTER_LAST_POST_MIN)
        elif card and hhmm >= POSTS_WAIT_UNTIL:
            st = now.replace(hour=CARD_ONLY_START[0], minute=CARD_ONLY_START[1], second=0, microsecond=0)
        elif not card and hhmm >= DETECT_UNTIL:
            return now
        else:
            sleep(300)
            continue
        if now >= st:
            return now
        if note is not None and st != told:
            note(st)
            told = st
        sleep(min(300.0, max(1.0, (st - now).total_seconds())))


# ---- 親と子 ---------------------------------------------------------------------------------------
def in_day_window(now: datetime | None = None) -> bool:
    return guard.in_window(now or datetime.now(), list(DAY_WINDOW))


def run_child(log: Path, args: list[str]) -> int:
    stamp(log, f"{Path(args[2]).name} {' '.join(args[3:])}")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}  # 出力の文字だけ(計算には効かない)
    with log.open("ab") as out:
        r = subprocess.run(args, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=FLAGS, env=env)
    stamp(log, f"終わり 終了コード {r.returncode}")
    return r.returncode


def parent(sleep=time.sleep) -> int:
    import late_odds as lo  # 発走時刻(読むだけ。jra_live の手元の記録)

    log = LOG_DIR / f"day_{datetime.now():%Y-%m-%d}.log"
    day = f"{datetime.now():%Y-%m-%d}"
    if OFF.exists():
        stamp(log, f"{OFF.name} があるので今日は始めない")
        return 0
    st = start_time(day, lo.jra_posts, lambda d: (CARD_DIR / f"card_{d}.json").exists(), lambda: datetime.now().astimezone(), sleep,
                    off=OFF, note=lambda t: stamp(log, f"中央の開催日なので、最後の発走の後の {t:%H:%M} から始める(それまでは live を先にする)"))
    if st is None:
        stamp(log, f"{OFF.name} があるので今日は始めない")
        return 0
    if not wait_free(sleep=sleep):
        stamp(log, f"夜の回か GPU の鍵(pid {lock_holder()})が {LOCK_WAIT_MIN} 分空かない。今日は始めない")
        return 0
    if not in_day_window():
        stamp(log, f"時間帯 {DAY_WINDOW[0]}〜{DAY_WINDOW[1]} の外なので始めない")
        return 0
    stamp(log, f"昼の回の始め(時間帯 {DAY_WINDOW[0]}〜{DAY_WINDOW[1]} はこの処理の中だけ。物理メモリの使える分 {MIN_AVAIL_GB}GB 未満・"
               f"{OFF.name} で止める)")
    me = str(Path(__file__).resolve())
    run_child(log, [str(PY_POSE), "-u", me, "looks"])
    for _ in range(POSE_TRIES):
        if OFF.exists() or not in_day_window():
            break
        if avail_phys_gb() < MIN_AVAIL_GB:
            stamp(log, f"物理メモリの使える分が {MIN_AVAIL_GB}GB 未満なので {MEM_WAIT_SEC // 60} 分待つ")
            sleep(MEM_WAIT_SEC)
            continue
        t0 = time.monotonic()
        run_child(log, [str(PY_POSE), "-u", me, "pose"])
        if time.monotonic() - t0 < 180 and avail_phys_gb() >= MIN_AVAIL_GB:
            break  # すぐ戻った = 関節を出す動画が無いか、メモリ以外の守りで止まった
    if OFF.exists():
        stamp(log, f"{OFF.name} があるので数値は夜の回に回す")
    elif f"{datetime.now():%H:%M}" >= FEAT_UNTIL:
        stamp(log, f"{FEAT_UNTIL} を過ぎたので数値は夜の回に回す(夜の回の関節と重ねない)")
    else:
        run_child(log, [str(PY_POSE), "-u", str(STAGE3B), "feat"])  # 数値(時間帯は見ない・GPU の鍵は使わない)
    stamp(log, "昼の回の終わり")
    return 0


def child(step: str) -> None:
    patch_guard(guard)
    sys.argv = [str(STAGE3B), step]
    runpy.run_path(str(STAGE3B), run_name="__main__")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        import no_window  # 画面なし(pythonw)のこのプロセスから起こす子に黒い画面を出さない
        no_window.install()
        sys.exit(parent())
    if sys.argv[1] in ("looks", "pose"):
        child(sys.argv[1])
    else:
        sys.exit(2)
