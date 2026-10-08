"""中央の過去データの取得が終わったら、地方のデータの拡張(2023-10-01〜2025-09-30)を始める(phase27、ユーザー指示 2026-10-04)。

1. backfill_hist の実行中のプロセスが終わるのを待つ(強制終了はしない)。ログに「完了」が無ければ地方は始めない。
2. 地方の試し取り(2023-10-01〜10-03)→ 品質を確かめる(結果・払戻・通過順位・騎手 id)。だめなら止める。
3. 全件(間隔3秒、JRA の開催時間帯も止まらない)。1日の上限(終了コード4)なら翌日 0:05 まで待って再開。
   通信の不調(終了コード8)なら30分待って再開(最大6回)。それ以外の失敗は止める。
logs/chain_nar.log に記録。logs/backfill_nar.stop を置けば地方の取得は区切りで止まり、この連携も終わる。

使い方: pythonw scripts/chain_nar_after_hist.py <backfill_hist の PID>
"""

from __future__ import annotations

import logging
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
HIST_LOG = ROOT / "logs" / "backfill_hist.log"
NAR_DB = ROOT / "keiba_nar.db"
STOP = ROOT / "logs" / "backfill_nar.stop"
FROM, TO = "2023-10-01", "2025-09-30"
SAMPLE = ("2023-10-01", "2023-10-03")
INTERVAL_TRY, INTERVAL_SAFE = 2, 3  # まず2秒。一度でも弾かれたら(403・429/503 が続く)3秒に戻す(ユーザー指示 2026-10-04)
ARGS = ["--jra-pause=00:00-00:00"]
BLOCKED_CODES = (2, 5)  # backfill_nar: 2 = Bot 対策・403、5 = HTTP エラー(429・503 など)が続いた
BLOCK_WAIT = 3600

log = logging.getLogger("chain_nar")


def pid_alive(pid: int) -> bool:
    """プロセスが動いているか。ウインドウを開かないよう、tasklist ではなく Windows の API で調べる(ユーザー指摘 2026-10-04)。"""
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel32.CloseHandle(handle)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def hist_completed() -> bool:
    tail = HIST_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
    return any("backfill_hist 完了" in line for line in tail)


def sample_quality(start: str, end: str) -> dict:
    conn = sqlite3.connect(f"file:{NAR_DB}?mode=ro", uri=True)
    one = lambda sql: conn.execute(sql, (start, end)).fetchone()  # noqa: E731
    q = {
        "races": one("SELECT count(*) FROM races WHERE date BETWEEN ? AND ?")[0],
        "no_entries": one("SELECT count(*) FROM races r WHERE date BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM entries e WHERE e.race_id=r.race_id)")[0],
        "no_payouts": one("SELECT count(*) FROM races r WHERE date BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM payouts p WHERE p.race_id=r.race_id)")[0],
        "entries": one("SELECT count(*) FROM entries e JOIN races r USING(race_id) WHERE r.date BETWEEN ? AND ?")[0],
        "missing_jockey_id": one("SELECT count(*) FROM entries e JOIN races r USING(race_id) WHERE r.date BETWEEN ? AND ? AND e.jockey_id IS NULL")[0],
        "missing_odds": one("SELECT count(*) FROM entries e JOIN races r USING(race_id) WHERE r.date BETWEEN ? AND ? AND e.win_odds IS NULL")[0],
        "missing_passing_flat": one("SELECT count(*) FROM entries e JOIN races r USING(race_id) WHERE r.date BETWEEN ? AND ? "
                                    "AND substr(r.race_id,5,2) <> '65' AND (e.passing_order IS NULL OR e.passing_order = '')")[0],
    }
    q["ok"] = (q["races"] > 0 and q["no_entries"] == 0 and q["no_payouts"] <= q["races"] * 0.02
               and q["missing_jockey_id"] <= q["entries"] * 0.01 and q["missing_passing_flat"] <= q["entries"] * 0.05)
    return q


def run_nar(start: str, end: str, interval: int) -> int:
    log.info("地方の取得を開始: %s〜%s(間隔 %d 秒)", start, end, interval)
    return subprocess.run([str(PY), str(ROOT / "scripts" / "backfill_nar.py"), "run", f"--from={start}", f"--to={end}",
                           f"--interval={interval}", *ARGS],
                          cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode


def fall_back(code: int) -> int:
    """弾かれた(403・HTTP エラーが続いた)→ 1時間あけて、以後は3秒で続ける。"""
    log.warning("2秒の間隔で弾かれました(終了コード %d)。%d 分あけて、以後は %d 秒に戻します", code, BLOCK_WAIT // 60, INTERVAL_SAFE)
    for _ in range(BLOCK_WAIT // 10):
        if STOP.exists():
            break
        time.sleep(10)
    return INTERVAL_SAFE


def main() -> int:
    (ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(filename=ROOT / "logs" / "chain_nar.log", level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    pids = [int(a) for a in sys.argv[1:] if a.isdigit()]
    pid = pids[0]
    log.info("中央の過去データの取得(PID %d)の終了を待ちます", pid)
    while pid_alive(pid):
        time.sleep(60)
    # 入れ替え前の古い見張り役(2番目以降の PID)は、停止ファイルで地方の取得をすぐ終えて自分で終了する。それを待ってから停止ファイルを消す
    for old in pids[1:]:
        log.info("古い見張り役(PID %d)の終了を待ちます", old)
        while pid_alive(old):
            time.sleep(10)
    if "--clear-stop" in sys.argv[1:] and STOP.exists():
        STOP.unlink()
        log.info("入れ替え用の停止ファイルを消しました")
    if not hist_completed():
        log.error("中央の過去データの取得が「完了」で終わっていないため、地方の取得は始めません")
        return 1
    log.info("中央の取得の完了を確認")
    interval = INTERVAL_TRY
    code = run_nar(*SAMPLE, interval)
    if code in BLOCKED_CODES:
        interval = fall_back(code)
        code = run_nar(*SAMPLE, interval)
    q = sample_quality(*SAMPLE)
    log.info("試し取り: 終了コード %d / 品質 %s", code, q)
    if code != 0 or not q["ok"]:
        log.error("試し取りの結果が基準に届かないため止めます(コード %d)", code)
        return 2
    net_retries = 0
    while True:
        code = run_nar(FROM, TO, interval)
        log.info("地方の取得の終了コード %d", code)
        if STOP.exists():  # 停止ファイルによる途中終了は「完了」と書かない(血統の連携が始まらないように)
            log.info("停止ファイルにより地方の取得を途中で終了しました(終了コード %d)", code)
            return 0
        if code == 0:
            log.info("地方の取得が完了")
            return 0
        if code in BLOCKED_CODES:
            if interval == INTERVAL_SAFE:
                log.error("3秒に戻した後も弾かれたため、取得を止めます(コード %d)。サイト側の状況を確認してください", code)
                return code
            interval = fall_back(code)
            continue
        if code == 4:  # 1日の上限(今は上限なし。念のため残す)
            nxt = (datetime.now() + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
            log.info("1日の上限のため %s まで待って再開します", nxt)
            time.sleep(max(60, (nxt - datetime.now()).total_seconds()))
            continue
        if code == 8 and net_retries < 6:
            net_retries += 1
            log.info("通信の不調のため30分待って再開します(%d/6)", net_retries)
            time.sleep(1800)
            continue
        log.error("終了コード %d のため止めます", code)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
