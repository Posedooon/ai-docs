"""phase198 時系列オッズの DB の v2(db_v2・phase198_migrate)のテスト。小さな元の形の DB を作って写し、照合・入れ替え・戻しを確かめる。"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402
from jvodds import db_umaren as udb  # noqa: E402
from jvodds import db_v2 as V  # noqa: E402
import phase198_migrate as M  # noqa: E402

FREE = namedtuple("Usage", "free")
BIG = lambda _p: FREE(10 ** 15)  # noqa: E731


def make_odds(p: Path) -> None:
    c = jdb.connect(p)
    for rid in ("202401010101", "202401010102"):
        for i, at in enumerate(("2024-01-06T09:00:00+09:00", "2024-01-06T10:00:00+09:00", "2024-01-06T10:05:00+09:00")):
            src = (f"2024-01-0{4 + i}T22:00:00+09:00", f"data/raw/{rid}_{i}.txt", f"sha{rid}{i}")
            for num in (1, 2, 3):
                c.execute("INSERT INTO odds_ts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (rid, "1", at, src[0], num, 1.5 * num + i, "", num, 1.1, 1.9, "", num, 3, 3, 1000 + i, 500, src[1], src[2]))
        c.execute("INSERT INTO odds_ts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (rid, "4", "2024-01-06T10:20:00+09:00", "2024-01-08T22:00:00+09:00", 1, 2.0, "", 1, None, None, None, None, 3, 3, 9, 9,
                   "data/raw/x.txt", "shax"))
        c.execute("INSERT INTO fetch_log (race_id, key, mode, started_at, ok) VALUES (?,?,?,?,1)", (rid, "k", "weekly", "2024-01-08T22:00:00"))
    c.close()


def make_umaren(p: Path) -> None:
    c = udb.connect(p)
    rid = "202401010101"
    for i, at in enumerate(("2024-01-06T09:30:00+09:00", "2024-01-06T10:05:00+09:00")):
        for pair in ("01-02", "01-03", "02-03"):
            c.execute("INSERT INTO umaren_ts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (rid, "1", at, "2024-01-08T22:30:00+09:00", pair, 5.5 + i, "", 1, 3, 3, "7", 100 + i, "data/raw/u.gz", "shau"))
    c.execute("INSERT INTO race_thin VALUES (?,?,?,?,?,?)", (rid, "2024-01-08T22:30:00+09:00", "2024-01-06T10:05:00+09:00",
                                                             "2024-01-06T09:05:00+09:00", 5, 2))
    udb.record_meta(c, "thin_minutes", "60", "2024-01-08T22:30:00+09:00")
    c.execute("INSERT INTO fetch_log (race_id, key, mode, started_at, thinned, ok) VALUES (?,?,?,?,?,1)", (rid, "k", "weekly", "x", 3))
    c.close()


@pytest.fixture
def odds(tmp_path):
    p = tmp_path / "keiba_jv_odds.db"
    make_odds(p)
    return p


@pytest.fixture
def umaren(tmp_path):
    p = tmp_path / "keiba_jv_umaren.db"
    make_umaren(p)
    return p


def test_view_columns_match_legacy_table(odds, tmp_path):
    new = tmp_path / "n.db"
    V.create(new, "odds").close()
    a = [r[1:3] for r in sqlite3.connect(odds).execute("PRAGMA table_info(odds_ts)")]
    b = [r[1] for r in sqlite3.connect(new).execute("PRAGMA table_info(odds_ts)")]
    assert [x[0] for x in a] == b


@pytest.mark.parametrize("kind,fixture", [("odds", "odds"), ("umaren", "umaren")])
def test_build_and_verify_pass(kind, fixture, request):
    old = request.getfixturevalue(fixture)
    out = M.build(kind, base=old, chunk=1, free=BIG)
    assert out["rows"] == (20 if kind == "odds" else 6) and M.paths(kind, old)["v2"].exists()
    v = M.verify(kind, base=old, sample=10)
    assert v["pass"], v["checks"]
    assert v["checks"]["race_sha_equal"] and v["checks"]["as_of_equal"] and v["checks"]["no_full_scan"]
    new = sqlite3.connect(M.paths(kind, old)["v2"])
    assert V.is_v2(new) and new.execute("PRAGMA user_version").fetchone()[0] == V.USER_VERSION


def test_as_of_reads_same_through_view(odds):
    M.build("odds", base=odds, free=BIG)
    old, new = M.ro(odds), M.ro(M.paths("odds", odds)["v2"])
    for t in ("2024-01-06T08:00:00+09:00", "2024-01-06T10:01:00+09:00", "9999"):
        assert jdb.as_of(old, "202401010102", t) == jdb.as_of(new, "202401010102", t)
    assert jdb.as_of(new, "202401010102", "2024-01-06T10:01:00+09:00")[0] == "2024-01-06T10:00:00+09:00"


def test_v2_is_append_only_and_legacy_connect_fails(odds):
    M.build("odds", base=odds, free=BIG)
    p = M.paths("odds", odds)["v2"]
    c = sqlite3.connect(p)
    for sql in ("UPDATE odds_body SET win_odds=1", "DELETE FROM odds_body", "DELETE FROM src", "UPDATE fetch_log SET ok=0",
                "INSERT INTO odds_ts (race_id) VALUES ('x')"):
        with pytest.raises(sqlite3.DatabaseError):
            c.execute(sql)
    c.close()
    with pytest.raises(sqlite3.OperationalError):
        jdb.connect(p)  # 固定の connect は VIEW に索引を作れず落ちる(書き手の直し漏れに気づける)


def test_open_writer_and_insert_counts(odds, tmp_path):
    legacy = V.open_writer("odds", odds)
    assert not V.is_v2(legacy)
    legacy.close()
    M.build("odds", base=odds, free=BIG)
    w = V.open_writer("odds", M.paths("odds", odds)["v2"])
    assert V.is_v2(w)
    sid = V.src_id(w, "2024-01-09T22:00:00+09:00", "data/raw/new.txt", "shanew")
    assert sid == V.src_id(w, "2024-01-09T22:00:00+09:00", "data/raw/new.txt", "shanew")
    key = ("202401010103", "1", "2024-01-07T09:00:00+09:00", 1)
    vals = (2.5, "", 1, 1.1, 1.5, "", 1, 8, 8, 10, 5)
    assert V.insert(w, "odds", sid, key, vals) == 1 and V.insert(w, "odds", sid, key, vals) == 0
    row = w.execute("SELECT fetched_at, src_file, win_odds FROM odds_ts WHERE race_id='202401010103'").fetchone()
    assert row == ("2024-01-09T22:00:00+09:00", "data/raw/new.txt", 2.5)


def test_build_stops_when_disk_low_and_removes_tmp(odds):
    with pytest.raises(RuntimeError):
        M.build("odds", base=odds, chunk=1, free=lambda _p: FREE(0))
    p = M.paths("odds", odds)
    assert not p["tmp"].exists() and not p["v2"].exists() and odds.exists()


def _verify_file(kind, old, tmp_path) -> Path:
    v = M.verify(kind, base=old, sample=5)
    v.pop("race_sha")
    f = tmp_path / f"verify_{kind}.json"
    f.write_text(json.dumps(v), encoding="utf-8")
    return f


def _is_v2(p: Path) -> bool:
    c = sqlite3.connect(p)
    try:
        return V.is_v2(c)
    finally:
        c.close()


def test_swap_and_rollback(umaren, tmp_path):
    M.build("umaren", base=umaren, free=BIG)
    vj = _verify_file("umaren", umaren, tmp_path)
    M.swap("umaren", vj, base=umaren, need_ledger=False, need_writers=False)
    p = M.paths("umaren", umaren)
    assert p["v1"].exists() and not p["v2"].exists() and _is_v2(umaren)
    held = sqlite3.connect(umaren)  # 開かれていれば Windows は名前を変えられない = 止まる
    with pytest.raises(PermissionError):
        M.rollback("umaren", base=umaren)
    held.close()
    M.rollback("umaren", base=umaren)
    assert not _is_v2(umaren) and not p["v1"].exists()


def test_swap_refuses_if_old_changed_after_verify(umaren, tmp_path):
    M.build("umaren", base=umaren, free=BIG)
    vj = _verify_file("umaren", umaren, tmp_path)
    c = udb.connect(umaren)
    c.execute("INSERT INTO fetch_log (race_id, key, mode, started_at, ok) VALUES ('r','k','weekly','y',0)")
    c.close()
    with pytest.raises(SystemExit):
        M.swap("umaren", vj, base=umaren, need_ledger=False, need_writers=False)
    assert not M.paths("umaren", umaren)["v1"].exists()


def test_swap_needs_ledger_and_writers(umaren, tmp_path):
    M.build("umaren", base=umaren, free=BIG)
    vj = _verify_file("umaren", umaren, tmp_path)
    with pytest.raises(SystemExit, match="open_writer|台帳"):
        M.swap("umaren", vj, base=umaren, need_ledger=True, need_writers=True)


def test_weekly_window():
    assert M.weekly_window(datetime(2026, 11, 3, 21, 40))  # 火
    assert M.weekly_window(datetime(2026, 11, 4, 0, 30))  # 水の 0 時台
    assert not M.weekly_window(datetime(2026, 11, 4, 10, 0))
