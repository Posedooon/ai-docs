"""地方(keiba_nar.db)の期間を絞る読み込み(phase133 P-5)。これからの地方の探索だけで使う。

`scripts/db_window.py` は H003・H009b・phase78 段 B・T6 の固定のハッシュに入っているので変えない(このファイルを別に置いた)。
- end が NAR_LIMIT(2026-06-30)より後なら WindowError(地方の取り置き 2026-07〜09・Forward 2026-10〜 を読まない)。
- 既存の地方のスクリプト(nar_v4_*・phase86〜124 など)は書き換えない。
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from db_window import _COND, TABLES, WindowError, _year_bounds, check_window  # noqa: E402

NAR_DB = Path(__file__).resolve().parents[1] / "keiba_nar.db"
NAR_LIMIT = "2026-06-30"


def load_window_nar(start: str, end: str, tables: dict[str, str] = TABLES, nar_db: Path = NAR_DB,
                    limit: str = NAR_LIMIT) -> sqlite3.Connection:
    """start〜end(両端を含む)の地方のレースの races・entries・payouts だけをメモリの DB に写して返す(元の DB は読み取り専用)。"""
    y0, y1 = _year_bounds(start, end)
    if end > limit:
        raise WindowError(f"地方は {limit} より後を読まない(取り置き 2026-07〜09・Forward): end = {end}")
    conn = sqlite3.connect(":memory:", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{Path(nar_db).as_posix()}?mode=ro' AS n")
    conn.execute("CREATE TEMP TABLE _win (race_id TEXT PRIMARY KEY)")
    conn.execute(f"INSERT INTO _win SELECT race_id FROM n.races WHERE {_COND}", {"y0": y0, "y1": y1, "s": start, "e": end})
    for t, cols in tables.items():
        conn.execute(f"CREATE TABLE {t} AS SELECT {cols} FROM n.{t} WHERE race_id IN (SELECT race_id FROM _win) ORDER BY rowid")
        conn.execute(f"CREATE INDEX idx_{t} ON {t}(race_id)")
    conn.commit()
    conn.execute("DETACH DATABASE n")
    conn.execute("DROP TABLE _win")
    check_window(conn, start, end, tables)
    return conn
