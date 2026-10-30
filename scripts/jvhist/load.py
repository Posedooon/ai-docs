"""蓄積系 RACE の生のファイル(fetch_race.ps1 の出力)を keiba_jv_hist*.db に取り込む(phase163 設計 D5)。

使い方:
  python scripts/jvhist/load.py load --db keiba_jv_hist_dev.db --from 2021-01-01 --to 2024-12-31 data/raw/jravan/race_hist/dev_*.txt
  python scripts/jvhist/load.py counts --db keiba_jv_hist_dev.db

- 残す行は RA・SE・HR・O1(確定 = 区分 4・5)だけ。範囲(--from/--to)の外の日付の行は捨てて数える(設計 D5: 範囲の外の行は捨てる)。
- 同じレースの RA・SE は区分の順位(7 成績 > A/B > 6 > … > 1)と作成日の新しい方を残す。HR は 2(成績)> 1。
- JV のファイル(JVRead の filename)ごとに 1 トランザクション。load_log に件数と生のファイルの sha256 を残す。
- 着順・払戻を読む側の守り(列の許可リスト)は rules.py。ここは取り込みだけ。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvhist import records as R  # noqa: E402
from jvodds import o1 as O1  # noqa: E402

JST = timezone(timedelta(hours=9))
KEEP = ("RA", "SE", "HR", "O1")
O1_FINAL = {"4", "5"}
HR_RANK = {"0": -1, "9": 0, "1": 1, "2": 2}

SCHEMA = """
CREATE TABLE IF NOT EXISTS races (
    race_id TEXT PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL, made_on TEXT NOT NULL,
    track_code TEXT, kai INTEGER, day INTEGER, race_number INTEGER, name TEXT, grade TEXT,
    type_code TEXT, symbol_code TEXT, weight_code TEXT, cond_code TEXT, cond_2 TEXT, cond_3 TEXT, cond_4 TEXT, cond_5 TEXT,
    distance INTEGER, track TEXT, surface TEXT, is_jump INTEGER, course TEXT, post_time TEXT,
    n_entries INTEGER, n_runners INTEGER, n_finished INTEGER, weather TEXT, turf_cond TEXT, dirt_cond TEXT,
    passing_1 TEXT, passing_2 TEXT, passing_3 TEXT, passing_4 TEXT, src_file TEXT
);
CREATE INDEX IF NOT EXISTS idx_races_date ON races(date);
CREATE TABLE IF NOT EXISTS runs (
    race_id TEXT NOT NULL, horse_id TEXT NOT NULL, date TEXT NOT NULL, kind TEXT NOT NULL, made_on TEXT NOT NULL,
    horse_number INTEGER, horse_name TEXT, sex TEXT, age INTEGER, trainer_code TEXT, trainer_name TEXT,
    weight_carried REAL, blinker INTEGER, jockey_code TEXT, jockey_name TEXT, body_weight INTEGER, body_weight_diff INTEGER,
    abnormal TEXT, finish_raw INTEGER, finish INTEGER, time REAL, margin_code TEXT,
    corner_1 INTEGER, corner_2 INTEGER, corner_3 INTEGER, corner_4 INTEGER,
    win_odds REAL, win_pop INTEGER, time_diff REAL, running_style TEXT, src_file TEXT,
    PRIMARY KEY (race_id, horse_id)
);
CREATE INDEX IF NOT EXISTS idx_runs_horse ON runs(horse_id, date);
CREATE TABLE IF NOT EXISTS payouts (
    race_id TEXT NOT NULL, bet_type TEXT NOT NULL, combination TEXT NOT NULL, payout_yen INTEGER, popularity_rank INTEGER,
    kind TEXT NOT NULL, made_on TEXT NOT NULL, src_file TEXT,
    PRIMARY KEY (race_id, bet_type, combination)
);
CREATE TABLE IF NOT EXISTS payout_heads (
    race_id TEXT PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL, made_on TEXT NOT NULL, n_entries INTEGER, n_runners INTEGER,
    refunded TEXT, src_file TEXT
);
CREATE TABLE IF NOT EXISTS odds_final (
    race_id TEXT NOT NULL, data_kind TEXT NOT NULL, made_on TEXT NOT NULL, horse_number INTEGER NOT NULL,
    win_odds REAL, win_flag TEXT, win_pop INTEGER, place_low REAL, place_high REAL, place_flag TEXT, place_pop INTEGER,
    n_entries INTEGER, n_runners INTEGER, src_file TEXT,
    PRIMARY KEY (race_id, data_kind, horse_number)
);
CREATE TABLE IF NOT EXISTS load_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, raw_file TEXT NOT NULL, raw_sha256 TEXT NOT NULL, range_from TEXT, range_to TEXT,
    started_at TEXT NOT NULL, ended_at TEXT, lines INTEGER, kept INTEGER, out_of_range INTEGER, dropped_type INTEGER, bad INTEGER,
    by_type TEXT, jv_files INTEGER, ok INTEGER NOT NULL DEFAULT 0
);
"""


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def connect_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def _newer(rank_new: int, made_new: str, row: tuple | None) -> bool:
    """既存の行(kind, made_on)より新しいか。無ければ True。"""
    if row is None:
        return True
    rank_old = R.KIND_RANK.get(row[0], HR_RANK.get(row[0], -1))
    return (rank_new, made_new) >= (rank_old, row[1])


def put_ra(conn: sqlite3.Connection, ra: R.RA, src: str) -> bool:
    row = conn.execute("SELECT kind, made_on FROM races WHERE race_id=?", (ra.race_id,)).fetchone()
    if not _newer(R.KIND_RANK[ra.kind], ra.made_on, row):
        return False
    conn.execute("INSERT OR REPLACE INTO races VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (ra.race_id, ra.date, ra.kind, ra.made_on, ra.track_code, ra.kai, ra.day, ra.race_number, ra.name, ra.grade,
                  ra.type_code, ra.symbol_code, ra.weight_code, ra.cond_code, *ra.cond_codes, ra.distance, ra.track, ra.surface,
                  int(ra.is_jump), ra.course, ra.post_time, ra.n_entries, ra.n_runners, ra.n_finished, ra.weather, ra.turf_cond,
                  ra.dirt_cond, *ra.passing, src))
    return True


def put_se(conn: sqlite3.Connection, se: R.SE, src: str) -> bool:
    row = conn.execute("SELECT kind, made_on FROM runs WHERE race_id=? AND horse_id=?", (se.race_id, se.horse_id)).fetchone()
    if not _newer(R.KIND_RANK[se.kind], se.made_on, row):
        return False
    conn.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (se.race_id, se.horse_id, se.date, se.kind, se.made_on, se.horse_number, se.horse_name, se.sex, se.age,
                  se.trainer_code, se.trainer_name, se.weight_carried, int(se.blinker), se.jockey_code, se.jockey_name,
                  se.body_weight, se.body_weight_diff, se.abnormal, se.finish_raw, se.finish, se.time, se.margin_code,
                  *se.corners, se.win_odds, se.win_pop, se.time_diff, se.running_style, src))
    return True


def put_hr(conn: sqlite3.Connection, hr: R.HR, src: str) -> bool:
    row = conn.execute("SELECT kind, made_on FROM payout_heads WHERE race_id=?", (hr.race_id,)).fetchone()
    if not _newer(HR_RANK[hr.kind], hr.made_on, row):
        return False
    conn.execute("DELETE FROM payouts WHERE race_id=?", (hr.race_id,))
    conn.execute("INSERT OR REPLACE INTO payout_heads VALUES (?,?,?,?,?,?,?,?)",
                 (hr.race_id, hr.date, hr.kind, hr.made_on, hr.n_entries, hr.n_runners, json.dumps(list(hr.refunded)), src))
    conn.executemany("INSERT OR REPLACE INTO payouts VALUES (?,?,?,?,?,?,?,?)",
                     [(hr.race_id, p.bet_type, p.combination, p.payout_yen, p.popularity_rank, hr.kind, hr.made_on, src) for p in hr.payouts])
    return True


def put_o1(conn: sqlite3.Connection, o: O1.O1Record, src: str) -> bool:
    row = conn.execute("SELECT made_on FROM odds_final WHERE race_id=? AND data_kind=? LIMIT 1", (o.race_id, o.data_kind)).fetchone()
    if row is not None and row[0] > o.made_on:
        return False
    conn.execute("DELETE FROM odds_final WHERE race_id=? AND data_kind=?", (o.race_id, o.data_kind))
    place = {n: (lo, hi, pop) for n, lo, hi, pop in o.place}
    rows = []
    for n, w, pop in o.win:
        lo, hi, ppop = place.get(n, (None, None, None))
        rows.append((o.race_id, o.data_kind, o.made_on, n, w.value, w.flag, pop, lo.value if lo else None, hi.value if hi else None,
                     lo.flag if lo else None, ppop, o.n_entries, o.n_runners, src))
    conn.executemany("INSERT INTO odds_final VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return True


def _date_of(rec: bytes) -> str:
    return R._key(rec)[1]


def load_file(conn: sqlite3.Connection, raw: Path, d_from: str, d_to: str) -> dict:
    """1 つの生のファイルを取り込む。JV のファイル名が変わるごとに commit。"""
    started = now_iso()
    sha = sha256_file(raw)
    if conn.execute("SELECT 1 FROM load_log WHERE raw_sha256=? AND ok=1", (sha,)).fetchone():
        raise SystemExit(f"同じ sha の生のファイルは取り込み済み: {raw.name}")
    st = Counter()
    by_type: Counter = Counter()
    cur_file, jv_files = None, 0
    conn.execute("BEGIN")
    try:
        with raw.open("rb") as f:
            for line in f:
                if not line.strip():
                    continue
                st["lines"] += 1
                try:
                    fname, rec = R.split_line(line)
                except R.ParseError:
                    st["bad"] += 1
                    continue
                if fname != cur_file:
                    if cur_file is not None:
                        conn.execute("COMMIT")
                        conn.execute("BEGIN")
                    cur_file, jv_files = fname, jv_files + 1
                t = R.record_type(rec)
                by_type[t] += 1
                if t not in KEEP:
                    st["dropped_type"] += 1
                    continue
                try:
                    date = _date_of(rec)
                    if not (d_from <= date <= d_to):
                        st["out_of_range"] += 1
                        continue
                    if t == "RA":
                        put_ra(conn, R.parse_ra(rec), fname)
                    elif t == "SE":
                        put_se(conn, R.parse_se(rec), fname)
                    elif t == "HR":
                        put_hr(conn, R.parse_hr(rec), fname)
                    else:
                        o = O1.parse_o1(rec.decode("cp932", "replace"))
                        if o.data_kind not in O1_FINAL:
                            st["dropped_type"] += 1
                            continue
                        put_o1(conn, o, fname)
                    st["kept"] += 1
                except (R.ParseError, O1.ParseError, ValueError):
                    st["bad"] += 1
        conn.execute("INSERT INTO load_log (raw_file, raw_sha256, range_from, range_to, started_at, ended_at, lines, kept, out_of_range, "
                     "dropped_type, bad, by_type, jv_files, ok) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                     (raw.name, sha, d_from, d_to, started, now_iso(), st["lines"], st["kept"], st["out_of_range"], st["dropped_type"],
                      st["bad"], json.dumps(dict(by_type)), jv_files))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return {"raw": raw.name, "sha256": sha, **st, "by_type": dict(by_type), "jv_files": jv_files}


def counts(conn: sqlite3.Connection) -> dict:
    """件数だけ(着順・払戻の値は読まない)。"""
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    out = {
        "races": q("SELECT COUNT(*) FROM races"), "runs": q("SELECT COUNT(*) FROM runs"),
        "payout_races": q("SELECT COUNT(*) FROM payout_heads"), "odds_final_races": q("SELECT COUNT(DISTINCT race_id) FROM odds_final"),
        "date_min": q("SELECT MIN(date) FROM races"), "date_max": q("SELECT MAX(date) FROM races"),
        "races_by_kind": dict(conn.execute("SELECT kind, COUNT(*) FROM races GROUP BY kind").fetchall()),
        "runs_by_kind": dict(conn.execute("SELECT kind, COUNT(*) FROM runs GROUP BY kind").fetchall()),
        "races_by_year": dict(conn.execute("SELECT substr(date,1,4), COUNT(*) FROM races GROUP BY 1").fetchall()),
        "flat_jra_by_year": dict(conn.execute("SELECT substr(date,1,4), COUNT(*) FROM races WHERE is_jump=0 AND kind NOT IN ('A','B') "
                                              "GROUP BY 1").fetchall()),
        "races_without_runs": q("SELECT COUNT(*) FROM races r WHERE NOT EXISTS (SELECT 1 FROM runs u WHERE u.race_id=r.race_id)"),
        "jra_races_without_payout": q("SELECT COUNT(*) FROM races r WHERE kind NOT IN ('A','B') AND NOT EXISTS "
                                      "(SELECT 1 FROM payout_heads p WHERE p.race_id=r.race_id)"),
        "jra_races_without_odds_final": q("SELECT COUNT(*) FROM races r WHERE kind NOT IN ('A','B') AND NOT EXISTS "
                                          "(SELECT 1 FROM odds_final o WHERE o.race_id=r.race_id)"),
        "loads": [dict(zip(("raw_file", "raw_sha256", "kept", "out_of_range", "ok"), r)) for r in
                  conn.execute("SELECT raw_file, raw_sha256, kept, out_of_range, ok FROM load_log ORDER BY seq")],
    }
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    a = sub.add_parser("load")
    a.add_argument("--db", required=True)
    a.add_argument("--from", dest="d_from", required=True)
    a.add_argument("--to", dest="d_to", required=True)
    a.add_argument("raw", nargs="+")
    c = sub.add_parser("counts")
    c.add_argument("--db", required=True)
    ns = ap.parse_args(argv)
    db = Path(ns.db) if Path(ns.db).is_absolute() else ROOT / ns.db
    if ns.mode == "load":
        conn = connect(db)
        for p in ns.raw:
            print(json.dumps(load_file(conn, Path(p), ns.d_from, ns.d_to), ensure_ascii=False))
        conn.close()
    else:
        conn = connect_ro(db)
        print(json.dumps(counts(conn), ensure_ascii=False, indent=1))
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
