"""phase165 のテスト。合成のデータと一時の DB だけ(本物の DB は開かない)。"""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase146_retro as pr  # noqa: E402
import phase165_drz_fav as p165  # noqa: E402


def test_judge():
    vb = {3: 0.90, 4: 0.95}
    assert p165.judge(0.95, 0.85, vb, 0.80)["go"] is True
    assert p165.judge(0.89, 0.85, vb, 0.80) == {"lift": False, "top_bands": True, "over_weighted": True, "go": False}  # 5pt に届かない
    assert p165.judge(0.95, 0.85, {3: 0.84, 4: 0.95}, 0.80)["top_bands"] is False  # 0.9〜1.0 の帯が (a) 以下
    assert p165.judge(0.95, 0.85, {4: 0.95}, 0.80)["top_bands"] is False  # 帯が無い
    assert p165.judge(0.95, 0.85, vb, 0.96)["over_weighted"] is False
    assert p165.judge(None, 0.85, vb, 0.80)["go"] is False


def test_fav_horses():
    r = pr.Race("202405010101", "2024-01-01", "芝", "", "")
    r.t10 = {1: 1.8, 2: 4.99, 3: 5.0, 4: 30.0}
    assert p165.fav_horses(r, {1: 1.0, 2: 0.8, 3: 0.9, 4: 1.2}) == [1, 2]
    assert p165.fav_horses(r, {2: 0.8}) == [2]  # 複勝の値段の無い馬は v に無い


def _db(tmp_path):
    db = tmp_path / "k.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT, surface TEXT, race_name TEXT, conditions TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL, popularity INTEGER, passing_order TEXT)")
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    for rid, d in (("202306040101", "2023-09-30"), ("202305050101", "2023-10-01"), ("202406050812", "2024-12-28"),
                   ("202506010101", "2025-01-05"), ("202644102511", "2024-05-01")):  # 最後は地方(場 44)
        c.execute("INSERT INTO races VALUES (?, ?, '芝', '', '')", (rid, d))
        c.execute("INSERT INTO entries VALUES (?, 'h', 1, 1, 2.0, 1, '')", (rid,))
        c.execute("INSERT INTO payouts VALUES (?, '複勝', '1', 120)", (rid,))
    c.commit()
    c.close()
    return sqlite3.connect(db)


def test_window_reads(tmp_path):
    conn = _db(tmp_path)
    races = p165.load_races_window(conn)
    assert sorted(races) == ["202305050101", "202406050812"]  # 期間の外と地方は読まない
    p165.attach_results_window(conn, races)
    assert races["202305050101"].pay["複勝"] == {"1": 120} and races["202406050812"].runners[1].finish == 1


def test_check_dates():
    ok = {"a": pr.Race("a", "2023-10-01", "芝", "", ""), "b": pr.Race("b", "2024-12-31", "芝", "", "")}
    p165.check_dates(ok)
    with pytest.raises(SystemExit):
        p165.check_dates({**ok, "c": pr.Race("c", "2025-01-05", "芝", "", "")})
    with pytest.raises(SystemExit):
        p165.check_dates({**ok, "c": pr.Race("c", "2023-09-30", "芝", "", "")})
