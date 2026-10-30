"""危険度 R2〜R4 の JV 版(phase163 設計 §3。phase116 2.1 の閾値そのまま)と、counts が読める列の許可リスト(設計 D2 (g))。

- R2 前走逃げ勝ち: 前走(中央、365 日以内)が 1着 かつ 最初のコーナーの順位が 1(graded_special.prev_front_win・phase116 lead_win と同じ)。
- R3 前走で大敗: 前走(中央)が 4着以下 かつ 1着とのタイム差 ≥ 2.0 秒 × 前走の距離 / 1600(phase110 loss_kind の big)。
- R4 休み明け: 直前の走(中央・地方を合わせる)から ≥ 90 日(phase114 REST_LONG)。
- 前走 = 対象の日より前の最後の走(取消・除外は走に数えない)。R2・R3 は前走が中央(区分 A・B でない)でなければ None。
- None = 判定できない(R の和では 0)。当日の着順・払戻・オッズは受け取らない。

許可リスト: 対象レースは発走前の値(単勝オッズ・人気・頭数・発走時刻・馬番)だけ、前走(対象の日より前の行)は着順・通過順・着差・距離・日付だけ。
対象レースの着順・払戻・3着内は run だけが読む。check_sql() で SQL の列を照合し、テストで守る。
"""
from __future__ import annotations

import re
import sqlite3
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date as _date

REST_LONG = 90
LEAD_DAYS = 365
BIG_LOSS, BASE_DIST = 2.0, 1600
R_NAMES = ("R2", "R3", "R4")
LOCAL_KINDS = {"A", "B"}

ALLOWED = {
    # counts が対象レースから読んでよい列(発走前の値)
    "pre": {"races": {"race_id", "date", "kind", "track_code", "race_number", "name", "grade", "type_code", "cond_code", "cond_2", "cond_3",
                      "cond_4", "cond_5", "distance", "track", "surface", "is_jump", "post_time", "n_entries", "n_runners"},
            "runs": {"race_id", "horse_id", "date", "kind", "horse_number", "abnormal", "win_odds", "win_pop"},
            "odds_final": {"race_id", "data_kind", "horse_number", "win_odds", "win_flag", "win_pop", "place_low", "place_high", "place_flag",
                           "place_pop", "n_entries", "n_runners"}},
    # 前走(対象の日より前の行)から読んでよい列
    "prev": {"runs": {"race_id", "horse_id", "date", "kind", "abnormal", "finish", "corner_1", "corner_2", "corner_3", "corner_4", "time_diff"},
             "races": {"race_id", "date", "kind", "distance"}},
    # run だけが読む列
    "run": {"runs": {"race_id", "horse_id", "date", "finish", "abnormal"}, "payouts": {"race_id", "bet_type", "combination", "payout_yen"},
            "payout_heads": {"race_id", "refunded"}},
}
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SQL_WORDS = {"select", "from", "where", "and", "or", "not", "in", "between", "order", "by", "group", "limit", "as", "on", "join", "left",
              "inner", "is", "null", "distinct", "count", "min", "max", "sum", "substr", "exists", "having", "asc", "desc", "like", "case",
              "when", "then", "else", "end", "coalesce", "abs", "round", "cast", "integer", "real", "text"}


def check_sql(sql: str, role: str) -> None:
    """SQL に出る識別子が、役割(pre / prev / run)の許可リストの表と列だけかを確かめる。違えば ValueError。"""
    allowed = ALLOWED[role]
    ok = set(allowed) | {c for cols in allowed.values() for c in cols}
    for w in _WORD.findall(re.sub(r"'[^']*'", "", sql)):
        lw = w.lower()
        if lw in _SQL_WORDS or lw in ok or re.fullmatch(r"[a-z]", lw):
            continue
        raise ValueError(f"許可リストに無い識別子 {w!r}(役割 {role})")


def q(conn: sqlite3.Connection, sql: str, role: str, params=()) -> list:
    check_sql(sql, role)
    return conn.execute(sql, params).fetchall()


@dataclass(frozen=True)
class Run:
    date: str
    race_id: str
    kind: str
    finish: int | None
    first_corner: int | None
    time_diff: float | None
    distance: int | None


def first_corner(corners) -> int | None:
    for c in corners:
        if c:
            return int(c)
    return None


def days_between(a: str, b: str) -> int:
    return (_date.fromisoformat(b) - _date.fromisoformat(a)).days


class Index:
    """horse_id → 走の列(日付順)。取消・除外(abnormal が 取消/発走除外/競走除外)は走に数えない。"""

    def __init__(self, runs: dict[str, list[Run]]):
        self.runs = {h: sorted(v, key=lambda r: (r.date, r.race_id)) for h, v in runs.items()}
        self._dates = {h: [r.date for r in v] for h, v in self.runs.items()}

    @classmethod
    def from_db(cls, conn: sqlite3.Connection, until: str) -> "Index":
        sql = ("SELECT u.horse_id, u.date, u.race_id, u.kind, u.finish, u.corner_1, u.corner_2, u.corner_3, u.corner_4, u.time_diff, r.distance "
               "FROM runs u LEFT JOIN races r ON r.race_id = u.race_id WHERE u.date < ? AND (u.abnormal IS NULL OR u.abnormal NOT IN ('取消', '発走除外', '競走除外'))")
        acc: dict[str, list[Run]] = {}
        for hid, d, rid, kind, fin, c1, c2, c3, c4, td, dist in q(conn, sql, "prev", (until,)):
            acc.setdefault(hid, []).append(Run(d, rid, kind, fin, first_corner((c1, c2, c3, c4)), td, dist))
        return cls(acc)

    def prev_run(self, hid: str, date: str) -> Run | None:
        ds = self._dates.get(hid)
        if not ds:
            return None
        i = bisect_left(ds, date)
        return self.runs[hid][i - 1] if i else None

    def r_flags(self, hid: str, date: str) -> dict[str, bool | None]:
        p = self.prev_run(hid, date)
        if p is None:
            return {"R2": None, "R3": None, "R4": None}
        gap = days_between(p.date, date)
        jra = p.kind not in LOCAL_KINDS
        r2 = (p.finish == 1 and p.first_corner == 1 and gap <= LEAD_DAYS) if (jra and p.first_corner is not None and p.finish) else None
        if jra and p.finish and p.time_diff is not None and p.distance:
            r3 = p.finish >= 4 and p.time_diff >= BIG_LOSS * p.distance / BASE_DIST
        else:
            r3 = None
        return {"R2": r2, "R3": r3, "R4": gap >= REST_LONG}


def r_sum(flags: dict[str, bool | None], names=R_NAMES) -> int:
    return sum(1 for k in names if flags.get(k))
