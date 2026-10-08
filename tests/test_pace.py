"""隊列予想・展開(pace.py)と予想モードのリプレイのテスト。データはテスト専用の合成値。"""

import sqlite3
from datetime import date, timedelta

import pytest

from keiba_ai import storage
from keiba_ai.pace import PaceState, _rank_norm, corner_positions, raw_pace_value, style_label


def test_corner_positions_use_3rd_and_4th_corner():
    assert corner_positions("3-3-2-1", 11) == (pytest.approx(0.1), 0.0)  # 3角=2番手, 4角=先頭
    assert corner_positions("5-3", 9) == (pytest.approx(0.5), pytest.approx(0.25))
    assert corner_positions("4", 9) == (None, pytest.approx(0.375))  # 値1つは3角欠損
    assert corner_positions(None, 9) == (None, None)


def test_raw_pace_value_and_short_distance_excluded():
    entries = [{"time": 72.0, "final_3f": 35.0, "finish_position": 1}, {"time": 72.4, "final_3f": 35.6, "finish_position": 2},
               {"time": 73.0, "final_3f": 36.0, "finish_position": 3}]
    # 1200m: 前半600m換算 = time - f3、値 = (t - f3) - f3 の中央値
    assert raw_pace_value(entries, 1200) == pytest.approx(72.4 - 35.6 - 35.6)
    assert raw_pace_value(entries, 1000) is None


def test_rank_norm_ties():
    assert _rank_norm([0.1, 0.1, 0.5]) == [pytest.approx(0.25), pytest.approx(0.25), 1.0]


def test_style_label_five_classes():
    assert style_label(0.0, True) == "逃げ"
    assert [style_label(x, False) for x in (0.2, 0.4, 0.7, 0.9)] == ["先行", "好位", "差し", "追込"]


class _Run:
    def __init__(self, pos3, pos4=None, pace_z=None, top3=False):
        self.pos3, self.pos4, self.pace_z, self.top3 = pos3, pos4 if pos4 is not None else pos3, pace_z, top3


def test_expectations_shrinkage_and_lone_speed():
    st = PaceState()
    entries = [{"horse_number": 1}, {"horse_number": 2}, {"horse_number": 3}]
    runs = [[_Run(0.0), _Run(0.0)], [_Run(0.6)], []]
    exp = st.expectations({"track_code": "05", "surface": "芝", "distance_m": 1600}, entries, runs)
    assert exp.adj_pos3[0] == pytest.approx((0.0 + 0.0 + 0.5) / 3)  # 縮小推定(事前0.5・重み1)
    assert exp.adj_pos3[2] == pytest.approx(0.5) and not exp.has_history[2]
    feats = st.features({"track_code": "05", "surface": "芝", "distance_m": 1600}, entries, runs)
    assert feats[0]["lone_speed"] == 1.0 and feats[1]["lone_speed"] == 0.0
    assert feats[0]["pos3_pred"] == 0.0


def _race(conn, rid, d, order, passing):
    storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": "05", "surface": "芝", "distance_m": 1600,
                               "conditions": "サラ系３歳以上 1勝クラス 本賞金:800万円"})
    for num, h in enumerate(["h1", "h2", "h3", "h4"], start=1):
        pos = order.index(h) + 1
        storage.insert_entry(conn, {"race_id": rid, "horse_id": h, "horse_number": num, "finish_position": pos,
                                    "passing_order": passing[h], "time": 96 + pos * 0.2, "final_3f": 35 + pos * 0.1,
                                    "win_odds": 3.0 + num, "jockey_name": f"j{num}"})


def test_pace_features_have_no_same_day_leak():
    """同日の先行レースの通過順位を入れ替えても、同日の別レースの展開特徴量は変わらない。"""
    import numpy as np

    from keiba_ai.model_v2 import FEATURE_NAMES, build_dataset

    def make(swap):
        conn = sqlite3.connect(":memory:")
        storage.init_db(conn)
        d0 = date(2024, 1, 1)
        base = {"h1": "1-1", "h2": "2-2", "h3": "3-3", "h4": "4-4"}
        for day in range(0, 200, 7):
            _race(conn, f"R{day:03d}", (d0 + timedelta(days=day)).isoformat(), ["h1", "h2", "h3", "h4"], base)
        same = (d0 + timedelta(days=203)).isoformat()
        p = {"h1": "4-4", "h2": "3-3", "h3": "2-2", "h4": "1-1"} if swap else base
        _race(conn, "S1", same, ["h1", "h2", "h3", "h4"], p)
        _race(conn, "S2", same, ["h1", "h2", "h3", "h4"], base)
        return {r.race_id: r for r in build_dataset(conn, lambda f: 0.0)}

    a, b = make(False), make(True)
    cols = [FEATURE_NAMES.index(n) for n in ("pos3_pred", "pos4_pred", "pace_x_pos", "course_style_adv")]
    assert np.allclose(a["S2"].X[:, cols], b["S2"].X[:, cols])
    # 過去の位置取りが反映されている(h1 は常に先頭 → 予想位置が最も前)
    assert a["S2"].X[0, FEATURE_NAMES.index("pos3_pred")] == 0.0


def test_relative_gaps_fixed_width_and_ties():
    from keiba_ai.replay import CORNER_SPACING, relative_gaps

    g = relative_gaps({"a": 0.1, "b": 0.1, "c": 0.3, "d": 0.5}, 4)
    assert g["a"] == g["b"] == 0.0
    assert g["d"] == pytest.approx(3 * CORNER_SPACING)  # 幅は常に (頭数−1)×0.8(馬群の長さは予想しない)
    assert g["c"] == pytest.approx(1.5 * CORNER_SPACING)  # 予想位置の差に比例
    # 予想位置が全体に縮んでいても幅は同じ
    assert relative_gaps({"a": 0.45, "d": 0.55, "b": 0.5, "c": 0.5}, 4)["d"] == pytest.approx(3 * CORNER_SPACING)
    assert set(relative_gaps({"a": 0.5, "b": 0.5}, 2).values()) == {0.0}


def test_prediction_replay_uses_position_gaps():
    from keiba_ai.pipeline import RacePrediction
    from keiba_ai.probabilities import compute_finish_probabilities
    from keiba_ai.replay import build_prediction_replay_data

    probs = {"a": 0.5, "b": 0.3, "c": 0.2}
    pred = RacePrediction(race_id="R", horse_scores=[])
    pred.finish = compute_finish_probabilities(probs)
    pred.pace_view = {"order3": ["c", "a", "b"], "order4": ["a", "c", "b"], "styles": {}, "no_history": ["b"],
                      "pos3": {"c": 0.0, "a": 0.1, "b": 1.0}, "pos4": {"a": 0.2, "c": 0.3, "b": 0.6}}
    result = {"race": {"race_id": "R", "race_name": "テスト"},
              "entries": [{"horse_id": k, "horse_name": k, "horse_number": i + 1, "post_position": i + 1} for i, k in enumerate(probs)]}
    d = build_prediction_replay_data(result, pred)
    by = {h["name"]: h for h in d["horses"]}
    assert by["c"]["corner_gaps"][0] == 0.0 and by["b"]["corner_gaps"][0] == pytest.approx(1.6)
    assert by["a"]["corner_gaps"][0] == pytest.approx(0.16)  # 先頭の近く(順位の等間隔なら0.8)
    assert by["b"]["no_position"] and not by["a"]["no_position"]
    assert any("相対位置(目安)" in n for n in d["notes"]) and any("模式的" in n for n in d["notes"])


def test_prediction_replay_data():
    from keiba_ai.pipeline import RacePrediction
    from keiba_ai.probabilities import compute_finish_probabilities
    from keiba_ai.replay import build_prediction_replay_data, render_html

    probs = {"a": 0.5, "b": 0.3, "c": 0.2}
    pred = RacePrediction(race_id="R", horse_scores=[])
    pred.finish = compute_finish_probabilities(probs)
    pred.pace_view = {"order3": ["c", "a", "b"], "order4": ["a", "c", "b"], "styles": {"a": "先行", "b": "差し", "c": "逃げ"},
                      "pace_label": "平均", "accuracy": {"rho3": 0.4, "rho4": 0.37, "lead": 0.23, "basis": "test"}}
    result = {"race": {"race_id": "R", "race_name": "テスト", "date": "2026-10-04"},
              "entries": [{"horse_id": k, "horse_name": k, "horse_number": None, "post_position": None} for k in probs]}
    d = build_prediction_replay_data(result, pred)
    by = {h["name"]: h for h in d["horses"]}
    assert by["c"]["corners"] == [1, 2] and by["a"]["finish"] == 1
    assert any("馬番が未確定" in n for n in d["notes"])
    assert "<title>テスト 展開予想</title>" in render_html(d)
