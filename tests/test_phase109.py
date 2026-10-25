"""phase109 前走の位置・着順・上がりの分解(探索)の純粋な関数のテスト。手で作った値だけ。"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase109_prev_decompose as p109  # noqa: E402


def pv(pos="前", fin="1", up="上", lead=False):
    return {"date": "2024-01-01", "pos": pos, "fin": fin, "up": up, "lead": lead}


MISS = {"missing": True}


def test_bands_and_boundaries():
    assert p109.pos_band(0.25) == "前" and p109.pos_band(0.26) == "中"   # 前は境目を含む
    assert p109.pos_band(0.75) == "後" and p109.pos_band(0.74) == "中"   # 後も境目を含む
    assert [p109.fin_band(x) for x in (1, 2, 3, 4, "12")] == ["1", "2-3", "2-3", "4+", "4+"]
    assert p109.fin_band(None) is None and p109.fin_band("中") is None and p109.fin_band(0) is None


def test_l3f_ranks_ties_and_non_finishers():
    ents = [{"horse_id": "a", "final_3f": 34.0, "finish_position": 1},
            {"horse_id": "b", "final_3f": 34.0, "finish_position": 2},   # 同タイムは小さい方の順位
            {"horse_id": "c", "final_3f": 34.5, "finish_position": 3},
            {"horse_id": "d", "final_3f": 33.0, "finish_position": None},  # 着順の無い馬は数えない
            {"horse_id": "e", "final_3f": None, "finish_position": 4}]
    assert p109.l3f_ranks(ents) == {"a": 1, "b": 1, "c": 3}


def test_enrich_missing_rules():
    res = {("h", "2024-01-01"): (2, 3), ("h", "2024-02-01"): (5, None), ("h", "2024-03-01"): (None, 1)}
    base = {"date": "2024-01-01", "pos4": 0.0, "top3": True, "hid": "h", "nar": True}
    assert p109.enrich(base, res) == {"date": "2024-01-01", "pos": "前", "fin": "2-3", "up": "上", "lead": True}
    assert p109.enrich({**base, "date": "2024-02-01"}, res) == MISS       # 上がりが無い
    assert p109.enrich({**base, "date": "2024-03-01"}, res) == MISS       # 着順が無い
    assert p109.enrich({**base, "nar": False}, res) == MISS               # 中央の走(転入馬)は着順を持たない
    assert p109.enrich(MISS, res) == MISS and p109.enrich(None, res) is None


def test_main_contrasts():
    assert p109.j_main(pv("前", "2-3"), 9, "C1") is True and p109.j_main(pv("後", "1"), 9, "C1") is False
    assert p109.j_main(pv("中", "1"), 9, "C1") is None and p109.j_main(pv("前", "4+"), 9, "C1") is None
    assert p109.j_main(pv("前", "1"), 9, "C2") is True and p109.j_main(pv("前", "4+"), 9, "C2") is False
    assert p109.j_main(pv("前", "2-3"), 9, "C2") is None and p109.j_main(pv("後", "1"), 9, "C2") is None
    assert p109.j_main(pv("中", "1", "上"), 9, "C3") is True and p109.j_main(pv("中", "2-3", "下"), 9, "C3") is False
    assert p109.j_main(pv("中", "4+", "上"), 9, "C3") is None
    assert p109.j_main(pv("後", "2-3", "上"), 9, "C4") is True
    assert p109.j_main(pv("後", "4+", "上"), 9, "C4") is False and p109.j_main(pv("前", "1", "上"), 9, "C4") is False
    assert p109.j_main(MISS, 1, "C4") is None and p109.j_main(None, 1, "C4") is None  # 欠け・前走なしは対照にも入れない


def test_pop_limit_and_subs():
    assert p109.j_main(pv("前", "1"), 4, "C2", 3) is None and p109.j_main(pv("前", "1"), 3, "C2", 3) is True
    assert p109.j_sub(pv("前", "1"), 9, "C1_win") is True and p109.j_sub(pv("前", "2-3"), 9, "C1_win") is None
    assert p109.j_sub(pv("前", "1", "下"), 9, "C3_front") is False and p109.j_sub(pv("後", "1"), 9, "C3_front") is None
    assert p109.j_sub(pv("後", "2-3", "上"), 9, "C3_back") is True


def test_cells():
    assert p109.j_cell(pv("前", "1", "上"), 9, ("前", "1", "上")) is True
    assert p109.j_cell(pv("中", "4+", "下"), 9, ("前", "1", "上")) is False  # 基準のセル
    assert p109.j_cell(pv("後", "1", "上"), 9, ("前", "1", "上")) is None
    assert len([k for k in p109.fn_table() if k.startswith("cell_")]) == 17


def test_check_dates_stops_on_reserved():
    p109.check_dates({"a": "2024-12-28", "b": None}, {"a": "2024-12-31", "b": "2024-12-31"})
    with pytest.raises(SystemExit):
        p109.check_dates({"a": "2026-01-04"}, {"a": "2024-12-31"})          # 中央の取り置き
    with pytest.raises(SystemExit):
        p109.check_dates({"n": "2026-07-01"}, {"n": "2026-06-30"})          # 地方の取り置き


def test_prev_results_and_tag():
    ents = [{"horse_id": "a", "finish_position": 1, "final_3f": 35.0}, {"horse_id": "b", "finish_position": 2, "final_3f": 34.0}]
    days = {"2024-01-01": [({"race_id": "r1"}, ents, [(0.0, 0.0), (1.0, 1.0)])]}
    assert p109.prev_results(days) == {("a", "2024-01-01"): (1, 2), ("b", "2024-01-01"): (2, 1)}
    prev = {("r2", "a"): {"date": "2024-01-01", "pos4": 0.0, "top3": True},
            ("r2", "c"): {"date": "2023-12-01", "pos4": 0.5, "top3": None}, ("r2", "d"): MISS}
    t = p109.tag_prev(prev, days)
    assert t[("r2", "a")]["nar"] is True and t[("r2", "c")]["nar"] is False and t[("r2", "d")] == MISS
