import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase113_first_corner_table as t  # noqa: E402


def m(region, tc, a, b, d):
    p = t.JRA[(tc, a, b)] if region == "jra" else t.NAR[(tc, a)]
    return t.estimate(p, float(d), t.OVERRIDE.get((region, tc, a, b, d)))


def test_saga_matches_labels():
    """佐賀は図のラベルと計算の地点がすべて一致した場(読み取りの記録)。"""
    assert m("nar", "55", "外", None, 900)["segment"] == "turn12"   # 2角の先の引き込み線
    assert abs(m("nar", "55", "外", None, 900)["m"] - 400) < 1e-6
    assert m("nar", "55", "外", None, 1300)["first"] == "1角" and abs(m("nar", "55", "外", None, 1300)["m"] - 250) < 1e-6
    assert m("nar", "55", "外", None, 1400)["segment"] == "turn34" and abs(m("nar", "55", "外", None, 1400)["m"] - 350) < 1e-6
    # 1400 と 2500 は同じ地点(ラベルが同じ位置)
    assert abs(m("nar", "55", "外", None, 2500)["m"] - m("nar", "55", "外", None, 1400)["m"]) < 1e-6
    assert abs(m("nar", "55", "外", None, 1750)["m"] - 150) < 1e-6


def test_same_spot_inner_outer_hanshin():
    """阪神: 図で同じ地点の 2000 内 と 2400 外、1200 内 と 1600 外 は近い値になる。"""
    assert abs(m("jra", "09", "芝", "inner", 2000)["m"] - m("jra", "09", "芝", "outer", 2400)["m"]) < 1
    assert abs(m("jra", "09", "芝", "inner", 1200)["m"] - m("jra", "09", "芝", "outer", 1600)["m"]) < 1


def test_niigata_long_straight():
    """新潟: 2400 内 と 3000 外 は同じ地点(外回りの長い直線)から 1角まで。"""
    a, b = m("jra", "04", "芝", "inner", 2400), m("jra", "04", "芝", "outer", 3000)
    assert a["first"] == b["first"] == "1角"
    assert abs(a["m"] - b["m"]) < 1


def test_kyoto_outer_long_chute():
    """京都 外 1800 は向正面の長い引き込み線から 3角まで(1600 外より 200m 長い)。"""
    a, b = m("jra", "08", "芝", "outer", 1800), m("jra", "08", "芝", "outer", 1600)
    assert a["first"] == "3角" and abs(a["m"] - b["m"] - 200) < 1e-6


def test_method_b_main_rule():
    assert m("nar", "48", "外", None, 1700)["main"] is True     # 誤差 7.6%
    assert m("nar", "46", "外", None, 1700)["main"] is False    # 15.5%
    assert m("nar", "42", "外", None, 1600)["main"] is False    # 点検なし
    assert m("jra", "05", "芝", "single", 2000)["main"] is False


def test_distances_positive():
    for (tc, a, b), p in t.JRA.items():
        for d in (1000, 1200, 1400, 1600, 1800, 2000, 2400):
            assert m("jra", tc, a, b, d)["m"] > 0
    for (tc, a), p in t.NAR.items():
        for d in (800, 1000, 1400, 1600, 2000):
            assert t.estimate(p, float(d))["m"] >= 0  # コーナーの入口ちょうどの発走は 0
