"""phase201 段 3a の守り(設計 reports/phase201_stage3a_design.md 3 章)。fetch.py と features.py の両方から使う。

夜だけ動く・確約の残りと C/D の空きで止まる・優先度を下げる・動画と関節の出力の置き場を D に振り分ける。
外の部品は使わない(本体の環境とパドックの環境の両方で読み込む)。値は config/paddock.json。
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "paddock"
CONFIG = ROOT / "config" / "paddock.json"
GPU_LOCK = "gpu.lock"


class Stop(Exception):
    """止める(理由をそのまま人に見せる)。"""


class GpuBusy(Stop):
    """GPU を別の処理が使っている(設計 phase201_stage3a2 1 章: GPU の重い処理は 1 つずつ)。"""


def ops(path: Path = CONFIG) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def in_window(now: datetime, window: list[str]) -> bool:
    """21:30〜07:30 のように日をまたぐ時間帯にも対応する。"""
    start, end = (datetime.strptime(x, "%H:%M").time() for x in window)
    t = now.time()
    return (t >= start or t < end) if start > end else (start <= t < end)


def minutes_left(now: datetime, window: list[str]) -> float:
    """時間帯の終わりまでの分(外なら 0)。ログインの窓の待ちを時間帯の中に収める。"""
    if not in_window(now, window):
        return 0.0
    end = datetime.combine(now.date(), datetime.strptime(window[1], "%H:%M").time())
    if end <= now:
        end += timedelta(days=1)
    return (end - now).total_seconds() / 60


def commit_free_gb() -> float:
    """確約の残り(GlobalMemoryStatusEx の ullAvailPageFile)。"""

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    m = MemoryStatus()
    m.dwLength = ctypes.sizeof(MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        raise Stop("確約の残りが読めない")
    return m.ullAvailPageFile / 1024**3


def check(cfg: dict, now: datetime | None = None, data: Path = DATA, commit=commit_free_gb,
          disk=shutil.disk_usage, sleep=time.sleep, clock=datetime.now, log=print, window: bool = True) -> None:
    """止める条件のどれかに当たれば Stop。1 本ごと・まとまりごとに呼ぶ。

    確約の残りだけは止めずに待つ(11/07 ユーザー「毎回手で起こし直すことはできない」): サイトの作り直しや予想の子が重なって
    一時的に減るだけなので、1 分おきに見直して `commit_max_wait_min`(無ければ 0 = 従来どおり止まる)分まで待つ。
    待っている間も時間帯の終わりと STOP は見る。待ち切れなければ従来どおり Stop。

    window=False は手元の計算(gait・looks)だけが使う。時間帯は外部サイトの取得の方針も兼ねるので、取得(fetch)は
    必ず既定の True で呼ぶ(テストで守る。設計 phase201_stage3a2 3 章)。"""
    now = now or clock()
    _check_static(cfg, now, data, disk, window)
    waited = 0
    while commit() < cfg["min_commit_free_gb"]:
        if waited >= cfg.get("commit_max_wait_min", 0):
            raise Stop(f"確約の残りが {cfg['min_commit_free_gb']}GB 未満" + (f"({waited} 分待っても空かない)" if waited else ""))
        if waited == 0:
            log(f"確約の残りが {cfg['min_commit_free_gb']}GB 未満。空くまで最長 {cfg.get('commit_max_wait_min', 0)} 分待つ", flush=True)
        sleep(60)
        waited += 1
        _check_static(cfg, clock(), data, disk, window)


def _check_static(cfg: dict, now: datetime, data: Path, disk, window: bool = True) -> None:
    """待っても変わらない条件(時間帯・STOP・C/D の空き)。"""
    if window and not in_window(now, cfg["window"]):
        raise Stop(f"時間帯 {cfg['window'][0]}〜{cfg['window'][1]} の外")
    if (data / "STOP").exists():
        raise Stop("data/paddock/STOP がある")
    if disk(data).free < cfg["min_free_c_gb"] * 1024**3:
        raise Stop(f"C の空きが {cfg['min_free_c_gb']}GB 未満")
    drive = Path(cfg["bulk_dir"]).anchor
    if not Path(drive).exists():
        raise Stop(f"{drive} が無い(外付けの HDD が外れている?)")
    if disk(drive).free < cfg["min_free_bulk_gb"] * 1024**3:
        raise Stop(f"{drive} の空きが {cfg['min_free_bulk_gb']}GB 未満")


def day_dir(kind: str, d: str, cfg: dict | None, data: Path = DATA) -> Path:
    """kind は raw(動画)か pose(関節の出力)。C にある日(段 1・2 の 11/01)はそのまま、無い日は D の置き場。"""
    here = data / kind / d
    if here.exists() or cfg is None:
        return here
    return Path(cfg["bulk_dir"]) / kind / d


def lower_priority() -> None:
    """この処理の優先度を「通常以下」にする(live の記録の邪魔をしない)。"""
    try:
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
    except (AttributeError, OSError):
        pass


def pid_alive(pid: int) -> bool:
    """その番号の処理がまだ動いているか(Windows の OpenProcess と GetExitCodeProcess)。分からなければ動いているとみなす。"""
    try:
        k = ctypes.windll.kernel32
    except AttributeError:
        return True
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return k.GetLastError() == 5  # 拒まれた(ERROR_ACCESS_DENIED)なら動いている側
    try:
        code = ctypes.c_ulong()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        k.CloseHandle(h)


@contextmanager
def gpu_lock(data: Path = DATA, alive=pid_alive):
    """GPU の重い処理(見た目の切り抜き・関節の推定)を 1 つずつにする。別の生きた処理が持っていれば GpuBusy。
    持ち主が落ちて残った lock は取り直す。"""
    p = data / GPU_LOCK
    data.mkdir(parents=True, exist_ok=True)
    if p.exists():
        try:
            pid = int(p.read_text(encoding="utf-8").split()[0])
        except (ValueError, IndexError, OSError):
            pid = None
        if pid is not None and pid != os.getpid() and alive(pid):
            raise GpuBusy(f"GPU を別の処理(pid {pid})が使っている")
        p.unlink(missing_ok=True)
    fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}".encode())
    finally:
        os.close(fd)
    try:
        yield p
    finally:
        try:
            if p.read_text(encoding="utf-8").split()[0] == str(os.getpid()):
                p.unlink()
        except (OSError, IndexError):
            pass
