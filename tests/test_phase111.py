"""phase111 前の馬の印の同時のモデル(探索)の純粋な関数のテスト。手で作った値だけ。"""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase111_front_signals as p111  # noqa: E402


def pv(pos4=0.1, win=True, first=1, gap=30):
    return {"pos4": pos4, "win": win, "first": first, "gap": gap}


def test_first_pass_and_days():
    assert p111.first_pass("1-1-2") == 1 and p111.first_pass("3-2") == 3
    assert p111.first_pass("") is None and p111.first_pass(None) is None
    assert p111.days_between("2024-01-31", "2023-01-31") == 365


def test_enrich_missing_rules():
    res = {("h", "2024-01-01"): (1, "1-1"), ("h", "2024-02-01"): (None, "2-2"), ("h", "2024-03-01"): (3, "")}
    base = {"hid": "h", "pos4": 0.0, "nar": True}
    assert p111.enrich(None, res, "2024-05-01") is None
    assert p111.enrich({"missing": True}, res, "2024-05-01") == {"missing": True}
    assert p111.enrich({**base, "date": "2024-01-01", "nar": False}, res, "2024-05-01") == {"missing": True}  # 転入馬の中央の走
    assert p111.enrich({**base, "date": "2024-02-01"}, res, "2024-05-01") == {"missing": True}  # 着順なし
    assert p111.enrich({**base, "date": "2024-03-01"}, res, "2024-05-01") == {"missing": True}  # 通過順なし
    e = p111.enrich({**base, "date": "2024-01-01"}, res, "2024-01-31")
    assert e == {"pos4": 0.0, "win": True, "first": 1, "gap": 30}


def test_signals_hierarchy_and_lead():
    s = p111.signals("前", pv(), 2, 3, nar=True)
    assert s == {"F": 1, "P": 1, "W": 1, "L": 1, "T": 1, "FP": 1, "FT": 1, "PT": 1, "FPT": 1, "N3": 1, "FN3": 1}
    s = p111.signals("中", pv(pos4=0.5, first=2), 5, 1, nar=False)
    assert s == {"F": 0, "P": 0, "W": 1, "L": 0, "T": 0, "FP": 0, "FT": 0, "PT": 0, "FPT": 0}
    assert p111.signals("前", pv(gap=366), 1, 0, nar=False)["L"] == 0  # 365 日を超える
    assert p111.signals("前", pv(win=False), 1, 0, nar=False)["L"] == 0  # L ⊂ W
    assert p111.signals("前", pv(pos4=p111.FRONT), 1, 0, nar=False)["P"] == 1  # 境界を含む
    assert p111.signals(None, pv(), 1, 0, nar=False) is None
    assert p111.signals("前", {"missing": True}, 1, 0, nar=False) is None
    assert p111.signals("前", None, 1, 0, nar=False) is None


def test_k_count_excludes_l():
    s = p111.signals("前", pv(), 1, 3, nar=True)
    assert p111.k_count(s, nar=False) == 3 and p111.k_count(s, nar=True) == 4


def _data(n=4000, seed=1):
    rng = np.random.default_rng(seed)
    S = (rng.random((n, 3)) < 0.4).astype(float)
    dec = rng.integers(0, p111.ND, n)
    y = 0.05 * S[:, 0] - 0.03 * S[:, 1] + 0.01 * dec + rng.normal(0, 0.01, n)
    K = S.sum(1).astype(int)
    return S, dec, y, K


def test_block_sums_equal_direct_ols_and_merge():
    S, dec, y, K = _data()
    blk = np.arange(len(y)) % 7
    arr = p111.block_sums(S, dec, y, K, blk, 7, 4, chunk=333)
    one = p111.block_sums(S, dec, y, K, np.zeros(len(y), int), 1, 4)
    assert np.allclose(arr.sum(0), one[0])  # ブロックの合計を足すと全体と同じ
    lay = p111.layout(3, 4)
    b = p111.solve(arr.sum(0), lay, [0, 1, 2])
    Z = np.hstack([S, np.eye(p111.ND)[dec]])
    direct = np.linalg.lstsq(Z, y, rcond=None)[0][:3]
    assert np.allclose(b, direct)
    # ブロックの重み(2 回選ばれた = 2 倍)は、行を 2 回並べたのと同じ
    w = np.zeros(7)
    w[3] = 2
    w[5] = 1
    m = np.isin(blk, [3, 5])
    rep = np.r_[np.flatnonzero(blk == 3), np.flatnonzero(blk == 3), np.flatnonzero(blk == 5)]
    dup = p111.block_sums(S[rep], dec[rep], y[rep], K[rep], np.zeros(len(rep), int), 1, 4)[0]
    assert np.allclose(w @ arr, dup) and m.sum() > 0


def test_solve_singular_returns_none():
    S, dec, y, K = _data()
    S2 = np.hstack([S, S[:, :1]])  # 同じ列 → 解けない
    arr = p111.block_sums(S2, dec, y, K, np.zeros(len(y), int), 1, 4)
    assert p111.solve(arr[0], p111.layout(4, 4), [0, 1, 2, 3]) is None


def test_solve_drop_empty_deciles():
    S, dec, y, K = _data()
    m = dec >= 3  # 十分位 0〜2 に行が無い
    arr = p111.block_sums(S[m], dec[m], y[m], K[m], np.zeros(int(m.sum()), int), 1, 4)
    lay = p111.layout(3, 4)
    assert p111.solve(arr[0], lay, [0, 1, 2]) is None
    b = p111.solve(arr[0], lay, [0, 1, 2], drop_empty=True)
    Z = np.hstack([S[m], np.eye(p111.ND)[dec[m]][:, 3:]])
    assert np.allclose(b, np.linalg.lstsq(Z, y[m], rcond=None)[0][:3])


def test_m3_weights_and_empty_decile():
    lay = p111.layout(1, 3)
    tot = np.zeros(lay["m"])
    n = np.zeros((3, p111.ND))
    s = np.zeros((3, p111.ND))
    n[0, :] = 10
    s[0, :] = 1.0          # K=0 の平均 0.1
    n[1, :5] = 10
    s[1, :5] = 3.0         # K=1 は 0〜4 の十分位だけ(平均 0.3)
    n[2, :] = 10
    s[2, :] = np.r_[np.full(5, 5.0), np.full(5, 7.0)]  # 0.5 と 0.7
    tot[lay["kn"]] = n.ravel()
    tot[lay["ks"]] = s.ravel()
    w = np.full(p111.ND, 0.1)
    out = p111.m3(tot, lay, w)
    assert out["m0"] == pytest.approx(0.1) and out["m1"] == pytest.approx(0.3)  # 空の十分位は重みを直す
    assert out["m2"] == pytest.approx(0.6) and out["d2"] == pytest.approx(0.5)
    assert out["d_ge2_vs_1"] == pytest.approx(0.3) and out["empty_deciles"]["1"] == 5


def test_stats_m2_delta_definitions():
    rng = np.random.default_rng(3)
    n = 6000
    raw = {k: (rng.random(n) < 0.4).astype(float) for k in ("F", "P", "W", "T")}
    raw["L"] = raw["W"] * (rng.random(n) < 0.5)
    names = p111.SIG_JRA
    cols = {"FP": raw["F"] * raw["P"], "FT": raw["F"] * raw["T"], "PT": raw["P"] * raw["T"],
            "FPT": raw["F"] * raw["P"] * raw["T"], **raw}
    S = np.column_stack([cols[k] for k in names])
    dec = rng.integers(0, p111.ND, n)
    y = -0.04 * cols["W"] - 0.02 * cols["L"] + rng.normal(0, 0.05, n)
    K = (cols["F"] + cols["P"] + cols["W"]).astype(int)
    arr = p111.block_sums(S, dec, y, K, np.zeros(n, int), 1, 4)
    lay = p111.layout(len(names), 4)
    st = p111.stats(arr[0], lay, names, np.full(p111.ND, 0.1))
    assert st["M2.L.W.delta"] == pytest.approx(st["M1.W"] - st["M2.L.W.after"])
    assert "M2.W.L.delta" not in st and "M2.W.L.after(Δなし)" in st  # W を抜いた L は Δ を出さない
    assert {"M2.F系統.P.delta", "M2.F系統.W.delta", "M2.F系統.L.delta", "M2.FPT.FP.delta"} <= set(st)
    # L を抜くと W が逃げ勝ちの分を吸う(負に動く)→ Δ > 0
    assert st["M2.L.W.delta"] > 0


def test_boot_stats_reproducible_and_summary():
    rng = np.random.default_rng(5)
    n = 3000
    names = p111.SIG_JRA
    raw = {k: (rng.random(n) < 0.4).astype(float) for k in ("F", "P", "W", "T")}
    raw["L"] = raw["W"] * (rng.random(n) < 0.5)
    cols = {"FP": raw["F"] * raw["P"], "FT": raw["F"] * raw["T"], "PT": raw["P"] * raw["T"],
            "FPT": raw["F"] * raw["P"] * raw["T"], **raw}
    S = np.column_stack([cols[k] for k in names])
    dec = rng.integers(0, p111.ND, n)
    y = rng.normal(0, 0.05, n)
    K = (cols["F"] + cols["P"] + cols["W"]).astype(int)
    blk = np.arange(n) % 40
    arr = p111.block_sums(S, dec, y, K, blk, 40, 4)
    lay = p111.layout(len(names), 4)
    w = np.full(p111.ND, 0.1)
    k1, b1 = p111.boot_stats(arr, lay, names, w, np.random.default_rng(p111.SEED), n_boot=12, chunk=5)
    k2, b2 = p111.boot_stats(arr, lay, names, w, np.random.default_rng(p111.SEED), n_boot=12, chunk=5)
    assert k1 == k2 and b1.shape == (12, len(k1)) and np.allclose(b1, b2, equal_nan=True)
    point = p111.stats(arr.sum(0), lay, names, w)
    sm = p111.summarize_boot(point, k1, b1, len(names))
    assert sm["M1.F"]["ci95"][0] <= sm["M1.F"]["ci95"][1] and "ci_bonf_normal" in sm["M1.F"]
    assert "ci_bonf_normal" not in sm["M3.d1"]


def test_check_rows_and_dates():
    p111.check_rows({"M1": 5, "M3": 5, "matched_F": 5})
    with pytest.raises(SystemExit):
        p111.check_rows({"M1": 5, "M3": 4})
    with pytest.raises(SystemExit):
        p111.check_dates({"jra_rows": "2025-01-05"}, {"jra_rows": "2024-12-31"})
    p111.check_dates({"jra_rows": "2024-12-28"}, {"jra_rows": "2024-12-31"})


def test_folds_use_only_past():
    for folds in (p111.JRA_FOLDS, p111.NAR_FOLDS):
        for (tr0, tr1), (te0, te1) in folds:
            assert tr0 <= tr1 < te0 <= te1
    assert p111.NAR_FOLDS[-1][1] == ("2026-01-01", "2026-06-30")
