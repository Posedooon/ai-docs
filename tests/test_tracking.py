"""予想の記録と答え合わせ(tracking.py)のテスト。データはテスト専用の合成値。"""

import json
import sqlite3

import pytest

from keiba_ai import storage
from keiba_ai.pipeline import RacePrediction
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.recommend import Bet, BetPlan, SkipDecision
from keiba_ai.tracking import evaluate_predictions, pre_race_flag, record_prediction


def test_pre_race_flag():
    assert pre_race_flag("2026-10-04", "2026-10-02T10:00:00+09:00") == "before"
    assert pre_race_flag("2026-10-04", "2026-10-04T10:00:00+09:00") == "same_day"
    assert pre_race_flag("2026-10-04", "2026-10-05T10:00:00+09:00") == "after"
    assert pre_race_flag(None, "2026-10-05T10:00:00+09:00") == "unknown"


def _prediction(race_id="R1"):
    probs = {"h1": 0.5, "h2": 0.3, "h3": 0.15, "h4": 0.05}
    fp = compute_finish_probabilities(probs)
    pred = RacePrediction(race_id=race_id, horse_scores=[])
    pred.finish = fp
    pred.horse_names = {k: k for k in probs}
    pred.plan_a = BetPlan("A", "既定", [Bet("ワイド", ("h1", "h2"), 0.4)], 0.4, "default")
    pred.skip_decision = SkipDecision("買い", [], [], 0.8, "S")
    return pred


def test_record_is_append_only_and_latest_pre_race_is_used():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    race = {"race_id": "R1", "date": "2099-01-01"}
    first = record_prediction(conn, race, _prediction(), "v2", True)
    second = record_prediction(conn, race, _prediction(), "v2", True)
    assert second > first
    assert conn.execute("select count(*) from predictions").fetchone()[0] == 2
    row = conn.execute("select probs_json, pre_race_flag from predictions where prediction_id=?", (second,)).fetchone()
    assert json.loads(row[0])["h1"]["top3"] is not None and row[1] == "before"


def test_evaluate_predictions_against_results():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    storage.insert_race(conn, {"race_id": "R1", "date": "2099-01-01"})
    # 着順: h2, h1, h4, h3 / 1番人気は h3(オッズ最小)
    for num, (h, pos, odds) in enumerate([("h1", 2, 3.0), ("h2", 1, 4.0), ("h3", 4, 1.5), ("h4", 3, 20.0)], start=1):
        storage.insert_entry(conn, {"race_id": "R1", "horse_id": h, "horse_number": num, "finish_position": pos, "win_odds": odds})
    for comb, yen in (("1", 130), ("2", 150), ("4", 400)):
        storage.insert_payout(conn, {"race_id": "R1", "bet_type": "複勝", "combination": comb, "payout_yen": yen, "popularity_rank": 1})
    storage.insert_payout(conn, {"race_id": "R1", "bet_type": "ワイド", "combination": "1-2", "payout_yen": 250, "popularity_rank": 1})
    record_prediction(conn, {"race_id": "R1", "date": "2099-01-01"}, _prediction(), "v2", True)
    record_prediction(conn, {"race_id": "R2", "date": "2099-01-01"}, _prediction("R2"), "v2", True)  # 結果未取込

    res = evaluate_predictions(conn, "v2", source="pre_race")
    assert res["races_evaluated"] == 1 and res["pending"] == 1
    assert res["honmei_place_rate"] == 1.0  # 本命 h1(3着内率最大)は2着
    assert res["favorite_place_rate"] == 0.0  # 1番人気 h3 は4着
    assert res["paired_diff_honmei_minus_favorite"] == 1.0
    assert res["plan_hit_rate"] == 1.0
    assert res["plan_roi(参考)"] == pytest.approx(2.5)
    assert res["by_verdict"]["買い"]["plan_hits"] == 1


# --- phase18: 一括の予想(主指標)と発走前の予想(副指標) ---------------------------------------


def _race_with_result(conn, race_id="R1", fav_tie=False, scratch_h1=False):
    storage.insert_race(conn, {"race_id": race_id, "date": "2099-01-01"})
    rows = [("h1", 2, 3.0), ("h2", 1, 4.0), ("h3", 4, 1.5), ("h4", 3, 1.5 if fav_tie else 20.0)]
    if scratch_h1:
        rows[0] = ("h1", None, None)
    for num, (h, pos, odds) in enumerate(rows, start=1):
        storage.insert_entry(conn, {"race_id": race_id, "horse_id": h, "horse_number": num, "finish_position": pos, "win_odds": odds})
    for comb in ("1", "2", "4"):
        storage.insert_payout(conn, {"race_id": race_id, "bet_type": "複勝", "combination": comb, "payout_yen": 150, "popularity_rank": 1})


def test_batch_flag_and_source_selection():
    from keiba_ai.tracking import honmei_agreement

    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    _race_with_result(conn)
    race = {"race_id": "R1", "date": "2099-01-01"}
    record_prediction(conn, race, _prediction(), "a1:general", True)  # 発走前('before')
    record_prediction(conn, race, _prediction(), "a1:general", True, flag="batch")  # 後から一括
    flags = [r[0] for r in conn.execute("select pre_race_flag from predictions order by prediction_id")]
    assert flags == ["before", "batch"]
    assert evaluate_predictions(conn, "a1:general")["races_evaluated"] == 1  # 主指標 = batch だけ
    assert evaluate_predictions(conn, "a1:general", source="pre_race")["races_evaluated"] == 1
    assert honmei_agreement(conn, "a1:general")["share"] == 1.0


def test_pre_race_source_ignores_after_and_final_odds():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    _race_with_result(conn)
    record_prediction(conn, {"race_id": "R1", "date": "2099-01-01"}, _prediction(), "a1:general", True, flag="after")
    assert evaluate_predictions(conn, "a1:general", source="pre_race")["races_evaluated"] == 0
    assert evaluate_predictions(conn, "a1:general")["races_evaluated"] == 0  # batch がなければ主指標の対象外


def test_favorite_tie_uses_smaller_number_and_scratched_honmei_is_excluded():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    _race_with_result(conn, fav_tie=True)  # h3(3番)と h4(4番)が同じ1.5倍 → 3番が1番人気(4着)
    record_prediction(conn, {"race_id": "R1", "date": "2099-01-01"}, _prediction(), "a1:general", True, flag="batch")
    assert evaluate_predictions(conn, "a1:general")["favorite_place_rate"] == 0.0
    conn2 = sqlite3.connect(":memory:")
    storage.init_db(conn2)
    _race_with_result(conn2, scratch_h1=True)  # 本命 h1 が取消
    record_prediction(conn2, {"race_id": "R1", "date": "2099-01-01"}, _prediction(), "a1:general", True, flag="batch")
    res = evaluate_predictions(conn2, "a1:general")
    assert res["races_evaluated"] == 0 and res["honmei_scratched_excluded"] == 1
