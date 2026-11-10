"""出馬表のページの騎手名を、DB(結果のページ由来)の書き方にそろえる(phase265)。

DB の騎手名は「減量の印(▲△☆★◇)+ 3 文字まで」(ルメー・Ｃデム)。出馬表は長い名前(ルメール・Ｃデムーロ)で出るので、
そのまま成績の表を名前で引くと見つからない。予想2 で計算する回だけ、計算に渡す写しの名前をここでそろえる。
画面と記録に出す名前は変えない。
"""
from __future__ import annotations

import logging
import sqlite3

logger = logging.getLogger(__name__)

MARKS = "▲△☆★◇"
BODY_LEN = 3


def db_jockey_name(name: str | None) -> str | None:
    """先頭の印を残し、残りを 3 文字までに切る。DB の名前に当てても変わらない。"""
    if not name:
        return name
    s = name.strip()
    i = 0
    while i < len(s) and s[i] in MARKS:
        i += 1
    return s[:i] + s[i:i + BODY_LEN]


def calc_entries(entries: list[dict]) -> list[dict]:
    """計算に渡す写し(騎手名だけ DB の書き方)。元の dict は変えない。"""
    return [dict(e, jockey_name=db_jockey_name(e.get("jockey_name"))) for e in entries]


def unmatched_jockeys(conn: sqlite3.Connection, entries: list[dict], table: dict) -> list[tuple[str, str]]:
    """そろえた名前が騎手の表に無く、同じ jockey_id で DB に別の名前の騎乗がある騎手 → [(出馬表の名前, DB の名前)]。
    DB に騎乗の無い騎手(初騎乗)は入れない。entries は calc_entries の前の物(出馬表の名前)。"""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for e in entries:
        raw, jid = e.get("jockey_name"), e.get("jockey_id")
        name = db_jockey_name(raw)
        if not name or not jid or name in table or jid in seen:
            continue
        seen.add(jid)
        row = conn.execute("SELECT jockey_name, COUNT(*) FROM entries WHERE jockey_id=? AND jockey_name IS NOT NULL "
                           "GROUP BY 1 ORDER BY 2 DESC LIMIT 1", (jid,)).fetchone()
        if row and row[0] != name:
            out.append((raw, row[0]))
    return out
