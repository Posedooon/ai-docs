"""phase254 当日の前残り・差し(表の間隔つき・人気の重み)の純粋な関数のテスト。"""

import numpy as np

import corner_gaps as cg
import phase254_corner_bias as p254
import track_bias_check as tb
from keiba_ai import nar


def test_parse_gaps_nar_example():
    # 2026-11-09 佐賀8R の 4コーナー(ユーザーが見せたページ)
    L, odd = cg.parse_gaps("8,7-(9,4)-6=3,5-2")
    assert L == {8: 0.0, 7: 1.5, 9: 5.0, 4: 5.0, 6: 8.5, 3: 14.5, 5: 16.0, 2: 19.5}
    assert odd == 0


def test_parse_gaps_jra_no_separator_is_under_one_length():
    L, odd = cg.parse_gaps("2(11,14)-4(7,9,16)")
    assert L == {2: 0.0, 11: 0.5, 14: 0.5, 4: 4.0, 7: 4.5, 9: 4.5, 16: 4.5}
    assert odd == 2


def test_parse_gaps_star_spaces_fullwidth():
    L, _ = cg.parse_gaps("(*1,3) ,2－(4,6)＝ 5")
    assert L == {1: 0.0, 3: 0.0, 2: 1.5, 4: 5.0, 6: 5.0, 5: 11.0}


def test_space_between_numbers_is_a_far_gap():
    # 中央の 202309040909 の 4コーナー(競走中止の 10 番が空白で区切られる)。空白を消すと「1110」になっていた
    s = "(*1,2)(3,9,12)6(7,4)8,5,11   10"
    L, _ = cg.parse_gaps(s)
    assert L[11] == L[5] + 1.5 and L[10] == L[11] + 6.0
    assert set(L) == set(nar.corner_ranks(s)) == {1, 2, 3, 9, 12, 6, 7, 4, 8, 5, 11, 10}
    html = "<table class=\"Corner_Num\"><tr><th>4コーナー</th><td>8,5,<span>11</span>   10</td></tr></table>"
    assert cg.table_rows(html) == [("4コーナー", "8,5,11 10")]


def test_order_matches_corner_ranks():
    s = "12,7(4,14)-(11,6)(13,1)(5,10)15,16,8,9=(2,3)"
    L, _ = cg.parse_gaps(s)
    rk = nar.corner_ranks(s)
    assert set(L) == set(rk)
    ns = sorted(L, key=lambda n: (rk[n], n))
    assert all(L[ns[i]] <= L[ns[i + 1]] for i in range(len(ns) - 1))


def test_table_rows_and_last_lap_rows():
    html = ("<table class=\"RaceCommon_Table Corner_Num\"><tbody>"
            "<tr><th><strong>1</strong>コーナー</th><td></td></tr>"
            "<tr><th>3コーナー</th><td>1,2</td></tr>"
            "<tr><th>2周目 3コーナー</th><td>2(<span class=\"fwB\">1</span>)</td></tr>"
            "<tr><th>4コーナー</th><td>2-1</td></tr></tbody></table>")
    rows = cg.table_rows(html)
    assert rows == [("1コーナー", ""), ("3コーナー", "1,2"), ("2周目 3コーナー", "2(1)"), ("4コーナー", "2-1")]
    assert cg.corner_strings(rows) == {3: "2(1)", 4: "2-1"}  # 後の周の行が勝つ・空の行は外す
    assert cg.corner_lengths(rows) == {3: {2: 0.0, 1: 0.5}, 4: {2: 0.0, 1: 3.5}}
    assert cg.table_rows("<table class='x'></table>") is None


def test_weights():
    p = np.array([0.01, 0.5, 0.99])
    assert list(p254.weights(p, 0.0)) == [1.0, 1.0, 1.0]
    w = p254.weights(p, 1.0)
    assert abs(w[0] - 1 / (0.05 * 0.95)) < 1e-9 and abs(w[2] - 1 / (0.95 * 0.05)) < 1e-9  # 0.05〜0.95 で止める
    assert abs(w[1] - 4.0) < 1e-9


def test_wslope_lambda0_is_phase87_r():
    e = np.array([0.6, -0.2, 0.5, -0.4, -0.5])
    c = np.array([-0.5, -0.25, 0.0, 0.25, 0.5])
    assert abs(p254.wslope(e, c, np.ones(5)) - tb.race_slope(e, c)) < 1e-12


def test_third_corner():
    assert p254.third_corner("3-3-2-1") == 2
    assert p254.third_corner("5-4") == 5
    assert p254.third_corner("7") is None
    assert p254.third_corner(None) is None


def test_lengths_c():
    c = p254.lengths_c([0.0, 6.0, 24.0])
    assert np.allclose(c, np.array([0.0, 0.5, 1.0]) - 0.5)  # 12 馬身で頭打ち・平均 0
    assert p254.lengths_c([0.0, None]) is None


def _race(rid, date, R, r):
    return {"race_id": rid, "date": date, "track": "05", "surface": "芝", "distance": 1600, "R": R,
            "r": {v: r for v in p254.VARIANTS}}


def test_b_uses_only_earlier_races_and_base_excludes_day():
    rs = [_race("a1", "2024-01-06", 1, 0.3), _race("a2", "2024-01-06", 2, -0.1), _race("a3", "2024-01-06", 3, 0.9),
          _race("b1", "2024-01-07", 1, 0.2)]
    p254.add_base_b(rs)
    v = "c4_0.0"
    assert rs[0]["b"][v] is None
    assert abs(rs[0]["base"][v] - 0.2) < 1e-12  # その日を除いた同じコースの平均(= 別の日の 0.2)
    assert abs(rs[2]["b"][v] - ((0.3 - 0.2) + (-0.1 - 0.2)) / 4) < 1e-12
    rs2 = [dict(x, r=dict(x["r"])) for x in rs]
    rs2[2]["r"] = {k: -5.0 for k in rs2[2]["r"]}  # 後のレースの結果を変えても前のレースの b は同じ
    for x in rs2:
        x.pop("b"), x.pop("base"), x.pop("resid")
    p254.add_base_b(rs2)
    assert abs(rs2[1]["b"][v] - rs[1]["b"][v]) < 1e-12


def test_effect_adj_subtracts_usual_position_gap():
    c = np.array([-0.5, 0.0, 0.5])
    # いつも前が来るコース(base = −0.4): 前の馬の e = +0.2 はいつもの分(+0.2)ちょうどで、差は 0
    rows = [{"date": f"2024-01-0{i}", "b": -1.0, "c": c, "e": np.array([0.2, 0.0, -0.2]), "base": -0.4} for i in range(1, 5)]
    out = p254.effect_adj(rows, n_boot=50)
    assert out["front_day_front"]["pt"] == 0.0 and out["front_day_back"]["pt"] == 0.0
    rows[0]["e"] = np.array([0.5, 0.0, -0.5])  # 1 日だけ前がいつもより +0.3
    out = p254.effect_adj(rows, n_boot=50)
    assert abs(out["front_day_front"]["pt"] - 7.5) < 1e-9  # 4 頭の平均 0.3 / 4 = +7.5pt
    assert "back_day_front" not in out  # 差しの日は無い


def test_choose_lambda_ties_go_small():
    sel = {lam: {"z": 1.0} for lam in p254.LAMBDAS}
    assert p254.choose_lambda(sel) == 0.0
    sel[0.75]["z"] = 2.5
    assert p254.choose_lambda(sel) == 0.75
