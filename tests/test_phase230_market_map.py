"""phase230 条件別の市場の甘さの地図(reports/phase230_market_map_design.md)。"""

import json

import numpy as np

import phase221_pool_depth as p
import phase230_market_map as m


def test_bands_and_labels():
    assert [m.dist_band(v) for v in (1000, 1300, 1400, 1600, 1700, 2000, 2100, 3600)] == ["短", "短", "マイル", "マイル", "中", "中", "長", "長"]
    assert m.dist_band(None) is None and m.dist_band(1350) is None
    assert m.surf_dist_band("芝", 1600) == "芝 マイル" and m.surf_dist_band("障害", 3000) is None and m.surf_dist_band("ダート", None) is None
    assert [m.head_band(v) for v in (5, 10, 11, 14, 15, 18)] == ["≤10", "≤10", "11-14", "11-14", "15-18", "15-18"]
    assert [m.going_band(v) for v in ("良", "稍重", "重", "不良", None, "")] == ["良", "稍重", "重不良", "重不良", None, None]
    assert [m.type_label(v) for v in ("11", "12", "13", "14", "18", "99", None)] == ["2歳", "3歳", "3歳以上", "4歳以上", None, None, None]
    assert [m.weight_label(v) for v in ("1", "2", "3", "4", "9")] == ["ハンデ", "別定", "馬齢", "定量", None]
    assert m.groups_of("going", {"重不良": 1, "良": 2}) == ["良", "重不良"]  # 決めた順
    assert m.groups_of("track", {"05 東京": 1, "01 札幌": 2}) == ["01 札幌", "05 東京"]  # 名前順(コードが先頭)
    assert m.groups_of("cls", {"重賞": 1, "新馬": 1, "other": 1}) == ["新馬", "重賞"]


def test_class_adjusted_matches_hand_calculation():
    v = np.array([1.0, 2.0, 3.0, 4.0, 10.0, 20.0, 30.0, 40.0])
    cls = np.array(["A"] * 4 + ["B"] * 4, dtype=object)
    mask = np.ones(8, dtype=bool)
    g = np.array([True, True, False, False, True, False, False, False])  # 群 = A の 1・2 と B の 10
    adj = m.class_adjusted(v, cls, mask)
    assert abs(adj[g].mean() - ((1 - 2.5) + (2 - 2.5) + (10 - 25)) / 3) < 1e-9  # クラスの中の差の頭数で重み付けした平均
    one = np.array(["A"] * 8, dtype=object)
    assert abs(m.class_adjusted(v, one, mask)[g].mean() - (v[g].mean() - v.mean())) < 1e-9  # 1 クラスなら 群の平均 − 全体の平均
    half = np.array([True] * 4 + [False] * 4)
    assert (m.class_adjusted(v, cls, half)[4:] == 0).all()  # mask の外は 0


def test_screen_candidates_rules():
    def cell(where, v, lo, hi, halves, n=5000):
        return {"where": where, "n_1-3": n, "n_8+": n, "a": {"v": v, "ci95": [lo, hi], "halves": halves}}

    cells = [cell("ok-", -3.0, -4.0, -2.0, [-2.0, -3.5]), cell("区間が 0 を含む", -3.0, -4.0, 0.5, [-2.0, -3.5]),
             cell("小さい", -1.5, -2.0, -1.0, [-1.0, -2.0]), cell("後半が逆", -3.0, -4.0, -2.0, [-3.0, 0.5]),
             cell("ok+", 2.5, 1.0, 4.0, [2.0, 3.0]), {"where": "頭数が足りない", "n_1-3": 10, "n_8+": 10}]
    cells += [cell(f"ok-{i}", -2.0 - i, -3.0 - i, -1.0 - i, [-2.0, -3.0]) for i in range(6)]
    out = m.screen_candidates(cells)
    assert [c["where"] for c in out["a_come"]] == ["ok+"]
    assert len(out["a_danger"]) == m.TOP_K and out["a_danger"][0]["where"] == "ok-5"  # 大きい順に 5 つ
    assert out["n_pass_a"] == 8 and out["n_cells"] == 12 and out["n_cells_a"] == 11 and out["n_excl0_a"] == 10
    assert out["b_hole_come"] == [] and out["b_hole_not"] == [] and out["n_cells_b"] == 0
    b1 = {"where": "穴", "n_1-3": 0, "n_8+": 3000, "b": {"roi": 85.0, "d": 12.0, "ci95": [3.0, 20.0], "halves": [10.0, 14.0]}}
    b2 = {"where": "穴2 後半が逆", "n_1-3": 0, "n_8+": 3000, "b": {"roi": 55.0, "d": -12.0, "ci95": [-20.0, -3.0], "halves": [-10.0, 2.0]}}
    b3 = {"where": "穴3 回収率が境の内", "n_1-3": 0, "n_8+": 3000, "b": {"roi": 70.0, "d": 5.0, "ci95": [1.0, 9.0], "halves": [4.0, 6.0]}}
    out = m.screen_candidates([b1, b2, b3])
    assert [c["where"] for c in out["b_hole_come"]] == ["穴"] and out["b_hole_not"] == [] and out["n_excl0_b"] == 3 and out["n_pass_b"] == 1


def _race():
    r = p.Race("r1", "2024-01-06", "10:00", 12, "05")
    r.runners = {1: {"ab": None, "fin": 1}, 2: {"ab": None, "fin": 3}, 3: {"ab": None, "fin": 2}, 4: {"ab": "取消", "fin": None},
                 5: {"ab": None, "fin": 5}, 6: {"ab": "中止", "fin": 4}}
    r.t10 = {1: 2.0, 2: 5.0, 3: 10.0, 5: 20.0, 6: 40.0}  # 取消の 4 は fill_t10 で外れている
    r.win_pay, r.place_pay, r.has_pay = {1: 200}, {1: 110, 2: 150, 3: 300}, True
    return r


def test_axis_values_and_rows():
    r = _race()
    attrs = {"r1": {"type": "3歳", "surf_dist": "芝 マイル", "track_name": "東京", "going": "良", "weight": "馬齢"}}
    ax = m.axis_values(r, attrs, {"r1": "未勝利"})
    assert ax == {"cls": "未勝利", "type": "3歳", "surf_dist": "芝 マイル", "track": "05 東京", "going": "良", "heads": "≤10", "weight": "馬齢"}
    assert m.axis_values(r, attrs, {"r1": "other"}) is None and m.axis_values(r, {}, {"r1": "未勝利"}) is None
    bad = {"r1": {**attrs["r1"], "going": None}}
    assert m.axis_values(r, bad, {"r1": "未勝利"}) is None and m.missing_axes(r, bad, {}) == ["going", "cls"]
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    rows = m.race_rows(r, 7, fixed, ax)
    assert [x["pop"] for x in rows] == [1, 2, 3, 4, 5] and all(x["cls"] == "未勝利" and x["heads"] == "≤10" and x["race"] == 7 for x in rows)
    by = {x["pop"]: x for x in rows}
    assert by[1]["win"] and by[1]["top3"] and by[1]["win_ret"] == 2.0 and by[1]["place_ret"] == 1.1 and by[1]["oband"] == "<5"
    assert by[2]["top3"] and by[2]["place_ret"] == 1.5 and by[4]["place_ret"] == 0.0 and not by[5]["top3"]  # 中止は着外


def test_table_without_ci_and_html():
    r = _race()
    attrs = {"r1": {"type": "3歳", "surf_dist": "芝 マイル", "track_name": "東京", "going": "良", "weight": "馬齢"}}
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    rows = m.race_rows(r, 7, fixed, m.axis_values(r, attrs, {"r1": "未勝利"}))
    t = m.Table(rows, p.Boot2(["2024-01-06"], n_boot=20))
    s = t.summary(np.ones(5, dtype=bool), ci=False)
    assert s["n"] == 5 and "ci95" not in s["top3_pt"] and s["place_roi"]["v"] == round((1.1 + 1.5 + 3.0) / 5 * 100, 4)
    assert "ci95" in t.summary(np.ones(5, dtype=bool))["top3_pt"]
    rep = t.report()
    cell = rep["cross"]["未勝利"]["type"]["3歳"]
    assert cell["pop_1-3"]["n"] == 3 and "ci95" not in cell["pop_1-3"]["top3_pt"]  # 1,000 頭未満は区間なし
    assert rep["axis"]["cls"]["未勝利"]["group"]["all"]["n"] == 5 and "ci95" in rep["axis"]["cls"]["未勝利"]["group"]["all"]["top3_pt"]
    assert rep["candidates"]["n_cells"] == 7 + 6 and rep["candidates"]["a_danger"] == [] and rep["candidates"]["n_cells_a"] == 0  # 頭数が足りず候補なし
    assert rep["halves_all"]["後半"]["pop_1-3_top3_pt"] is not None and rep["halves_all"]["前半"]["pop_1-3_top3_pt"] is None
    page = m.build_html({"report": rep, "window": list(p.WINDOW), "rows": 5, "races_with_axes": 1, "made_at": "x", "head": "y"})
    assert "未勝利" in page and "<table" in page and "候補" in page and "条件を満たすマスなし" in page
