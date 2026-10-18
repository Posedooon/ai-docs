import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase78_k5_power as k5  # noqa: E402


def test_moments_match_taylor_for_small_d():
    m, v = k5.delta_moments(0.4, 0.001, 0.001)
    tm, tv = k5.taylor_moments(0.4, 0.001, 0.001)
    assert math.isclose(m, tm, rel_tol=0.01) and math.isclose(v, tv, rel_tol=0.01)


def test_zero_improvement_at_half_d():
    # τ = d/2 で改善の期待値はほぼ 0、τ = 0 では負(補正が予測を悪くする)
    assert abs(k5.delta_moments(0.3, 0.03, 0.015)[0]) < 1e-4
    assert k5.delta_moments(0.3, 0.03, 0.0)[0] < 0


def test_power_at_half_d_is_about_alpha():
    assert abs(k5.power(0.3, 0.03, 0.015, 300, 0.025) - 0.025) < 0.01


def test_mde_reproduces_power_target():
    t = k5.mde(0.4, 0.03, 300, 0.025, 0.8)
    assert t is not None and abs(k5.power(0.4, 0.03, t, 300, 0.025) - 0.8) < 1e-6


def test_mde_decreases_with_n_and_shifts_with_d():
    assert k5.mde(0.4, 0.03, 600, 0.025, 0.5) < k5.mde(0.4, 0.03, 150, 0.025, 0.5)
    # 近似では MDE − d/2 は d に依らない → d を上げると MDE は大きくなる
    assert k5.mde(0.4, 0.05, 300, 0.025, 0.5) > k5.mde(0.4, 0.01, 300, 0.025, 0.5)


def test_excess_reference_matches_phase43():
    # phase43: 200 騎乗で SE 約 3pt、最小検出差 約 8pt(両側 5%・80% ≒ 片側 2.5%・80%)
    assert abs(k5.excess_mde(200, 0.025, 0.8) - 0.083) < 0.005


def test_scenarios_from_k1():
    k1 = {"counts": {"H-a": {"rides_per_year_mean": 125.25}, "H-c": {"rides_per_year_mean": 321.5},
                     "H-b": {"rides_per_year_mean": 295.75,
                             "r1_overlap_reference": {"2021": {"R1 の対象外(4番人気以下)": 197}, "2022": {"R1 の対象外(4番人気以下)": 182}}}}}
    sc = k5.scenarios(k1)
    assert sc["H-b(案 X、4番人気以下・参考)"] == 189.5 and sc["H-a"] == 125.25
