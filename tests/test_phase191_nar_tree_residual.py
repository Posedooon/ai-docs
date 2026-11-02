"""phase191 地方の M0* の上の木(scripts/phase191_nar_tree_residual.py)。合成の DB と合成のデータだけ。"""
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import nar_market_base as nmb  # noqa: E402
import phase191_nar_tree_residual as p191  # noqa: E402
from db_window import WindowError  # noqa: E402
from test_db_window import DDL  # noqa: E402

CFG = json.loads(p191.CFG_PATH.read_text(encoding="utf-8"))  # M0*(読むだけ)
DAYS = [f"2026-06-{d:02d}" for d in range(1, 31)] + ["2026-07-01"]


def _db(path: Path, mutate=None) -> Path:
    """1 日 1 レース・6 頭(10 頭を回す)。2026-07-01 のレースも入れる(読まれてはいけない)。"""
    rng = np.random.default_rng(1)
    c = sqlite3.connect(path)
    for s in DDL:
        c.execute(s)
    for di, d in enumerate(DAYS):
        rid = f"202644{d[5:7]}{d[8:10]}01"
        c.execute("INSERT INTO races (race_id, date, track_code, surface, distance_m, track_condition, conditions) "
                  "VALUES (?, ?, '44', 'ダート', ?, '良', '本賞金:50.0、20.0万円')", (rid, d, 1200 + 200 * (di % 2)))
        fins = rng.permutation(6) + 1
        for k in range(6):
            f = int(fins[k])
            row = {"race_id": rid, "horse_id": f"h{(di + k) % 10}", "post_position": k + 1, "horse_number": k + 1, "sex_age": "牡4",
                   "weight_carried": 55.0, "jockey_id": f"j{k}", "trainer_name": f"t{k % 3}", "finish_position": f,
                   "time": 72.0 + 0.2 * f, "passing_order": f"{f}-{f}", "final_3f": 38.0 + 0.1 * f, "win_odds": 2.0 + k,
                   "popularity": k + 1}
            if mutate:
                row = mutate(d, row)
            cols = ",".join(row)
            c.execute(f"INSERT INTO entries ({cols}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
        c.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, '複勝', '1', 120)", (rid,))
    c.commit()
    c.close()
    return path


def _load(db: Path):
    races, rows, meta, info = p191.load_all(nar_db=db, jra_dbs=(), hist_from="2026-06-01", start="2026-06-01", end="2026-06-30")
    allr, drop = p191.assemble(races, rows, meta, CFG)
    p191.encode_track(allr, ["44"])
    return allr, info, drop


def test_no_outcomes_after_limit_are_read(tmp_path):
    db = _db(tmp_path / "nar.db")
    for end in ("2026-07-01", "2026-09-30"):
        with pytest.raises(WindowError):
            p191.load_all(nar_db=db, jra_dbs=(), hist_from="2026-06-01", start="2026-06-01", end=end)
        with pytest.raises(WindowError):
            p191.window_copy("2026-06-01", end, db, tmp_path / f"x{end}.db")
    allr, info, drop = _load(db)
    assert info["window_copy"]["max_date"] == "2026-06-30" and info["window_copy"]["races"] == 30
    assert max(r["date"] for r in allr) == "2026-06-30" and len(allr) == 30 and drop == {k: 0 for k in drop}


def test_features_use_only_past_dates(tmp_path):
    base, _i, _d = _load(_db(tmp_path / "a.db"))
    target = "2026-06-20"

    def later(d, row):  # その日とそれより後の結果を全部変える → その日のレースの特徴量は変わらないはず
        if d >= target:
            row = {**row, "finish_position": 7 - row["finish_position"], "time": row["time"] + 3.0, "final_3f": 40.0,
                   "passing_order": "1-1"}
        return row

    def earlier(d, row):  # 前の日の結果を変える → 特徴量は変わるはず(履歴が効いている確かめ)
        return {**row, "finish_position": 7 - row["finish_position"]} if d == "2026-06-19" else row

    chg_later, _i, _d = _load(_db(tmp_path / "b.db", later))
    chg_earlier, _i, _d = _load(_db(tmp_path / "c.db", earlier))

    def x_of(rs, d):
        return next(r for r in rs if r["date"] == d)["X"]

    v1 = slice(0, len(p191.V1))  # nar_v1 の 32 列(市場の列は結果に依らない)
    for d in [x for x in DAYS if x <= target]:
        assert np.array_equal(x_of(base, d)[:, v1], x_of(chg_later, d)[:, v1]), d
    assert not np.array_equal(x_of(base, target)[:, v1], x_of(chg_earlier, target)[:, v1])
    chk = p191.leak_check(base)
    assert chk["horses_with_history"] > 0 and chk["same_day_or_future_prev_run"] == 0 and chk["min_days_since_prev_run"] >= 1


def _synth(n_races: int, seed: int, beta: float = 0.8):
    """市場 log q に、市場が見ていない列 x の効果 beta を足した真の勝率で 1 着を引く。"""
    rng = np.random.default_rng(seed)
    races, xs = [], []
    for i in range(n_races):
        n = int(rng.integers(6, 13))
        lq = rng.normal(0, 1.0, n)
        q = np.exp(lq) / np.exp(lq).sum()
        x = rng.normal(0, 1, n)
        s = np.log(q) + beta * x
        p = np.exp(s - s.max()) / np.exp(s - s.max()).sum()
        races.append({"rid": f"r{seed}_{i}", "date": "2025-01-01", "n": n, "w": int(rng.choice(n, p=p)), "q": q, "p0": q})
        xs.append(np.column_stack([x, rng.normal(0, 1, n)]))
    f = nmb.flat(races)
    X = np.vstack(xs)
    y = np.zeros(len(X))
    y[f["win"]] = 1.0
    return {**f, "X": X, "y": y, "s0": np.concatenate([np.log(r["p0"]) for r in races]), "cat": np.array([False, False])}


def test_conditional_boost_finds_signal_and_sums_to_one():
    dfit, dval = _synth(1500, 0), _synth(800, 1)
    trees, info = p191.fit_b(dfit, dval, {"max_leaf_nodes": 7, "min_samples_leaf": 50}, nu=0.2, rounds=60, patience=15)
    base_ll = float(p191.race_ll(dval["s0"], dval).mean())
    assert info["best_rounds"] > 0 and info["ll_T1"] < base_ll - 0.01
    s = p191.score_b(trees, dval, nu=0.2)
    assert abs(float(p191.race_ll(s, dval).mean()) - info["ll_T1"]) < 1e-5  # 止めた所のスコアを作り直せる
    p = nmb.softmax_by_race(info["T"] * s, dval)
    assert np.allclose(np.add.reduceat(p, dval["starts"]), 1.0)


def test_per_horse_model_renormalized_sums_to_one(monkeypatch):
    monkeypatch.setattr(p191, "A_ITERS", 100)
    dfit, dval = _synth(800, 2), _synth(400, 3)
    clf, curve, best = p191.fit_a(dfit, dval, {"max_leaf_nodes": 7, "min_samples_leaf": 50})
    assert [c["iters"] for c in curve] == [50, 100] and best in curve
    s = p191.score_a(clf, best["iters"], dval["X"])
    p = nmb.softmax_by_race(best["T"] * s, dval)
    assert np.allclose(np.add.reduceat(p, dval["starts"]), 1.0)
    assert abs(float(p191.race_ll(best["T"] * s, dval).mean()) - best["ll"]) < 1e-5


def test_linear_reference_finds_linear_signal():
    dfit, dval = _synth(1500, 5), _synth(800, 6)
    model, info = p191.fit_lin(dfit, dval, l2s=(1e-4, 1e-2))
    assert 0.5 < model["w"][0] / model["std"][0] < 1.1 and abs(model["w"][1]) < 0.1  # 効果 0.8 の列を拾い、雑音の列はほぼ 0
    s = p191.score_lin(model, dval)
    assert info["ll"] < float(p191.race_ll(dval["s0"], dval).mean()) - 0.01
    p = nmb.softmax_by_race(model["T"] * s, dval)
    assert np.allclose(np.add.reduceat(p, dval["starts"]), 1.0)


def test_temperature_is_near_one_when_calibrated():
    d = _synth(3000, 4, beta=0.0)
    T, _ll = p191.fit_temp(d["s0"], d)
    assert 0.85 < T < 1.15


def test_value_bands_counts_and_roi():
    ev = []
    for i in range(20):
        p0 = np.array([0.5, 0.3, 0.2])
        ev.append({"rid": f"r{i}", "date": f"2026-01-{1 + i % 5:02d}", "n": 3, "w": 0, "p0": p0, "odds": np.array([2.0, 3.0, 5.0]),
                   "hn": np.array([1, 2, 3]), "place": {1: 110.0, 2: 150.0}})
    pm = [np.array([0.5, 0.36, 0.14]) for _ in ev]  # v = 1.0・1.2・0.7
    rows = p191.value_bands(ev, pm)
    assert sum(r["horses"] for r in rows) == 60
    by = {r["band"]: r for r in rows}
    assert by["1.0–1.1"]["win_roi"] == 2.0 and by["1.0–1.1"]["place_roi"] == 1.1
    assert by["1.1–1.25"]["wins"] == 0 and by["1.1–1.25"]["place_roi"] == 1.5
    assert by["0.0–0.8"]["horses"] == 20 and by["0.0–0.8"]["place_roi"] == 0.0
