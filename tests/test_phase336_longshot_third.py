"""phase336 人気薄で3着に寄る騎手(記述)の道具のテスト 2 本。設計 reports/phase336_longshot_third_design.md 6 章。"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase336_longshot_third as p  # noqa: E402


def test_bias_zero_when_rides_follow_cell_rates():
    """見込みを (人気の順位, 頭数) の区分ごとに作るのをやめて全体の率で見込むと、
    人気の混ざり方が全体と違う騎手に偏りが付いて落ちる。"""
    rows = []
    # 区分 (10, 16): 騎手 X と Y が 50 騎乗ずつ、どちらも 1着 2・2着 2・3着 2
    for j in ("X", "Y"):
        rows += [("2021-01-01", j, 10, 16, pos) for pos in (1, 1, 2, 2, 3, 3)] + [("2021-01-01", j, 10, 16, None)] * 44
    # 区分 (15, 16): Y だけ 100 騎乗、3着 5 だけ(1・2着なし)
    rows += [("2021-01-01", "Y", 15, 16, 3)] * 5 + [("2021-01-01", "Y", 15, 16, None)] * 95
    cells = p.bias_cells(rows, 10)
    assert abs(cells[("X",)][1]) < 1e-9


def test_load_skips_dates_outside_window(tmp_path):
    """読み込みの SQL から日付の絞りが外れて、取り置きの 2025 年以降を読んだら落ちる。"""
    db = tmp_path / "t.db"
    c = sqlite3.connect(db)
    c.execute("create table races (race_id, date, surface)")
    c.execute("create table entries (race_id, horse_number, jockey_id, win_odds, finish_position)")
    c.execute("create table entries_jv (race_id, horse_number, abnormal)")
    for rid, d in (("A", "2024-12-28"), ("B", "2025-01-05")):
        c.execute("insert into races values (?, ?, '芝')", (rid, d))
        for n in range(1, 7):
            c.execute("insert into entries values (?, ?, 'J1', ?, ?)", (rid, n, float(n), n))
            c.execute("insert into entries_jv values (?, ?, NULL)", (rid, n))
    c.commit()
    c.close()
    rows = p.load(True, path=db)
    assert rows and max(r[0] for r in rows) <= "2024-12-31"
