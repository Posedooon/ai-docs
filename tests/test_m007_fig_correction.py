"""scripts/m007_fig_correction.py の部品のテスト(単位・符号・式の手計算の例、同点の処理)。"""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import m006_time_index as m6  # noqa: E402
import m007_fig_correction as m7  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402


def sc(x):
    return 2.0 * math.tanh(x / 2.0)


def run(date, fig, z=None, dist=1600):
    return m2.PastRun(date=date, finish_norm=None, market_log=None, pop_norm=None, margin_per_km=None,
                      l3f_rank_norm=None, prize_log=None, distance_m=dist, dnf=False, fig=fig, pace_z=z)


def test_weight_devs_closed_within_race():
    es = [{"weight_carried": 57.0}, {"weight_carried": 55.0}, {"weight_carried": 56.0}, {"weight_carried": None}]
    assert m7.weight_devs(es) == [1.0, -1.0, 0.0, None]   # 平均 56(欠けは平均に入れない)
    assert m7.weight_devs([{"weight_carried": None}]) == [None]


def test_weight_correction_unit_and_sign():
    # 2kg 重い斤量で fig 0.5 の走り、c = 0.1 秒/kg(1000m あたり)→ 0.5 + 0.2 = 0.7(距離は掛けない)
    tr = np.array([[[np.nan] * 3, [np.nan] * 3, [0.5, 2.0, 0.0]]])
    f = m7.v1_features(tr, "c", 0.1)
    assert f[0].tolist() == pytest.approx([sc(0.7), sc(0.7), sc(0.7), 0.0])
    f = m7.v1_features(tr, "c", 0.0)
    assert f[0, 0] == pytest.approx(sc(0.5))


def test_pace_correction_unit_sign_and_missing():
    # pace_z = 1.5(ハイペース)、γ = 0.1 → +0.15。pace_z が無い走りは補正 0
    tr = np.array([[[np.nan] * 3, [1.0, 0.0, np.nan], [0.5, 0.0, 1.5]]])
    f = m7.v1_features(tr, "g", 0.1)
    assert f[0].tolist() == pytest.approx([sc(0.65), max(sc(1.0), sc(0.65)), (sc(1.0) + sc(0.65)) / 2, 0.0])
    f = m7.v1_features(tr, "g", -0.2)
    assert f[0, 0] == pytest.approx(sc(0.5 - 0.3))


def test_trip_matches_v1_and_excludes_same_day():
    runs = [run("2023-01-01", 1.0, 0.2), run("2023-02-01", -0.5), run("2023-03-01", 0.4, -1.0),
            run("2023-04-01", None), run("2023-06-10", 3.0)]
    surf = ["ダート", "芝", "ダート", "ダート", "ダート"]
    wdev = [1.0, 0.0, None, -2.0, 0.0]
    race = {"date": "2023-06-10", "surface": "ダート", "distance_m": 1600}
    tr = m7.trip(runs, surf, wdev, race)
    assert np.isnan(tr[0]).all()
    assert tr[1].tolist() == [1.0, 1.0, 0.2] and tr[2, 0] == 0.4 and np.isnan(tr[2, 1]) and tr[2, 2] == -1.0
    assert np.allclose(m7.v1_features(tr[None]), [m6.new_features(runs, surf, race)["V1"]], atol=1e-12)


def test_v1_features_missing():
    f = m7.v1_features(np.full((1, 3, 3), np.nan), "c", 0.2)
    assert f[0].tolist() == [0.0, 0.0, 0.0, 1.0]


def test_choose_tie_rules():
    assert m7.choose([0.0, 0.05, 0.1, 0.2], [0.5, 0.4, 0.45, 0.41]) == 0.05
    assert m7.choose([-0.1, 0.0, 0.1], [0.4, 0.4 + 1e-10, 0.4]) == 0.0      # 同点は |値| の小さい方
    assert m7.choose([-0.1, 0.0, 0.1], [0.4, 0.5, 0.4]) == 0.1             # 次に正の方
