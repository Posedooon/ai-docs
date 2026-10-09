"""朝の予想の履歴の写し(設計 7.2)と、データの完全性の判定(設計 7.7 条件6)。

写し: keiba.db だけから、as_of より前の行を1つの読み取りのトランザクションの中でメモリ上の DB に写す。
挿入は元の rowid の順。全列の sha256・行数・最終日を記録する。完全性の件数・集合は写しの上で数える(同じ時点)。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KEIBA_DB = ROOT / "keiba.db"
BATCH_LOG = ROOT / "logs" / "weekend_batch.log"
JRA_TRACKS = tuple(f"{i:02d}" for i in range(1, 11))

# (表, as_of で絞る条件)。races の日付で絞る表は race_id で結ぶ
_BY_RACE = ("entries", "payouts", "odds_history")
# 予測が conn から読まない表(ページの保存。predict_race はキャッシュを別に受け取る)。写しに入れない
_SKIP = ("page_cache",)


def make_snapshot(as_of: str, src: Path = KEIBA_DB) -> tuple[sqlite3.Connection, dict]:
    mem = sqlite3.connect(":memory:", uri=True)  # uri=True で ATTACH の mode=ro が効く
    mem.execute(f"ATTACH DATABASE 'file:{src.as_posix()}?mode=ro' AS src")
    tables = [r[0] for r in mem.execute("SELECT name FROM src.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
              if r[0] not in _SKIP]
    mem.execute("BEGIN")  # 1つの読み取りのトランザクション
    for t in tables:
        ddl = mem.execute("SELECT sql FROM src.sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
        mem.execute(ddl)
        if t == "races":
            mem.execute(f"INSERT INTO main.{t} SELECT * FROM src.{t} WHERE date < ? ORDER BY rowid", (as_of,))
        elif t in _BY_RACE:
            mem.execute(f"INSERT INTO main.{t} SELECT * FROM src.{t} WHERE race_id IN "
                        f"(SELECT race_id FROM src.races WHERE date < ?) ORDER BY rowid", (as_of,))
        elif t == "predictions":
            mem.execute(f"INSERT INTO main.{t} SELECT * FROM src.{t} WHERE race_date < ? ORDER BY rowid", (as_of,))
        else:
            mem.execute(f"INSERT INTO main.{t} SELECT * FROM src.{t} ORDER BY rowid")
    idx = mem.execute("SELECT sql, tbl_name FROM src.sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchall()
    for sql in [s for s, t in idx if t not in _SKIP]:
        mem.execute(re.sub(r"(?i)^CREATE (UNIQUE )?INDEX (IF NOT EXISTS )?", lambda m: f"CREATE {m.group(1) or ''}INDEX IF NOT EXISTS ", sql))
    mem.execute("COMMIT")
    mem.execute("DETACH DATABASE src")
    h = hashlib.sha256()
    rows = 0
    for t in sorted(tables):
        for row in mem.execute(f"SELECT * FROM {t} ORDER BY rowid"):
            h.update(json.dumps([t, *row], ensure_ascii=False, default=str).encode("utf-8"))
            rows += 1
    through = mem.execute("SELECT MAX(date) FROM races WHERE substr(race_id,5,2) IN (%s)" % ",".join("?" * 10), JRA_TRACKS).fetchone()[0]
    return mem, {"sha256": h.hexdigest(), "rows": rows, "through": through}


def passing_missing_count(conn, day: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM races r WHERE r.date=? AND NOT EXISTS (SELECT 1 FROM entries e WHERE e.race_id=r.race_id "
        "AND e.passing_order IS NOT NULL)", (day,)).fetchone()[0]


# ---- weekend_batch.log の読み方(設計 7.7 条件6 の 2・6) ----
_LINE = re.compile(r"^\S+ \S+ (\w+) weekend_batch (.*)$")
_DAY = re.compile(r"^(\d{4}-\d{2}-\d{2}): (\d+) レース$")


def read_batch_log(d_prev: str, text: str) -> dict:
    """D_prev の行を含む最後の実行で判定する。戻り値 {ok, n, reason}。"""
    lines = text.splitlines()
    idx = None
    for i, line in enumerate(lines):
        m = _LINE.match(line)
        if m:
            dm = _DAY.match(m.group(2))
            if dm and dm.group(1) == d_prev:
                idx = i
    if idx is None:
        return {"ok": False, "n": None, "reason": "log_no_day_line"}
    n = int(_DAY.match(_LINE.match(lines[idx]).group(2)).group(2))
    for line in lines[idx + 1:]:
        m = _LINE.match(line)
        if not m:
            continue
        level, msg = m.groups()
        if msg.startswith("実行の開始"):
            return {"ok": False, "n": n, "reason": "log_new_run_before_done"}
        if level == "ERROR":
            return {"ok": False, "n": n, "reason": "log_error"}
        dm = _DAY.match(msg)
        if dm and dm.group(1) < d_prev:
            return {"ok": False, "n": n, "reason": "log_other_run"}
        if msg.startswith("完了: "):
            try:
                summ = json.loads(msg[len("完了: "):])
            except json.JSONDecodeError:
                return {"ok": False, "n": n, "reason": "log_bad_summary"}
            bad = [k for k in ("pending", "failed", "no_prediction") if summ.get(k)]
            return {"ok": not bad, "n": n, "reason": f"log_summary_{'_'.join(bad)}" if bad else None}
    return {"ok": False, "n": n, "reason": "log_no_done"}


def is_confirmed(conn, race_id: str) -> bool:
    n_fin = conn.execute("select count(*) from entries where race_id=? and finish_position is not null", (race_id,)).fetchone()[0]
    kinds = {r[0] for r in conn.execute("select distinct bet_type from payouts where race_id=?", (race_id,))}
    return n_fin >= 3 and {"単勝", "複勝"} <= kinds


def completeness(snap, prev_rec: dict | None, log_text: str | None) -> dict:
    """7.7 条件6。満たさない・判定できないものが1つでもあれば偽。"""
    if not prev_rec or prev_rec.get("status") != "ok" or not prev_rec.get("d_prev"):
        return {"ok": False, "reason": "prev_list_unconfirmed", "d_prev": None}
    d_prev = prev_rec["d_prev"]
    ext = {r["race_id"] for races in prev_rec["tracks"].values() for r in races}
    # 5c: 場ごとに R が 01 から最終レースまで欠けなく続く(独立の一覧で)
    for track, races in prev_rec["tracks"].items():
        rs = sorted(r["r"] for r in races)
        if rs != list(range(1, rs[-1] + 1)):
            return {"ok": False, "reason": f"external_r_gap:{track}", "d_prev": d_prev}
    if log_text is None:
        return {"ok": False, "reason": "log_missing", "d_prev": d_prev}
    lg = read_batch_log(d_prev, log_text)
    if not lg["ok"]:
        return {"ok": False, "reason": lg["reason"], "d_prev": d_prev}
    n = lg["n"]
    q = "SELECT race_id FROM races WHERE date=? AND substr(race_id,5,2) IN (%s)" % ",".join("?" * 10)
    races = {r[0] for r in snap.execute(q, (d_prev, *JRA_TRACKS))}
    batch = {r[0] for r in snap.execute("SELECT DISTINCT race_id FROM predictions WHERE race_date=? AND model_kind='a1:general' "
                                        "AND pre_race_flag='batch'", (d_prev,))}
    conf = {rid for rid in races if is_confirmed(snap, rid)}
    for name, s in (("races", races), ("batch", batch), ("confirmed", conf), ("external", ext)):
        if len(s) != n:
            return {"ok": False, "reason": f"count_{name}_{len(s)}_vs_{n}", "d_prev": d_prev}
    if not (races == batch == conf == ext):
        return {"ok": False, "reason": "race_id_sets_differ", "d_prev": d_prev}
    through = snap.execute("SELECT MAX(date) FROM races WHERE substr(race_id,5,2) IN (%s)" % ",".join("?" * 10), JRA_TRACKS).fetchone()[0]
    if through != d_prev:
        return {"ok": False, "reason": f"history_through_{through}", "d_prev": d_prev}
    return {"ok": True, "reason": None, "d_prev": d_prev}
