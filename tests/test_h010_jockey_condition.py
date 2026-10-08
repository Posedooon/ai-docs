"""phase43 H010 騎手 × 条件の部品のテスト(合成データ)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import h010_jockey_condition as hj  # noqa: E402


def test_levels():
    assert hj.dist_band(1150) == "<=1200" and hj.dist_band(1300) == "1300-1600" and hj.dist_band(2000) == "1700-2000"
    assert hj.dist_band(2100) == ">=2100"
    assert hj.going("不良") == "重・不良" and hj.going("稍重") == "稍重"
    assert hj.pop_band(3) == "1-3" and hj.pop_band(4) == "4-6" and hj.pop_band(7) == "7+"
    assert hj.style_levels(np.array([0.1, 0.5, 0.9])) == ["前", "中", "後"]
    lv = hj.levels_of("07", "ダート", 1200, "重", 5, "前")
    assert lv == ("07", "ダート", "<=1200", "前", "重・不良", "4-6", "07|ダート", "ダート|<=1200")


def _L(track="05", surf="芝"):
    return hj.levels_of(track, surf, 1600, "良", 2, "中")


def test_jc_uses_only_previous_days_and_centers_levels():
    st = hj.JCState()
    st.k = {d: 0.0 for d in hj.DIMS} | {"all": 0.0}
    assert st.features("a", _L())[0] == 0.0
    # 全騎手が芝で +0.1 超過(水準そのもののずれ)→ 中心化で騎手の条件別の値には入らない
    st.update_day([("a", _L(surf="芝"), 0.1), ("b", _L(surf="芝"), 0.1), ("a", _L(surf="ダート"), -0.1), ("b", _L(surf="ダート"), -0.1)])
    st.update_day([("a", _L(surf="芝"), 0.1), ("b", _L(surf="芝"), 0.1), ("a", _L(surf="ダート"), -0.1), ("b", _L(surf="ダート"), -0.1)])
    f = st.features("a", _L(surf="芝"))
    assert f[2 + 1] == pytest.approx(0.0, abs=1e-12)  # D2 芝の条件別
    # 主効果の列は芝がプラス
    assert st.main_effect("D2", "芝") > 0 > st.main_effect("D2", "ダート")


def test_jc_condition_specific_and_shrink():
    st = hj.JCState()
    st.k = {d: 10.0 for d in hj.DIMS} | {"all": 10.0}
    rides = []
    for _ in range(20):
        rides += [("a", _L(track="07"), 0.3), ("a", _L(track="05"), -0.1), ("b", _L(track="07"), -0.1), ("b", _L(track="05"), -0.1)]
    st.update_day(rides)
    fa = st.features("a", _L(track="07"))
    fb = st.features("b", _L(track="07"))
    assert fa[2] > 0 and fb[2] < 0 + 1e-9  # D1 中京の条件別は a がプラス
    st2 = hj.JCState()
    st2.k = {d: 1000.0 for d in hj.DIMS} | {"all": 1000.0}
    st2.update_day(rides)
    assert abs(st2.features("a", _L(track="07"))[2]) < abs(fa[2])  # 縮小が強いほど小さい


def test_known_cells():
    assert hj.is_known("01171", "D7", "08|芝") and hj.is_known("01171", "D1", "08") and hj.is_known("01171", "D7", "08|ダート")
    assert not hj.is_known("01171", "D3", "<=1200")
    assert hj.is_known("01216", "D5", "良")  # 吉村は全セル
    assert hj.is_known("00666", "D8", "ダート|<=1200")  # D2 ダートが既知
    assert not hj.is_known("99999", "D1", "05")


def test_cells_and_stability_return_only_summaries():
    rng = np.random.default_rng(0)
    rides = []
    for i in range(4000):
        d = f"202{1 + i % 4}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        j = f"j{i % 5}"
        rides.append((d, j, _L(track=["05", "06"][i % 2]), float(rng.normal(0, 0.4)), 0.25))
    cells = hj.cells_of(rides)
    assert all(len(v) >= hj.MIN_CELL for v in cells.values())
    st = hj.cell_stability(rides, cells)
    for v in st.values():
        assert set(v) <= {"cells", "r_excess", "r_interaction", "note"}  # セルごとの値は返さない


def test_estimate_k_and_guard():
    rng = np.random.default_rng(1)
    rides = [(f"j{i % 20}", _L(track=["05", "06"][i % 2]), float(rng.normal(0.02 * (i % 20 == 0), 0.4))) for i in range(6000)]
    k = hj.estimate_k(rides)
    assert set(k) == set(hj.DIMS) | {"all"} and all(v["k"] > 0 for v in k.values())
    with pytest.raises(RuntimeError):
        hj.build("2026-02-01")
