"""scripts/db_window.py(phase58 1章・8章)のテスト。合成の小さな DB だけを使う(本物の DB は読まない)。"""
import re
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import fade_check as fc  # noqa: E402
from hist_recheck import TABLES  # noqa: E402

SCHEMA = {
    "races": "PRIMARY KEY (race_id)",
    "entries": "PRIMARY KEY (race_id, horse_number)",
    "payouts": "PRIMARY KEY (race_id, bet_type, combination)",
}


def _make_db(path: Path, races: list[tuple[str, str | None]], extra_entries: list[str] = ()) -> None:
    """races: (race_id, date)。各レースに馬 3 頭(horse_number の逆の順に挿入 = rowid と主キーの順が逆)と払戻 2 行。"""
    c = sqlite3.connect(path)
    for t, cols in TABLES.items():
        c.execute(f"CREATE TABLE {t} ({cols}, {SCHEMA[t]})")
    for rid, date in races:
        c.execute("INSERT INTO races (race_id, date, race_name) VALUES (?, ?, ?)", (rid, date, f"{path.stem}-{rid}"))
    for rid in [r for r, _ in races] + list(extra_entries):
        for n in (3, 2, 1):
            c.execute("INSERT INTO entries (race_id, horse_number, horse_id, finish_position, win_odds) "
                      "VALUES (?, ?, ?, ?, ?)", (rid, n, f"{path.stem}{rid}{n}", n, 2.0 * n))
        c.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, '単勝', '1', 200)", (rid,))
        c.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, '複勝', '1', 110)", (rid,))
    c.commit()
    c.close()


@pytest.fixture()
def dbs(tmp_path):
    h, m = tmp_path / "hist.db", tmp_path / "main.db"
    # h: 2023〜2026。2024 の date が NULL の行、m と重複する race_id を含む
    _make_db(h, [("202305010101", "2023-03-01"), ("202405010101", "2024-06-01"), ("202405010102", None),
                 ("202405010103", "2024-12-28"), ("202305010199", "2023-10-07"),
                 ("202505010101", "2025-02-01"), ("202605010101", "2026-03-01"), ("202605010201", "2026-10-10")],
             extra_entries=["202406010101"])  # h の entries にだけあり、races は m にだけある race_id
    # m: h と重複する race_id(日付が違う)、m にだけあるレース(rowid の順と race_id の順が逆)
    _make_db(m, [("202406010199", "2024-11-30"), ("202406010101", "2024-02-01"),
                 ("202405010103", "2024-12-29"), ("202305010101", "2023-03-02"),
                 ("202506010101", "2025-05-05"), ("202606010101", "2026-09-27")])
    return h, m


def _dump(conn, t):
    return conn.execute(f"SELECT {TABLES[t]} FROM {t} ORDER BY rowid").fetchall()


def _dates(conn):
    return [d for (d,) in conn.execute("SELECT date FROM races")]


def test_t1_no_rows_outside_window(dbs):
    conn = dw.load_window("2021-01-01", "2024-12-31", hist_db=dbs[0], main_db=dbs[1])
    assert all("2021-01-01" <= d <= "2024-12-31" for d in _dates(conn))
    for t in TABLES:
        ids = {r for (r,) in conn.execute(f"SELECT race_id FROM {t}")}
        assert ids and not any(r[:4] in ("2025", "2026") for r in ids), t
    # 期間の中の race_id がすべて入っている(h 優先・m の重複は除く)
    assert {r for (r,) in conn.execute("SELECT race_id FROM races")} == {
        "202305010101", "202405010101", "202405010103", "202305010199", "202406010199", "202406010101"}


@pytest.mark.parametrize("end", ["2024-12-31", "2023-09-30", "2024-11-30", "2026-12-31"])
def test_t2_same_as_materialize(dbs, monkeypatch, end):
    monkeypatch.setattr(fc, "HIST_DB", dbs[0])
    monkeypatch.setattr(fc, "MAIN_DB", dbs[1])
    old = fc.materialize(end=end)
    new = dw.load_window("1900-01-01", end, hist_db=dbs[0], main_db=dbs[1])
    for t in TABLES:
        assert _dump(new, t) == _dump(old, t), t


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
        for frm in re.finditer(r"FROM ([hm])\.(races|entries|payouts)(.*?)(?=FROM [hm]\.|$)", s, re.S):
            tail = frm.group(3)
            assert re.match(r"\s+WHERE (race_id >= |race_id IN \(SELECT race_id FROM _win)", tail), s


def _plans(conn, sql, params=None):
    return [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params or {})]


def test_t4_index_search_not_full_scan(dbs):
    conn = dw.attach(dbs[0], dbs[1])
    p = {"y0": "2021", "y1": "2025", "s": "2021-01-01", "e": "2024-12-31"}
    for sql in dw.SELECT_WIN:
        plans = _plans(conn, sql, p)
        assert not any(d.startswith("SCAN") for d in plans), plans
        assert any("race_id>? AND race_id<?" in d for d in plans), plans
        conn.execute(sql, p)
    for sql in dw.copy_statements():
        plans = _plans(conn, sql)
        scans = [d for d in plans if d.startswith("SCAN") and "_win" not in d]
        assert not scans, plans
        assert any(d.startswith("SEARCH") and "(race_id=?)" in d for d in plans), plans


def test_t5_attached_dbs_are_read_only(dbs):
    conn = dw.attach(dbs[0], dbs[1])
    for db in ("h", "m"):
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(f"INSERT INTO {db}.races (race_id, date) VALUES ('209901010101', '2099-01-01')")


def test_t6_mid_year_end(dbs):
    conn = dw.load_window("2021-01-01", "2023-09-30", hist_db=dbs[0], main_db=dbs[1])
    assert _dates(conn) == ["2023-03-01"]
    for t in TABLES:
        assert {r for (r,) in conn.execute(f"SELECT race_id FROM {t}")} == {"202305010101"}, t


def test_start_filter_and_bad_range(dbs):
    conn = dw.load_window("2024-01-01", "2024-12-31", hist_db=dbs[0], main_db=dbs[1])
    assert min(_dates(conn)) >= "2024-01-01"
    with pytest.raises(dw.WindowError):
        dw.load_window("2024-12-31", "2024-01-01", hist_db=dbs[0], main_db=dbs[1])
    with pytest.raises(dw.WindowError):
        dw.load_window("2024-1-1", "2024-12-31", hist_db=dbs[0], main_db=dbs[1])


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
    d = dw.describe(conn)
    assert d["rows"] == {"races": 2, "entries": 6, "payouts": 4}
    assert (d["min_date"], d["max_date"]) == ("2023-03-01", "2023-10-07")
    assert len(d["race_id_sha256"]) == 64
