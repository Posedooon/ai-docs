"""★1 データ拡充: 全10場 × 2023-10-01〜2026-09-27 の結果を取り込む(ユーザー許可 2026-10-02)。

- 取得間隔 6 秒(ユーザー指示「取得レートを落として今日中に全件」)。リクエスト上限はこの実行に限り 8,000。
- 開催日は netkeiba の月別カレンダー(36ページ)から取得し、日別のレース一覧を総当たりしない。
- 取得済みのレースはスキップする(何度実行しても途中から再開できる)。
- 403・Bot対策ページを検知したら、その時点で全体を停止する(回避はしない)。連続失敗が10件で停止。
- 結果ページの払戻(payouts)・レース条件(races.conditions)も保存する(fetch_and_store_race_result)。
"""

from __future__ import annotations

import logging
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # scripts/archive/ に移したため(phase30)
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import cli, storage  # noqa: E402
from keiba_ai.cache import TwoStageCache  # noqa: E402
from keiba_ai.fetcher import BotBlockedError, RateLimiter  # noqa: E402

FROM, TO = "2023-10-01", "2026-09-27"
INTERVAL = 6.0
MAX_REQUESTS = 8000
CALENDAR_URL = "https://race.netkeiba.com/top/calendar.html?year={y}&month={m}"


def months(start: str, end: str):
    y, m = int(start[:4]), int(start[5:7])
    while (y, m) <= (int(end[:4]), int(end[5:7])):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def is_complete(conn: sqlite3.Connection, race_id: str) -> bool:
    """races・entries・payouts がそろっているレースだけを「取得済み」とみなす(レビュー指摘1)。"""
    if storage.get_race(conn, race_id) is None:
        return False
    n_entries = conn.execute("select count(*) from entries where race_id=?", (race_id,)).fetchone()[0]
    n_payouts = conn.execute("select count(*) from payouts where race_id=?", (race_id,)).fetchone()[0]
    return n_entries > 0 and n_payouts > 0


def main() -> int:
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.FileHandler(log_dir / "backfill_all_tracks.log", encoding="utf-8"), logging.StreamHandler()],
    )
    log = logging.getLogger("backfill")
    conn = sqlite3.connect(ROOT / "keiba.db")
    storage.init_db(conn)
    cache = TwoStageCache(conn)
    fetcher = cli.build_default_fetcher(rate_limiter=RateLimiter(min_interval=INTERVAL), max_requests_per_day=MAX_REQUESTS)

    dates: list[str] = []
    for y, m in months(FROM, TO):
        html = fetcher.get(CALENDAR_URL.format(y=y, m=m)).text
        dates += sorted(set(re.findall(r"kaisai_date=(\d{8})", html)))
    dates = sorted({d for d in dates if FROM.replace("-", "") <= d <= TO.replace("-", "")})
    log.info("開催日 %d 日を取得(%s〜%s)", len(dates), dates[0], dates[-1])

    added = skipped = failed = consecutive_fail = 0
    for i, d in enumerate(dates, start=1):
        try:
            race_ids = cli.discover_race_ids_for_date(d, fetcher, track_codes=None)
        except BotBlockedError:
            log.error("Bot対策ページを検知したため停止します(日付 %s)", d)
            return 2
        iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        for rid in race_ids:
            if is_complete(conn, rid):
                skipped += 1
                continue
            try:
                cli.fetch_and_store_race_result(rid, fetcher, cache, conn, known_date=iso)
                added += 1
                consecutive_fail = 0
            except BotBlockedError:
                log.error("Bot対策ページを検知したため停止します(race_id=%s)", rid)
                return 2
            except RuntimeError as exc:
                if "request limit" in str(exc):
                    log.error("リクエスト上限(%d件)に達したため停止します。再実行すると続きから再開します", MAX_REQUESTS)
                    return 4
                failed += 1
                consecutive_fail += 1
                log.exception("race_id=%s の取得に失敗", rid)
                if consecutive_fail >= 10:
                    log.error("連続10件失敗したため停止します")
                    return 3
            except Exception:  # noqa: BLE001
                failed += 1
                consecutive_fail += 1
                log.exception("race_id=%s の取得に失敗", rid)
                if consecutive_fail >= 10:
                    log.error("連続10件失敗したため停止します")
                    return 3
        log.info("進捗 %d/%d日 (%s): 追加%d 既存スキップ%d 失敗%d", i, len(dates), d, added, skipped, failed)
    total = conn.execute("select count(*) from races").fetchone()[0]
    incomplete = conn.execute(
        "select r.race_id from races r where not exists (select 1 from entries e where e.race_id=r.race_id) "
        "or not exists (select 1 from payouts p where p.race_id=r.race_id)"
    ).fetchall()
    log.info("完了: 追加%d 既存スキップ%d 失敗%d / races総数=%d / 出走馬か払戻が欠けたレース=%d件 %s",
             added, skipped, failed, total, len(incomplete), [r[0] for r in incomplete[:20]])
    return 0


if __name__ == "__main__":
    t = time.time()
    code = main()
    logging.getLogger("backfill").info("終了コード %d / 所要 %.1f 時間", code, (time.time() - t) / 3600)
    raise SystemExit(code)
