import numpy as np
import pytest

from paddock import gait as G

FPS = 29.97
CFG = {"peak_r_frac": 0.35, "prom_frac": 0.3, "min_iv": 4, "min_iv_half": 3, "min_iv_cadence": 2, "trot_step_s": 0.385,
       "smooth_k": 5, "min_valid": 0.3, "stand_win_s": 1.0, "stand_step_s": 0.25, "stand_range": 0.05}


def spread(cadence: float, seconds: float) -> np.ndarray:
    """両後脚の開き: 1 完歩で 2 回山になり、後脚どうしがすれ違う所でとがった谷になる(test_paddock_features と同じ形)。"""
    t = np.arange(int(seconds * FPS)) / FPS
    return np.abs(np.cos(2 * np.pi * cadence * t)) + 0.05 * np.sin(2 * np.pi * 3.1 * t)


def crossings(times, seconds: float) -> np.ndarray:
    """決めた時刻にすれ違う開き(一番近いすれ違いまでの時間に比例)。"""
    t = np.arange(int(seconds * FPS)) / FPS
    return np.min(np.abs(t[:, None] - np.array(times)[None, :]), axis=1)


def stats(seg, cad):
    return G.interval_stats(np.diff(G.step_marks(seg, FPS, cad, 0.35, 0.3)) / FPS, 0.385, 4, 2)


def test_regular_walk_gives_cadence_and_small_variation():
    for c in (0.8, 0.9, 0.95, 1.1):
        st = stats(spread(c, 6.0), c)
        assert st["cadence_robust"] == pytest.approx(c, abs=0.01), (c, st)
        assert st["step_cv"] < 0.02 and st["step_asym"] < 0.02 and st["trot_frac"] == 0.0, (c, st)


def test_alternating_steps_show_asymmetry_and_variation():
    times, s = [], 0.3
    for k in range(12):
        times.append(s)
        s += 0.45 if k % 2 == 0 else 0.65
    seg = crossings(times, s)
    m = G.step_marks(seg, FPS, 1 / (2 * 0.55), 0.35, 0.3)
    assert len(m) == 12
    st = G.interval_stats(np.diff(m) / FPS, 0.385, 4, 2)
    assert st["step_asym"] == pytest.approx(0.2 / np.mean(np.diff(times)), abs=0.01)
    assert st["step_cv"] > 0.15


def test_fast_steps_count_as_trot():
    assert stats(spread(1.6, 5.0), 1.6)["trot_frac"] == 1.0


def test_interval_stats_needs_enough_steps():
    st = G.interval_stats(np.array([0.5, 0.5, 0.5]), 0.385, 4, 2)
    assert st["cadence_robust"] == pytest.approx(1.0) and st["step_cv"] is None
    assert all(v is None for v in G.interval_stats(np.array([0.5]), 0.385, 4, 2).values())


def test_step_marks_none_on_flat_or_missing_cadence():
    assert len(G.step_marks(np.ones(100), FPS, 1.0, 0.35, 0.3)) == 0
    assert len(G.step_marks(spread(1.0, 3.0), FPS, None, 0.35, 0.3)) == 0


def test_step_marks_subframe_position():
    m = G.step_marks(crossings([1.0, 1.6, 2.2], 3.0), FPS, 1 / 1.2, 0.35, 0.3)
    assert np.allclose(m / FPS, [1.0, 1.6, 2.2], atol=0.2 / FPS)


def test_stand_fraction_flat_moving_and_mixed():
    flat = np.full(int(3 * FPS), 0.1)
    move = spread(1.0, 3.0)
    assert G.stand_fraction(flat, FPS, 1.0, 0.25, 0.05) == 1.0
    assert G.stand_fraction(move, FPS, 1.0, 0.25, 0.05) == 0.0
    mixed = G.stand_fraction(np.concatenate([flat, move]), FPS, 1.0, 0.25, 0.05)
    assert 0.3 < mixed < 0.55
    assert G.stand_fraction(flat[:10], FPS, 1.0, 0.25, 0.05) is None


def test_angular_speed_drops_single_frame_spike_and_measures_swing():
    t = np.arange(int(6 * FPS)) / FPS
    still = np.zeros(len(t))
    still[50] = 40.0  # 1 コマだけの点の飛び
    assert G.angular_speed_p95(still, FPS, 5, 0.3) == pytest.approx(0.0, abs=1e-9)
    swing = 10 * np.sin(2 * np.pi * 1.0 * t)  # 最大の角速度は 62.8 度/秒
    assert 50 < G.angular_speed_p95(swing, FPS, 5, 0.3) < 65
    half_missing = swing.copy()
    half_missing[::3] = np.nan
    half_missing[1::3] = np.nan
    assert G.angular_speed_p95(half_missing, FPS, 5, 0.5) is None


def test_angle_up_is_positive_and_spread_needs_valid_points():
    assert G.angle_deg(1.0, -1.0) == pytest.approx(45.0)  # v は下向き、上は正
    assert G.angle_deg(1.0, 1.0) == pytest.approx(-45.0)
    x = np.full(10, np.nan)
    x[:2] = [1.0, 2.0]
    assert G.spread_9010(x, 0.3) is None and G.median_valid(x, 0.3) is None
    assert G.spread_9010(np.arange(11.0), 0.3) == pytest.approx(8.0)


def test_gait_values_keys_halves_and_geometry():
    seg = spread(0.9, 6.0)
    n = len(seg)

    def const(u, v):
        return np.full(n, u), np.full(n, v)

    pts = {"nose": const(1.3, 0.3), "neck_base": const(1.0, 0.0), "neck_end": const(1.2, -0.3),
           "tail_end": const(-0.1, 0.6), "back_middle": const(0.5, -0.1), "belly_bottom": const(0.5, 0.3)}
    out = G.gait_values(seg, FPS, 0.9, pts, CFG)
    for k in G.FEATURES:
        for tag in ("", "_h1", "_h2"):
            assert k + tag in out
    assert out["cadence_robust"] == pytest.approx(0.9, abs=0.01)
    assert out["cadence_robust_h1"] == pytest.approx(0.9, abs=0.02)
    assert out["neck_angle"] == pytest.approx(np.degrees(np.arctan2(0.3, 0.2)), abs=0.01)
    assert out["belly_depth"] == pytest.approx(0.4, abs=1e-4)
    assert out["tail_swish"] == 0.0 and out["head_jerk"] == 0.0 and out["stand_frac"] == 0.0
    assert out["n_steps"] >= 10


def test_real_spec_has_gait_values():
    assert set(CFG) <= set(G.gait_cfg())
