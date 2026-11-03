"""phase209 ばんえいのモデルの上積み(scripts/phase209_banei_model.py)。合成のデータだけ。"""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase209_banei_model as p209  # noqa: E402
from db_window_nar import NAR_LIMIT  # noqa: E402


def _row(h, num, fin, odds, pop, wc=600.0, jockey="J1", time=120.0):
    return {"horse_id": h, "horse_number": num, "post_position": num, "sex_age": "牡4", "weight_carried": wc, "jockey_id": jockey,
            "body_weight": 1000, "body_weight_diff": 0, "time": time + fin, "finish_position": fin, "win_odds": odds, "popularity": pop}


def _race(rid, d, horses, cond="本賞金:30.0、11.1万円"):
    rows = [_row(h, i + 1, i + 1, 2.0 + 2 * i, i + 1) for i, h in enumerate(horses)]
    return {"race_id": rid, "date": d, "conditions": cond, "rows": rows, "pay": {"単勝": {"1": 200}, "複勝": {"1": 110}}}


HORSES = ["A", "B", "C", "D", "E"]


def test_periods_and_guards():
    assert p209.FIT[1] < p209.VAL[0] and p209.VAL[1] == "2025-12-31" < p209.TEST[0]
    assert p209.TEST == ("2026-01-01", "2026-06-30") and p209.TEST[1] <= NAR_LIMIT  # 取り置き 2026-07〜 は読まない
    assert p209.prize1("2回 帯広(ば) 本賞金:26.0、9.8万円") == 26.0 and p209.prize1("なし") is None


def test_features_use_only_previous_days():
    races = [_race("202465010101", "2024-01-01", HORSES),
             _race("202465010201", "2024-01-02", HORSES), _race("202465010202", "2024-01-02", HORSES),
             _race("202465010301", "2024-01-03", HORSES)]
    rs = p209.build(races, {r["race_id"]: 1.0 + i for i, r in enumerate(races)})
    col = {c: i for i, c in enumerate(p209.FEATURES)}
    n_starts = {r["race_id"]: r["X"][0, col["n_starts"]] for r in rs}
    # 同じ日の 1R の走りは 2R の特徴に入らない(前日までの 1 走だけ)
    assert n_starts == {"202465010101": 0.0, "202465010201": 1.0, "202465010202": 1.0, "202465010301": 3.0}
    first = rs[0]["X"][0]
    assert first[col["has_prev"]] == 0.0 and np.isnan(first[col["d_wc"]]) and first[col["j_n"]] == 0.0
    # 水分はその日の最初のレースの値(1/2 の 2R も 1R の 2.0)
    assert [r["moist"] for r in rs] == [1.0, 2.0, 2.0, 4.0]


def test_dead_heat_and_small_fields_excluded():
    r = _race("202465010101", "2024-01-01", HORSES)
    r["rows"][1]["finish_position"] = 1
    assert p209.starters(r["rows"]) is None
    assert p209.starters(_race("202465010102", "2024-01-01", HORSES[:4])["rows"]) is None


def _synthetic(n_races, seed):
    rng = np.random.default_rng(seed)
    out = []
    for k in range(n_races):
        n = 7
        q = rng.dirichlet(np.ones(n) * 2)
        X = rng.normal(size=(n, len(p209.FEATURES)))
        X[:, 0] = np.log(q)
        X[rng.random(size=X.shape) < 0.05] = np.nan
        X[:, 0] = np.log(q)
        logit = np.log(q) + 0.3 * np.nan_to_num(X[:, 2])
        p = np.exp(logit) / np.exp(logit).sum()
        out.append({"race_id": f"r{k}", "date": f"2024-{1 + k % 12:02d}-{1 + k % 28:02d}", "moist": 1.5, "n": n,
                    "w": int(rng.choice(n, p=p)), "q": q, "X": X, "win_pay": np.full(n, 300.0), "place_pay": np.full(n, 120.0)})
    return out


def test_fit_all_is_deterministic_and_finds_signal(monkeypatch):
    monkeypatch.setattr(p209, "B_ROUNDS", 20)  # テストを短くする(本番は 400・早止め 50)
    monkeypatch.setattr(p209, "B_PATIENCE", 5)
    dfit, dval = p209.stack(_synthetic(600, 1)), p209.stack(_synthetic(300, 2))
    a, b = p209.fit_all(dfit, dval), p209.fit_all(dfit, dval)
    sa, sb = a["score"](dval["X"], dval["s0"]), b["score"](dval["X"], dval["s0"])
    assert a["selected"] == b["selected"] and p209.sha_scores(sa) == p209.sha_scores(sb)
    ev = p209.evaluate(dval, a["T"] * dval["s0"], sa)
    assert ev["D"]["mean"] > 0  # 合成の上積み(列 2)を拾う


def test_quantize_keeps_order_and_nan():
    X = np.array([[1.0, np.nan], [2.0, 5.0], [3.0, 6.0], [np.nan, 7.0]])
    Q = p209.quantize(X, p209.bin_edges(X, max_bins=4))
    assert np.isnan(Q[3, 0]) and np.isnan(Q[0, 1])
    assert Q[0, 0] <= Q[1, 0] <= Q[2, 0] and Q[1, 1] <= Q[2, 1] <= Q[3, 1]
    assert len(np.unique(Q[~np.isnan(Q[:, 0]), 0])) == 3


def test_cluster_mean():
    x = np.array([1.0, 1.0, 3.0, 3.0])
    out = p209.cluster_mean(x, np.array(["d1", "d1", "d2", "d2"]))
    assert out["mean"] == 2.0 and out["days"] == 2 and out["lo"] < 2.0 < out["hi"]


def test_ledger_guard():
    dev = {"selected": "M2_linear", "val_score_sha256": "abcdef1234567890"}
    with pytest.raises(p209.GuardError):
        p209.check_ledger("| 2026-11-04 | 記述 | 何か |", dev)
    with pytest.raises(p209.GuardError):
        p209.check_ledger(f"| {p209.LEDGER_KEY} | M3_tree_7_200 abcdef123456 |", dev)
    p209.check_ledger(f"| {p209.LEDGER_KEY} | M2_linear・VAL abcdef123456… |", dev)


def test_test_refuses_when_val_not_better(tmp_path, monkeypatch):
    dev = tmp_path / "dev.json"
    dev.write_text(json.dumps({"val": {"D": {"mean": -0.001}}, "selected": "M2_linear", "val_score_sha256": "x" * 64}), encoding="utf-8")
    monkeypatch.setattr(p209, "DEV_OUT", dev)
    monkeypatch.setattr(p209, "TEST_OUT", tmp_path / "test.json")
    with pytest.raises(p209.GuardError, match="TEST は使わずに閉じる"):
        p209.run_test()
    monkeypatch.setattr(p209, "TEST_OUT", dev)  # 出力があれば止まる
    with pytest.raises(p209.GuardError):
        p209.run_test()


def test_dev_refuses_existing_output(tmp_path, monkeypatch):
    out = tmp_path / "dev.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(p209, "DEV_OUT", out)
    with pytest.raises(p209.GuardError):
        p209.run_dev()
