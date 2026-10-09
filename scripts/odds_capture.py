"""発走前の固定の時点(約10分前)の JRA 公式オッズの記録(reports/phase48_odds_capture_design.md v5)。
ユーザーの運用判断による取得(JRA の許可は未確認)。自動の購入はしない。取得したデータは外に公開しない。

使い方(開催日の朝に手で起動。OS の設定は変えない):
  python scripts/odds_capture.py run [--date YYYY-MM-DD]       robots.txt → 前の開催日の一覧(JRA)→ 朝の予想 → 各レースの約10分前に1回
  python scripts/odds_capture.py morning-only [--date ...]     朝の予想だけ(JRA には触らない。前の開催日の一覧の記録が要る)
  python scripts/odds_capture.py resume-after-failure --date ... --note "確かめた原因"   連続の失敗の停止だけ、1回まで再開
  python scripts/odds_capture.py evaluate --date ...           事後の判定(結果の取り込みの後。回収率は計算しない)
  python scripts/odds_capture.py report --date ... [--date ...] 18.3 の集計
  python scripts/odds_capture.py status --date ...             当日の状態(表示だけ)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from oddscap import OPERATION_NOTE, db, state  # noqa: E402

LOCK = ROOT / "logs" / "odds_capture.lock"
LOG = ROOT / "logs" / "odds_capture.log"


def acquire_lock() -> bool:
    """単一の起動の lock(待たない)。古い lock は自動で消さない(設計 8.3)。"""
    LOCK.parent.mkdir(exist_ok=True)
    try:
        with LOCK.open("x", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "started": state.now_iso()}))
        return True
    except FileExistsError:
        return False


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["run", "morning-only", "resume-after-failure", "evaluate", "report", "status"])
    ap.add_argument("--date", action="append")
    ap.add_argument("--note", default="")
    a = ap.parse_args(argv)
    days = a.date or [datetime.now(state.JST).date().isoformat()]
    LOG.parent.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(LOG, encoding="utf-8"), logging.StreamHandler()])
    log = logging.getLogger("odds_capture")
    day = days[0]
    if a.command in ("report", "status", "evaluate"):
        conn = db.connect()
        if a.command == "status":
            from oddscap.gate import daystate_snapshot
            print(json.dumps(daystate_snapshot(conn, day), ensure_ascii=False, indent=1))
        elif a.command == "evaluate":
            from oddscap.evaluate import evaluate_day
            print(json.dumps(evaluate_day(conn, day), ensure_ascii=False, indent=1))
        else:
            from oddscap.evaluate import report
            print(json.dumps(report(conn, days), ensure_ascii=False, indent=1, default=str))
        return 0
    if a.command == "resume-after-failure":
        if not a.note:
            print("--note に確かめた原因を書いてください")
            return 1
        conn = db.connect()
        print(state.resume_after_failure(conn, day, socket.gethostname(), a.note))
        return 0
    # run / morning-only
    if not db.DB_PATH.exists() and state.stop_file(day).exists():
        print("keiba_odds.db が無いのに当日の記録の写しがある(記録の継続性が失われた)ため起動しません")
        return 2
    if not acquire_lock():
        print(f"別の odds_capture が動いているか、古い lock が残っています({LOCK})。確かめてから消してください")
        return 1
    try:
        conn = db.connect()
        from keiba_ai.cli import DEFAULT_USER_AGENT, build_default_fetcher
        from oddscap.morning import run_morning
        log.info("開始 %s %s(%s)", a.command, day, OPERATION_NOTE)
        nk = build_default_fetcher(min_interval_seconds=3.0, max_requests_per_day=200)

        def morning():
            ms = run_morning(conn, day, nk)
            log.info("朝の予想: %s", json.dumps(ms, ensure_ascii=False, default=str))

        if a.command == "run":
            from oddscap.capture import Capture
            cap = Capture(conn, day, DEFAULT_USER_AGENT,
                          on_warn=lambda n: log.warning("1日のリクエストが %d 回(上限の80%%)に達しました。止める場合は Ctrl+C", n))
            summary = cap.run(before_plan=morning)
            log.info("完了: %s", json.dumps(summary, ensure_ascii=False, default=str))
        else:
            morning()
        return 0
    finally:
        if LOCK.exists():
            LOCK.unlink()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
