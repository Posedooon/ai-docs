"""keiba_jv_odds.db(phase130 4 章)。追記だけ。odds_ts・fetch_log はトリガーで書き換え・削除を拒む。

発走前の値として読めるのは「データ区分 1(中間)かつ 発表時刻 ≤ 判断の時点」だけ(レビュー 1)。読む側は as_of() を通す。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "keiba_jv_odds.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS odds_ts (
    race_id TEXT NOT NULL, data_kind TEXT NOT NULL, announced_at TEXT NOT NULL, fetched_at TEXT NOT NULL,
    horse_number INTEGER NOT NULL, win_odds REAL, win_flag TEXT, win_pop INTEGER,
    place_low REAL, place_high REAL, place_flag TEXT, place_pop INTEGER,
    n_entries INTEGER, n_runners INTEGER, win_sold INTEGER, place_sold INTEGER,
    src_file TEXT NOT NULL, src_sha256 TEXT NOT NULL,
    PRIMARY KEY (race_id, data_kind, announced_at, horse_number)
);
CREATE INDEX IF NOT EXISTS idx_odds_ts_race ON odds_ts(race_id, announced_at);
CREATE TABLE IF NOT EXISTS fetch_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, race_id TEXT NOT NULL, key TEXT NOT NULL, mode TEXT NOT NULL,
    started_at TEXT NOT NULL, ended_at TEXT, init_rc INTEGER, open_rc INTEGER, read_rc INTEGER,
    records INTEGER, parsed INTEGER, inserted INTEGER, dup_ignored INTEGER, bad INTEGER,
    file TEXT, file_sha256 TEXT, error TEXT, ok INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_fetch_log_race ON fetch_log(race_id, started_at);
CREATE TRIGGER IF NOT EXISTS trg_odds_ts_no_update BEFORE UPDATE ON odds_ts
BEGIN SELECT RAISE(ABORT, 'odds_ts is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_odds_ts_no_delete BEFORE DELETE ON odds_ts
BEGIN SELECT RAISE(ABORT, 'odds_ts is append-only'); END;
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


def as_of(conn: sqlite3.Connection, race_id: str, t: str) -> tuple[str, dict[int, dict]] | None:
    """判断の時点 t(JST ISO)以前の最新の中間オッズ(区分 1)。(発表時刻, {馬番: {win, win_flag, place_low, place_high, ...}})。無ければ None。
    区分 2〜5(前日売最終・最終・確定)は返さない(発走前の値ではない。設計 3 章)。"""
    row = conn.execute("SELECT max(announced_at) FROM odds_ts WHERE race_id=? AND data_kind='1' AND announced_at<=?", (race_id, t)).fetchone()
    if not row or not row[0]:
        return None
    at = row[0]
    out = {}
    for r in conn.execute("SELECT horse_number, win_odds, win_flag, win_pop, place_low, place_high, place_flag, place_pop, n_entries, n_runners, "
                          "win_sold, place_sold FROM odds_ts WHERE race_id=? AND data_kind='1' AND announced_at=?", (race_id, at)):
        out[r[0]] = {"win": r[1], "win_flag": r[2], "win_pop": r[3], "place_low": r[4], "place_high": r[5], "place_flag": r[6],
                     "place_pop": r[7], "n_entries": r[8], "n_runners": r[9], "win_sold": r[10], "place_sold": r[11]}
    return at, out
