"""phase198 時系列オッズの DB の v2(db_v2・phase198_migrate)のテスト。小さな元の形の DB を作って写し、照合・入れ替え・戻しを確かめる。"""
from __future__ import annotations

import json
import sqlite3
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import pytest

from jvodds import db as jdb
from jvodds import db_umaren as udb
from jvodds import db_v2 as V
import phase198_migrate as M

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


def test_swap_needs_ledger_and_writers(umaren, tmp_path, monkeypatch):
    M.build("umaren", base=umaren, free=BIG)
    vj = _verify_file("umaren", umaren, tmp_path)
    ledger, writer = tmp_path / "ledger.md", tmp_path / "w.py"
    ledger.write_text("| 2026-11-05 | 別の行 |\n", encoding="utf-8")
    writer.write_text("conn = udb.connect()\n", encoding="utf-8")
    monkeypatch.setattr(M, "LEDGER", ledger)  # 本物の台帳・書き手の状態に左右されない(段 1・2 の後も守りを確かめる)
    monkeypatch.setattr(M, "WRITERS", (writer,))
    with pytest.raises(SystemExit, match="台帳"):
        M.swap("umaren", vj, base=umaren, need_ledger=True, need_writers=False)
    with pytest.raises(SystemExit, match="open_writer"):
        M.swap("umaren", vj, base=umaren, need_ledger=False, need_writers=True)
    assert not M.paths("umaren", umaren)["v1"].exists()


def test_weekly_window():
    assert M.weekly_window(datetime(2026, 11, 3, 21, 40))  # 火
    assert M.weekly_window(datetime(2026, 11, 4, 0, 30))  # 水の 0 時台
    assert not M.weekly_window(datetime(2026, 11, 4, 10, 0))


def test_fetch_ingest_same_rows_in_legacy_and_v2(tmp_path, monkeypatch):
    """段 2: fetch.py は元の形なら今と同じ、v2 なら本体と src へ。VIEW から見える行・数え方・as_of が同じ。"""
    from jvodds import fetch
    from test_jvodds_o1 import _rec
    monkeypatch.setattr(fetch, "ROOT", tmp_path)
    raw = tmp_path / "r.txt"
    raw.write_text("f1\t" + _rec(mmddhhmm="10251400") + "\nf1\t" + _rec(mmddhhmm="10251420") + "\nf1\t" + _rec(kind="4", mmddhhmm="        ") + "\n",
                   encoding="cp932")
    old = V.open_writer("odds", tmp_path / "old.db")  # 無ければ元の connect で作る
    V.create(tmp_path / "new.db", "odds").close()
    new = V.open_writer("odds", tmp_path / "new.db")
    assert not V.is_v2(old) and V.is_v2(new)
    a = fetch.ingest_file(old, raw, "2026-10-26T21:00:00+09:00")
    b = fetch.ingest_file(new, raw, "2026-10-26T21:00:00+09:00")
    assert a == b and a["inserted"] == 12 and a["dup_ignored"] == 0
    q = "SELECT * FROM odds_ts ORDER BY race_id, data_kind, announced_at, horse_number"
    assert old.execute(q).fetchall() == new.execute(q).fetchall()
    assert new.execute("SELECT count(*) FROM src").fetchone()[0] == 1  # 1 回の取得に 1 行
    again = fetch.ingest_file(new, raw, "2026-10-26T22:00:00+09:00")
    assert again["inserted"] == 0 and again["dup_ignored"] == 12
    for t in ("2026-10-25T14:25:00+09:00", "2026-10-25T14:10:00+09:00", "2026-10-25T13:00:00+09:00"):
        assert jdb.as_of(old, "202605040811", t) == jdb.as_of(new, "202605040811", t)
    old.close()
    new.close()


def test_fetch_o2_ingest_same_rows_in_legacy_and_v2(tmp_path, monkeypatch):
    """段 2: fetch_o2.py も同じ。間引き・race_thin・meta(INSERT OR IGNORE)は v2 の追記だけの守りに当たらない。"""
    from jvodds import fetch_o2
    from test_jvodds_o2 import _rec
    monkeypatch.setattr(fetch_o2, "ROOT", tmp_path)
    raw = tmp_path / "r.txt"
    raw.write_text("f1\t" + _rec(mmddhhmm="10251000") + "\nf1\t" + _rec(mmddhhmm="10251400") + "\nf1\t" + _rec(mmddhhmm="10251420") + "\nf1\t"
                   + _rec(kind="4", mmddhhmm="        ") + "\n", encoding="cp932")
    body = raw.read_bytes()
    old = V.open_writer("umaren", tmp_path / "old.db")
    V.create(tmp_path / "new.db", "umaren").close()
    new = V.open_writer("umaren", tmp_path / "new.db")
    res = []
    for conn in (old, new):
        if not raw.exists():
            raw.write_bytes(body)  # ingest_file は生を gz にして消すので、同じ本文を置き直す(src_file・sha も同じ)
        udb.record_meta(conn, "thin_rule", "x", "2026-10-29")
        res.append(fetch_o2.ingest_file(conn, raw, "2026-10-26T21:00:00+09:00"))
    assert res[0] == res[1] and res[0]["inserted"] == 15 and res[0]["thinned"] == 1
    for q in ("SELECT * FROM umaren_ts ORDER BY race_id, data_kind, announced_at, pair", "SELECT * FROM race_thin ORDER BY race_id, fetched_at",
              "SELECT * FROM meta ORDER BY key, set_at"):
        assert old.execute(q).fetchall() == new.execute(q).fetchall()
    assert new.execute("SELECT count(*) FROM src").fetchone()[0] == 1
    for t in ("2026-10-25T14:25:00+09:00", "2026-10-25T14:10:00+09:00", "2026-10-25T10:30:00+09:00"):
        assert udb.as_of_umaren(old, "202605040811", t) == udb.as_of_umaren(new, "202605040811", t)
    old.close()
    new.close()
    assert M.writers_ready()  # 本物の 2 本が open_writer を通す(入れ替えの前提)


def test_fetch_low_space_puts_stop(tmp_path, monkeypatch):
    """段 2(設計 4 の 2): fetch.py も空きが 10 GB を切ったら STOP を置いて止まる(fetch_o2 と同じ)。"""
    from jvodds import fetch
    monkeypatch.setattr(fetch, "BASE", tmp_path / "o")
    monkeypatch.setattr(fetch, "STOP", tmp_path / "o" / "STOP")
    monkeypatch.setattr(fetch, "free_gb", lambda path=None: 5.0)
    assert fetch.stop_if_low_space() is True and (tmp_path / "o" / "STOP").exists()
    monkeypatch.setattr(fetch, "free_gb", lambda path=None: 50.0)
    assert fetch.stop_if_low_space() is False and fetch.MIN_FREE_GB == 10.0


def test_fetch_clears_only_its_own_low_space_stop(tmp_path, monkeypatch):
    """phase250 R10: 自分で置いた空き不足の STOP(中身の JSON の印)だけを、C の空きが 15 GB 以上なら移す。"""
    from jvodds import fetch
    stop = tmp_path / "o" / "STOP"
    monkeypatch.setattr(fetch, "BASE", tmp_path / "o")
    monkeypatch.setattr(fetch, "STOP", stop)
    monkeypatch.setattr(fetch, "free_gb", lambda path=None: 8.26)
    assert fetch.stop_if_low_space() is True
    d = json.loads(stop.read_text(encoding="utf-8"))
    assert (d["self_placed"], d["reason"], d["set_by"], d["free_gb"], d["min_free_gb"]) == (
        True, "low_disk_space", "scripts/jvodds/fetch.py", 8.3, 10.0) and d["at"].startswith("20")
    assert fetch.clear_own_low_space_stop(stop, fetch.SELF_STOP_BY, lambda: 14.9) is None and stop.exists()  # 15 GB 未満は残す
    assert "cleared" in fetch.clear_own_low_space_stop(stop, fetch.SELF_STOP_BY, lambda: 15.0)
    assert not stop.exists() and len(list(stop.parent.glob("STOP.cleared.*"))) == 1
    assert fetch.clear_own_low_space_stop(stop, fetch.SELF_STOP_BY, lambda: 99.0) is None  # STOP が無い
    for body in ("", "止める", "low disk space 8.0 GB < 10.0 GB 2026-11-09T22:00:00+09:00", "phase198_migrate", "[1]",
                 json.dumps({**d, "set_by": "scripts/jvodds/fetch_o2.py"}), json.dumps({**d, "self_placed": "true"}),
                 json.dumps({**d, "reason": "user"})):  # ユーザーの置いた物・前の形の印・別の書き手の印は外さない
        stop.write_text(body, encoding="utf-8")
        assert fetch.clear_own_low_space_stop(stop, fetch.SELF_STOP_BY, lambda: 500.0) is None
        assert stop.read_text(encoding="utf-8") == body
    stop.write_bytes(b"\xff\xfe\x00")  # 読めない
    assert fetch.clear_own_low_space_stop(stop, fetch.SELF_STOP_BY, lambda: 500.0) is None and stop.exists()
    stop.write_text("ユーザー", encoding="utf-8")  # 既にある STOP は自分の印で書き換えない
    monkeypatch.setattr(fetch, "free_gb", lambda path=None: 5.0)
    assert fetch.stop_if_low_space() is True and stop.read_text(encoding="utf-8") == "ユーザー"


def test_fetch_weekly_clears_own_stop_before_fetching(tmp_path, monkeypatch, capsys):
    from jvodds import fetch
    stop = tmp_path / "o" / "STOP"
    monkeypatch.setattr(fetch, "STOP", stop)
    monkeypatch.setattr(fetch, "free_gb", lambda path=None: 5.0)
    fetch.stop_if_low_space()
    monkeypatch.setattr(fetch, "free_gb", lambda path=None: 40.0)
    monkeypatch.setattr(fetch, "list_races", lambda a, b: [])
    seen = []
    monkeypatch.setattr(fetch, "run_many", lambda races, mode, *a, **k: seen.append((mode, stop.exists())) or {"stopped": None})
    assert fetch.main(["weekly"]) == 0 and seen == [("weekly", False)]
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert "STOP.cleared." in out["stop_cleared"]
    stop.write_text("ユーザー", encoding="utf-8")  # ユーザーの STOP があれば外さず、そのまま run_many が止まる
    assert fetch.main(["weekly"]) == 0 and seen[-1] == ("weekly", True)
    assert "stop_cleared" not in json.loads(capsys.readouterr().out.strip().splitlines()[-1])
