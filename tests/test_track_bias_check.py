"""phase38 当日の内外の偏りの部品のテスト(合成データ)。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import track_bias_check as tb  # noqa: E402


def test_rnum_and_positions():
    assert tb.rnum("202405020311") == 11
    c = tb.positions([1, 2, 4, 5])  # 3番が取消でも −0.5〜+0.5
    assert c.min() == pytest.approx(-0.5) and c.max() == pytest.approx(0.5) and len(c) == 4


def _runner(num, top3, exp3=0.3):
    return SimpleNamespace(number=num, top3=top3, exp3=exp3, finish=(1 if top3 else 9))


def _race(rid, date, runners, track="05", surface="芝", dist=1600):
    return SimpleNamespace(race_id=rid, date=date, track=track, surface=surface, distance=dist, runners=runners, condition="良")


def _field(inner_wins: bool):
    # 10頭、3頭が3着内。内の3頭か外の3頭
    win = {1, 2, 3} if inner_wins else {8, 9, 10}
    return [_runner(i, i in win) for i in range(1, 11)]


def test_b_day_uses_only_earlier_races_same_day_track_surface():
    races = [_race("202405020301", "2024-05-01", _field(True)),
             _race("202405020302", "2024-05-01", _field(True)),
             _race("202405020303", "2024-05-01", _field(False)),
             _race("202405020304", "2024-05-01", _field(True), surface="ダート"),
             _race("202409020305", "2024-05-01", _field(False), track="09")]
    rs = {x["race_id"]: x for x in tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]}
    assert rs["202405020301"]["b_day"] is None  # 前のレースなし
    b3 = rs["202405020303"]["b_day"]
    assert b3 is not None and b3 < 0  # 前の2レースは内が来た(r < 0)
    # 今回(3R)の結果を変えても 3R の b_day は変わらない
    races[2] = _race("202405020303", "2024-05-01", _field(True))
    rs2 = {x["race_id"]: x for x in tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]}
    assert rs2["202405020303"]["b_day"] == pytest.approx(b3)
    assert rs["202405020304"]["b_day"] is None and rs["202409020305"]["b_day"] is None  # 別の芝ダ・別の場は混ぜない


def test_straight_course_excluded_and_shrinkage():
    races = [_race("202404020101", "2024-05-01", _field(True)), _race("202404020102", "2024-05-01", _field(True))]
    rs = tb.build(races, ("2024-01-01", "2024-12-31"), {"202404020101": "直"}, {})["races"]
    assert [x["race_id"] for x in rs] == ["202404020102"] and rs[0]["b_day"] is None


def test_b_prev_same_kai_within_14_days():
    races = [_race("202405020101", "2024-05-04", _field(True)), _race("202405020201", "2024-05-05", _field(False)),
             _race("202405030101", "2024-05-11", _field(False))]  # 3つ目は別の回
    rs = {x["race_id"]: x for x in tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]}
    assert rs["202405020101"]["b_prev"] is None and rs["202405020201"]["b_prev"] < 0
    assert rs["202405030101"]["b_prev"] is None


def test_placebo_uses_other_days_only():
    # 日ごとに偏りの向きがランダムで、日の中では続く → 本物の γ > 0、別の日の b を当てる偽の γ は 0 前後
    rng = np.random.default_rng(2)
    races = []
    for d in range(1, 29):
        inner = rng.random() < 0.5
        for R in range(1, 9):
            races.append(_race(f"20240502{d:02d}{R:02d}", f"2024-05-{d:02d}", _field(inner if rng.random() < 0.9 else not inner)))
    rs = tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]
    g = tb.carry(rs, "b_day", np.random.default_rng(0), 300)["gamma"]
    p = tb.placebo(rs, "b_day", g, n=100)
    assert g > p["q975"] and abs(p["mean"]) < g / 2


def test_carry_detects_persistence():
    rng = np.random.default_rng(1)
    races = []
    for d in range(60):
        date = f"2024-{1 + d // 28:02d}-{1 + d % 28:02d}"
        inner = rng.random() < 0.5
        for R in range(1, 9):
            races.append(_race(f"2024050201{R:02d}"[:10] + f"{R:02d}", date, _field(inner if rng.random() < 0.85 else not inner)))
    rs = tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]
    r = tb.carry(rs, "b_day", np.random.default_rng(0), 500)
    assert r["gamma"] > 0 and r["ci95"][0] > 0
