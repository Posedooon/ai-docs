"""phase309 リーディング騎手で連対した馬の乗り替わり(scripts/phase309_leading_jockey_switch.py)。1 回だけの調べなので全体テストの外(tests/oneshot)。

走らせ方: uv run pytest tests/oneshot/test_phase309_leading_jockey_switch.py -p no:cacheprovider
"""
from __future__ import annotations

import numpy as np
import pytest

import phase309_leading_jockey_switch as p


def test_rank_uses_only_wins_before_the_day():
    """順位の窓を「その日を含む」か「365 日より前も数える」に変えたら、A と B の順位が入れ替わって落ちる。"""
    dates = ["2024-01-01", "2024-01-01",             # 2025-01-01 の 366 日前: 数えない
             "2024-01-02",                           # ちょうど 365 日前: 数える
             "2024-06-01",
             "2025-01-01", "2025-01-01", "2025-01-01"]  # 当日: 数えない
    jocks = ["B", "B", "A", "A", "B", "B", "B"]
    ranks = p.rank_table(dates, [""] * len(dates), jocks, {("", "2025-01-01")})
    assert ranks[("", "2025-01-01")] == {"A": 1}


def test_prev_is_the_latest_earlier_ride_of_the_same_horse():
    """前走を「後の走り」や「別の馬」から取る形に変えたら落ちる(並びは日 → レースの順)。"""
    horse = np.array(["h1", "h2", "h1", "h1", ""], dtype=object)
    date = np.array(["2025-03-01", "2025-02-01", "2025-01-01", "2025-02-01", "2025-01-01"], dtype=object)
    race = np.array(["r3", "r2", "r1", "r2", "r1"], dtype=object)
    prev = p.prev_index(horse, date, race)
    assert prev.tolist() == [3, -1, -1, 2, -1]


def test_other_horse_flag_needs_the_old_jockey_in_this_race():
    """「前走の騎手が同じレースの別の馬に乗っている」を、別のレースの騎乗や継続でも立つ形に変えたら落ちる。"""
    race = np.array(["r1", "r1", "r2", "r3"], dtype=object)
    jockey = np.array(["X", "Y", "Z", "X"], dtype=object)
    prev_j = np.array(["Y", "", "X", "X"], dtype=object)  # 行 0: 前走 Y は r1 で別の馬 / 行 2: 前走 X は r2 にいない / 行 3: 継続
    assert p.other_horse_flag(race, jockey, prev_j).tolist() == [True, False, False, False]


def test_window_guard_stops_outside_dates():
    """窓の確かめを外したら、中央の 2025 年(読まない期間)を読んでも止まらずに落ちる。"""
    with pytest.raises(SystemExit):
        p.check_window(["2024-12-28", "2025-01-05"], p.SPEC["jra"]["window"], "中央")
