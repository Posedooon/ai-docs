"""phase203 v1: JV-Link の窓口の部品(reports/phase203_jvlink_broker_design.md 7・8 章)。

  with hold("phase200_weekly") as h:   取れるまで待つ(上限 = 時間割の deadline)。h.note_child(pid) で子の pid を書く
  python scripts/jvlink_lock.py status 読むだけ(mutex が持たれているか・lock の中身と形・pid の生死)
  python scripts/jvlink_lock.py sweep  新しい形の持ち主が死んだ残りだけを stale へ移す(live_launcher が 5 分ごとに呼ぶ)

- 新しい形の持ち主どうしは OS の排他: 消さない jvlink.mutex を開いたまま 1 バイトを msvcrt.locking で持つ(死ねば OS が外す)。
- その上で今と同じ jvlink.lock を O_EXCL で作る(旧の持ち主・読み手は今のまま「ファイルがあれば取得中」)。中身は JSON。
- 取れなければ 30 秒ごとに見て until まで待つ。過ぎたら LockBusy(奪わない)。時間割の blocked の間は取りに行かない。
- mutex を持った状態で見つけた JSON の lock は、親も子も死んでいれば .stale-<時刻> へ移す(消さない)。旧の形(テキスト・空)は触らない。
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import msvcrt
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
MUTEX = LOCK.with_name("jvlink.mutex")
POLL_SEC = 30
_HELD: dict[str, list] = {}  # 同じプロセスの再入(lock の場所 → [回数, Holder])


class LockBusy(RuntimeError):
    pass


def pid_alive(pid: int | None) -> bool:
    """OpenProcess で生死を見る(os.kill(pid, 0) は Windows では相手を止めるので使わない)。分からなければ生きている扱い。"""
    if not pid:
        return False
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER = その pid のプロセスは無い。他(拒否など)は生きている扱い
    try:
        code = ctypes.c_ulong()
        if not k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def read_lock(lock: Path = LOCK) -> tuple[str, dict | None]:
    """("none" | "json" | "legacy", 中身)。空・読めない・JSON でも pid の無い物は旧の形(触らない)。"""
    try:
        raw = lock.read_bytes()
    except FileNotFoundError:
        return "none", None
    except OSError:
        return "legacy", None
    try:
        d = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "legacy", None
    if isinstance(d, dict) and isinstance(d.get("pid"), int) and d.get("format") == "phase203":
        return "json", d
    return "legacy", None


def _dead(d: dict, alive=pid_alive) -> bool:
    return not alive(d.get("pid")) and not alive(d.get("child_pid"))


class _Mutex:
    def __init__(self, path: Path):
        self.path, self.fd = path, None

    def try_take(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT)
        try:
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            os.close(fd)
            return False
        self.fd = fd
        return True

    def release(self) -> None:
        if self.fd is None:
            return
        try:
            os.lseek(self.fd, 0, 0)
            msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(self.fd)
            self.fd = None


def _move_stale(lock: Path) -> Path:
    dst = lock.with_name(f"{lock.name}.stale-{datetime.now():%Y%m%d%H%M%S}")
    os.replace(lock, dst)
    return dst


class Holder:
    def __init__(self, lock: Path, info: dict):
        self.lock, self.info = lock, info

    def note_child(self, pid: int) -> None:
        """子(JV-Link を動かす PowerShell)の pid を書く。親だけが落ちても子が生きていれば片付けない(reviewer 1)。"""
        self.info["child_pid"] = int(pid)
        tmp = self.lock.with_name(self.lock.name + ".tmp")
        tmp.write_text(json.dumps(self.info, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.lock)


def _try_once(who: str, until: datetime, lock: Path, mutex: _Mutex, alive) -> tuple[Holder | None, str]:
    if not mutex.try_take():
        return None, "新しい形の持ち主が動いている(jvlink.mutex)"
    kind, d = read_lock(lock)
    if kind == "legacy":
        mutex.release()
        return None, "旧の形の jvlink.lock がある(旧の持ち主が動いているか前回の残り。人が確かめる)"
    if kind == "json":
        if not _dead(d, alive):
            mutex.release()
            return None, f"jvlink.lock の持ち主({d.get('who')} pid {d.get('pid')}・子 {d.get('child_pid')})が生きている"
        _move_stale(lock)
    info = {"format": "phase203", "who": who, "pid": os.getpid(), "child_pid": None,
            "started": datetime.now().isoformat(timespec="seconds"), "until": until.isoformat(timespec="seconds")}
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        mutex.release()
        return None, "jvlink.lock を作る直前に旧の持ち主が取った"
    try:
        os.write(fd, json.dumps(info, ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    return Holder(lock, info), ""


def _wait_default() -> bool:
    try:
        import jvlink_slots as S
        return bool(S.load().get("broker", {}).get("wait", True))
    except (OSError, ValueError):
        return True


@contextlib.contextmanager
def hold(who: str, until: datetime | None = None, *, lock: Path = LOCK, mutex: Path = MUTEX, wait: bool | None = None,
         now=datetime.now, sleep=time.sleep, blocked=None, alive=pid_alive):
    """JV-Link を使う間これで囲む。同じプロセスの再入は数えるだけ(reviewer 2)。"""
    key = str(lock.resolve())
    if key in _HELD:
        _HELD[key][0] += 1
        try:
            yield _HELD[key][1]
        finally:
            _HELD[key][0] -= 1
        return
    if until is None or blocked is None:
        import jvlink_slots as S
        until = until or S.deadline(now())
        blocked = blocked or S.blocked
    wait = _wait_default() if wait is None else wait
    m = _Mutex(mutex)
    while True:
        why = blocked(now())
        if why is None:
            h, why = _try_once(who, until, lock, m, alive)
            if h is not None:
                break
        else:
            why = f"時間割: {why}"
        left = (until - now()).total_seconds()
        if not wait or left <= 0:
            raise LockBusy(f"JV-Link を取れない({why})。{'待たない設定' if not wait else f'{until:%m/%d %H:%M} まで待った'}")
        sleep(min(POLL_SEC, left))
    _HELD[key] = [1, h]
    try:
        yield h
    finally:
        del _HELD[key]
        try:
            kind, d = read_lock(lock)
            if kind == "json" and d.get("pid") == os.getpid():
                lock.unlink()
        finally:
            m.release()


def sweep(lock: Path = LOCK, mutex: Path = MUTEX, alive=pid_alive) -> str:
    """新しい形の持ち主が死んだ残りだけを stale へ移す(reviewer 3)。旧の形・持ち主のいる物は触らない。"""
    if str(lock.resolve()) in _HELD:
        return "held_here"
    m = _Mutex(mutex)
    if not m.try_take():
        return "busy"
    try:
        kind, d = read_lock(lock)
        if kind != "json":
            return kind
        if not _dead(d, alive):
            return "alive"
        return f"moved:{_move_stale(lock).name}"
    finally:
        m.release()


def status(lock: Path = LOCK, mutex: Path = MUTEX, alive=pid_alive) -> dict:
    m = _Mutex(mutex)
    free = m.try_take()
    if free:
        m.release()
    kind, d = read_lock(lock)
    out = {"mutex_held": not free, "lock": kind, "content": d}
    if kind == "legacy":
        with contextlib.suppress(OSError):
            out["content_text"] = lock.read_bytes()[:200].decode("utf-8", "replace")
    if kind != "none":
        with contextlib.suppress(OSError):
            out["age_min"] = round((time.time() - lock.stat().st_mtime) / 60, 1)
    if d:
        out["pid_alive"], out["child_alive"] = alive(d.get("pid")), alive(d.get("child_pid"))
    return out


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        print(json.dumps(status(), ensure_ascii=False))
    elif cmd == "sweep":
        print(sweep())
    else:
        raise SystemExit("status か sweep")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
