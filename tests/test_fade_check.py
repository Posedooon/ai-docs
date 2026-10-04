"""scripts/fade_check.py(phase32)のテスト(合成データ)。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fade_check as fc  # noqa: E402
import horse_aptitude as ha  # noqa: E402
from keiba_ai.recommend import Bet, BetPlan  # noqa: E402


def _race(rid, date, surface, runners):
    rs = [ha.Runner(h, i + 1, f, None, None, None, o) for i, (h, f, o) in enumerate(runners)]
    return ha.RaceRec(rid, date, "05", surface, 1600, "良", rs)


def test_x1_uses_previous_run_only():
    races = [
        _race("a", "2020-12-01", "芝", [("S", 1, 2.0), ("T", 2, 3.0), ("U", 3, 4.0), ("V", 4, 5.0), ("W", 5, 6.0)]),
        _race("b", "2021-01-10", "ダート", [("S", 3, 2.0), ("T", 1, 3.0), ("N", 2, 4.0), ("V", 4, 9.0), ("W", 5, 6.0)]),
        _race("c", "2021-02-10", "ダート", [("S", 1, 5.0), ("T", 2, 2.0), ("N", 3, 4.0), ("V", 4, 3.0), ("W", 5, 6.0)]),
    ]
    rows = fc.x1_rows(races, period=("2021-01-01", "2021-12-31"))
    f = {(rw.race_id, rw.horse_id): rw.flags["X1"] for rw in rows}
    assert f[("b", "S")] is True and f[("b", "N")] is None  # 前走が芝 → 替わり / 前走なし → 判定しない
    assert f[("c", "S")] is False  # 前走(b)はダート。今回の結果は使わない
    pop = {(rw.race_id, rw.horse_id): rw.flags["popularity"] for rw in rows}
    assert pop[("b", "S")] == 1 and pop[("b", "V")] == 5


def test_axis_of():
    plan = BetPlan("A", "r", [Bet("ワイド", ("a", "b"), 0.1), Bet("ワイド", ("a", "c"), 0.1)], 0.2)
    assert fc.axis_of(plan) == {"a"}
