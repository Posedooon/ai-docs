"""scripts/m005_manual_weights.py の部品のテスト(合成のデータと重みのファイルだけ)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import m005_manual_weights as m5  # noqa: E402
from keiba_ai.model import _FEATURE_WEIGHTS, HorseRaceAdvisor  # noqa: E402


def test_weights_file_follows_rule():
    w = m5.load_weights()
    assert w["A"] == _FEATURE_WEIGHTS
    for v in ("B", "C", "D"):
        assert sum(w[v].values()) == pytest.approx(1.0)
        raw = {k: (x * 2 if k in w["emphasis"][v] and x > 0 else x) for k, x in _FEATURE_WEIGHTS.items()}
        for k in w["emphasis"][v]:
            raw.setdefault(k, 0.10)
        s = sum(raw.values())
        assert all(w[v][k] == pytest.approx(x / s) for k, x in raw.items())


def test_a_table_equals_default_advisor():
    rng = np.random.default_rng(0)
    f = {k: float(rng.random()) for k in list(_FEATURE_WEIGHTS) + ["pace_style", "track_condition_aptitude"]}
    assert HorseRaceAdvisor(feature_weights=m5.load_weights()["A"]).score(f) == HorseRaceAdvisor().score(f)


def test_pop_band():
    assert m5.pop_band(np.array([1, 3, 4, 6, 7, 9, 10, 18])).tolist() == [0, 0, 1, 1, 2, 2, 3, 3]


def test_group_share():
    feats = [{"recent_form": a, "time_index": b} for a, b in [(0.1, 0.5), (0.5, 0.5), (0.9, 0.5)]]
    r = {"features": feats}
    assert m5.group_share(r, {"recent_form": 0.5, "time_index": 0.5}, ["recent_form"]) == pytest.approx(1.0)
    assert m5.group_share({"features": [{"recent_form": 0.2}] * 3}, {"recent_form": 1.0}, ["recent_form"]) is None


def test_design_adds_one_score_column():
    r = {"logq": np.log(np.array([0.5, 0.3, 0.2])), "n": 3, "dirt": 1, "score": {"B": np.array([0.1, 0.2, 0.3])}}
    knots = np.quantile(np.log(np.linspace(0.02, 0.6, 50)), m5.mg.KNOT_Q)
    base = m5.design(r, (True, None), knots)
    full = m5.design(r, (True, "B"), knots)
    assert full.shape[1] == base.shape[1] + 1 and np.allclose(full[:, -1], [0.1, 0.2, 0.3])
