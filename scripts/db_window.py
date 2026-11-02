"""期間を絞って2つの DB を読み込む(phase58 1章・8章)。これからの研究(M003・H016 など)だけで使う。

既存の fade_check.materialize は全行をメモリに写してから end より後を削除するため、取り置き・Forward の行が
一時的にメモリに載る。ここでは DB の読み込みの段階で期間を絞る:
  - races は race_id の年の範囲(主キーの索引)と date で絞る。race_id の先頭4桁は年(2026-10-15 に両 DB で
    年の食い違い 0 件を確認)。
  - entries・payouts は対象の race_id で主キーの索引から探すので、範囲の外の行は読まない。
  - 結果の中身と行の順は materialize(end) と同じ(h → m、各 DB の元の rowid の順。m は h に同じ race_id が
    あれば除く)。
限界: end が年の途中なら、end と同じ年の end より後の races の行(着順の列は無い)は条件の判定のために
SQLite の内部でページとして読まれ得る(Python・メモリの表には渡らない)。end を年末にすればこれも無い。
凍結の対象(model_freeze)と既存の materialize・union_connection は変えない。

注意:
  - 前提: race_id の先頭4桁 = date の年。違う行は黙って落ちる(materialize とは結果が違う)。2026-10-15 に両 DB で
    食い違い 0 件(phase58 9章)。DB を取り込み直したら数え直す。
  - start は model_v2.build_dataset の慣らし(最初の日から 180 日)と履歴の起点になる。既存の結果と比べるときは
    start を DB の最初の日以前にする(両 DB の最初の日は 2020-01-05)。
  - 読み込みの間(本物の DB で約 2 秒)は両 DB に読み取りのロックを持つ。取り込みの一括処理の時間帯は避ける
    (materialize も同じ)。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hist_recheck import HIST_DB, MAIN_DB, TABLES  # noqa: E402


class WindowError(RuntimeError):
    """写した行が期間の外にある・期間の指定が正しくない。"""


def _year_bounds(start: str, end: str) -> tuple[str, str]:
    try:
        ok = all(len(s) == 10 and dt.date.fromisoformat(s).isoformat() == s for s in (start, end)) and start <= end
    except (TypeError, ValueError):
        ok = False
    if not ok:
        raise WindowError(f"期間の指定が正しくない(YYYY-MM-DD、start <= end): {start} 〜 {end}")
    return start[:4], str(int(end[:4]) + 1)


_COND = "race_id >= :y0 AND race_id < :y1 AND date BETWEEN :s AND :e"
# 対象の race_id(src = 'h' / 'm')。m は h に同じ race_id があれば除く(materialize と同じ)。
# 同じ race_id は同じ年なので、除くための h.races の読み込みも年の範囲に絞る。
SELECT_WIN = [
    f"INSERT INTO _win SELECT race_id, 'h' FROM h.races WHERE {_COND}",
    f"INSERT INTO _win SELECT race_id, 'm' FROM m.races WHERE {_COND} AND race_id NOT IN "
    "(SELECT race_id FROM h.races WHERE race_id >= :y0 AND race_id < :y1)",
]


def copy_statements(tables: dict[str, str] = TABLES) -> list[str]:
    """表を写す文(_win の race_id だけ。各 DB の元の rowid の順)。テストの実行計画の確かめにも使う。"""
    out = []
    for t, cols in tables.items():
        out.append(f"CREATE TABLE {t} AS SELECT {cols} FROM h.{t} "
                   f"WHERE race_id IN (SELECT race_id FROM _win) ORDER BY rowid")
        out.append(f"INSERT INTO {t} SELECT {cols} FROM m.{t} "
                   f"WHERE race_id IN (SELECT race_id FROM _win WHERE src = 'm') ORDER BY rowid")
    return out


def attach(hist_db: Path = HIST_DB, main_db: Path = MAIN_DB) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", uri=True)  # uri=True で ATTACH の mode=ro が効く
    conn.execute(f"ATTACH DATABASE 'file:{Path(hist_db).as_posix()}?mode=ro' AS h")
    conn.execute(f"ATTACH DATABASE 'file:{Path(main_db).as_posix()}?mode=ro' AS m")
    conn.execute("CREATE TEMP TABLE _win (race_id TEXT PRIMARY KEY, src TEXT NOT NULL)")
    return conn


def load_window(start: str, end: str, tables: dict[str, str] = TABLES,
                hist_db: Path = HIST_DB, main_db: Path = MAIN_DB) -> sqlite3.Connection:
    """start〜end(両端を含む)のレースの races・entries・payouts だけをメモリの DB に写して返す(元の DB は読み取り専用)。"""
    y0, y1 = _year_bounds(start, end)
    conn = attach(hist_db, main_db)
    p = {"y0": y0, "y1": y1, "s": start, "e": end}
    for sql in SELECT_WIN:
        conn.execute(sql, p)
    for sql in copy_statements(tables):
        conn.execute(sql)
    for t in tables:
        conn.execute(f"CREATE INDEX idx_{t} ON {t}(race_id)")
    conn.commit()
    conn.execute("DETACH DATABASE h")
    conn.execute("DETACH DATABASE m")
    conn.execute("DROP TABLE _win")
    check_window(conn, start, end, tables)
    return conn


def check_window(conn: sqlite3.Connection, start: str, end: str, tables: dict[str, str] = TABLES) -> None:
    """全表の行が期間の中のレースだけであることを確かめる。外なら WindowError。"""
    lo, hi = conn.execute("SELECT min(date), max(date) FROM races").fetchone()
    if lo is not None and not (start <= lo and hi <= end):
        raise WindowError(f"races の日付が期間の外: {lo} 〜 {hi}")
    for t in tables:
        if t == "races":
            continue
        n = conn.execute(f"SELECT count(*) FROM {t} WHERE race_id NOT IN (SELECT race_id FROM races)").fetchone()[0]
        if n:
            raise WindowError(f"{t} に期間の中の races に無い行が {n} 行")


def describe(conn: sqlite3.Connection, start: str, end: str, tables: dict[str, str] = TABLES) -> dict:
    """指定の期間・写した行数・日付の範囲・race_id の集合のハッシュ(結果の列は読まない)。"""
    ids = [r[0] for r in conn.execute("SELECT race_id FROM races ORDER BY race_id")]
    lo, hi = conn.execute("SELECT min(date), max(date) FROM races").fetchone()
    return {"start": start, "end": end, "rows": {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables},
            "min_date": lo, "max_date": hi,
            "race_id_sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest()}
