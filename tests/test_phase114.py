import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase114_nar_transfer as p  # noqa: E402

JRA = [("2023-09-01", 2, "未勝利"), ("2023-11-05", 4, "1勝")]


def test_transfer_info_counts_nar_runs_after_last_jra():
    nar = ["2023-10-20", "2023-12-01", "2024-01-10", "2024-02-01"]
    ti = p.transfer_info("2024-02-01", JRA, nar)
    assert ti["j_date"] == "2023-11-05" and ti["j_pop"] == 4 and ti["k"] == 3 and ti["in_window"]
    assert p.transfer_info("2023-08-01", JRA, nar) is None


def test_transfer_info_out_of_window():
    ti = p.transfer_info("2023-10-20", JRA, ["2023-10-20"])
    assert ti["j_date"] == "2023-09-01" and ti["k"] == 1 and not ti["in_window"]


def test_j_main():
    ti = {"j_date": "2023-11-05", "j_pop": 4, "j_class": "1勝", "k": 2, "in_window": True}
    assert p.j_main(ti, 1) is True
    assert p.j_main({**ti, "j_pop": 6}, 1) is False
    assert p.j_main({**ti, "j_pop": None}, 1) is None
    assert p.j_main({**ti, "k": 4}, 1) is None
    assert p.j_main(ti, 5, max_pop=3) is None
    assert p.j_main(ti, 1, sire=p.SS, drop_ss=True) is None
    assert p.j_main(ti, 1, hi=3) is None  # 4 番人気は ≤3 にも ≥6 にも入らない
    assert p.j_main({**ti, "in_window": False}, 1) is None
    assert p.j_main(None, 1) is None
    assert p.j_class(ti) is True and p.j_class({**ti, "j_class": "新馬"}) is False


def test_last_run_and_rest_and_jockey():
    nar = [("2024-03-01", "A"), ("2024-05-01", "B")]
    lr = p.last_run("2024-08-15", ["2024-04-01"], nar)
    assert lr == ("2024-05-01", "B", "nar")
    assert p.last_run("2024-04-15", ["2024-04-01"], nar) == ("2024-04-01", None, "jra")
    assert p.j_rest("2024-08-15", lr, 1) is True          # 106 日
    assert p.j_rest("2024-05-31", lr, 1) is False         # 30 日
    assert p.j_rest("2024-07-15", lr, 1) is None          # 75 日は間
    assert p.j_rest("2024-03-15", lr, 1) is None          # REST_FROM より前
    assert p.j_jockey(lr, "C", 1) is True and p.j_jockey(lr, "B ", 1) is False
    assert p.j_jockey(("2024-04-01", None, "jra"), "C", 1) is None


def test_supplement_gap_split():
    import phase114_supplement as s
    ti = {"j_date": "2024-03-01", "j_pop": 3, "j_class": "1勝", "k": 1, "in_window": True}
    lr_short, lr_long = ("2024-04-01", None, "jra"), ("2024-01-01", None, "jra")
    assert s.j_h088_gap(ti, lr_short, "2024-05-01", 1, False) is True
    assert s.j_h088_gap(ti, lr_short, "2024-05-01", 1, True) is None
    assert s.j_h088_gap(ti, lr_long, "2024-05-01", 1, True) is True   # 121 日
    assert s.j_rest_group(None, lr_long, "2024-05-01", 1, False) is True
    assert s.j_rest_group(None, lr_long, "2024-05-01", 1, True) is None
    assert s.j_rest_group(ti, lr_long, "2024-05-01", 1, True) is True


def test_j_first():
    ti = {"j_date": "2024-03-01", "j_pop": 3, "j_class": "1勝", "k": 1, "in_window": True}
    assert p.j_first(ti, "2024-05-01", 1) is True
    assert p.j_first(None, "2024-05-01", 1) is False
    assert p.j_first({**ti, "k": 2}, "2024-05-01", 1) is None
    assert p.j_first(ti, "2024-02-01", 1) is None
