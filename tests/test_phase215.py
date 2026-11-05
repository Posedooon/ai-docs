"""phase215 entries(horse_id) の索引: 前後で問い合わせの結果が同じ・計画が SEARCH になる・戻せる。"""
import sqlite3

import pytest

import phase215_index as pi


def _db(path):
    c = sqlite3.connect(str(path))
    c.executescript("""
    CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT, track_code TEXT, distance_m INTEGER, surface TEXT, conditions TEXT, race_name TEXT, head_count INTEGER);
    CREATE TABLE entries (race_id TEXT, horse_number INTEGER, horse_id TEXT, jockey_id TEXT, jockey_name TEXT, finish_position INTEGER,
                          passing_order TEXT, time REAL, win_odds REAL, popularity INTEGER, PRIMARY KEY (race_id, horse_number));
    """)
    rows = []
    for d, rid in (("2026-10-01", "202644100101"), ("2026-10-15", "202644101501"), ("2026-10-29", "202644102901"), ("2026-11-03", "202644110301")):
        c.execute("INSERT INTO races VALUES (?,?,?,?,?,?,?,?)", (rid, d, "44", 1400, "ダ", "C1", "r", 8))
        for n in range(1, 9):
            hid = f"h{(n + int(rid[-2:])) % 10}"
            rows.append((rid, n, hid, f"j{n % 3}", f"J{n % 3}", n, f"{n}-{n}", 90.0 + n, 2.0 * n, n))
    # わざと rowid の順を日付と逆にして、並びが索引で変わらないことを確かめる
    for r in sorted(rows, key=lambda x: x[0], reverse=True):
        c.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)", r)
    c.commit()
    c.close()
    return path


@pytest.fixture
def db(tmp_path):
    return _db(tmp_path / "keiba_nar.db")


def test_add_changes_plan_and_keeps_results(db, tmp_path):
    c = pi.ro(db)
    horses = pi.recent_horses(c, "2026-11-04", days=40)
    assert horses
    before = pi.query_hashes(c, horses, "2026-11-04")
    assert all("SCAN e" in s or "SEARCH" not in s for s in pi.plan(c)[:1])
    c.close()
    out = pi.add("nar", db, need_lock=False)
    assert out["after"]["has_index"] and out["counts_same"] and out["after"]["integrity_check"] == "ok"
    assert any(pi.INDEX in s for s in out["after"]["plan"])
    c = pi.ro(db)
    after = pi.query_hashes(c, horses, "2026-11-04")
    assert after == before
    assert sum(v["rows"] for v in after.values()) > 0
    c.close()


def test_rehearse_refuses_original(db):
    with pytest.raises(ValueError):
        pi.rehearse("nar", pi.DBS["nar"]) if pi.DBS["nar"].exists() else pytest.skip("元が無い")


def test_verify_copy_vs_original(db, tmp_path):
    out = pi.copy("nar", tmp_path / "bk", db)
    assert out["dst_counts"] == {"entries": 32, "races": 4} and out["dst_quick_check"] == "ok"
    other = tmp_path / "bk" / "keiba_nar.db"
    r = pi.rehearse("nar", other)
    assert r["has_index"]
    v = pi.verify("nar", other, db, site=False, date="2026-11-04")
    assert v["all_same"] and not v["a_has_index"] and v["b_has_index"]
    assert all(q["rows"] > 0 for k, q in v["queries"].items() if k != "fade_jra_sorted")


def test_verify_self_on_copy(db, tmp_path):
    other = (tmp_path / "bk2" / "keiba_nar.db")
    pi.copy("nar", other.parent, db)
    v = pi.verify_self("nar", other, site=False, date="2026-11-04")
    assert v["all_same"] and not v["without"]["has_index"] and v["with"]["has_index"]
    assert all(q["rows"][0] == q["rows"][1] for q in v["queries"].values())
    assert pi.has_index(pi.ro(other))
    with pytest.raises(ValueError):
        pi.verify_self("nar", pi.DBS["nar"]) if pi.DBS["nar"].exists() else pytest.skip("元が無い")


def test_drop_restores(db):
    pi.add("nar", db, need_lock=False)
    out = pi.drop("nar", db)
    assert not out["has_index"] and out["integrity_check"] == "ok"


def test_add_needs_lock(db, monkeypatch, tmp_path):
    monkeypatch.setattr(pi, "LOCK", tmp_path / "no.lock")
    with pytest.raises(RuntimeError):
        pi.add("nar", db)
