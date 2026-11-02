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


# --- 追補 v2(実装後レビュー)対応のテスト --------------------------------------------


def test_conditional_logit_gradient_matches_numeric():
    """損失の解析勾配が数値微分と一致する(fit_conditional_logit 内部と同じ式を再現して確認)。"""
    from keiba_ai.model_v2 import _stack

    rows = _synthetic_rows(n_races=30, seed=3)
    X, starts, winners = _stack(rows)
    Z = (X - X.mean(axis=0)) / np.where(X.std(axis=0) < 1e-9, 1.0, X.std(axis=0))
    l2 = 0.05
    sizes = np.diff(np.append(starts, len(Z)))

    def loss(w):
        s = Z @ w
        total = 0.0
        for st, sz, win in zip(starts, sizes, winners):
            seg = s[st:st + sz]
            total += np.log(np.exp(seg - seg.max()).sum()) + seg.max() - s[win]
        return total / len(rows) + l2 * w @ w

    def grad(w):
        s = Z @ w
        g = np.zeros_like(w)
        for st, sz, win in zip(starts, sizes, winners):
            seg = s[st:st + sz]
            p = np.exp(seg - seg.max())
            p /= p.sum()
            g += Z[st:st + sz].T @ p - Z[win]
        return g / len(rows) + 2 * l2 * w

    w = np.random.default_rng(0).normal(size=Z.shape[1]) * 0.1
    num = np.array([(loss(w + e) - loss(w - e)) / 2e-6 for e in np.eye(len(w)) * 1e-6])
    assert np.allclose(grad(w), num, atol=1e-5)
    # fit 結果の勾配がほぼ0(最適解)
    m = fit_conditional_logit(rows, l2=l2)
    assert np.linalg.norm(grad(np.array(m.coef))) < 1e-3


def test_lambda_one_matches_harville_and_lambda_shrinks_favorite():
    from keiba_ai.betting import show_probability
    from keiba_ai.probabilities import check_finish_probabilities, compute_finish_probabilities

    wp = {"a": 0.4, "b": 0.25, "c": 0.15, "d": 0.1, "e": 0.06, "f": 0.04}
    base = compute_finish_probabilities(wp)
    for k in wp:
        assert base.top3[k] == pytest.approx(show_probability(wp, k))
    damped = compute_finish_probabilities(wp, lam2=0.7, lam3=0.6)
    assert check_finish_probabilities(damped) == []
    assert damped.top3["a"] < base.top3["a"]  # 人気馬の3着内率が下がる
    assert damped.win == base.win  # 勝率(周辺)は不変


def test_bet_probabilities_from_joint_distribution_are_consistent():
    from keiba_ai.probabilities import compute_finish_probabilities
    from keiba_ai.recommend import Bet, _single_bet_probability, plan_hit_probability

    wp = {"a": 0.4, "b": 0.25, "c": 0.15, "d": 0.1, "e": 0.06, "f": 0.04}
    fp = compute_finish_probabilities(wp, lam2=0.8, lam3=0.7)
    quinella = _single_bet_probability(Bet("馬連", ("a", "b"), 0), wp, fp)
    exacta_ab = _single_bet_probability(Bet("馬単", ("a", "b"), 0), wp, fp)
    exacta_ba = _single_bet_probability(Bet("馬単", ("b", "a"), 0), wp, fp)
    assert quinella == pytest.approx(exacta_ab + exacta_ba)
    wide = _single_bet_probability(Bet("ワイド", ("a", "b"), 0), wp, fp)
    assert wide >= quinella
    # 全ワイド組の合計 = 3(各着順で3組が的中)
    keys = list(wp)
    total_wide = sum(_single_bet_probability(Bet("ワイド", (x, y), 0), wp, fp)
                     for i, x in enumerate(keys) for y in keys[i + 1:])
    assert total_wide == pytest.approx(3.0)
    union = plan_hit_probability([Bet("ワイド", ("a", "b"), 0), Bet("ワイド", ("a", "c"), 0)], wp, fp)
    assert union <= wide + _single_bet_probability(Bet("ワイド", ("a", "c"), 0), wp, fp) + 1e-12


def test_split_runners_and_dnf_in_dataset():
    from keiba_ai.model_v2 import split_runners

    entries = [{"finish_position": 1, "win_odds": 2.0}, {"finish_position": None, "win_odds": None},
               {"finish_position": None, "win_odds": 30.0}]
    runners, scratched = split_runners(entries)
    assert len(runners) == 2 and len(scratched) == 1

    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    d0 = date(2024, 1, 1)
    hs = ["h1", "h2", "h3", "h4", "h5"]
    for day in range(0, 200, 7):
        _race(conn, f"R{day:03d}", (d0 + timedelta(days=day)).isoformat(), hs, hs)
    # 最終レース: h5 取消(オッズなし)、h4 競走中止(オッズあり)
    conn.execute("update entries set finish_position=NULL, win_odds=NULL, time=NULL where race_id='R196' and horse_id='h5'")
    conn.execute("update entries set finish_position=NULL, time=NULL where race_id='R196' and horse_id='h4'")
    conn.commit()
    rows = build_dataset(conn, lambda f: 0.0)
    last = next(r for r in rows if r.race_id == "R196")
    assert "h5" not in last.keys and "h4" in last.keys
    assert last.finish["h4"] == 99
    j = last.keys.index("h1")
    assert last.X[j, FEATURE_NAMES.index("umaban_rel")] == pytest.approx(1 / 4)  # 頭数は取消を除いた4


def test_build_dataset_has_no_same_day_leak():
    """同日の別レースの結果を入れ替えても、その日のレースの特徴量は変わらない。"""
    def make(swap: bool):
        conn = sqlite3.connect(":memory:")
        storage.init_db(conn)
        d0 = date(2024, 1, 1)
        hs = ["h1", "h2", "h3", "h4"]
        for day in range(0, 200, 7):
            _race(conn, f"R{day:03d}a", (d0 + timedelta(days=day)).isoformat(), hs, hs)
        same_day = (d0 + timedelta(days=203)).isoformat()
        order = ["h4", "h3", "h2", "h1"] if swap else hs
        _race(conn, "S1", same_day, hs, order)  # 同日の先行レース(結果を入れ替える)
        _race(conn, "S2", same_day, hs, hs)
        return {r.race_id: r for r in build_dataset(conn, lambda f: 0.0)}

    a, b = make(False), make(True)
    assert np.allclose(a["S2"].X, b["S2"].X)


def test_train_and_evaluate_runs_end_to_end_on_synthetic_db():
    from keiba_ai.model import HorseRaceAdvisor
    from keiba_ai.train_v2 import train_and_evaluate

    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    rng = random.Random(5)
    horses = [f"h{i:02d}" for i in range(24)]
    strength = {h: rng.random() for h in horses}
    d0 = date(2024, 1, 1)
    for day in range(0, 520, 4):
        for r in range(2):
            field = rng.sample(horses, 8)
            order = sorted(field, key=lambda h: strength[h] + rng.random(), reverse=True)
            _race(conn, f"R{day:03d}{r}", (d0 + timedelta(days=day)).isoformat(), field, order)
    artifact, rules, metrics = train_and_evaluate(conn, HorseRaceAdvisor().score)
    assert set(artifact.calibration) == {"tau", "lam2", "lam3"}
    assert artifact.provisional and artifact.confirm_from
    assert len(artifact.adoption_checks) == 5
    assert rules["v2"].weights == "v2"
    assert metrics["v2"]["logloss_test"] > 0


# --- 馬場差補正タイム指数(phase5)のテスト ------------------------------------------


def _fig_history_with_par(par_per_km=60.0, n=40, key=("05", "芝", 1600)):
    hist = HorseHistoryV2()
    hist.par_times[key] = [par_per_km] * n
    return hist


def _day_race(rid, d, times, conditions="サラ系３歳以上 1勝クラス 本賞金:800万円", track="05"):
    race = {"race_id": rid, "date": d, "track_code": track, "surface": "芝", "distance_m": 1600, "conditions": conditions}
    keys = list(times)
    entries = [{"horse_id": k, "horse_number": i + 1, "finish_position": i + 1, "time": t, "win_odds": 3.0 + i,
                "popularity": i + 1} for i, (k, t) in enumerate(times.items())]
    return race, entries, keys


def test_class_bucket():
    from keiba_ai.model_v2 import class_bucket

    assert class_bucket("サラ系２歳 新馬") == "debut"
    assert class_bucket("サラ系３歳 未勝利") == "maiden"
    assert class_bucket("サラ系３歳以上 2勝クラス") == "c2"
    assert class_bucket("サラ系３歳以上 オープン (国際)") == "open"


def test_speed_figure_hand_calculation_and_day_variant():
    """par=60秒/km、1600m。3レースとも全馬が par より 1000mあたり0.5秒速い日 → 馬場差 v=-0.5、指数は相対差のみ。"""
    hist = _fig_history_with_par()
    km = 1.6
    races = [
        _day_race("A", "2024-06-01", {"a1": (60 - 0.5) * km - 0.32, "a2": (60 - 0.5) * km, "a3": (60 - 0.5) * km + 0.32}),
        _day_race("B", "2024-06-01", {"b1": (60 - 0.5) * km - 0.32, "b2": (60 - 0.5) * km, "b3": (60 - 0.5) * km + 0.32}),
        _day_race("C", "2024-06-01", {"c1": (60 - 0.5) * km - 0.32, "c2": (60 - 0.5) * km, "c3": (60 - 0.5) * km + 0.32}),
    ]
    hist.update_day(races)
    assert hist.runs["a2"][-1].fig == pytest.approx(0.0, abs=1e-9)  # 速い馬場は補正される
    assert hist.runs["a1"][-1].fig == pytest.approx(0.2)  # 0.32秒/1.6km 速い
    assert hist.runs["a3"][-1].fig == pytest.approx(-0.2)


def test_speed_figure_shrinks_variant_for_single_race_day():
    hist = _fig_history_with_par()
    km = 1.6
    hist.update_day([_day_race("A", "2024-06-01", {"a1": 59 * km, "a2": 59 * km, "a3": 59 * km})])
    # 残差 -1.0 の1レースのみ → v = -1.0/(1+2) = -1/3、fig = 1 - 1/3
    assert hist.runs["a1"][-1].fig == pytest.approx(2 / 3)


def test_speed_figure_missing_without_enough_par_data():
    hist = HorseHistoryV2()  # par の蓄積なし
    hist.update_day([_day_race("A", "2024-06-01", {"a1": 96.0, "a2": 96.5, "a3": 97.0})])
    assert hist.runs["a1"][-1].fig is None
    # par はその日の後に蓄積される
    assert len(hist.par_times[("05", "芝", 1600)]) == 3


def test_speed_figure_features_and_soft_clip():
    from keiba_ai.model_v2 import soft_clip

    hist = _fig_history_with_par()
    km = 1.6
    hist.update_day([_day_race("A", "2024-06-01", {"h1": 57 * km, "h2": 60 * km, "h3": 60 * km})])
    race = {"date": "2024-06-08", "distance_m": 1600, "conditions": "1勝クラス 本賞金:800万円", "track_code": "05", "surface": "芝"}
    feats = hist.features_for_race(race, [{"horse_number": 1}, {"horse_number": 2}], ["h1", "new"])
    assert feats[0]["fig_missing"] == 0.0 and feats[0]["fig_last"] == pytest.approx(soft_clip(hist.runs["h1"][-1].fig))
    assert abs(feats[0]["fig_last"]) < 2.0
    assert feats[1]["fig_missing"] == 1.0 and feats[1]["fig_last"] == 0.0


# --- ★2 着順全体(Plackett-Luce 上位3着)のテスト -------------------------------------


def test_ranking_logit_gradient_matches_numeric_with_stage_weights():
    """重み(1,0.5,0.25)の損失について、内部の解析勾配が数値微分と一致する(最適解で勾配≈0)。"""
    from scipy.optimize import approx_fprime

    import keiba_ai.model_v2 as mv

    rows = _synthetic_rows(n_races=40, seed=7)
    weights = (1.0, 0.5, 0.25)
    m = fit_conditional_logit(rows, l2=0.05, stage_weights=weights)
    X, starts, _ = mv._stack(rows)
    Z = (X - np.array(m.mean)) / np.array(m.std)
    top = mv._top3_positions(rows, starts)
    sizes = np.diff(np.append(starts, len(Z)))

    def loss(w):
        s = Z @ w
        total, norm = 0.0, 0.0
        for i, (st, sz) in enumerate(zip(starts, sizes)):
            remaining = list(range(st, st + sz))
            for j, wj in enumerate(weights):
                h = top[i, j]
                if h < 0:
                    break
                seg = s[remaining]
                total += wj * (np.log(np.exp(seg - seg.max()).sum()) + seg.max() - s[h])
                norm += wj
                remaining.remove(h)
        return total / norm + 0.05 * w @ w

    num = approx_fprime(np.array(m.coef), loss, 1e-6)
    assert np.linalg.norm(num) < 1e-3  # 学習結果が最適解(数値微分でも勾配≈0)


def test_ranking_logit_uses_more_information():
    """2・3着の情報を使うと、少ないレース数でも真の向きをより安定して復元できる。"""
    rows = _synthetic_rows(n_races=80, seed=11)
    # 合成データの2・3着も真のモデルに従って並べ直す
    rng = random.Random(11)
    for r in rows:
        s = 1.5 * r.X[:, 0] - 1.0 * r.X[:, 1]
        remaining = list(range(len(r.keys)))
        order = []
        while remaining:
            p = np.exp(s[remaining] - s[remaining].max())
            p /= p.sum()
            pick = remaining[min(int(np.searchsorted(np.cumsum(p), rng.random())), len(remaining) - 1)]
            order.append(pick)
            remaining.remove(pick)
        r.finish.update({r.keys[j]: pos + 1 for pos, j in enumerate(order)})
    win_only = fit_conditional_logit(rows, l2=0.001)
    ranked = fit_conditional_logit(rows, l2=0.001, stage_weights=(1.0, 1.0, 1.0))
    true = np.array([1.5, -1.0])

    def err(m):
        c = np.array(m.coef[:2]) / np.array(m.std[:2])
        return np.linalg.norm(c - true)

    assert err(ranked) < err(win_only)
