"""keiba_jv_odds.db・keiba_jv_umaren.db の v2 の形(phase198 設計 4.1)。読み手には元と同じ名前・列の VIEW を見せる。

- 出所の 3 列(fetched_at・src_file・src_sha256。1 回の取得の中で同じ値)を表 src に分け、本体は WITHOUT ROWID・PK だけ。
- 追記だけ: 本体・src・fetch_log(と馬連の meta・race_thin)は UPDATE・DELETE をトリガーで拒む。VIEW には書けない。
- 固定の db.py・db_umaren.py の connect() は v2 のファイルでは VIEW に索引を作ろうとして落ちる(書き手の直し漏れに気づける)。
  書き手は open_writer() を通す(ファイルが v2 なら v2、元の形なら元の connect)。
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from jvodds import db as jdb
from jvodds import db_umaren as udb

USER_VERSION = 198
_NO_CHANGE = """
CREATE TRIGGER IF NOT EXISTS trg_{t}_no_update BEFORE UPDATE ON {t} BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_{t}_no_delete BEFORE DELETE ON {t} BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;
"""
SRC = """
CREATE TABLE IF NOT EXISTS src (
    src_id INTEGER PRIMARY KEY, fetched_at TEXT NOT NULL, src_file TEXT NOT NULL, src_sha256 TEXT NOT NULL,
    UNIQUE (fetched_at, src_file, src_sha256)
);
"""
# 種類ごと: 本体の表・VIEW の名前・本体の列(src_id の後)・VIEW の列の並び(元の表と同じ)・元の形の connect・元のパス
KINDS = {
    "odds": {
        "body": "odds_body", "view": "odds_ts", "path": jdb.DB_PATH, "legacy": jdb.connect,
        "key": ("race_id", "data_kind", "announced_at", "horse_number"),
        "cols": ("win_odds", "win_flag", "win_pop", "place_low", "place_high", "place_flag", "place_pop",
                 "n_entries", "n_runners", "win_sold", "place_sold"),
        "body_sql": """CREATE TABLE IF NOT EXISTS odds_body (
    race_id TEXT NOT NULL, data_kind TEXT NOT NULL, announced_at TEXT NOT NULL, horse_number INTEGER NOT NULL, src_id INTEGER NOT NULL,
    win_odds REAL, win_flag TEXT, win_pop INTEGER, place_low REAL, place_high REAL, place_flag TEXT, place_pop INTEGER,
    n_entries INTEGER, n_runners INTEGER, win_sold INTEGER, place_sold INTEGER,
    PRIMARY KEY (race_id, data_kind, announced_at, horse_number)
) WITHOUT ROWID;""",
        "view_order": ("race_id", "data_kind", "announced_at", "fetched_at", "horse_number", "win_odds", "win_flag", "win_pop",
                       "place_low", "place_high", "place_flag", "place_pop", "n_entries", "n_runners", "win_sold", "place_sold",
                       "src_file", "src_sha256"),
        "extra_tables": ("fetch_log",),
    },
    "umaren": {
        "body": "umaren_body", "view": "umaren_ts", "path": udb.DB_PATH, "legacy": udb.connect,
        "key": ("race_id", "data_kind", "announced_at", "pair"),
        "cols": ("odds", "flag", "pop", "n_entries", "n_runners", "sale_flag", "sold"),
        "body_sql": """CREATE TABLE IF NOT EXISTS umaren_body (
    race_id TEXT NOT NULL, data_kind TEXT NOT NULL, announced_at TEXT NOT NULL, pair TEXT NOT NULL, src_id INTEGER NOT NULL,
    odds REAL, flag TEXT, pop INTEGER, n_entries INTEGER, n_runners INTEGER, sale_flag TEXT, sold INTEGER,
    PRIMARY KEY (race_id, data_kind, announced_at, pair)
) WITHOUT ROWID;""",
        "view_order": ("race_id", "data_kind", "announced_at", "fetched_at", "pair", "odds", "flag", "pop", "n_entries", "n_runners",
                       "sale_flag", "sold", "src_file", "src_sha256"),
        "extra_tables": ("fetch_log", "meta", "race_thin"),
    },
}
_SRC_COLS = {"fetched_at", "src_file", "src_sha256"}


def _legacy_schema(kind: str) -> str:
    """元の形の fetch_log・meta・race_thin の CREATE TABLE・INDEX(元の本体の表と索引は除く。トリガーは v2 で作る)。"""
    src = jdb.SCHEMA if kind == "odds" else udb.SCHEMA
    view = KINDS[kind]["view"]
    stmts = re.findall(r"CREATE (?:TABLE|INDEX)[^;]*;", src)
    return "\n".join(s for s in stmts if not re.search(rf"\b{view}\b", s))


def schema(kind: str) -> str:
    k = KINDS[kind]
    view_cols = ", ".join(f"s.{c}" if c in _SRC_COLS else f"b.{c}" for c in k["view_order"])
    parts = [SRC, k["body_sql"], _legacy_schema(kind),
             f"CREATE VIEW IF NOT EXISTS {k['view']} AS SELECT {view_cols} FROM {k['body']} b JOIN src s ON s.src_id = b.src_id;"]
    return "\n".join(parts)


def triggers(kind: str) -> str:
    return "".join(_NO_CHANGE.format(t=t) for t in (KINDS[kind]["body"], "src", *KINDS[kind]["extra_tables"]))


def is_v2(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='src'").fetchone() is not None


def create(path: Path | str, kind: str, with_triggers: bool = True) -> sqlite3.Connection:
    """新しい v2 のファイルを作る(既にあれば止まる)。移し替えでは写した後にトリガーを付ける(with_triggers=False)。"""
    if Path(path).exists():
        raise FileExistsError(path)
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.executescript(schema(kind) + (triggers(kind) if with_triggers else ""))
    conn.execute(f"PRAGMA user_version={USER_VERSION}")
    return conn


def open_writer(kind: str, path: Path | str | None = None) -> sqlite3.Connection:
    """書き手の入口。ファイルが v2 なら v2 のまま(形は作り直さない)、元の形(か無い)なら元の connect。"""
    k = KINDS[kind]
    p = Path(path or k["path"])
    if p.exists():
        conn = sqlite3.connect(str(p), timeout=30, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=30000")
        if is_v2(conn):
            return conn
        conn.close()
    return k["legacy"](p)


def src_id(conn: sqlite3.Connection, fetched_at: str, src_file: str, sha: str) -> int:
    conn.execute("INSERT OR IGNORE INTO src (fetched_at, src_file, src_sha256) VALUES (?,?,?)", (fetched_at, src_file, sha))
    return conn.execute("SELECT src_id FROM src WHERE fetched_at=? AND src_file=? AND src_sha256=?",
                        (fetched_at, src_file, sha)).fetchone()[0]


def insert(conn: sqlite3.Connection, kind: str, sid: int, key: tuple, values: tuple) -> int:
    """本体に 1 行(INSERT OR IGNORE)。入れたら 1、重複なら 0(元の cur.rowcount と同じ数え方)。"""
    k = KINDS[kind]
    cols = (*k["key"], "src_id", *k["cols"])
    cur = conn.execute(f"INSERT OR IGNORE INTO {k['body']} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       (*key, sid, *values))
    return cur.rowcount
