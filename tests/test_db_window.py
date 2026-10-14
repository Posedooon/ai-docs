"""scripts/db_window.py(phase58 1章・8章・9章)のテスト。合成の小さな DB を使う(本物の DB は実行計画だけ)。"""
import hashlib
import re
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import fade_check as fc  # noqa: E402
from hist_recheck import HIST_DB, MAIN_DB, TABLES  # noqa: E402

# 本物の DB と同じ表の定義(2026-10-15 に sqlite_master で確認)
DDL = [
    "CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT, track_code TEXT, track_name TEXT, race_number INTEGER, "
    "race_name TEXT, grade TEXT, surface TEXT, distance_m INTEGER, direction TEXT, weather TEXT, track_condition TEXT, "
    "head_count INTEGER, conditions TEXT)",
    "CREATE TABLE entries (race_id TEXT NOT NULL, horse_id TEXT, post_position INTEGER, horse_number INTEGER, "
    "horse_name TEXT, sex_age TEXT, weight_carried REAL, jockey_name TEXT, jockey_id TEXT, trainer_name TEXT, "
    "affiliation TEXT, body_weight INTEGER, body_weight_diff INTEGER, finish_position INTEGER, time REAL, margin TEXT, "
    "passing_order TEXT, final_3f REAL, win_odds REAL, popularity INTEGER, PRIMARY KEY (race_id, horse_number), "
    "FOREIGN KEY (race_id) REFERENCES races (race_id))",
    "CREATE TABLE payouts (race_id TEXT NOT NULL, bet_type TEXT NOT NULL, combination TEXT NOT NULL, payout_yen INTEGER, "
    "popularity_rank INTEGER, PRIMARY KEY (race_id, bet_type, combination), FOREIGN KEY (race_id) REFERENCES races (race_id))",
]


def _make_db(path: Path, races: list[tuple[str, str | None]], extra_entries: list[str] = ()) -> None:
    """races: (race_id, date)。各レースに馬 3 頭(horse_number の逆の順に挿入 = rowid と主キーの順が逆)と払戻 2 行。"""
    c = sqlite3.connect(path)
    for s in DDL:
        c.execute(s)
    for rid, date in races:
        c.execute("INSERT INTO races (race_id, date, race_name, distance_m) VALUES (?, ?, ?, 1600)",
                  (rid, date, f"{path.stem}-{rid}"))
    for rid in [r for r, _ in races] + list(extra_entries):
        for n in (3, 2, 1):
            c.execute("INSERT INTO entries (race_id, horse_number, horse_id, finish_position, win_odds, time) "
                      "VALUES (?, ?, ?, ?, ?, ?)", (rid, n, f"{path.stem}{rid}{n}", n, 2.0 * n, 95.5))
        c.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, '単勝', '1', 200)", (rid,))
        c.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, '複勝', '1', 110)", (rid,))
    c.commit()
    c.close()


@pytest.fixture()
def dbs(tmp_path):
    h, m = tmp_path / "hist.db", tmp_path / "main.db"
    # h: 2023〜2026。date が NULL の行、m と重複する race_id(日付が違う)を含む
    _make_db(h, [("202305010101", "2023-03-01"), ("202405010101", "2024-06-01"), ("202405010102", None),
                 ("202405010103", "2024-12-28"), ("202405010104", "2024-12-20"), ("202305010199", "2023-10-07"),
                 ("202505010101", "2025-02-01"), ("202605010101", "2026-03-01"), ("202605010201", "2026-10-10")],
             # h の entries にだけあり races は m にだけある race_id / どの races にも無い race_id
             extra_entries=["202406010101", "202407010101"])
    # m: h と重複する race_id(h は NULL・h は end より後で m は end 以内 など)、m にだけあるレース(rowid と race_id の順が逆)
    _make_db(m, [("202406010199", "2024-11-30"), ("202406010101", "2024-02-01"), ("202405010102", "2024-05-05"),
                 ("202405010104", "2024-10-01"), ("202405010103", "2024-12-29"), ("202305010101", "2023-03-02"),
                 ("202506010101", "2025-05-05"), ("202606010101", "2026-09-27")],
             extra_entries=["202407010101"])
    return h, m


def _dump(conn, t):
    """値と型(typeof)を並べて比べる(2 と 2.0 の違いも見る)。"""
    cols = [c.strip() for c in TABLES[t].split(",")]
    sel = ", ".join(f"{c}, typeof({c})" for c in cols)
    return conn.execute(f"SELECT {sel} FROM {t} ORDER BY rowid").fetchall()


def _dates(conn):
    return [d for (d,) in conn.execute("SELECT date FROM races")]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_t1_no_rows_outside_window(dbs):
    conn = dw.load_window("2021-01-01", "2024-12-31", hist_db=dbs[0], main_db=dbs[1])
    assert all("2021-01-01" <= d <= "2024-12-31" for d in _dates(conn))
    for t in TABLES:
        ids = {r for (r,) in conn.execute(f"SELECT race_id FROM {t}")}
        assert ids and not any(r[:4] in ("2025", "2026") for r in ids), t
    # 期間の中の race_id がすべて入っている(h 優先・m の重複は除く。h が NULL・h が範囲の外の重複は落ちる)
    assert {r for (r,) in conn.execute("SELECT race_id FROM races")} == {
        "202305010101", "202405010101", "202405010103", "202405010104", "202305010199", "202406010199", "202406010101"}
    assert conn.execute("SELECT count(*) FROM entries WHERE race_id = '202407010101'").fetchone()[0] == 0


@pytest.mark.parametrize("end", ["2024-12-31", "2023-09-30", "2024-11-30", "2024-12-25", "2026-12-31"])
def test_t2_same_as_materialize(dbs, monkeypatch, end):
    monkeypatch.setattr(fc, "HIST_DB", dbs[0])
    monkeypatch.setattr(fc, "MAIN_DB", dbs[1])
    old = fc.materialize(end=end)
    new = dw.load_window("1900-01-01", end, hist_db=dbs[0], main_db=dbs[1])
    for t in TABLES:
        assert _dump(new, t) == _dump(old, t), t
        assert new.execute(f"PRAGMA table_info({t})").fetchall() == old.execute(f"PRAGMA table_info({t})").fetchall(), t


def test_year_mismatch_differs_from_materialize(tmp_path, monkeypatch):
    """前提(race_id の年 = date の年)が崩れると、その行は落ちて materialize と違う結果になる(docstring の注意の確認)。"""
    h, m = tmp_path / "h.db", tmp_path / "m.db"
    _make_db(h, [("202305019999", "2024-03-03"), ("202405010101", "2024-06-01")])
    _make_db(m, [])
    monkeypatch.setattr(fc, "HIST_DB", h)
    monkeypatch.setattr(fc, "MAIN_DB", m)
    old = {r for (r,) in fc.materialize(end="2024-12-31").execute("SELECT race_id FROM races")}
    new = {r for (r,) in dw.load_window("2024-01-01", "2024-12-31", hist_db=h, main_db=m).execute("SELECT race_id FROM races")}
    assert old == {"202305019999", "202405010101"} and new == {"202405010101"}


def test_t3_every_read_of_attached_tables_is_filtered(dbs, monkeypatch):
    seen = []
    orig = dw.attach

    def traced(*a, **k):
        c = orig(*a, **k)
        c.set_trace_callback(seen.append)
        return c

    monkeypatch.setattr(dw, "attach", traced)
    dw.load_window("2021-01-01", "2024-12-31", hist_db=dbs[0], main_db=dbs[1])
    reads = [s for s in seen if re.search(r"\b[hm]\.(races|entries|payouts)\b", s)]
    assert len(reads) == 2 + 2 * len(TABLES)
    for s in reads:
        for f in re.finditer(r"FROM [hm]\.\w+", s):
            assert re.match(r"\s+WHERE (race_id >= |race_id IN \(SELECT race_id FROM _win)", s[f.end():]), s


def _check_plans(conn):
    p = {"y0": "2021", "y1": "2025", "s": "2021-01-01", "e": "2024-12-31"}
    for sql in dw.SELECT_WIN:
        plans = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, p)]
        assert not any(d.startswith("SCAN") for d in plans), plans
        assert any("race_id>? AND race_id<?" in d for d in plans), plans
    for sql in dw.copy_statements():
        plans = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql)]
        assert not [d for d in plans if d.startswith("SCAN") and "_win" not in d], plans
        assert any(d.startswith("SEARCH") and "(race_id=?)" in d for d in plans), plans


def test_t4_index_search_not_full_scan(dbs):
    _check_plans(dw.attach(dbs[0], dbs[1]))


@pytest.mark.skipif(not (HIST_DB.exists() and MAIN_DB.exists()), reason="本物の DB が無い")
def test_t4_real_db_plans():
    """本物の DB でも同じ実行計画か(EXPLAIN QUERY PLAN だけ。行は読まない)。"""
    _check_plans(dw.attach())


def test_t5_attached_dbs_are_read_only(dbs):
    before = [_sha(p) for p in dbs]
    conn = dw.attach(dbs[0], dbs[1])
    for db in ("h", "m"):
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(f"INSERT INTO {db}.races (race_id, date) VALUES ('209901010101', '2099-01-01')")
    conn.close()
    dw.load_window("2021-01-01", "2024-12-31", hist_db=dbs[0], main_db=dbs[1]).close()
    assert [_sha(p) for p in dbs] == before


def test_t6_mid_year_end(dbs):
    conn = dw.load_window("2021-01-01", "2023-09-30", hist_db=dbs[0], main_db=dbs[1])
    assert _dates(conn) == ["2023-03-01"]
    for t in TABLES:
        assert {r for (r,) in conn.execute(f"SELECT race_id FROM {t}")} == {"202305010101"}, t


@pytest.mark.parametrize("start,end", [("2024-12-31", "2024-01-01"), ("2024-1-1", "2024-12-31"),
                                       ("2024/01/01", "2024-12-31"), ("2024-01-01", "x024-12-31"),
                                       ("2024-02-30", "2024-12-31")])
def test_bad_range(dbs, start, end):
    with pytest.raises(dw.WindowError):
        dw.load_window(start, end, hist_db=dbs[0], main_db=dbs[1])


def test_start_filter(dbs):
    conn = dw.load_window("2024-01-01", "2024-12-31", hist_db=dbs[0], main_db=dbs[1])
    assert min(_dates(conn)) >= "2024-01-01"


def test_check_window_detects_outside_rows():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE races (race_id, date)")
    conn.execute("CREATE TABLE entries (race_id)")
    conn.execute("INSERT INTO races VALUES ('202501010101', '2025-01-05')")
    with pytest.raises(dw.WindowError):
        dw.check_window(conn, "2024-01-01", "2024-12-31", {"races": "", "entries": ""})
    conn.execute("DELETE FROM races")
    conn.execute("INSERT INTO entries VALUES ('202501010101')")
    with pytest.raises(dw.WindowError):
        dw.check_window(conn, "2024-01-01", "2024-12-31", {"races": "", "entries": ""})


def test_describe_counts(dbs):
    conn = dw.load_window("2023-01-01", "2023-12-31", hist_db=dbs[0], main_db=dbs[1])
    d = dw.describe(conn, "2023-01-01", "2023-12-31")
    assert (d["start"], d["end"]) == ("2023-01-01", "2023-12-31")
    assert d["rows"] == {"races": 2, "entries": 6, "payouts": 4}
    assert (d["min_date"], d["max_date"]) == ("2023-03-01", "2023-10-07")
    assert len(d["race_id_sha256"]) == 64
