"""phase151_blinker_t10 の合成データのテスト(本物の DB は開かない)。"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402
import phase151_blinker_t10 as pb  # noqa: E402


def test_classify_like_phase35():
    assert pb.classify(1, [0, 0]) == "first"
    assert pb.classify(1, [0, 1]) == "repeat"
    assert pb.classify(0, [0, 0]) == "ctrl_never"
    assert pb.classify(0, [1, 0]) == "ctrl_ever"
    assert pb.classify(1, []) is None  # 前走なしは判定しない
    assert pb.classify(1, [0, None]) is None  # 情報の欠けた走があれば確認できない
    assert pb.classify(None, [0]) is None


def test_status_of():
    ok = {"R1"}
    b = {("R1", 3): 1, ("R2", 3): 0}
    assert pb.status_of("R1", 3, ok, b) == 1
    assert pb.status_of("R2", 3, ok, b) is None  # blinker_races が ok でない
    assert pb.status_of("R1", 4, ok, b) is None


def test_race_marks_band_matched_control():
    r = pr.Race("202105010101", "2021-05-01", "芝", "", "", post="15:00", post_n=1)
    r.t10 = {1: 12.0, 2: 15.0, 3: 3.0, 4: 18.0, 5: 60.0}
    r.runners = {i: pr.Runner(i, f"h{i}", None, None, None, None) for i in range(1, 6)}
    ok = {"P", "202105010101"}
    b = {("P", 1): 0, ("P", 2): 0, ("P", 3): 0, ("P", 4): 1, ("P", 5): 0,
         ("202105010101", 1): 1, ("202105010101", 2): 0, ("202105010101", 3): 0, ("202105010101", 4): 0, ("202105010101", 5): 1}
    runs = {f"h{i}": [("2021-04-01", "P", i)] for i in range(1, 6)}
    first, ctrl, never, c = pb.race_marks(r, runs, ok, b)
    assert sorted(first) == [1, 5]  # 1 は 10〜20 倍の帯、5 は ≥50 倍の帯
    assert sorted(ctrl) == [2, 4]  # 同じ帯(10〜20 倍)の非着用。3 は帯が違う
    assert never == [2]  # 4 は前走で着用 → 一度も着用なしの対照に入らない
    assert c["first"] == 2 and c["ctrl_ever"] == 1


def test_needed_R_and_gate():
    g = pb.needed_and_gate([(0.05, 25.0)] * 20000)
    assert g["needed_R"] == pytest.approx(1 / 0.658, rel=1e-4) and g["pass"]  # 要る R は 4 桁に丸めて返す
    g2 = pb.needed_and_gate([(0.2, 4.0)] * 10)
    assert g2["needed_R"] == pytest.approx(1 / 0.818, rel=1e-4) and not g2["pass"]


def test_all_runs_cap():
    import sqlite3
    conn = sqlite3.connect(":memory:")
    with pytest.raises(SystemExit):
        pb.all_runs(conn, "2024-01-01")
