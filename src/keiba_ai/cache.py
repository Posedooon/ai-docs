"""二段階キャッシュ (docs/scraping_design.md 3.2節)。

JRAは審議によりレース終了後に着順が変更(降着・失格)されることがあるため、
result.html取得直後に即座に恆久キャッシュ化すると訂正前の誤った着順を
永久保持してしまうリスクがある。そのため以下の2段階で管理する:

1. レース終了直後は provisional として保存
2. 24〜48時間後に再取得し、差分がなければ confirmed に昇格
   (差分があれば内容を更新して再度 provisional 扱いに戻す)
3. confirmed になったデータのみを恆久キャッシュとして扱う(再取得不要)

永続化にはSQLiteを使用し、プロセスをまたいでキャッシュを再利用できるようにする。
"""

from __future__ import annotations

import sqlite3
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS page_cache (
    cache_key TEXT PRIMARY KEY,
    content TEXT,
    status TEXT NOT NULL,
    stored_at REAL NOT NULL
);
"""


class TwoStageCache:
    def __init__(
        self,
        conn: sqlite3.Connection,
        clock=time.monotonic,
        reconfirm_after: float = 24 * 3600,
    ) -> None:
        self._conn = conn
        self._clock = clock
        self._reconfirm_after = reconfirm_after
        self._hits = 0
        self._misses = 0
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def get(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT content FROM page_cache WHERE cache_key = ?", (key,)
        ).fetchone()
        if row is None:
            self._misses += 1
            return None
        self._hits += 1
        return row[0]

    def put_provisional(self, key: str, content: str) -> None:
        self._conn.execute(
            "INSERT INTO page_cache (cache_key, content, status, stored_at) "
            "VALUES (?, ?, 'provisional', ?) "
            "ON CONFLICT(cache_key) DO UPDATE SET "
            "content = excluded.content, status = 'provisional', stored_at = excluded.stored_at",
            (key, content, self._clock()),
        )
        self._conn.commit()

    def status(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT status FROM page_cache WHERE cache_key = ?", (key,)
        ).fetchone()
        return row[0] if row else None

    def needs_reconfirmation(self, key: str) -> bool:
        row = self._conn.execute(
            "SELECT status, stored_at FROM page_cache WHERE cache_key = ?", (key,)
        ).fetchone()
        if row is None:
            return False
        status, stored_at = row
        if status != "provisional":
            return False
        return (self._clock() - stored_at) >= self._reconfirm_after

    def confirm(self, key: str, new_content: str) -> str:
        """再取得したnew_contentと既存内容を比較し、confirmed/provisionalを判定する。

        差分がなければconfirmedに昇格する。差分があれば内容を更新した上で
        provisionalに留め、stored_atをリセットして再度reconfirm対象とする。
        """
        row = self._conn.execute(
            "SELECT content FROM page_cache WHERE cache_key = ?", (key,)
        ).fetchone()
        if row is None:
            raise KeyError(key)

        if row[0] == new_content:
            new_status = "confirmed"
            self._conn.execute(
                "UPDATE page_cache SET status = ? WHERE cache_key = ?", (new_status, key)
            )
        else:
            new_status = "provisional"
            self._conn.execute(
                "UPDATE page_cache SET content = ?, status = ?, stored_at = ? WHERE cache_key = ?",
                (new_content, new_status, self._clock(), key),
            )
        self._conn.commit()
        return new_status

    @property
    def hit_rate(self) -> float:
        total = self._hits + self._misses
        return self._hits / total if total else 0.0
