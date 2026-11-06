"""中央の馬の血統を keiba_extra.db に集める(reports/phase29_v3_draft.md 9章)。

- 対象: keiba.db・keiba_hist.db に出てくる馬(読み取りのみ)。取得済みの馬は飛ばす(再実行で続きから)。
- 取得元: db.netkeiba.com/horse/ped/{馬ID}/(5代の血統表。EUC-JP)。父・母・父父・父母・母父・母母の名前と id を保存。
- 安全装置は backfill_nar と同じ(間隔2秒以上、403 で終了、通信の不調は再試行、一括処理の実行中・停止ファイルで止まる)。
  JRA の開催時間帯は止まらない(ユーザー指示)。logs/backfill_pedigree.stop で区切りよく終了。

使い方:
  python scripts/backfill_pedigree.py sample           … 3頭だけ取って読み取りを確かめる
  python scripts/backfill_pedigree.py run [--interval=2]
"""

from __future__ import annotations

import logging
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import backfill_nar as bn  # noqa: E402

EXTRA_DB = ROOT / "keiba_extra.db"
SOURCES = (ROOT / "keiba.db", ROOT / "keiba_hist.db")
PED_URL = "https://db.netkeiba.com/horse/ped/{horse_id}/"
PAUSE_FILE = ROOT / "logs" / "backfill_pedigree.pause"
STOP_FILE = ROOT / "logs" / "backfill_pedigree.stop"
BATCH_LOCK = ROOT / "logs" / "weekend_batch.lock"
SAMPLE_IDS = ("2021105898", "2019105219", "2020103532")
FIELDS = ("sire", "dam", "sire_sire", "sire_dam", "dam_sire", "dam_dam")
_HID = re.compile(r"/horse/(\w+)/?$")

log = logging.getLogger("backfill_pedigree")


def init_db(conn: sqlite3.Connection) -> None:
    cols = ", ".join(f"{f}_name TEXT, {f}_id TEXT" for f in FIELDS)
    conn.execute(f"CREATE TABLE IF NOT EXISTS pedigree (horse_id TEXT PRIMARY KEY, {cols}, fetched_at TEXT, status TEXT)")
    conn.commit()


def parse_pedigree(html: str) -> dict | None:
    """5代の血統表から、父・母(rowspan=16)と父父・父母・母父・母母(rowspan=8)を読む。表が無ければ None。"""
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", class_=re.compile("blood_table"))
    if table is None:
        return None

    def cell(td):
        a = next((a for a in td.find_all("a") if _HID.search(a.get("href", "")) and "/ped/" not in a.get("href", "")
                  and "/sire/" not in a.get("href", "")), None)
        name = (a.get_text(strip=True) if a else td.get_text(" ", strip=True).split(" ")[0]) or None
        hid = _HID.search(a["href"]).group(1) if a else None
        return name, hid

    g1 = [cell(td) for td in table.find_all("td", rowspan="16")]
    g2 = [cell(td) for td in table.find_all("td", rowspan="8")]
    if len(g1) < 2 or len(g2) < 4:
        return None
    vals = dict(zip(FIELDS, [g1[0], g1[1], g2[0], g2[1], g2[2], g2[3]]))
    return {f"{k}_{x}": v[i] for k, v in vals.items() for i, x in enumerate(("name", "id"))}


def target_ids(extra: sqlite3.Connection) -> list[str]:
    ids: set[str] = set()
    for db in SOURCES:
        if db.exists():
            c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
            ids |= {r[0] for r in c.execute("SELECT DISTINCT horse_id FROM entries WHERE horse_id IS NOT NULL")}
            c.close()
    done = {r[0] for r in extra.execute("SELECT horse_id FROM pedigree")}
    return sorted(ids - done)


class PedRunner(bn.Runner):
    stop_file = STOP_FILE  # 名前解決の待ちの間もこの停止ファイルで止まる(phase225)

    def __init__(self, conn, interval: float):
        super().__init__(conn, interval, pause_window=((0, 0), (0, 0)))  # JRA の開催時間帯も止まらない

    def wait_if_paused(self) -> None:
        announced = False
        while True:
            if STOP_FILE.exists():
                raise bn.Stop(0, "停止ファイルがあるため終了します(再実行で続きから再開)")
            reason = "一括処理の実行中" if BATCH_LOCK.exists() else "一時停止ファイル" if PAUSE_FILE.exists() else None
            if reason is None:
                return
            if not announced:
                log.info("一時停止中(%s)", reason)
                announced = True
            time.sleep(60)

    def refresh_jra_days_daily(self) -> None:  # 開催日のカレンダーは使わない
        pass


def fetch_one(runner: PedRunner, extra: sqlite3.Connection, hid: str) -> str:
    html = runner.get_bytes(PED_URL.format(horse_id=hid)).decode("euc-jp", errors="replace")
    row = parse_pedigree(html)
    status = "ok" if row else "no_table"
    row = row or {}
    cols = ["horse_id"] + [f"{f}_{x}" for f in FIELDS for x in ("name", "id")] + ["fetched_at", "status"]
    vals = [hid] + [row.get(f"{f}_{x}") for f in FIELDS for x in ("name", "id")] + [datetime.now().isoformat(timespec="seconds"), status]
    extra.execute(f"INSERT OR REPLACE INTO pedigree ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
    extra.commit()
    return status


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    mode = args[0] if args else "run"
    interval = 2.0
    for a in sys.argv[1:]:
        if a.startswith("--interval="):
            interval = float(a.split("=", 1)[1])
    if interval < bn.MIN_INTERVAL:
        print(f"間隔は {bn.MIN_INTERVAL} 秒以上にしてください")
        return 1
    (ROOT / "logs").mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(ROOT / "logs" / "backfill_pedigree.log", encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)
    extra = sqlite3.connect(EXTRA_DB)
    init_db(extra)
    runner = PedRunner(extra, interval)
    ids = list(SAMPLE_IDS) if mode == "sample" else target_ids(extra)
    log.info("開始: モード %s / 間隔 %.1f 秒 / 対象 %d 頭", mode, interval, len(ids))
    ok = ng = consecutive = 0
    try:
        for i, hid in enumerate(ids, start=1):
            runner.wait_if_paused()
            try:
                st = fetch_one(runner, extra, hid)
                ok += st == "ok"
                ng += st != "ok"
                consecutive = 0 if st == "ok" else consecutive + 1
            except bn.Stop:
                raise
            except Exception:  # noqa: BLE001
                ng += 1
                consecutive += 1
                log.exception("horse_id=%s の取得に失敗", hid)
            if consecutive >= 20:
                raise bn.Stop(3, "連続20頭で血統表が読めないため停止します(ページの形式の変化の疑い)")
            if i % 500 == 0 or mode == "sample":
                log.info("進捗 %d/%d 頭: 読めた %d / 読めない %d", i, len(ids), ok, ng)
        log.info("完了: 読めた %d / 読めない %d / 保存済み %d 頭", ok, ng, extra.execute("SELECT count(*) FROM pedigree").fetchone()[0])
        return 0
    except bn.Stop as stop:
        (log.info if stop.code == 0 else log.error)("%s", stop)
        return stop.code


if __name__ == "__main__":
    t = time.time()
    code = main()
    log.info("終了コード %d / 所要 %.1f 時間", code, (time.time() - t) / 3600)
    raise SystemExit(code)
