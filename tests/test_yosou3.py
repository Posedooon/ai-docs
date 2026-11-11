"""phase268 予想3(人気との差のモデル)の部品のテスト。DB を開かない。"""
from __future__ import annotations

import math
from datetime import date, datetime

import numpy as np
import pytest

import yosou3
import yosou3_features as yf
import yosou3_model as ym


def _eq(a: dict, b: dict) -> bool:
    return a.keys() == b.keys() and all((isinstance(a[k], float) and isinstance(b[k], float) and math.isnan(a[k]) and math.isnan(b[k]))
                                        or a[k] == b[k] for k in a)


# ---- 列と小さな部品 ---------------------------------------------------------------------------------
def test_feature_lists():
    assert len(set(yf.FEATURES)) == len(yf.FEATURES)
    assert set(yf.NEW) <= set(yf.FEATURES) and not set(yf.NEW) & set(yf.CONTEXT)
    assert set(yf.NEW) | set(yf.CONTEXT) == set(yf.FEATURES)
    assert all("v3" not in n for n in ("yosou3", "yosou3_features", "yosou3_model"))


def test_small_parts():
    assert yf.race_class("サラ系３歳 未勝利 馬齢") == (0, 0)
    assert yf.race_class("2歳 新馬") == (0, 1)
    assert yf.race_class("3歳以上1勝クラス") == (1, 0)
    assert yf.race_class("3歳以上オープン") == (4, 0)
    assert yf.is_handicap("3歳以上3勝クラス ハンデ") == 1 and yf.is_handicap("3歳 未勝利 馬齢") == 0
    assert yf.parse_sex_age("牝4") == (4.0, 1.0) and yf.parse_sex_age("セ5") == (5.0, 0.0)
    a, f = yf.parse_sex_age(None)
    assert math.isnan(a) and math.isnan(f)
    assert yf.first_pass("4-4-3-2") == 4 and yf.first_pass("") is None


def test_periods_and_guards():
    assert yf.LEARN == ("2022-01-01", "2024-12-31") and yf.SELECT == ("2025-01-01", "2025-12-31") and yf.HI == "2025-12-31"
    assert yf.FIT[1] < yf.VAL[0] and yf.VAL[1] == yf.LEARN[1]
    with pytest.raises(SystemExit):
        yf.load_learning(periods=(("2026-01-01", "2026-01-31"),))   # 取り置きの期間は読まない(DB を開く前に止まる)
    with pytest.raises(ValueError):
        yf.load_learning(points=(10,))                                # 60 分前より後のオッズは読まない
    assert yosou3.part_of("2024-06-30") == "fit" and yosou3.part_of("2024-07-01") == "val" and yosou3.part_of("2025-12-31") == "select"
    assert yosou3.part_of("2026-01-01") is None


# ---- 馬の履歴(D 以降を使わない) -----------------------------------------------------------------------
ROWS = [
    ("R1", "2024-01-06", "3歳以上1勝クラス", 1600, "H1", 1, 2, True, True, 96.5, "2-2", 55.0),
    ("R1", "2024-01-06", "3歳以上1勝クラス", 1600, "W1", 2, 1, True, True, 96.0, "1-1", 56.0),
    ("R1", "2024-01-06", "3歳以上1勝クラス", 1600, "S1", 3, None, False, True, None, None, 55.0),  # 取消
    ("R2", "2024-02-10", "4歳以上2勝クラス", 2000, "H1", 1, None, True, False, None, "5-6", 57.0),  # 中止
]


def test_build_history():
    h = yf.build_history(ROWS)
    assert "S1" not in h
    r1, r2 = h["H1"]
    assert r1.fin == 2 and not r1.dnf and r1.margin == pytest.approx(0.5) and r1.pass_rel == pytest.approx(1.0) and r1.cls_rank == 1
    assert r2.fin is None and r2.dnf and r2.margin is None and r2.cls_rank == 2
    assert h["W1"][0].margin == pytest.approx(0.0)


def test_history_no_leak():
    h = yf.build_history(ROWS)
    assert [r.rid for r in yf.prior_runs(h, "H1", "2024-02-10")] == ["R1"]   # 同じ日は含めない
    D = "2024-03-01"
    f = yf.history_features(yf.prior_runs(h, "H1", D), D, 1, 56.0)
    assert f["days"] == 20.0 and f["prev_dnf"] == 1.0 and math.isnan(f["prev_fin"]) and f["cls_diff"] == -1.0
    assert f["starts730"] == 2.0 and f["runs_cls730"] == 1.0 and f["w_diff_prev"] == -1.0
    later = ROWS + [("R3", "2024-03-01", "3歳以上1勝クラス", 1600, "H1", 1, 1, True, True, 95.0, "1-1", 55.0),
                    ("R4", "2024-03-09", "3歳以上1勝クラス", 1600, "H1", 1, 1, True, True, 95.0, "1-1", 55.0)]
    h2 = yf.build_history(later)
    assert _eq(f, yf.history_features(yf.prior_runs(h2, "H1", D), D, 1, 56.0))


def test_training_no_leak():
    D = date(2024, 6, 1)
    base = [("2024-05-20", "0800", "W", 0, 0.3, 0.2, True), ("2024-05-29", "0800", "S", 0, -1.0, -0.5, True)]
    f = yf.training_features(base, D)
    assert f["T1"] == -1.0 and f["T2"] == -0.5 and f["T4"] == 0.3 and f["T6"] == 2.0 and f["slope_cov"] == 1.0 and f["wood_cov"] == 1.0
    later = sorted(base + [("2024-06-01", "0700", "S", 0, -3.0, -3.0, True), ("2024-06-02", "0700", "S", 0, -5.0, -5.0, True)])
    assert _eq(f, yf.training_features(later, D))
    g = yf.training_features([("2023-06-25", "0800", "S", 0, -1.0, -0.5, True)], date(2023, 7, 1))   # 美浦の坂路が無い期間
    assert g["slope_cov"] == 0.0 and math.isnan(g["T1"])


def test_sale_no_leak():
    S = yf.s14.Sale
    sales = [S("H1", 2021, "2022-07-10", 1, 20_000_000, "a"), S("H1", 2021, "2023-05-01", 2, 50_000_000, "b")]
    f = yf.sale_features(sales, "安平町", "2023-05-01")   # 同じ日に終わったセリは入れない
    assert f["sale_logp"] == pytest.approx(math.log10(2e7)) and f["sale_age"] == 1.0 and f["sale_none"] == 0.0 and f["foreign"] == 0.0
    g = yf.sale_features([], "米", "2023-05-01")
    assert math.isnan(g["sale_logp"]) and g["foreign"] == 1.0 and g["sale_none"] == 0.0


def test_level_features():
    assert yf.level_features({"guard": "ok", "s": 0.12, "K": 8}) == {"lv_s": 0.12, "lv_k": 8.0}
    a = yf.level_features({"guard": "ok", "s": None, "K": 0})
    assert math.isnan(a["lv_s"]) and a["lv_k"] == 0.0
    b = yf.level_features({"guard": "unknown", "s": 0.1, "K": 9})
    assert math.isnan(b["lv_s"]) and math.isnan(b["lv_k"])


# ---- 市場と行列 ------------------------------------------------------------------------------------
def test_market_block_and_asof():
    mk = yf.market_block({1: 2.0, 2: 4.0, 3: 4.0}, 1)
    assert [round(mk[n]["q"], 6) for n in (1, 2, 3)] == [0.5, 0.25, 0.25]
    assert [mk[n]["pop"] for n in (1, 2, 3)] == [1, 2, 3] and mk[3]["pop_rel"] == 1.0 and mk[1]["n"] == 3.0 and mk[1]["dirt"] == 1.0
    post = datetime.fromisoformat("2024-06-01T15:00:00+09:00")
    h = {1: {"win": 2.0, "win_flag": "ok"}, 2: {"win": 5.0, "win_flag": "ok"}, 3: {"win": None, "win_flag": "----"}}
    alive, at, why = yf.alive_from_asof(("2024-06-01T13:55:00+09:00", h), post, 60)
    assert why == "ok" and alive == {1: 2.0, 2: 5.0}
    assert yf.alive_from_asof(("2024-06-01T12:59:00+09:00", h), post, 60)[2] == "stale"
    assert yf.alive_from_asof(None, post, 60)[2] == "no_odds"
    assert yf.alive_from_asof(("2024-06-01T11:59:00+09:00", h), post, 120)[2] == "stale"   # 120 分前の時点は 180 分前まで
    assert yf.alive_from_asof(("2024-06-01T12:01:00+09:00", h), post, 120)[2] == "ok"
    assert yf.MAX_AGE == 120
    with pytest.raises(ValueError):
        yf.alive_from_asof(("2024-06-01T14:01:00+09:00", h), post, 60)


def test_assemble_centering():
    D = "2024-06-01"
    st = {n: yf.static_features(D, "3歳以上1勝クラス", 1600, {"sex_age": "牡3", "w": w}, [], None, None, None, None)
          for n, w in ((1, 55.0), (2, 57.0), (3, None))}
    st[1]["prev_fin"], st[2]["prev_fin"] = 2.0, 6.0
    mk = yf.market_block({1: 2.0, 2: 4.0, 3: 8.0}, 0)
    X = yf.assemble([1, 2, 3], st, mk)
    col = {f: i for i, f in enumerate(yf.FEATURES)}
    assert X.shape == (3, len(yf.FEATURES))
    assert X[:, col["c_prev_fin"]].tolist()[:2] == [-2.0, 2.0] and math.isnan(X[2, col["c_prev_fin"]])
    assert X[:, col["w_rel"]].tolist()[:2] == [-1.0, 1.0] and math.isnan(X[2, col["w_rel"]])
    assert X[0, col["logq"]] == pytest.approx(math.log(mk[1]["q"]))


# ---- モデル -----------------------------------------------------------------------------------------
def test_race_shift_sums():
    rng = np.random.default_rng(1)
    n = np.array([5, 8, 12, 16])
    gid = np.repeat(np.arange(4), n)
    z = rng.normal(size=gid.size) * 2
    out = ym.race_shift(z, gid, np.minimum(3.0, n).astype(float))
    s = np.bincount(gid, weights=ym.sigmoid(out))
    assert np.allclose(s, 3.0, atol=1e-8)
    assert np.allclose(np.diff(out - z)[np.diff(gid) == 0], 0.0)   # レースの中は同じだけずらす


def _synth(races: int, seed: int):
    rng = np.random.default_rng(seed)
    n = 10
    x1 = rng.normal(size=(races, n))
    noise = rng.normal(size=(races, n))
    score = 0.9 * x1 + rng.gumbel(size=(races, n))
    y = np.zeros((races, n))
    top = np.argsort(-score, axis=1)[:, :3]
    np.put_along_axis(y, top, 1.0, axis=1)
    X = np.stack([x1, noise], axis=2).reshape(-1, 2)
    X[::17, 1] = np.nan   # 欠けも辿れること
    gid = np.repeat(np.arange(races), n)
    totals = np.full(races, 3.0)
    s0 = ym.race_shift(np.zeros(races * n), gid, totals)
    return {"X": X, "y": y.ravel(), "s0": s0, "gid": gid, "totals": totals}


def test_fit_trees_finds_signal_and_stops():
    a, b = _synth(400, 2), _synth(200, 3)
    trees, info = ym.fit_trees(a["X"], a["y"], a["s0"], {"max_leaf_nodes": 7, "min_samples_leaf": 50}, 80, val=b, patience=10)
    assert info["best_rounds"] > 0 and info["val_ll"] < info["val_ll_market"] and len(trees) == info["best_rounds"]
    p = ym.predict({"X": b["X"], "gid": b["gid"], "totals": b["totals"]}, b["s0"], trees)
    assert np.allclose(np.bincount(b["gid"], weights=p), 3.0, atol=1e-8)
    t2, inf2 = ym.fit_trees(a["X"], a["y"], a["s0"], {"max_leaf_nodes": 7, "min_samples_leaf": 50}, 5)
    assert len(t2) == 5 and inf2 == {"rounds": 5}


def test_export_matches_sklearn():
    a = _synth(150, 4)
    trees, _ = ym.fit_trees(a["X"], a["y"], a["s0"], {"max_leaf_nodes": 7, "min_samples_leaf": 30}, 4)
    art = {"nu": ym.NU, "trees": ym.export_trees(trees)}
    assert np.abs(ym.json_tree_sum(art, a["X"]) - ym.tree_sum(trees, a["X"])).max() <= 1e-9


def test_labels():
    p = np.array([0.40, 0.25, 0.349, 0.30])
    pm = np.array([0.34, 0.30, 0.30, 0.30])
    assert ym.labels(p, pm).tolist() == [1, -1, 0, 0]


def test_market_design_rejects_q():
    st = {"logq": np.array([0.5, 0.3]), "gid": np.array([0, 0]), "n_alive": np.array([2.0]), "dirt": np.array([0.0])}
    with pytest.raises(ValueError):
        ym.market_design(st, np.array([-3.0, -2.0, -1.5, -1.0, -0.5]))
