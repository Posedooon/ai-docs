"""phase121 危険度の束ね方(群の割り当て)のテスト。合成の入力だけ。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase121_danger_bundle as b  # noqa: E402


def test_j_danger():
    assert b.j_danger(2, 1, 3) is True and b.j_danger(3, 3, 3) is True
    assert b.j_danger(1, 2, 3) is False and b.j_danger(0, 1, 3) is False
    assert b.j_danger(2, 4, 3) is None  # 4 番人気以下は外す
    assert b.j_danger(2, 1, 3, hi=3) is None and b.j_danger(3, 1, 3, hi=3) is True and b.j_danger(1, 1, 3, hi=3) is False
    assert b.j_danger(2, 2, 1) is None and b.j_danger(2, 1, 1) is True


def test_j_n_partition():
    for r in range(0, 6):
        hits = [b.j_n(r, 1, nm) for nm in ("N0", "N1", "N2", "N3p")]
        assert sum(hits) == 1
    assert b.j_n(2, 4, "N2") is None


def test_flags_for_and_rows():
    x = {"R_sum": 2, "pop": 2, "R": {"R1": True, "R2": None, "R4": False}, "hid": "h", "exp3": 0.5, "q": 0.3,
         "top3": True, "win": False, "win_ret": None, "place_ret": 1.5}
    f = b.flags_for(x, ("R1", "R2", "R4"))
    assert f["D2_p3"] is True and f["D3_p3"] is None and f["D2_p1"] is None and f["pop3"] and not f["pop1"]
    assert f["N2"] and not f["N1"] and f["mat_R1"] is True and f["mat_R2"] is False and f["mat_R4"] is False
    reg = {"races": [{"rid": "r1", "date": "2024-05-01", "year": "2024", "runners": [x, {**x, "pop": 5, "hid": "h2"}]}], "names": ("R1", "R2", "R4")}
    rows = b.rows_of(reg)
    assert len(rows) == 2 and rows[0].flags["year"] == "2024" and rows[1].flags["D2_p3"] is None and rows[1].flags["mat_R1"] is None
    assert rows[0].expw == 0.3 and rows[0].win_ret != rows[0].win_ret  # nan
    c = b.counts(rows, reg["names"])
    assert c["pop3"] == 1 and c["N_dist_p3"]["N2"] == 1 and c["material_true_p3"]["R1"] == 1
