"""phase114 8 章(重なりの数え上げ)の判定のテスト。合成の入力だけ。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase114_overlap as o  # noqa: E402

TI_K1 = {"j_date": "2024-03-01", "j_pop": 3, "j_class": "1勝", "k": 1, "in_window": True}
TI_K2 = {**TI_K1, "k": 2}
LR_LONG = ("2024-01-01", None, "jra")  # 2024-05-01 まで 121 日
LR_SHORT = ("2024-04-01", None, "jra")  # 30 日
D = "2024-05-01"


def test_marks():
    m = o.marks(TI_K1, LR_LONG, D, 1, "シルバーステート")
    assert m == {"A": True, "L1": True, "L3": True, "SS": True}
    m = o.marks(TI_K2, LR_SHORT, D, 1, "他")
    assert m == {"A": True, "L1": False, "L3": False, "SS": False}
    assert o.marks({**TI_K2, "j_pop": 8}, LR_SHORT, D, 1, "他")["A"] is False  # 対照は A でない
    assert o.marks(None, LR_SHORT, D, 1, "シルバーステート") == {"A": False, "L1": False, "L3": False, "SS": False}  # 転入馬でない
    assert o.marks(TI_K1, None, D, 1, None) is None and o.marks(TI_K1, LR_LONG, "2024-03-01", 1, None) is None


def test_stripped_versions():
    # k = 2〜3 だけ: k = 1 は外す
    assert o.j_h088_stripped(TI_K1, LR_SHORT, D, 1, "他", False, False) is None
    assert o.j_h088_stripped(TI_K2, LR_SHORT, D, 1, "他", False, False) is True
    assert o.j_h088_stripped({**TI_K2, "j_pop": 6}, LR_SHORT, D, 1, "他", False, False) is False
    # < 90 日だけ
    assert o.j_h088_stripped(TI_K2, LR_LONG, D, 1, "他", True, False) is None
    assert o.j_h088_stripped(TI_K2, LR_SHORT, D, 1, "他", True, False) is True
    # SS 除く
    assert o.j_h088_stripped(TI_K2, LR_SHORT, D, 1, "シルバーステート", True, True) is None
    assert o.j_h088_stripped(TI_K2, LR_SHORT, D, 1, "シルバーステート", True, False) is True


def test_n_marks_partition():
    for want, exp in (("N0", False), ("N1", False), ("N2", False), ("N3p", True)):
        assert o.n_marks_flag(TI_K1, LR_LONG, D, 1, "シルバーステート", want) is exp
    assert o.n_marks_flag(TI_K2, LR_SHORT, D, 1, "他", "N1") is True
    assert o.n_marks_flag(None, LR_SHORT, D, 1, None, "N0") is True
    assert o.n_marks_flag(TI_K1, None, D, 1, None, "N0") is None


def test_fn_table_names_and_overlap_table():
    t = o.fn_table()
    assert {"H088", "H088_k2to3_gapS_noSS", "N3p_p3", "mark_SS", "H088_ctrl", "pop3"} <= set(t)
    assert t["mark_L3"](TI_K1, LR_SHORT, D, 1, None, None) is True
    assert t["H088_ctrl"]({**TI_K2, "j_pop": 8}, LR_SHORT, D, 1, None, None) is True

    class R:
        def __init__(self, hid, flags):
            self.horse_id, self.flags = hid, flags
    rows = [R("h1", {"mark_A": True, "mark_L1": True, "mark_L3": True, "mark_SS": False, "pop3": True}),
            R("h1", {"mark_A": True, "mark_L1": False, "mark_L3": False, "mark_SS": False, "pop3": False}),
            R("h2", {"mark_A": False, "mark_L1": True, "mark_L3": False, "mark_SS": False, "pop3": True})]
    ot = o.overlap_table(rows, "mark_A", False)
    assert ot["n"] == 2 and ot["horses"] == 1 and ot["each"]["L1"]["n"] == 1 and ot["pairs"]["L1&L3"] == 1
    assert ot["combos"]["A+L1+L3"] == {"runs": 1, "horses": 1} and ot["combos"]["A"] == {"runs": 1, "horses": 1}
    assert o.overlap_table(rows, "mark_A", True)["n"] == 1
