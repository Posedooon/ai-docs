"""phase123 騎手の「前で残す力」× 前の馬の買いかぶり(探索)の純粋な関数のテスト。手で作った値だけ。"""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import horse_aptitude as ha  # noqa: E402
import phase123_front_jockey as p  # noqa: E402
from keiba_ai.nar_formation import Run  # noqa: E402


def test_is_front_ride_and_excess():
    assert p.is_front_ride(0.25) is True and p.is_front_ride(0.26) is False and p.is_front_ride(None) is False
    assert p.excess3(3, 0.4) == pytest.approx(0.6) and p.excess3(4, 0.4) == pytest.approx(-0.4)
    assert p.excess3(None, 0.4) is None and p.excess3("中止", 0.4) is None


def test_prev_front_uses_last_run_before_date():
    hs = [Run("2024-01-01", 0.5, 0.6, True), Run("2024-02-01", 0.1, 0.2, True)]
    assert p.prev_front(hs, "2024-03-01") is True
    assert p.prev_front(hs[:1], "2024-03-01") is False and p.prev_front([], "2024-03-01") is False
    with pytest.raises(ValueError):
        p.prev_front(hs, "2024-02-01")  # 当日・未来の走は入れない


def test_band_edges_and_band_of():
    e = p.band_edges([1, 2, 3, 4, 5, 6])
    assert e[0] < e[1]
    assert p.band_of(-10.0, 100, e) == "下" and p.band_of(100.0, 100, e) == "上" and p.band_of(3.5, 100, e) == "中"
    assert p.band_of(100.0, 29, e) == "少" and p.band_of(None, 100, e) is None and p.band_of(1.0, None, e) is None


def test_jc_of_shrinks_toward_zero():
    import h010_jockey_condition as hj
    st = hj.JCState()
    st.k["all"] = 10.0
    st.update_day([("j1", p.DUMMY_LV, 0.5), ("j1", p.DUMMY_LV, 0.5)])
    j, n = p.jc_of(st, "j1")
    assert n == 2 and 0 < j < 0.5  # 中心化と縮め
    assert p.jc_of(st, "j2") == (0.0, 0)


def _rows(spec):
    """spec: [(date, horse, jid, band, flag_main, top3, exp3)]。"""
    out = []
    for d, h, j, b, m, t3, e3 in spec:
        rw = ha.Row(f"r{d}", d, h, e3, 0.1, t3, False, float("nan"), float("nan"))
        rw.flags = {"main": m, "band": b, "jid": j, "year": d[:4]}
        out.append(rw)
    return out


def test_dod_sign_and_clusters():
    spec = []
    # 上の帯: P の馬は見込みどおり(D ≈ 0)、下の帯: P の馬は見込みより来ない(D < 0) → DoD > 0
    for i in range(40):
        d = f"2024-01-{i % 20 + 1:02d}"
        spec += [(d, f"hU{i}", f"jU{i % 5}", "上", True, i % 2 == 0, 0.5), (d, f"cU{i}", f"jU{i % 5}", "上", False, i % 2 == 0, 0.5),
                 (d, f"hL{i}", f"jL{i % 5}", "下", True, i % 4 == 0, 0.5), (d, f"cL{i}", f"jL{i % 5}", "下", False, i % 2 == 0, 0.5)]
    rows = _rows(spec)
    deciles = np.array([0.5])
    r = p.dod(rows, "main", "band", deciles, np.random.default_rng(0), 300)
    assert r["dod"] == pytest.approx(0.25) and r["n_hi"] == 80 and r["n_lo"] == 80
    assert r["ci95"][0] <= 0.25 <= r["ci95"][1]
    rj = p.dod(rows, "main", "band", deciles, np.random.default_rng(0), 300, cluster="jockey")
    assert rj["dod"] == pytest.approx(0.25)
    rh = p.dod(rows, "main", "band", deciles, np.random.default_rng(0), 300, cluster="horse")
    assert rh["dod"] == pytest.approx(0.25)
    assert "dod" not in p.dod(rows, "main", "band", deciles, np.random.default_rng(0), 10, hi="中")  # 帯が空


def test_reliability_gate():
    rel = [(0.1 * i, 0.1 * i + 0.01, 60, 60, f"j{i}") for i in range(40)]
    r = p.reliability(rel)
    assert r["pass"] is True and r["r_front"] > 0.99 and r["jockeys_both_halves_ge50"] == 40
    few = [(0.1 * i, -0.1 * i, 60, 60, f"j{i}") for i in range(40)]
    assert p.reliability(few)["pass"] is False  # 相関が負
    small = [(0.1 * i, 0.1 * i, 10, 60, f"j{i}") for i in range(40)]
    assert p.reliability(small)["pass"] is False and p.reliability(small)["enough_jockeys"] is False
