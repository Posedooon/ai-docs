"""phase181 A(上限の物差し)と B2(日付の点検)の純粋関数のテスト(合成の値。DB・ネットワークなし)。"""

import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase181_ceiling as pc  # noqa: E402
import phase181_date_check as dc  # noqa: E402


def test_theory_rms_and_edges():
    t = pc.theory(0.0007)
    assert t["rms_log_ratio"] == pytest.approx(math.sqrt(0.0014))
    assert t["edge_in_rms"]["単勝"] == pytest.approx(math.log(1.25) / math.sqrt(0.0014))
    assert t["edge_in_rms"]["3連単"] > t["edge_in_rms"]["3連複"] > t["edge_in_rms"]["単勝"]
    assert pc.theory(0.0)["edge_in_rms"]["単勝"] is None
    assert pc.edges_table()["複勝"]["ratio_needed"] == pytest.approx(1.25)


def test_delta_stats_zero_when_same_and_kl_matches_small_shift():
    p0 = [np.array([0.5, 0.3, 0.2])]
    s = pc.delta_stats(p0, p0)
    assert s["rms_centered_weighted"] == 0.0 and s["kl_p1_p0_mean"] == 0.0 and s["share_ge_ln125"] == 0.0
    p1 = np.array([0.52, 0.29, 0.19])
    s = pc.delta_stats(p0, [p1])
    assert 0.5 * s["rms_centered_weighted"] ** 2 == pytest.approx(s["kl_p1_p0_mean"], rel=0.1)  # 小さいずれでは KL ≈ ½ RMS²
    big = pc.delta_stats([np.array([0.5, 0.5])], [np.array([0.7, 0.3])])
    assert big["share_ge_ln125"] == 0.5  # 0.7/0.5 = 1.4 ≥ 1.25 の 1 頭


def test_bands_partition():
    assert pc.band_of(0.65, pc.EV_EDGES) == "<0.7"
    assert pc.band_of(0.7, pc.EV_EDGES) == "0.7-0.8"
    assert pc.band_of(1.1, pc.EV_EDGES) == ">=1.1"
    assert pc.band_labels(pc.R3_EDGES) == ["<0.9", "0.9-1.0", "1.0-1.1", "1.1-1.2", ">=1.2"]
    vals = np.array([0.5, 0.75, 0.95, 1.05, 1.3, 1.3])
    ret = np.array([0, 0, 300, 0, 0, 500.0])
    dates = ["d1", "d1", "d2", "d2", "d3", "d3"]
    out = pc.by_band(vals, ret, dates, pc.EV_EDGES)
    assert sum(r["n"] for r in out.values()) == 6
    assert out[">=1.1"]["roi_pct"] == pytest.approx(250.0)


def test_boot_roi_point_and_interval():
    ret = np.array([0, 0, 0, 400.0, 0, 120.0])
    r = pc.boot_roi(ret, ["a", "a", "b", "b", "c", "c"])
    assert r["roi_pct"] == pytest.approx(520 / 600 * 100)
    assert r["ci95_pct"][0] <= r["roi_pct"] <= r["ci95_pct"][1]
    assert r["hits"] == 2 and r["days"] == 3
    assert pc.boot_roi(np.array([]), []) == {"n": 0}


def test_win_return_refund_and_pay():
    assert pc.win_return(None, None, None) == (100.0, "refund")  # T−10 の後の取消は返還
    assert pc.win_return(1, 3.4, 340) == (340.0, "win")
    assert pc.win_return(None, 12.0, None) == (0.0, "lose")  # 競走中止
    assert pc.win_return(5, 12.0, None) == (0.0, "lose")


def test_shares_by_group():
    s = pc.shares(np.array([0.9, 1.0, 1.3, 0.5]), np.array(["1-1", "1-1", "3-7", "3-7"]))
    assert s["all"][">=1.0"] == 0.5 and s["all"][">=1.25"] == 0.25
    assert s["1-1"][">=1.0"] == 0.5 and s["3-7"]["n"] == 2


def test_measures_runs_on_synthetic_rows():
    rng = np.random.default_rng(0)
    rows, p0s, p1s = [], [], []
    for i in range(40):
        q = rng.dirichlet(np.ones(8))
        p0 = q * 0.9 + 0.1 / 8
        p1 = p0 * np.exp(rng.normal(0, 0.05, 8))
        p1 /= p1.sum()
        p0s.append(p0)
        p1s.append(p1)
        win = int(rng.integers(8))
        for j in range(8):
            odds = 0.8 / q[j]
            rows.append({"race_id": f"R{i}", "date": f"2024-01-{i % 9 + 1:02d}", "pop": "3-7", "q": q[j], "p0": p0[j], "p1": p1[j],
                         "odds": odds, "win_ret": (odds * 100 if j == win else 0.0) if i % 10 else None, "top3": float(j < 3),
                         "t0": min(0.95, 3 * p0[j]), "t1": min(0.95, 3 * p1[j]), "place_ret": 150.0 if j < 3 else 0.0})
    m = pc.measures(rows, p0s, p1s, 0.0007)
    assert m["a4_win_roi_by_ev"]["all_horses"]["n"] == 36 * 8  # 単勝の払戻の記録が無いレース(win_ret None)は外す
    assert sum(r["n"] for r in m["a4_win_roi_by_ev"]["D"].values()) == 36 * 8
    assert m["a5_place_by_r3"]["horses"] == 320
    assert set(m["a3_ev_shares"]["M0"]) == {"all", "3-7"}
    assert m["a2_delta"]["D_vs_M0"]["races"] == 40


def test_date_check_races_central_and_nar():
    rows = [("202405010101", "2024-05-01"), ("202405010102", "2024-05-01"), ("202405010201", "2024-05-02"),
            ("202405010202", "2024-05-03"),  # 同じ日の番号で日付が 2 つ
            ("202405010301", "2024-04-30"),  # 日の番号が増えたのに日付が戻る
            ("202505010401", "2024-05-05"),  # 年の食い違い
            ("202405010501", None), ("202405010601", "2024/05/06")]
    r = dc.check_races(rows, nar=False)["counts"]
    assert r["races"] == 8 and r["date_null"] == 1 and r["date_bad_format"] == 1 and r["year_mismatch"] == 1
    assert r["jra_same_day_number_two_dates"] == 1 and r["jra_day_number_date_goes_back"] == 1
    n = dc.check_races([("202544100112", "2025-10-01"), ("202544100212", "2025-10-01")], nar=True)
    assert n["counts"]["nar_mmdd_match"] == 1 and n["examples"]["nar_mmdd_mismatch"] == ["202544100212"]


def test_date_check_double_runs_and_predictions():
    d = dc.check_double_runs([("h1", "2024-05-01", "A"), ("h1", "2024-05-01", "B"), ("h2", "2024-05-01", "A"), ("h1", "2024-05-01", "A")])
    assert d["count"] == 1 and d["examples"][0]["race_ids"] == ["A", "B"]
    p = dc.check_predictions([("A", None, "2024-05-01T10:00", "pre"), ("B", "2024-05-02", "2024-05-01T10:00", "pre"),
                              ("C", "2024-05-01", "2024-05-02T09:00", "post"), ("D", "2024-05-01", "2024-05-01T09:00", "pre")],
                             {"B": "2024-05-03", "C": "2024-05-01"})
    assert p["counts"] == {"rows": 4, "race_date_null": 1, "race_date_differs_from_races": 1, "predicted_after_race_day|post": 1}
