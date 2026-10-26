"""phase109 8 章(C2 から H003 の形を抜いた版・検出力)のテスト。合成の入力だけ。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase109_c2_overlap as o  # noqa: E402


def pv(pos="前", fin="1", lead=False, up="下"):
    return {"date": "2024-01-01", "pos": pos, "fin": fin, "up": up, "lead": lead}


def test_c2_split():
    assert o.j_c2_split(pv(lead=False), 1, False) is True
    assert o.j_c2_split(pv(fin="4+", lead=False), 1, False) is False
    assert o.j_c2_split(pv(fin="2-3", lead=False), 1, False) is None
    assert o.j_c2_split(pv(lead=True), 1, False) is None and o.j_c2_split(pv(lead=True), 1, True) is True
    assert o.j_c2_split(pv(lead=False), 1, True) is None
    assert o.j_c2_split(pv(pos="中"), 1, False) is None
    assert o.j_c2_split({"missing": True}, 1, False) is None and o.j_c2_split(None, 1, False) is None
    assert o.j_c2_split(pv(), 4, False, max_pop=3) is None and o.j_c2_split(pv(), 3, False, max_pop=3) is True


def test_split_partitions_c2():
    """nolead と lead を合わせると元の C2 と同じ判定になる。"""
    for lead in (False, True):
        for fin in ("1", "2-3", "4+"):
            x = pv(fin=fin, lead=lead)
            parts = [o.j_c2_split(x, 1, False), o.j_c2_split(x, 1, True)]
            assert sum(v is not None for v in parts) == (1 if fin != "2-3" else 0)
            assert next((v for v in parts if v is not None), None) == o.p.j_main(x, 1, "C2")


def test_power_table():
    t = o.power_table(-0.016, (-0.0264, -0.0054))
    assert abs(t["se_dev"] - 0.0105 / 1.96) < 1e-6
    assert abs(t["effects"]["half"] - 0.008) < 1e-9 and abs(t["effects"]["ci_near_zero"] - 0.0054) < 1e-9
    p1 = t["power"]["1y_alpha0.025"]
    assert 0 < p1["ci_near_zero"] < p1["half"] < 1
    assert t["power"]["2y_alpha0.025"]["half"] > p1["half"]  # 2 年の方が高い
    assert t["power"]["1y_alpha0.05"]["half"] > p1["half"]  # α が大きい方が高い
    assert t["mde"]["1y_alpha0.025"]["power80"] > t["mde"]["1y_alpha0.025"]["power50"] > 0
    # 区間が 0 をまたげば「0 に近い側」の効果は 0 で検出力は α
    z = o.power_table(0.01, (-0.01, 0.03))
    assert z["effects"]["ci_near_zero"] == 0 and abs(z["power"]["1y_alpha0.025"]["ci_near_zero"] - 0.025) < 1e-9


def test_fn_table_names():
    assert set(o.fn_table()) == {"C2", "C2_p3", "C2_nolead", "C2_nolead_p3", "C2_lead", "C2_lead_p3"}
