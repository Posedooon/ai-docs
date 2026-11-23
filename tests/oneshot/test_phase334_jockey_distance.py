"""phase334(騎手の距離の得意)の数え方の守り。設計 reports/phase334_jockey_distance_design.md 6 章。"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import phase334_jockey_distance as p  # noqa: E402


def test_cell_value_is_net_of_jockey_track_overall():
    """half_cells が「その場のその騎手の全体の値」を引く材料を返さなくなったら落ちる
    (引き忘れると、距離の得意でなく場の札 phase189 を測り直すことになる)。"""
    rides = [("j1", "44", 1200, 0.10)] * 3 + [("j1", "44", 1600, 0.10)] * 2 + [("j1", "43", 1200, -0.30)] * 4
    cells = p.half_cells(rides)
    n, s, overall = cells[("j1", "44", 1200)]
    assert n == 3
    assert abs(s / n - overall) < 1e-12  # どの距離でも同じだけ来る騎手の組の値は 0(別の場の −0.30 は混ざらない)


def test_load_nar_skips_races_outside_window(tmp_path):
    """load_nar が窓の外(地方 2026-07 以降の取り置き)のレースを読むようになったら落ちる。"""
    db = tmp_path / "nar.db"
    c = sqlite3.connect(db)
    c.execute("create table races (race_id, date, track_code, distance_m)")
    c.execute("create table entries (race_id, jockey_id, finish_position, win_odds)")
    for rid, d in (("in", "2026-06-30"), ("out", "2026-07-01")):
        c.execute("insert into races values (?, ?, '44', 1200)", (rid, d))
        c.executemany("insert into entries values (?, ?, ?, ?)", [(rid, f"j{i}", i + 1, 2.0 + i) for i in range(5)])
    c.commit()
    c.close()
    rows = p.load_nar(db, "2023-10-01", "2026-06-30")
    assert {r[1] for r in rows} == {"2026-06-30"}
    assert len(rows) == 5
