"""keiba_jv_umaren.db(phase155 4 章)。0B42(馬連の時系列)の表。追記だけ。umaren_ts・fetch_log はトリガーで書き換え・削除を拒む。

0B41 の keiba_jv_odds.db とは別のファイル(取得中も 0B41 の読みを止めないため)。
発走前の値として読めるのは「データ区分 1(中間)かつ 発表時刻 ≤ 判断の時点」だけ。読む側は as_of_umaren() を通す。
DB に入れる区分 1 の時点は「そのレースの最後の中間の発表 − THIN_MINUTES 分以降」だけ(間引き。生の gz は全時点)。規則は meta 表に、
レースごとの保持の起点(最後の中間・切る時刻)は race_thin 表に残し、as_of_umaren は保持の外の時点なら「入れていない」として None を返す。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "keiba_jv_umaren.db"
THIN_MINUTES = 60  # レビュー 1: T−30 の窓 10 分を余裕をもって含める

SCHEMA = """
CREATE TABLE IF NOT EXISTS umaren_ts (
    race_id TEXT NOT NULL, data_kind TEXT NOT NULL, announced_at TEXT NOT NULL, fetched_at TEXT NOT NULL,
    pair TEXT NOT NULL, odds REAL, flag TEXT, pop INTEGER,
    n_entries INTEGER, n_runners INTEGER, sale_flag TEXT, sold INTEGER,
    src_file TEXT NOT NULL, src_sha256 TEXT NOT NULL,
    PRIMARY KEY (race_id, data_kind, announced_at, pair)
);
CREATE INDEX IF NOT EXISTS idx_umaren_ts_race ON umaren_ts(race_id, announced_at);
CREATE TABLE IF NOT EXISTS fetch_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, race_id TEXT NOT NULL, key TEXT NOT NULL, mode TEXT NOT NULL,
    started_at TEXT NOT NULL, ended_at TEXT, init_rc INTEGER, open_rc INTEGER, read_rc INTEGER,
    records INTEGER, parsed INTEGER, inserted INTEGER, dup_ignored INTEGER, bad INTEGER, thinned INTEGER,
    file TEXT, file_sha256 TEXT, error TEXT, ok INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_fetch_log_race ON fetch_log(race_id, started_at);
CREATE TABLE IF NOT EXISTS meta (key TEXT NOT NULL, value TEXT NOT NULL, set_at TEXT NOT NULL, PRIMARY KEY (key, set_at));
CREATE TABLE IF NOT EXISTS race_thin (
    race_id TEXT NOT NULL, fetched_at TEXT NOT NULL, last_mid TEXT, cut_at TEXT, n_mid_total INTEGER, n_mid_kept INTEGER,
    PRIMARY KEY (race_id, fetched_at)
);
CREATE TRIGGER IF NOT EXISTS trg_umaren_ts_no_update BEFORE UPDATE ON umaren_ts
BEGIN SELECT RAISE(ABORT, 'umaren_ts is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_umaren_ts_no_delete BEFORE DELETE ON umaren_ts
BEGIN SELECT RAISE(ABORT, 'umaren_ts is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_fetch_log_no_update BEFORE UPDATE ON fetch_log
BEGIN SELECT RAISE(ABORT, 'fetch_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_fetch_log_no_delete BEFORE DELETE ON fetch_log
BEGIN SELECT RAISE(ABORT, 'fetch_log is append-only'); END;
"""


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=30000")
    conn.executescript(SCHEMA)
    return conn


def connect_ro(path: Path | str = DB_PATH) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)


def record_meta(conn: sqlite3.Connection, key: str, value: str, set_at: str) -> None:
    conn.execute("INSERT OR IGNORE INTO meta (key, value, set_at) VALUES (?,?,?)", (key, value, set_at))


def retained_from(conn: sqlite3.Connection, race_id: str) -> str | None:
    """そのレースの区分 1 を DB に入れた起点(cut_at)。複数回取ったときは最も早い物。無ければ None(入れたことがない)。"""
    row = conn.execute("SELECT min(cut_at) FROM race_thin WHERE race_id=?", (race_id,)).fetchone()
    return row[0] if row and row[0] else None


def as_of_umaren(conn: sqlite3.Connection, race_id: str, t: str) -> tuple[str, dict[str, dict]] | None:
    """判断の時点 t(JST ISO)以前の最新の中間オッズ(区分 1)。(発表時刻, {組 "01-02": {odds, flag, pop, sold, n_runners}})。無ければ None。
    区分 2〜5(前日売最終・最終・確定)は返さない(発走前の値ではない)。
    間引きで入れていない時点(t がそのレースの保持の起点 cut_at より前)は None(「無い」と区別するなら retained_from() を見る)。"""
    cut = retained_from(conn, race_id)
    if cut is not None and t < cut:
        return None
    row = conn.execute("SELECT max(announced_at) FROM umaren_ts WHERE race_id=? AND data_kind='1' AND announced_at<=?", (race_id, t)).fetchone()
    if not row or not row[0]:
        return None
    at = row[0]
    out = {}
    for r in conn.execute("SELECT pair, odds, flag, pop, sold, n_runners, n_entries FROM umaren_ts WHERE race_id=? AND data_kind='1' AND announced_at=?",
                          (race_id, at)):
        out[r[0]] = {"odds": r[1], "flag": r[2], "pop": r[3], "sold": r[4], "n_runners": r[5], "n_entries": r[6]}
    return at, out
