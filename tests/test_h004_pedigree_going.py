"""phase44 H4 血統 × 馬場の部品のテスト(合成データ)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import h004_pedigree_going as hg  # noqa: E402


def test_going_and_decile():
    assert hg.going3("不良") == "重" and hg.going3("重") == "重" and hg.going3("稍重") == "稍" and hg.going3("良") == "良"
    assert hg.dec_of(0.01) == 0 and hg.dec_of(0.6) == 9


def test_sire_stats_leave_self_out_and_surface():
    st = hg.SireStats()
    st.add("S", "芝", "h1", "重", 0.3)
    st.add("S", "芝", "h2", "重", 0.1)
    st.add("S", "芝", "h2", "良", -0.1)
    st.add("S", "ダート", "h3", "重", 0.9)  # 芝ダは混ざらない
    v = st.raw("S", "芝", "h1")  # 本人(h1)を除く
    assert v[4] == 1 and v[5] == pytest.approx(0.1) and v[0] == 1
    assert st.raw(None, "芝", "h1") is None
    assert st.raw("X", "芝", "h1").sum() == 0


def test_d_and_main_and_combine():
    v = np.array([10, -1.0, 4, 0.4, 10, 1.0, 24, 0.4])  # 良 平均 −0.1、重 平均 +0.1
    d, main, nh = hg.d_and_main(v, 10.0, 10.0)
    assert d == pytest.approx(0.2 * 10 / 20) and main == pytest.approx(0.4 / 34) and nh == 10
    ds, _, nhs = hg.d_and_main(v, 10.0, 10.0, soft=True)  # 稍重も道悪に入れる版
    assert nhs == 14
    assert hg.combine(0.2, None) == 0.2 and hg.combine(None, None) is None and hg.combine(0.2, 0.4) == pytest.approx(0.3)


class _R:
    pass


def test_ped_wet_zero_on_good_going():
    r = _R()
    r.keys = ["a", "b"]
    v = np.array([10, -1.0, 0, 0.0, 10, 1.0, 20, 0.0])
    r.raw_s, r.raw_d = [v, v], [None, None]
    r.sire, r.dsire = ["S", "S"], [None, None]
    k = {"d": {"k": 1.0}, "main": {"k": 1.0}}
    r.going = "良"
    assert np.all(hg.features(r, k)["ped_wet"] == 0)
    r.going = "重"
    f = hg.features(r, k)
    assert np.all(f["ped_wet"] > 0) and np.all(f["miss"] == 0)


def test_estimate_k_and_guard():
    rng = np.random.default_rng(0)
    rides = [(f"202{i % 4}-06-01", f"s{i % 30}", "芝", ["良", "重"][i % 2], float(rng.normal(0, 0.4))) for i in range(6000)]
    k = hg.estimate_k(rides)
    assert k["d"]["k"] > 0 and k["main"]["k"] > 0
    # 案B: end より後の騎乗は使わない
    k1 = hg.estimate_k(rides, end="2021-12-31")
    assert k1["d"]["groups"] <= k["d"]["groups"]
    assert hg.estimate_k([r for r in rides if r[0] <= "2021-12-31"], end="2023-12-31") == k1
    with pytest.raises(RuntimeError):
        hg.build("2026-01-10")
