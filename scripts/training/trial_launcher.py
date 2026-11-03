"""phase50 調教データの毎日の取得の起動(設計 4.4・11 章)。Claude のタスクとして切り離したプロセスで動かす。OS のスケジューラーは使わない。

使い方: python scripts/training/trial_launcher.py --start 2026-10-11
- 時刻表 08:00・11:00・14:00・18:00・23:30。各枠で SLOP・WOOD を 1 回ずつ取得し、取り込む。
- 枠の時刻から 30 分を過ぎて気づいた枠(スリープ・再起動・前の回が長引いた)は「取り逃した」と記録して飛ばす。
- TARGET(プロセス名 TFJV)が動いていれば、その枠を飛ばして記録する(TARGET は止めない)。
- 他の JV-Link の取得の lock(data/raw/jravan/jvlink.lock)があれば 45 分まで待ち、残っていれば枠を飛ばして記録する
  (lock は消さない。2026-11-04 夜間の総点検 3 章 10、ユーザーの了承)。
- 止める規則(設計 3 章): 恒久的な失敗は 1 回で止める。一時的な失敗が同じ dataspec で 3 回続いたら、その日の残りの枠を飛ばし、
  翌日の最初の枠で 1 回だけ再開。そこでも一時的な失敗なら止める。
- 試行は開始の日から 42 日(取得 35 日 + 最終の版 7 日)。その後も同じ仕組みで続ける(ログに区切りの行)。
- 止めるときは、このプロセスを終了する。電源・スリープ・時計の設定は変えない。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from training import daily  # noqa: E402

SLOTS = ("08:00", "11:00", "14:00", "18:00", "23:30")
LATE_MIN = 30
TRIAL_DAYS = 42
JVLINK_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"   # jvodds・phase200 などと同じ
LOCK_WAIT_MIN = 45        # 枠の回とみなす 90 分(trial_report の SLOT_WINDOW_MIN)の内に始められるように


def slot_times(d: date) -> list[datetime]:
    return [datetime.combine(d, datetime.strptime(s, "%H:%M").time()).astimezone() for s in SLOTS]


def slots_between(after: datetime, upto: datetime) -> list[datetime]:
    """after より後、upto 以前の枠の時刻(時刻の順)。"""
    out = []
    d = after.date()
    while d <= upto.date():
        out += [t for t in slot_times(d) if after < t <= upto]
        d += timedelta(days=1)
    return out


def target_running(run=subprocess.run) -> bool | None:
    """TARGET(TFJV)が動いているか(読み取りだけ)。確かめられなければ None(その枠は飛ばす)。"""
    try:
        out = run(["tasklist", "/FI", "IMAGENAME eq TFJV.EXE", "/NH"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return "TFJV.EXE" in (out or "").upper()


def wait_jvlink_lock(lock: Path = JVLINK_LOCK, sleep=time.sleep, limit_min: int = LOCK_WAIT_MIN) -> float | None:
    """lock がある間は 30 秒ごとに見て待つ。待った秒数を返し、limit_min を過ぎても残れば None。前回の残りかは人が確かめる。"""
    waited = 0.0
    while lock.exists():
        if waited >= limit_min * 60:
            return None
        sleep(30)
        waited += 30
    return waited


class StopRules:
    """一時的な失敗の数え方(dataspec ごと)。"""

    def __init__(self):
        self.temp_streak = {s: 0 for s in daily.SPECS}
        self.skip_day: date | None = None
        self.retry_day: date | None = None

    def after(self, spec: str, cls: str, d: date) -> str | None:
        """取得の後に呼ぶ。'stop' / 'skip_day' / None。"""
        if cls == "perm":
            return "stop"
        if cls == "temp":
            if self.retry_day == d:
                return "stop"                       # 翌日の 1 回の再開も一時的な失敗
            self.temp_streak[spec] += 1
            if self.temp_streak[spec] >= 3:
                self.skip_day, self.retry_day = d, d + timedelta(days=1)
                self.temp_streak[spec] = 0
                return "skip_day"
            return None
        self.temp_streak[spec] = 0
        if self.retry_day == d:
            self.retry_day = None
        return None


def run_slot(t: datetime, rules: StopRules, base: Path, run_once=daily.run_once, ingest=None, is_target=target_running,
             lock_wait=wait_jvlink_lock) -> str | None:
    d = t.date()
    if rules.skip_day == d:
        daily.append_log({"type": "slot", "slot": t.isoformat(), "result": "skipped_temp_streak"}, base)
        return None
    tr = is_target()
    if tr is None or tr:
        daily.append_log({"type": "slot", "slot": t.isoformat(),
                          "result": "skipped_target_unknown" if tr is None else "skipped_target_running"}, base)
        return None
    w = lock_wait()
    if w is None:
        daily.append_log({"type": "slot", "slot": t.isoformat(), "result": "skipped_jvlink_lock"}, base)
        return None
    if w:
        daily.append_log({"type": "slot", "slot": t.isoformat(), "result": "waited_jvlink_lock", "wait_sec": int(w)}, base)
    for spec in daily.SPECS:
        rec = run_once(spec, base)
        act = rules.after(spec, rec["class"], d)
        if act == "stop":
            daily.set_status("stopped", f"{spec} の取得が {rec['class']}(戻り値 {rec['summary']})で止まった", base)
            daily.append_log({"type": "stop", "slot": t.isoformat(), "spec": spec, "class": rec["class"]}, base)
            return "stop"
        if act == "skip_day":
            daily.append_log({"type": "slot", "slot": t.isoformat(), "result": "temp_streak_skip_rest_of_day", "spec": spec}, base)
            break
    try:
        (ingest or _ingest)(base)
    except Exception as exc:  # noqa: BLE001 - 取り込みの失敗は status に書いて止める(軽-3)
        daily.set_status("stopped", f"取り込みが止まった: {type(exc).__name__}: {exc}", base)
        daily.append_log({"type": "stop", "slot": t.isoformat(), "reason": f"ingest:{type(exc).__name__}"}, base)
        return "stop"
    return None


def _ingest(base: Path) -> None:
    conn = daily.connect()
    try:
        tot = daily.ingest_from_log(conn, base)
    finally:
        conn.close()
    if tot.get("bad") or tot.get("sha_mismatch"):
        daily.set_status("warning", f"取り込みで不正な行 {tot.get('bad')}・sha256 の不一致 {tot.get('sha_mismatch')}", base)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    a = ap.parse_args(argv)
    base = daily.BASE
    start = date.fromisoformat(a.start)
    trial_end = start + timedelta(days=TRIAL_DAYS)
    daily.append_log({"type": "launcher_start", "at": daily.now_iso(), "trial_start": a.start, "trial_end": trial_end.isoformat()}, base)
    daily.set_status("running", "起動した", base)
    rules = StopRules()
    last = datetime.now().astimezone()
    marked_operation = False
    while True:
        now = datetime.now().astimezone()
        due = slots_between(last, now)
        for t in due:
            if (now - t).total_seconds() > LATE_MIN * 60:
                daily.append_log({"type": "slot", "slot": t.isoformat(), "result": "missed"}, base)
                continue
            if run_slot(t, rules, base) == "stop":
                return 1
            now = datetime.now().astimezone()
        last = now
        if not marked_operation and now.date() >= trial_end:
            daily.append_log({"type": "phase", "at": daily.now_iso(), "note": "試行の期間の終わり。以後は運用の期間(同じ仕組みで取得を続ける)"}, base)
            marked_operation = True
        time.sleep(30)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
