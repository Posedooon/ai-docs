"""JRA の過去の結果(2020-01-01〜2023-09-30)を keiba_hist.db に集める(reports/phase25_jockey_adj_and_history_design.md B・D)。

- keiba.db には書かない(安定モデルの入力が変わり、確認期間が壊れるため)。分析だけが keiba_hist.db を読む。
- 安全装置は backfill_nar.py と同じ: 間隔3秒以上、1日 20,000 回まで、403 で終了、通信の不調は5分ごと最大1時間再試行。
- 止まる: JRA の開催日の 8:30〜19:00、一括処理のロック(logs/weekend_batch.lock)がある間、logs/backfill_hist.pause がある間。
  logs/backfill_hist.stop があれば区切りのよいところで終了(再実行で続きから)。

使い方:
  python scripts/backfill_hist.py sample   … 各年(2020〜2023)の1日分(平地と障害を含む)を取って項目を確かめる
  python scripts/backfill_hist.py run      … 全件(再実行で続きから)
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import backfill_nar as bn  # noqa: E402
from keiba_ai import storage  # noqa: E402
from keiba_ai.cli import NETKEIBA_RACE_LIST_URL, fetch_and_store_race_result  # noqa: E402

DB_PATH = ROOT / "keiba_hist.db"
MAIN_DB = ROOT / "keiba.db"
FROM, TO = "2020-01-01", "2023-09-30"
PAUSE_FILE = ROOT / "logs" / "backfill_hist.pause"
STOP_FILE = ROOT / "logs" / "backfill_hist.stop"
BATCH_LOCK = ROOT / "logs" / "weekend_batch.lock"
SAMPLE_DAYS = ("20200105", "20210110", "20220108", "20230107")  # 各年の最初の開催日付近(障害を含む日)
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
_RACE_ID = re.compile(r"race_id=(\d{12})")

log = logging.getLogger("backfill_hist")


class HistRunner(bn.Runner):
    stop_file = STOP_FILE  # 名前解決の待ちの間もこの停止ファイルで止まる(phase225)

    def __init__(self, conn: sqlite3.Connection, interval: float, jra_pause: bool = True):
        super().__init__(conn, interval)
        self.jra_pause = jra_pause  # False: JRA の開催時間帯も止まらない(ユーザー指示 2026-10-04)

    def wait_if_paused(self) -> None:
        announced = False
        while True:
            self.refresh_jra_days_daily()
            if STOP_FILE.exists():
                raise bn.Stop(0, "停止ファイルがあるため終了します(再実行で続きから再開)")
            now = datetime.now(bn.JST)
            start, end = self.pause_window
            in_jra = self.jra_pause and now.strftime("%Y%m%d") in self.jra_days and start <= (now.hour, now.minute) < end
            reason = ("JRA の開催時間帯" if in_jra else "一括処理の実行中" if BATCH_LOCK.exists()
                      else "一時停止ファイル" if PAUSE_FILE.exists() else None)
            if reason is None:
                return
            if not announced:
                log.info("一時停止中(%s)", reason)
                announced = True
            time.sleep(60)

    def jra_days_between(self, start: str, end: str) -> list[str]:
        days: set[str] = set()
        for y, m in bn.months(start, end):
            days |= set(re.findall(r"kaisai_date=(\d{8})", self.get(bn.JRA_CALENDAR_URL.format(y=y, m=m), cache=True)))
        return sorted(d for d in days if start.replace("-", "") <= d <= end.replace("-", ""))

    def race_ids(self, d: str) -> list[str]:
        html = self.get(NETKEIBA_RACE_LIST_URL.format(date=d), cache=True)
        return [r for r in dict.fromkeys(_RACE_ID.findall(html)) if r[4:6] in JRA_TRACKS]


class _Adapter:
    def __init__(self, runner: HistRunner):
        self.runner = runner

    def get(self, url: str):
        return type("R", (), {"text": self.runner.get(url, cache=False)})()


def fetch_day(runner: HistRunner, d: str, stats: dict) -> None:
    iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    adapter = _Adapter(runner)
    for rid in runner.race_ids(d):
        if runner.is_complete(rid):
            stats["skipped"] += 1
            continue
        runner.wait_if_paused()
        try:
            fetch_and_store_race_result(rid, adapter, runner.cache, runner.conn, known_date=iso)
            stats["added"] += 1
            stats["consecutive"] = 0
        except bn.Stop:
            raise
        except Exception:  # noqa: BLE001
            stats["failed"] += 1
            stats["consecutive"] += 1
            log.exception("race_id=%s の取得に失敗", rid)
            if stats["consecutive"] >= 10:
                raise bn.Stop(3, "連続10件失敗したため停止します")


def check_quality(conn: sqlite3.Connection, race_ids: list[str]) -> dict:
    q = ",".join("?" * len(race_ids))
    one = lambda sql: conn.execute(sql.format(q=q), race_ids).fetchone()  # noqa: E731
    return {
        "races": len(race_ids),
        "jump_races": one("select count(*) from races where race_id in ({q}) and surface is null")[0],
        "entries": one("select count(*) from entries where race_id in ({q})")[0],
        "missing_odds": one("select count(*) from entries where race_id in ({q}) and win_odds is null")[0],
        "missing_popularity": one("select count(*) from entries where race_id in ({q}) and popularity is null")[0],
        "missing_finish": one("select count(*) from entries where race_id in ({q}) and finish_position is null")[0],
        "missing_passing": one("select count(*) from entries where race_id in ({q}) and (passing_order is null or passing_order='')")[0],
        "missing_jockey_id": one("select count(*) from entries where race_id in ({q}) and jockey_id is null")[0],
        "races_without_payouts": one("select count(*) from races r where race_id in ({q}) and not exists "
                                     "(select 1 from payouts p where p.race_id=r.race_id)")[0],
        "win_payout_mismatch": one(
            "select count(*) from entries e join payouts p on p.race_id=e.race_id and p.bet_type='単勝' and p.combination=cast(e.horse_number as text) "
            "where e.race_id in ({q}) and e.finish_position=1 and abs(e.win_odds*100 - p.payout_yen) > 10")[0],
    }


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    mode = args[0] if args else "run"
    interval = 3.0
    for a in sys.argv[1:]:
        if a.startswith("--interval="):
            interval = float(a.split("=", 1)[1])
    if interval < bn.MIN_INTERVAL:
        print(f"間隔は {bn.MIN_INTERVAL} 秒以上にしてください")
        return 1
    if DB_PATH.resolve() == MAIN_DB.resolve():
        raise SystemExit("出力先が keiba.db になっています")
    (ROOT / "logs").mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(ROOT / "logs" / "backfill_hist.log", encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)
    conn = sqlite3.connect(DB_PATH)
    storage.init_db(conn)
    jra_pause = "--no-jra-pause" not in sys.argv[1:]
    runner = HistRunner(conn, interval, jra_pause)
    log.info("開始: モード %s / 間隔 %.1f 秒 / 出力 %s / JRA の開催時間帯に%s", mode, interval, DB_PATH.name,
             "止まる" if jra_pause else "止まらない")
    stats = {"added": 0, "skipped": 0, "failed": 0, "consecutive": 0}
    try:
        runner.load_jra_days()
        if mode == "sample":
            rids = []
            for d in SAMPLE_DAYS:
                fetch_day(runner, d, stats)
                rids += runner.race_ids(d)
            report = {"days": SAMPLE_DAYS, "stats": stats, "quality": check_quality(conn, rids)}
            out = ROOT / "reports" / "phase25_logs" / "hist_sample.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
            log.info("試し取り: %s", json.dumps(report, ensure_ascii=False))
            return 0
        days = runner.jra_days_between(FROM, TO)
        log.info("開催日 %d 日(%s〜%s)", len(days), days[0], days[-1])
        for i, d in enumerate(days, start=1):
            fetch_day(runner, d, stats)
            log.info("進捗 %d/%d日 (%s): 追加%d 既存%d 失敗%d", i, len(days), d, stats["added"], stats["skipped"], stats["failed"])
        total = conn.execute("select count(*) from races").fetchone()[0]
        log.info("完了: 追加%d 既存%d 失敗%d / races総数=%d", stats["added"], stats["skipped"], stats["failed"], total)
        return 0
    except bn.Stop as stop:
        (log.info if stop.code == 0 else log.error)("%s", stop)
        return stop.code


if __name__ == "__main__":
    t = time.time()
    code = main()
    log.info("終了コード %d / 所要 %.1f 時間", code, (time.time() - t) / 3600)
    raise SystemExit(code)
