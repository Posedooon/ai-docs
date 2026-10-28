"""phase151_blinker_t10 の合成データのテスト(本物の DB は開かない)。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402
import phase151_blinker_t10 as pb  # noqa: E402


def test_uses_phase35_classify():
    assert pb.bc_classify(1, [0, 0])["first"] is True
    assert pb.bc_classify(1, [0, 1])["first"] is None  # 継続は印でも対照でもない
    assert pb.bc_classify(0, [1, 0])["first"] is False and pb.bc_classify(0, [1, 0])["never_ctrl"] is None
    assert pb.bc_classify(0, [0])["never_ctrl"] is False
    assert pb.bc_classify(1, [0, None])["first"] is None  # 欠けた走があれば確認できない


def test_status_of():
    ok = {"R1"}
    b = {("R1", 3): 1, ("R2", 3): 0}
    assert pb.status_of("R1", 3, ok, b) == 1
    assert pb.status_of("R2", 3, ok, b) is None
    assert pb.status_of("R1", 4, ok, b) is None


def _race():
    r = pr.Race("202105010101", "2021-05-01", "芝", "", "", post="15:00", post_n=1)
    r.t10 = {1: 12.0, 2: 15.0, 3: 3.0, 4: 18.0, 5: 60.0, 6: 11.0}
    ids = {1: "2017100001", 2: "2017100002", 3: "2017100003", 4: "2017100004", 5: "2017100005", 6: "000a012345"}
    r.runners = {i: pr.Runner(i, ids[i], None, None, None, None) for i in range(1, 7)}
    return r


def test_race_groups_band_and_foreign():
    r = _race()
    ok = {"P", r.rid}
    b = {("P", i): 0 for i in range(1, 7)} | {("P", 4): 1}
    b |= {(r.rid, 1): 1, (r.rid, 2): 0, (r.rid, 3): 0, (r.rid, 4): 0, (r.rid, 5): 1, (r.rid, 6): 1}
    runs = {r.runners[i].horse_id: [("2021-04-01", "P", i)] for i in range(1, 7)}
    groups, c = pb.race_groups(r, runs, ok, b)
    g = {x.band: x for x in groups}
    assert sorted(g) == [2, 4]  # 印は 1(10〜20 倍)と 5(≥50 倍)。6 は外国の id なので外す
    assert g[2].mark == [1] and sorted(g[2].ctrl) == [2, 4] and g[2].never == [2]
    assert g[4].mark == [5] and g[4].ctrl == []  # 対照 0 頭の組
    assert c["no_id_or_foreign"] == 1


def test_weighted_rows_excludes_no_control_and_weights():
    r = _race()
    groups = [pb.Group(r, 2, mark=[1], ctrl=[2, 4]), pb.Group(r, 4, mark=[5], ctrl=[])]
    ew = {1: 0.10, 2: 0.05, 4: 0.15, 5: 0.02}
    exp = {r.rid: ({}, ew)}
    flags = {r.rid: {"flags": {1: (1, 1), 2: (0, 0), 4: (1, 0), 5: (0, 0)}}}
    mr, cr, c = pb.weighted_rows(groups, flags, exp, "ew")
    assert mr == [(r.date, 1.0, 0.10)]
    w = 0.10 / 0.20
    assert cr == [(r.date, 0.0, w * 0.05), (r.date, 0.0, w * 0.15)]
    assert sum(x[2] for x in cr) == pytest.approx(0.10)  # 対照の見込みの合計を印にそろえた
    assert c["mark_without_control"] == 1


def test_needed_R():
    assert pb.needed_R([(0.05, 25.0)] * 10) == pytest.approx(1 / 0.658)
    assert pb.needed_R([(0.2, 4.0), (0.2, 30.0)]) == pytest.approx(0.4 / (0.2 * 0.818 + 0.2 * 0.658))


def test_boosted_raises_marked_win_rate():
    r = _race()
    rng = np.random.default_rng(0)
    q = pr.normalize(r.t10)
    wins = sum(pb.boosted(r, rng, {5}, 3.0)["flags"][5][1] for _ in range(4000))
    assert wins / 4000 > 2.0 * q[5]  # 印だけ勝ちやすくなる


def test_all_runs_cap():
    import sqlite3
    with pytest.raises(SystemExit):
        pb.all_runs(sqlite3.connect(":memory:"), "2024-01-01")


def test_build_stops_when_jvlink_lock(monkeypatch):
    def boom():
        raise SystemExit("lock")
    monkeypatch.setattr(pr, "check_jv_free", boom)
    with pytest.raises(SystemExit):
        pb.build(dry=True)
