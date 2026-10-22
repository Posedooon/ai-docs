"""phase87 前後の偏り × 隊列の予想(探索)の純粋な関数のテスト。"""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase87_front_bias as p87  # noqa: E402


def test_centered_rank():
    c = p87.centered_rank([0.1, 0.5, 0.3])
    assert list(c) == [-0.5, 0.5, 0.0]
    assert p87.centered_rank([0.1, None]) is None


def test_pred_c_unknown_is_zero():
    c = p87.pred_c([0.2, None, 0.8])
    assert list(c) == [-0.5, 0.0, 0.5]
    assert list(p87.pred_c([None, 0.3])) == [0.0, 0.0]  # 予想が 1 頭だけなら順位を作らない


def test_b_from_prior_shrinks():
    assert p87.b_from_prior([]) is None
    assert abs(p87.b_from_prior([0.4, 0.2]) - 0.6 / 4) < 1e-12  # (数 + 2) で割る


def test_front_bias_sign():
    """前(c<0)の馬が来た = r < 0。"""
    import track_bias_check as tb
    e = np.array([0.6, 0.1, -0.7])
    c = p87.centered_rank([1, 2, 3])
    assert tb.race_slope(e, c) < 0


def test_formation_pred_uses_only_prior_days():
    """レビュー 3: 予想はその日より前の走だけ(当日の結果・後の日の走を使わない)。"""
    from keiba_ai import nar_formation as nf

    def race(rid, order):  # order: [(horse_id, 4角の順位)]
        ents = [{"horse_id": h, "horse_number": i + 1, "jockey_name": None, "finish_position": i + 1,
                 "passing_order": f"{p}-{p}", "win_odds": 3.0} for i, (h, p) in enumerate(order)]
        pos = [nf.pace.corner_positions(x["passing_order"], len(ents)) for x in ents]
        return (nf.course_race(rid, "05", 1600), ents, pos)

    days = {"2021-01-01": [race("r1", [("a", 1), ("b", 2)])],
            "2021-01-02": [race("r2", [("a", 2), ("b", 1)])],
            "2021-01-03": [race("r3", [("a", 2), ("b", 1)])]}
    pred = p87.formation_pred(days, "2021-01-01", "2021-01-02")
    assert pred[("r1", "a")] is None  # 初日は過去走なし
    assert pred[("r2", "a")] < pred[("r2", "b")]  # 1/1 の a の先行だけを使う(当日 r2・後の r3 の逆転は使わない)
    assert ("r3", "a") not in pred  # 期間の外は予想しない


def test_lane_split_masks_groups():
    lane = [{"race_id": "r", "date": "2024-01-01", "b_day": 0.1, "c": np.array([-0.5, -0.1, 0.5]), "e": np.zeros(3), "base": 0.0,
             "horse_ids": ["a", "b", "c"]}]
    pred = {("r", "a"): 0.9, ("r", "b"): 0.1, ("r", "c"): 0.5}  # 予想の前 = b(3 頭は前 1・中 1・後 1)
    fr = p87.lane_split(lane, pred, True)[0]["c"]
    bk = p87.lane_split(lane, pred, False)[0]["c"]
    assert list(fr) == [0.0, -0.1, 0.0]
    assert list(bk) == [-0.5, 0.0, 0.5]
