"""ばんえいの馬の血統を 1 回だけ集める(reports/phase331_banei_pedigree_design.md)。

- 対象: D:\\keiba_banei\\banei_db.db の結果ページ(phase210)に出てくる netkeiba の馬 ID(B で始まる)。取得済みは飛ばす。
- 取得元: db.netkeiba.com/horse/ped/{ID}/。読み取りと守りは backfill_pedigree と同じ(403 で終了・5xx と通信の不調は
  phase225/250 のまま・一括処理の実行中と一時停止の印で待つ・20 頭続けて読めなければ止める)。間隔は 3 秒。
- 保存: D:\\keiba_banei\\banei_ped.db(新しいファイル。banei_db.db は読むだけ)。ページの本文も zlib で残す。
- 止める: logs/banei_pedigree.stop

使い方:
  python scripts/banei_pedigree.py sample   … 3 頭だけ取って読み取りを確かめる
  python scripts/banei_pedigree.py run
  python scripts/banei_pedigree.py check    … 件数の一致と読み取りのずれの兆し(取得しない)
"""

from __future__ import annotations

import logging
import re
import sqlite3
import sys
import time
import zlib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import backfill_nar as bn  # noqa: E402
import backfill_pedigree as bp  # noqa: E402

PASS_DB = Path(r"D:\keiba_banei\banei_db.db")
PED_DB = Path(r"D:\keiba_banei\banei_ped.db")
STOP_FILE = ROOT / "logs" / "banei_pedigree.stop"
PAUSE_FILE = ROOT / "logs" / "banei_pedigree.pause"
INTERVAL = 3.0
_BANEI_HID = re.compile(r"/horse/(B\d{9})/")
COLS = ["horse_id"] + [f"{f}_{x}" for f in bp.FIELDS for x in ("name", "id")] + ["fetched_at", "status", "body"]

log = logging.getLogger("banei_pedigree")


MAX_TRIES = 3  # 読めないページはこの回数まで(取得済みの ok は取り直さない)


def init_db(conn: sqlite3.Connection) -> None:
    cols = ", ".join(f"{f}_name TEXT, {f}_id TEXT" for f in bp.FIELDS)
    conn.execute(f"CREATE TABLE IF NOT EXISTS pedigree (horse_id TEXT PRIMARY KEY, {cols}, fetched_at TEXT, status TEXT, body BLOB)")
    conn.execute("CREATE TABLE IF NOT EXISTS fail (horse_id TEXT PRIMARY KEY, tries INTEGER NOT NULL, at TEXT NOT NULL, why TEXT NOT NULL)")
    conn.commit()


def horse_ids_in_pages(pass_conn: sqlite3.Connection) -> set[str]:
    ids: set[str] = set()
    for (body,) in pass_conn.execute("SELECT body FROM page"):
        ids |= set(_BANEI_HID.findall(zlib.decompress(body).decode("utf-8", "ignore")))
    return ids


def target_ids(pass_conn: sqlite3.Connection, ped: sqlite3.Connection) -> list[str]:
    """保存済み(ok)と、読めないまま MAX_TRIES 回に達した馬を飛ばす。"""
    done = {r[0] for r in ped.execute("SELECT horse_id FROM pedigree")}
    done |= {r[0] for r in ped.execute("SELECT horse_id FROM fail WHERE tries >= ?", (MAX_TRIES,))}
    return sorted(horse_ids_in_pages(pass_conn) - done)


def sample_ids(ids: list[str]) -> list[str]:
    """いちばん古い・真ん中・いちばん新しい馬(古い馬ほど祖先の空欄が多い見込み)。"""
    return sorted({ids[0], ids[len(ids) // 2], ids[-1]}) if ids else []


def decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("euc-jp", errors="replace")


class BaneiPedRunner(bp.PedRunner):
    stop_file = STOP_FILE

    def wait_if_paused(self) -> None:
        announced = False
        while True:
            if STOP_FILE.exists():
                raise bn.Stop(0, "停止ファイルがあるため終了します(再実行で続きから再開)")
            reason = "一括処理の実行中" if bp.BATCH_LOCK.exists() else "一時停止ファイル" if PAUSE_FILE.exists() else None
            if reason is None:
                return
            if not announced:
                log.info("一時停止中(%s)", reason)
                announced = True
            time.sleep(60)


def save(ped: sqlite3.Connection, hid: str, raw: bytes) -> str:
    """血統表の枠があり、ページに本人の ID がある時だけ保存する(空欄は NULL)。そうでなければ fail に回数を足し、保存しない
    (案内や制限のページを「祖先不明」として残さない。phase331 レビュー 1)。"""
    html = decode(raw)
    row = bp.parse_pedigree(html)
    why = None if row else "no_table"
    if row and f"/horse/{hid}/" not in html:
        why = "id_mismatch"
    now = datetime.now().isoformat(timespec="seconds")
    if why:
        ped.execute("INSERT INTO fail VALUES (?, 1, ?, ?) ON CONFLICT(horse_id) DO UPDATE SET tries = tries + 1, at = excluded.at, why = excluded.why",
                    (hid, now, why))
        ped.commit()
        return why
    vals = [hid] + [row.get(c) for c in COLS[1:-3]] + [now, "ok", zlib.compress(raw)]
    ped.execute(f"INSERT OR REPLACE INTO pedigree ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})", vals)
    ped.execute("DELETE FROM fail WHERE horse_id = ?", (hid,))
    ped.commit()
    return "ok"


def check(pass_conn: sqlite3.Connection, ped: sqlite3.Connection) -> dict:
    """全件の後の機械の確かめ(レビュー 2・4)。数えの一致と、読み取りのずれの兆し。"""
    all_ids = horse_ids_in_pages(pass_conn)
    ok = {r[0] for r in ped.execute("SELECT horse_id FROM pedigree")}
    fail = {r[0] for r in ped.execute("SELECT horse_id FROM fail")}
    q = lambda sql: ped.execute(sql).fetchone()[0]  # noqa: E731
    ids_cols = ", ".join(f"{f}_id" for f in bp.FIELDS)
    return {
        "対象": len(all_ids), "読めた": len(ok & all_ids), "読めない": len(fail & all_ids),
        "まだ": len(all_ids - ok - fail),
        "父と母の ID が同じ": q("SELECT count(*) FROM pedigree WHERE sire_id IS NOT NULL AND sire_id = dam_id"),
        "本人が祖先に出る": q(f"SELECT count(*) FROM pedigree WHERE horse_id IN ({ids_cols})"),
        "父と母父の ID が同じ": q("SELECT count(*) FROM pedigree WHERE sire_id IS NOT NULL AND sire_id = dam_sire_id"),
        **{f"{f} が空": q(f"SELECT count(*) FROM pedigree WHERE {f}_name IS NULL") for f in bp.FIELDS},
    }


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    (ROOT / "logs").mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(ROOT / "logs" / "banei_pedigree.log", encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers)
    pass_conn = sqlite3.connect(f"file:{PASS_DB.as_posix()}?mode=ro", uri=True)
    ped = sqlite3.connect(PED_DB)
    init_db(ped)
    if mode == "check":
        for k, v in check(pass_conn, ped).items():
            print(f"{k}: {v}")
        return 0
    runner = BaneiPedRunner(ped, INTERVAL)
    ids = target_ids(pass_conn, ped)
    if mode == "sample":
        ids = sample_ids(ids)
    log.info("開始: モード %s / 間隔 %.1f 秒 / 対象 %d 頭", mode, INTERVAL, len(ids))
    ok = ng = consecutive = 0
    try:
        for i, hid in enumerate(ids, start=1):
            runner.wait_if_paused()
            try:
                st = save(ped, hid, runner.get_bytes(bp.PED_URL.format(horse_id=hid)))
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
            if i % 200 == 0 or mode == "sample":
                log.info("進捗 %d/%d 頭: 読めた %d / 読めない %d", i, len(ids), ok, ng)
        log.info("完了: 読めた %d / 読めない %d / 保存済み %d 頭", ok, ng, ped.execute("SELECT count(*) FROM pedigree").fetchone()[0])
        return 0
    except bn.Stop as stop:
        (log.info if stop.code == 0 else log.error)("%s", stop)
        return stop.code


if __name__ == "__main__":
    t = time.time()
    code = main()
    log.info("終了コード %d / 所要 %.2f 時間", code, (time.time() - t) / 3600)
    raise SystemExit(code)
