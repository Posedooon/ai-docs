"""phase335(外の一覧の距離の得意)の数え方の守り。設計 reports/phase335_listed_jockey_distance_design.md 5 章。"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import phase335_listed_jockey_distance as p  # noqa: E402


def test_d_is_zero_when_jockey_is_equal_in_every_band():
    """どの帯でも同じだけ来る騎手の d が 0 でなくなったら落ちる(全体の値の引き忘れ・載っている側と載っていない側の取り違え)。
    菱田は一覧で 短・中 に載り、マイル・長 には載っていない。"""
    j = p._N["菱田裕二"]
    jids, bands, ex = [], [], []
    for b, n in (("短", 30), ("マイル", 10), ("中", 20), ("長", 5), (None, 7)):
        jids += [j] * n
        bands += [b] * n
        ex += [(0.05, 0.3)] * n
    pj = p.per_jockey_d(p.cells(jids, bands, ex))
    assert abs(pj[j][0]) < 1e-12
    bands2 = ["短" if b == "短" else b for b in bands]
    ex2 = [(0.15, 0.3) if b == "短" else x for b, x in zip(bands2, ex)]
    assert p.per_jockey_d(p.cells(jids, bands2, ex2))[j][0] > 0  # 載っている短で多く来れば正


def test_load_skips_2026_races(tmp_path):
    """load が 2026 年(1〜9 月は取り置き)のレースを読むようになったら落ちる。"""
    db = tmp_path / "jra.db"
    c = sqlite3.connect(db)
    c.execute("create table races (race_id, date, surface, distance_m)")
    c.execute("create table entries (race_id, jockey_id, finish_position, win_odds)")
    for rid, d in (("in", "2025-12-28"), ("out", "2026-01-05")):
        c.execute("insert into races values (?, ?, '芝', 1600)", (rid, d))
        c.executemany("insert into entries values (?, ?, ?, ?)", [(rid, f"j{i}", i + 1, 2.0 + i) for i in range(6)])
    c.commit()
    c.close()
    rows = p.load(db, p.FROM, p.TO)
    assert {r[0] for r in rows} == {"2025-12-28"}
