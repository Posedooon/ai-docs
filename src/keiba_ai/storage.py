"""SQLiteストレージ層 (docs/data_spec.md のテーブル定義に対応)。

MVPではローカルSQLiteを使用する(docs/data_spec.md 5節)。
生HTML/PDFは保存せず、本モジュールで定義した構造化フィールドのみを保存する。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS races (
    race_id TEXT PRIMARY KEY,
    date TEXT,
    track_code TEXT,
    track_name TEXT,
    race_number INTEGER,
    race_name TEXT,
    grade TEXT,
    surface TEXT,
    distance_m INTEGER,
    direction TEXT,
    weather TEXT,
    track_condition TEXT,
    head_count INTEGER
);

CREATE TABLE IF NOT EXISTS entries (
    race_id TEXT NOT NULL,
    horse_id TEXT,
    post_position INTEGER,
    horse_number INTEGER,
    horse_name TEXT,
    sex_age TEXT,
    weight_carried REAL,
    jockey_name TEXT,
    jockey_id TEXT,
    trainer_name TEXT,
    affiliation TEXT,
    body_weight INTEGER,
    body_weight_diff INTEGER,
    finish_position INTEGER,
    time REAL,
    margin TEXT,
    passing_order TEXT,
    final_3f REAL,
    win_odds REAL,
    popularity INTEGER,
    PRIMARY KEY (race_id, horse_number),
    FOREIGN KEY (race_id) REFERENCES races (race_id)
);

CREATE TABLE IF NOT EXISTS horses (
    horse_id TEXT PRIMARY KEY,
    horse_name TEXT,
    birth_date TEXT,
    sex TEXT,
    trainer_id TEXT,
    owner_name TEXT,
    breeder_name TEXT,
    origin TEXT,
    career_record TEXT,
    sire TEXT,
    dam TEXT
);

CREATE TABLE IF NOT EXISTS odds_history (
    race_id TEXT NOT NULL,
    combination TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    bet_type TEXT NOT NULL,
    odds_value REAL,
    PRIMARY KEY (race_id, combination, captured_at, bet_type),
    FOREIGN KEY (race_id) REFERENCES races (race_id)
);

CREATE TABLE IF NOT EXISTS payouts (
    race_id TEXT NOT NULL,
    bet_type TEXT NOT NULL,
    combination TEXT NOT NULL,
    payout_yen INTEGER,
    popularity_rank INTEGER,
    PRIMARY KEY (race_id, bet_type, combination),
    FOREIGN KEY (race_id) REFERENCES races (race_id)
);

-- 予想の記録(追記のみ・上書き禁止、reports/phase6_design.md 7章-7)
CREATE TABLE IF NOT EXISTS predictions (
    prediction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    race_id TEXT NOT NULL,
    race_date TEXT,
    predicted_at TEXT NOT NULL,
    model_kind TEXT NOT NULL,
    is_primary INTEGER NOT NULL,
    model_hash TEXT,
    rules_hash TEXT,
    code_commit TEXT,
    odds_status TEXT,
    odds_fetched_at TEXT,
    probability_source TEXT,
    probs_json TEXT NOT NULL,
    plan_json TEXT,
    verdict TEXT,
    grade TEXT,
    confidence REAL,
    pre_race_flag TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bias_patterns (
    pattern_id TEXT PRIMARY KEY,
    condition TEXT,
    sample_size INTEGER,
    unique_horse_count INTEGER,
    observed_win_rate REAL,
    market_implied_win_rate REAL,
    edge REAL,
    p_value REAL,
    fdr_adjusted INTEGER,
    valid_from TEXT,
    valid_until TEXT,
    status TEXT
);
"""

# JSON/bool <-> SQLite の変換が必要な列(テーブルごと)
_JSON_COLUMNS = {"bias_patterns": {"condition"}}
_BOOL_COLUMNS = {"bias_patterns": {"fdr_adjusted"}}


# 既存DBに後から追加した列(テーブル → [(列名, 型)])。init_dbで存在しなければ追加する。
_ADDED_COLUMNS: dict[str, list[tuple[str, str]]] = {
    # RaceData02 の文字列(例: "4回 中山 9日目 サラ系３歳以上 オープン ...")。若駒戦・新馬戦の判定用
    "races": [("conditions", "TEXT")],
    # phase16: 中間オッズの値の時点(netkeiba の「オッズ最終更新」)と、オッズ表示の取消・除外で外した馬名(JSON)
    "predictions": [("odds_as_of", "TEXT"), ("scratched_json", "TEXT"),
                    # phase17: オッズの取得元(jra / netkeiba / manual)と、人気に使った単勝オッズの値(馬名→倍率、JSON)
                    ("odds_source", "TEXT"), ("odds_json", "TEXT"),
                    # phase21: 連系の買い目B(参考、JSON。判定には使わない)
                    ("plan_b_json", "TEXT"),
                    # phase25 A: 騎手補正(参考、JSON。判定には使わない)
                    ("jockey_adj_json", "TEXT")],
}


def _migrate(conn: sqlite3.Connection) -> None:
    """列が無い場合のみ ALTER TABLE ADD COLUMN する(冪等、reports/phase3b_design.md R8)。"""
    for table, columns in _ADDED_COLUMNS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, column_type in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}")
    conn.commit()


def init_db(conn: sqlite3.Connection) -> None:
    """data_spec.md 記載の全テーブルを作成する(既存テーブルはスキップ)。"""
    conn.executescript(_SCHEMA)
    conn.commit()
    _migrate(conn)


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _decode_row(table: str, row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    record = _row_to_dict(row)
    for column in _JSON_COLUMNS.get(table, ()):
        if record.get(column) is not None:
            record[column] = json.loads(record[column])
    for column in _BOOL_COLUMNS.get(table, ()):
        if record.get(column) is not None:
            record[column] = bool(record[column])
    return record


def _encode_value(table: str, column: str, value: Any) -> Any:
    if column in _JSON_COLUMNS.get(table, ()) and value is not None:
        return json.dumps(value, ensure_ascii=False)
    if column in _BOOL_COLUMNS.get(table, ()) and value is not None:
        return int(bool(value))
    return value


def _upsert(conn: sqlite3.Connection, table: str, record: dict[str, Any], key_columns: list[str]) -> None:
    """PRIMARY KEY衝突時は上書きするupsertヘルパー。"""
    columns = list(record.keys())
    values = [_encode_value(table, column, record[column]) for column in columns]
    placeholders = ", ".join("?" for _ in columns)
    update_clause = ", ".join(
        f"{column} = excluded.{column}" for column in columns if column not in key_columns
    )
    conflict_target = ", ".join(key_columns)
    sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"
    if update_clause:
        sql += f" ON CONFLICT({conflict_target}) DO UPDATE SET {update_clause}"
    else:
        sql += f" ON CONFLICT({conflict_target}) DO NOTHING"
    conn.execute(sql, values)
    conn.commit()


def _row_factory_conn(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.row_factory = sqlite3.Row
    return conn


# --- races ---------------------------------------------------------------

def insert_race(conn: sqlite3.Connection, race: dict[str, Any]) -> None:
    _upsert(conn, "races", race, key_columns=["race_id"])


def get_race(conn: sqlite3.Connection, race_id: str) -> dict[str, Any] | None:
    _row_factory_conn(conn)
    row = conn.execute("SELECT * FROM races WHERE race_id = ?", (race_id,)).fetchone()
    return _decode_row("races", row)


# --- entries ---------------------------------------------------------------

def insert_entry(conn: sqlite3.Connection, entry: dict[str, Any]) -> None:
    _upsert(conn, "entries", entry, key_columns=["race_id", "horse_number"])


def get_entries_for_race(conn: sqlite3.Connection, race_id: str) -> list[dict[str, Any]]:
    _row_factory_conn(conn)
    rows = conn.execute(
        "SELECT * FROM entries WHERE race_id = ? ORDER BY horse_number", (race_id,)
    ).fetchall()
    return [_decode_row("entries", row) for row in rows]


# --- horses ---------------------------------------------------------------

def insert_horse(conn: sqlite3.Connection, horse: dict[str, Any]) -> None:
    _upsert(conn, "horses", horse, key_columns=["horse_id"])


def get_horse(conn: sqlite3.Connection, horse_id: str) -> dict[str, Any] | None:
    _row_factory_conn(conn)
    row = conn.execute("SELECT * FROM horses WHERE horse_id = ?", (horse_id,)).fetchone()
    return _decode_row("horses", row)


# --- odds_history ------------------------------------------------------------

def insert_odds_history(conn: sqlite3.Connection, odds: dict[str, Any]) -> None:
    _upsert(
        conn,
        "odds_history",
        odds,
        key_columns=["race_id", "combination", "captured_at", "bet_type"],
    )


def get_odds_history_for_race(conn: sqlite3.Connection, race_id: str) -> list[dict[str, Any]]:
    _row_factory_conn(conn)
    rows = conn.execute(
        "SELECT * FROM odds_history WHERE race_id = ? ORDER BY captured_at", (race_id,)
    ).fetchall()
    return [_decode_row("odds_history", row) for row in rows]


# --- payouts ---------------------------------------------------------------

def insert_payout(conn: sqlite3.Connection, payout: dict[str, Any]) -> None:
    _upsert(conn, "payouts", payout, key_columns=["race_id", "bet_type", "combination"])


def get_payouts_for_race(conn: sqlite3.Connection, race_id: str) -> list[dict[str, Any]]:
    _row_factory_conn(conn)
    rows = conn.execute("SELECT * FROM payouts WHERE race_id = ?", (race_id,)).fetchall()
    return [_decode_row("payouts", row) for row in rows]


# --- bias_patterns -----------------------------------------------------------

def upsert_bias_pattern(conn: sqlite3.Connection, pattern: dict[str, Any]) -> None:
    """requirements.md 4.2.1 / data_spec.md 2.6 対応。

    閾値未達・非有意なパターンも status 付きで記録し続ける方針のため、
    既存レコードは削除せず上書き更新する。
    """
    _upsert(conn, "bias_patterns", pattern, key_columns=["pattern_id"])


def get_bias_pattern(conn: sqlite3.Connection, pattern_id: str) -> dict[str, Any] | None:
    _row_factory_conn(conn)
    row = conn.execute(
        "SELECT * FROM bias_patterns WHERE pattern_id = ?", (pattern_id,)
    ).fetchone()
    return _decode_row("bias_patterns", row)
