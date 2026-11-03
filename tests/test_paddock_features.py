import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import features as F  # noqa: E402

FPS = 29.97


def spread(cadence: float, seconds: float) -> np.ndarray:
    """両後脚の開き: 1 完歩で 2 回山になる。"""
    t = np.arange(int(seconds * FPS)) / FPS
    return np.abs(np.cos(2 * np.pi * cadence / 2 * t * 2)) + 0.05 * np.sin(2 * np.pi * 3.1 * t)


def test_step_freq_finds_fundamental_not_double_lag():
    for c in (0.75, 0.9, 1.1):
        got = F._step_freq(spread(c, 6.0), FPS)
        assert got is not None and abs(got - c) < 0.03, (c, got)


def test_step_freq_none_on_flat_or_short():
    assert F._step_freq(np.ones(100), FPS) is None
    assert F._step_freq(np.array([1.0]), FPS) is None


def test_fill_short_gaps_only():
    v = np.arange(30, dtype=float)
    v[5:9] = np.nan  # 4 コマ → 埋める
    v[15:25] = np.nan  # 10 コマ → 残す
    out = F._fill(v)
    assert not np.isnan(out[5:9]).any() and np.allclose(out[5:9], [5, 6, 7, 8])
    assert np.isnan(out[15:25]).all()


def test_longest_run():
    assert F._longest_run([False, True, True, False, True, True, True]) == (4, 7)
    assert F._longest_run([False, False]) == (0, 0)
