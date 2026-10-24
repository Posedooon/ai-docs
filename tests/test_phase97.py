"""phase97 前に行く人気馬 × 前走の位置(探索)の純粋な関数のテスト。手で作った値だけ。"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase97_front_prev as p97  # noqa: E402
from keiba_ai.nar_formation import Run  # noqa: E402

F = {"grp": "前", "leader": False, "lone": False}
M = {"grp": "中", "leader": False, "lone": False}
PV_P = {"date": "2024-01-01", "pos4": 0.2, "top3": True}
PV_LEAD = {"date": "2024-01-01", "pos4": 0.0, "top3": False}
PV_N = {"date": "2024-01-01", "pos4": 0.6, "top3": None}
MISS = {"missing": True}


def test_is_p_threshold_and_missing():
    assert p97.is_p({"pos4": 0.25}) is True and p97.is_p({"pos4": 0.26}) is False  # 境目を含む
    assert p97.is_p(PV_LEAD, lead_only=True) is True and p97.is_p(PV_P, lead_only=True) is False
    assert p97.is_p(None) is None and p97.is_p(MISS) is None


def test_j_split_main():
    assert p97.j_split(F, PV_P, 2) is True and p97.j_split(F, PV_N, 3) is False
    assert p97.j_split(F, PV_P, 4) is None                        # 1〜3 番人気だけ
    assert p97.j_split(F, PV_P, 9, None) is True                  # 全人気の版
    assert p97.j_split(M, PV_P, 1) is None and p97.j_split(F, MISS, 1) is None


def test_j_cell_and_front_nonp():
    assert p97.j_cell(F, PV_P, 1, True, True) is True
    assert p97.j_cell(M, PV_N, 1, True, True) is False            # 基準 = 中・後 かつ 前走で前でない
    assert p97.j_cell(M, PV_P, 1, True, True) is None             # 他のセルは外す
    assert p97.j_cell(M, PV_P, 1, False, True) is True
    assert p97.j_front_nonp(F, PV_N, 1) is True and p97.j_front_nonp(F, PV_P, 1) is None
    assert p97.j_front_nonp(M, PV_P, 1) is False and p97.j_front_nonp(M, None, 1) is False


def test_j_split_sub():
    assert p97.j_split_sub(F, PV_LEAD, 1, "lead") is True and p97.j_split_sub(F, PV_P, 1, "lead") is None
    assert p97.j_split_sub(F, PV_N, 1, "lead") is False
    assert p97.j_split_sub(F, PV_P, 1, "p_top3") is True and p97.j_split_sub(F, PV_P, 1, "p_out") is None
    assert p97.j_split_sub(F, {**PV_P, "top3": None}, 1, "p_top3") is None
    assert p97.j_split_sub(F, PV_P, 1, "adj_le", 0.2) is True and p97.j_split_sub(F, PV_P, 1, "adj_gt", 0.2) is None
    assert p97.j_split_sub(F, PV_N, 1, "adj_gt", 0.4) is False


def test_prev_of_missing_and_dates():
    fin = {("h", "2024-01-05"): 2}
    hs = [Run("2024-01-01", 0.1, 0.1, True), Run("2024-01-05", 0.3, 0.2, True)]
    assert p97.prev_of(hs, ["2024-01-01", "2024-01-05"], "2024-02-01", fin, "h") == {"date": "2024-01-05", "pos4": 0.2, "top3": True}
    # 直近の走(01-20)に通過順が無い → 2 走前に戻らず missing(レビュー 3)
    assert p97.prev_of(hs, ["2024-01-01", "2024-01-05", "2024-01-20"], "2024-02-01", fin, "h") == {"missing": True}
    assert p97.prev_of([], ["2024-01-20"], "2024-02-01", fin, "h") == {"missing": True}
    assert p97.prev_of([], [], "2024-02-01", fin, "h") is None
    # 中央の走(転入馬)は直近の地方の走と比べない・着順は持たない
    assert p97.prev_of([Run("2023-12-01", 0.1, 0.0, False)], [], "2024-02-01", fin, "h") == {"date": "2023-12-01", "pos4": 0.0, "top3": None}
    with pytest.raises(ValueError):                               # 当日の走は入れない(レビュー 2)
        p97.prev_of([Run("2024-02-01", 0.1, 0.1, True)], [], "2024-02-01", fin, "h")


def test_formation_prev_uses_only_prior_days():
    """Engine の前日までの走だけで前走を作る(当日の別レースは入らない)。"""
    def ent(h, n, po, fin):
        return {"horse_id": h, "horse_number": n, "jockey_name": "j", "finish_position": fin, "passing_order": po,
                "win_odds": 3.0, "time": None, "final_3f": None}
    race = lambda rid: {"race_id": rid, "track_code": "44", "surface": None, "distance_m": 1400}  # noqa: E731
    from keiba_ai import pace
    def day(rid, es):
        n = len(es)
        return (race(rid), es, [pace.corner_positions(x["passing_order"], n) for x in es])
    days = {"2024-01-01": [day("r1", [ent("a", 1, "1-1", 1), ent("b", 2, "2-2", 2)])],
            "2024-01-08": [day("r2", [ent("a", 1, "2-2", 2), ent("b", 2, "1-1", 1)]),
                           day("r3", [ent("c", 1, "1-1", 1), ent("a", 2, None, 3)])]}  # a は同じ日に 2 回(作り物)
    _pred, prev = p97.formation_prev(days, ("2024-01-08", "2024-01-08"), "fallback")
    assert prev[("r2", "a")] == {"date": "2024-01-01", "pos4": 0.0, "top3": True}
    assert prev[("r2", "b")]["pos4"] == 1.0 and ("r3", "c") not in prev
