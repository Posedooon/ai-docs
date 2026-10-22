"""phase86 隊列予想 × 市場の見込み(探索)の判定の関数のテスト。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase86_formation_market as p86  # noqa: E402


def test_race_formation_groups_and_lone():
    f = p86.race_formation([0.0, 0.5, 0.6, 0.9, 0.3, 0.8], [True, True, True, True, True, False], list("abcdef"))
    assert f["a"]["leader"] and f["a"]["lone"]  # 0.3 − 0.0 ≥ 0.15
    assert [f[h]["grp"] for h in "abcde"] == ["前", "中", "後", "後", "前"]  # 5 頭で前 2・中 1・後 2
    assert f["f"]["grp"] is None and not f["f"]["leader"]  # 過去走なし


def test_not_lone_when_close():
    f = p86.race_formation([0.10, 0.20, 0.5], [True] * 3, list("abc"))
    assert f["a"]["leader"] and not f["a"]["lone"]


def test_flags():
    front = {"grp": "前", "leader": True, "lone": False}
    back = {"grp": "後", "leader": False, "lone": False}
    assert p86.j_front(front) is True and p86.j_front(back) is False and p86.j_front(None) is None
    assert p86.j_lone(front) is False and p86.j_lone(back) is None
    assert p86.j_front_in(front, "不良", p86.HEAVY) is True and p86.j_front_in(back, "重", p86.HEAVY) is False
    assert p86.j_front_in(front, "稍重", p86.HEAVY) is None and p86.j_front_in(front, "良", p86.GOOD) is True


def test_did():
    d = p86.did({"diff": 0.03, "ci95": [0.01, 0.05]}, {"diff": 0.01, "ci95": [0.0, 0.02]})
    assert abs(d["diff"] - 0.02) < 1e-12 and d["ci95"][0] < 0.02 < d["ci95"][1]
    assert p86.did({}, {"diff": 0.0, "ci95": [0, 0]}) == {}


def test_load_nar_until_excludes_reserved_period():
    import sqlite3
    from keiba_ai import nar_formation as nf
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id, date, track_code, distance_m, surface)")
    c.execute("CREATE TABLE entries (race_id, horse_id, horse_number, jockey_id, jockey_name, finish_position, passing_order, win_odds,"
              " time, final_3f)")
    for rid, d in (("a", "2026-06-30"), ("b", "2026-07-01"), ("c", "2026-10-01")):
        c.execute("INSERT INTO races (race_id, date, track_code, distance_m) VALUES (?,?,?,?)", (rid, d, "44", 1200))
        c.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)", (rid, "h", 1, "j", None, 1, "1-1", 2.0, None, None))
    assert max(nf.load_nar(c, until=p86.UNTIL)) == "2026-06-30"
