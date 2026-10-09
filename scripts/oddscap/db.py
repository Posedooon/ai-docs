"""keiba_odds.db の表(設計 6章・2.3・7.2)。記録は追記だけ。events と requests はトリガーで書き換え・削除を拒む。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "keiba_odds.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS odds_capture_requests (
    date TEXT NOT NULL, seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, race_id TEXT,
    url TEXT, sent_at TEXT NOT NULL, received_at TEXT, failed_at TEXT, status_code INTEGER, date_header TEXT,
    body_len INTEGER, exception TEXT, bot_detected INTEGER, host TEXT
);
CREATE INDEX IF NOT EXISTS idx_ocr_date ON odds_capture_requests(date);
CREATE TABLE IF NOT EXISTS odds_capture_events (
    date TEXT NOT NULL, seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL,
    detail TEXT, host TEXT
);
CREATE INDEX IF NOT EXISTS idx_oce_date ON odds_capture_events(date);
CREATE TABLE IF NOT EXISTS odds_capture_runs (
    race_id TEXT NOT NULL, target_label TEXT NOT NULL DEFAULT 'T-10', date TEXT NOT NULL,
    scheduled_at TEXT, request_started_at TEXT, sent_at TEXT, received_at TEXT, snapshot_fetched_at TEXT,
    odds_as_of TEXT, post_time_morning TEXT, post_time_at_fetch TEXT, post_time_source TEXT,
    server_received_at TEXT, clock_offset REAL, d_seconds REAL, source TEXT DEFAULT 'jra',
    capture_status TEXT, capture_reason TEXT, quality_reason TEXT, window_status TEXT,
    primary_category INTEGER, link_status TEXT, link_fail_reason TEXT, morning_prediction_id INTEGER,
    decision TEXT, no_odds_at_t10 TEXT, mixed_info INTEGER, n_horses INTEGER, host TEXT, code_commit TEXT,
    worktree_summary TEXT, operation_note TEXT, recorded_at TEXT,
    PRIMARY KEY (race_id, target_label)
);
CREATE TABLE IF NOT EXISTS odds_capture_quotes (
    race_id TEXT NOT NULL, target_label TEXT NOT NULL DEFAULT 'T-10', horse_number INTEGER, horse_name TEXT,
    bet_type TEXT NOT NULL, odds_low REAL, odds_high REAL, is_scratched_display INTEGER, invalid_reason TEXT,
    PRIMARY KEY (race_id, target_label, horse_number, bet_type)
);
CREATE TABLE IF NOT EXISTS prev_day_lists (
    date TEXT NOT NULL, fetched_at TEXT NOT NULL, for_date TEXT NOT NULL, source TEXT NOT NULL,
    races_json TEXT, status TEXT NOT NULL, reason TEXT,
    PRIMARY KEY (for_date, fetched_at)
);
CREATE TABLE IF NOT EXISTS morning_predictions (
    morning_prediction_id INTEGER PRIMARY KEY AUTOINCREMENT, race_id TEXT NOT NULL, predicted_at TEXT NOT NULL,
    as_of TEXT, shutuba_fetched_at TEXT, shutuba_sha256 TEXT, shutuba_going TEXT, post_time TEXT,
    history_snapshot_sha256 TEXT, history_rows INTEGER, history_through TEXT, passing_missing INTEGER,
    completeness_ok INTEGER, completeness_reason TEXT, model_kind TEXT, freeze_ok INTEGER, module_digest TEXT,
    module_baseline_ok INTEGER, code_commit TEXT, dirty INTEGER, dirty_other TEXT, host TEXT, versions_json TEXT,
    probs_json TEXT, plan_json TEXT, verdict TEXT, entries_json TEXT, race_json TEXT, status TEXT, reason TEXT,
    recompute_ok TEXT,
    UNIQUE (race_id, predicted_at)
);
CREATE TABLE IF NOT EXISTS morning_shutuba (
    race_id TEXT NOT NULL, fetched_at TEXT NOT NULL, sha256 TEXT NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY (race_id, fetched_at)
);
CREATE TRIGGER IF NOT EXISTS trg_events_no_update BEFORE UPDATE ON odds_capture_events
BEGIN SELECT RAISE(ABORT, 'odds_capture_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_events_no_delete BEFORE DELETE ON odds_capture_events
BEGIN SELECT RAISE(ABORT, 'odds_capture_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_requests_no_delete BEFORE DELETE ON odds_capture_requests
BEGIN SELECT RAISE(ABORT, 'odds_capture_requests is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_requests_update_once BEFORE UPDATE ON odds_capture_requests
WHEN OLD.received_at IS NOT NULL OR OLD.failed_at IS NOT NULL
  OR NEW.date IS NOT OLD.date OR NEW.seq IS NOT OLD.seq OR NEW.kind IS NOT OLD.kind
  OR NEW.race_id IS NOT OLD.race_id OR NEW.sent_at IS NOT OLD.sent_at
BEGIN SELECT RAISE(ABORT, 'odds_capture_requests: recorded rows cannot change'); END;
"""


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)  # 自動コミット。BEGIN IMMEDIATE は明示
    conn.execute("PRAGMA busy_timeout=30000")
    conn.executescript(SCHEMA)
    return conn
