"""model_v2 / train_v2 のテスト(合成データ。テスト専用の架空レース)。"""

import math
import random
import sqlite3
from datetime import date, timedelta

import numpy as np
import pytest

from keiba_ai import storage
from keiba_ai.model_v2 import (
    FEATURE_NAMES,
    HorseHistoryV2,
    ModelV2Artifact,
    RaceRow,
    build_dataset,
    build_history,
    extract_prize_log,
    fit_conditional_logit,
    is_debut_race,
    is_jump_race,
    load_artifact,
    model_from_artifact,
    save_artifact,
)


def test_prize_and_race_type_parsing():
    cond = "4回 東京 2日目 サラ系３歳以上 オープン (国際)(指) 別定 17頭 本賞金:6700,2700,1700,1000,670万円"
    assert extract_prize_log(cond) == pytest.approx(math.log1p(6700))
    assert extract_prize_log("条件なし") is None
    assert is_jump_race("3回 東京 1日目 障害３歳以上 未勝利")
    assert not is_jump_race(cond)
    assert is_debut_race("サラ系２歳 新馬")


def _race(conn, race_id, d, horses, order, times=None, odds=None, conditions="サラ系３歳以上 1勝クラス 本賞金:800万円"):
    storage.insert_race(conn, {"race_id": race_id, "date": d, "track_code": "05", "surface": "芝", "distance_m": 1600,
                               "conditions": conditions})
    for num, h in enumerate(horses, start=1):
        pos = order.index(h) + 1
        storage.insert_entry(conn, {
            "race_id": race_id, "horse_id": h, "horse_name": h, "horse_number": num, "finish_position": pos,
            "jockey_name": f"j{num}", "trainer_name": "t", "sex_age": "牝4" if num % 2 else "牡5", "weight_carried": 55.0,
            "time": (times or {}).get(h, 96.0 + pos * 0.2), "final_3f": 34.0 + pos * 0.1,
            "win_odds": (odds or {}).get(h, 2.0 + pos), "popularity": pos,
        })


def test_history_uses_only_previous_dates_and_computes_margin():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    hs = ["h1", "h2", "h3"]
    _race(conn, "R1", "2024-01-01", hs, ["h1", "h2", "h3"], times={"h1": 96.0, "h2": 96.8, "h3": None})
    _race(conn, "R2", "2024-01-08", hs, ["h3", "h2", "h1"])
    hist = build_history(conn, before_date="2024-01-08")
    run = hist.runs["h2"][-1]
    assert run.margin_per_km == pytest.approx(0.8 / 1.6)
    assert hist.runs["h3"][-1].dnf  # タイム欠損は中止扱い
    assert len(hist.runs["h1"]) == 1  # 2024-01-08 のレースは含まない
    # 同日のレースの結果は、同日の別レースの特徴量に使われない(日付単位更新)
    race = storage.get_race(conn, "R2")
    entries = storage.get_entries_for_race(conn, "R2")
    feats = hist.features_for_race(race, entries, hs)
    assert feats[0]["no_history"] == 0.0


def test_jump_race_excluded_from_history():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    _race(conn, "J1", "2024-01-01", ["h1", "h2", "h3"], ["h1", "h2", "h3"], conditions="障害３歳以上 未勝利")
    hist = build_history(conn, before_date=None)
    assert not hist.runs.get("h1")


def _synthetic_rows(n_races=600, seed=0, true_w=(1.5, -1.0)):
    rng = random.Random(seed)
    rows = []
    d0 = date(2024, 1, 1)
    for i in range(n_races):
        n = 8
        X = np.zeros((n, len(FEATURE_NAMES)))
        X[:, 0] = [rng.gauss(0, 1) for _ in range(n)]
        X[:, 1] = [rng.gauss(0, 1) for _ in range(n)]
        s = true_w[0] * X[:, 0] + true_w[1] * X[:, 1]
        p = np.exp(s - s.max())
        p /= p.sum()
        winner = int(np.searchsorted(np.cumsum(p), rng.random()))
        winner = min(winner, n - 1)
        keys = [f"r{i}h{j}" for j in range(n)]
        order = [winner] + [j for j in range(n) if j != winner]
        finish = {keys[j]: order.index(j) + 1 for j in range(n)}
        rows.append(RaceRow(f"R{i}", (d0 + timedelta(days=i // 6)).isoformat(), keys, X, finish,
                            {k: j + 1 for j, k in enumerate(keys)}, {k: 5.0 for k in keys}, None, None, 0.0, [0.0] * n))
    return rows


def test_conditional_logit_recovers_true_direction():
    rows = _synthetic_rows()
    m = fit_conditional_logit(rows, l2=0.001)
    coef = np.array(m.coef) / np.array(m.std)  # 標準化前のスケールに戻す
    assert coef[0] > 0.8 and coef[1] < -0.5
    p = m.win_probabilities(rows[0].X)
    assert p.sum() == pytest.approx(1.0)


def test_l2_shrinks_coefficients():
    rows = _synthetic_rows(n_races=200)
    weak = fit_conditional_logit(rows, l2=0.0001)
    strong = fit_conditional_logit(rows, l2=10.0)
    assert np.linalg.norm(strong.coef) < np.linalg.norm(weak.coef)


def test_artifact_roundtrip(tmp_path):
    m = fit_conditional_logit(_synthetic_rows(n_races=50), l2=0.1)
    art = ModelV2Artifact(model=m.__dict__, adopted=True, train_period=("a", "b"), test_period=("c", "d"), fitted_at="t")
    save_artifact(art, tmp_path / "m.json")
    loaded = load_artifact(tmp_path / "m.json")
    assert loaded.adopted and model_from_artifact(loaded).coef == pytest.approx(m.coef)
    assert load_artifact(tmp_path / "missing.json") is None


def test_build_dataset_respects_warmup_and_date_order():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    rng = random.Random(1)
    horses = [f"h{i}" for i in range(12)]
    d0 = date(2024, 1, 1)
    for day in range(0, 260, 7):
        for r in range(2):
            field = rng.sample(horses, 6)
            order = field[:]
            rng.shuffle(order)
            _race(conn, f"R{day:03d}{r}", (d0 + timedelta(days=day)).isoformat(), field, order)
    rows = build_dataset(conn, lambda f: 0.0)
    assert rows and min(r.date for r in rows) >= (d0 + timedelta(days=180)).isoformat()
    assert all(r.X.shape == (len(r.keys), len(FEATURE_NAMES)) for r in rows)


def test_rule_disabling_uses_binomial_test():
    """OOFで予測より有意に当たらないルールは無効化される(件数下限あり)。"""
    from keiba_ai.recommend import build_plan_a
    from keiba_ai.probabilities import compute_finish_probabilities
    from keiba_ai.train_v2 import RULE_MIN_COUNT, _rules_from_oof

    probs = {"a": 0.6, "b": 0.2, "c": 0.1, "d": 0.05, "e": 0.05}
    rule = build_plan_a(compute_finish_probabilities(probs)).rule_key
    oof = []
    for i in range(RULE_MIN_COUNT + 20):
        keys = list(probs)
        row = RaceRow(f"R{i}", "2024-01-01", keys, np.zeros((5, 1)), {k: j + 1 for j, k in enumerate(reversed(keys))},
                      {k: j + 1 for j, k in enumerate(keys)}, {k: 3.0 for k in keys}, None, None, 0.0, [0.0] * 5)
        oof.append((row, probs))
    rules = _rules_from_oof(oof, {}, "v2", ("a", "b"))  # 払戻なし=全て不的中
    assert rule in rules.disabled_rules
