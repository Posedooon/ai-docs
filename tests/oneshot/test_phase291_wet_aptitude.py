"""phase291 雨の得意・不得意(reports/phase291_wet_aptitude_design.md 6 章の 7 本)。11/16 に dev を 1 回動かして終えたので tests/oneshot/ に移した(全体テストでは集めない)。"""
from types import SimpleNamespace

import numpy as np
import pytest

import phase291_wet_aptitude as w


def _race(date, surface="芝", going="良"):
    return {"date": date, "surface": surface, "going": going}


def test_windows_stop_before_v2_fit(monkeypatch):
    """W・A・市場の当てはめの窓の境を後ろにずらすか、A の読み込み・温度の行に 2024-03-30(予想2 の当てはめの始め)からの行が入るように変えたら落ちる。"""
    dates = ("2014-06-06", "2014-06-07", "2019-12-28", "2019-12-29", "2020-12-31", "2021-01-01", "2023-12-31",
             "2024-01-01", "2024-03-29", "2024-03-30")
    races = [_race(d) for d in dates]
    assert [r["date"] for r in w.w_rows(races)] == ["2014-06-07", "2019-12-28"]
    a = ["2021-01-01", "2023-12-31", "2024-01-01", "2024-03-29"]
    assert [r["date"] for r in w.a_rows(races)] == a
    assert [r["date"] for r in w.temp_fit_rows(races)] == a
    assert [r["date"] for r in w.mkt_train_rows(races)] == ["2021-01-01", "2023-12-31"]
    seen = {}
    monkeypatch.setattr(w.dw, "load_window", lambda start, end, **k: seen.update(start=start, end=end))
    w.load_a()
    assert seen["start"] >= "2020-01-01" and seen["end"] < "2024-03-30"


def test_bands_need_both_and_previous_days(conn):
    """「経験なし」を走の数でなく x の値で決める(片方の走しか無い馬を分位の帯に入れる)か、前日までの切り方を外して同じ日の結果を数えたら落ちる。"""
    races = [("202106010101", "2021-01-09", "良"), ("202106010102", "2021-01-09", "重"), ("202106010201", "2021-01-10", "重")]
    for rid, d, cond in races:
        conn.execute("INSERT INTO races (race_id, date, track_code, surface, track_condition, conditions) VALUES (?,?,?,?,?,?)",
                     (rid, d, "06", "芝", cond, "サラ系３歳 未勝利"))
    entries = [("202106010101", "H", 1, 1), ("202106010101", "X1", 2, 2),
               ("202106010102", "H", 1, 2), ("202106010102", "X2", 2, 1),  # 同じ日に 2 回(作り物): 1 回目の結果は数えない
               ("202106010201", "H", 1, 1), ("202106010201", "X3", 2, 2)]
    for rid, hid, num, fin in entries:
        conn.execute("INSERT INTO entries (race_id, horse_id, horse_number, finish_position, win_odds) VALUES (?,?,?,?,?)",
                     (rid, hid, num, fin, 3.0))
    counts = w.own_run_counts(conn, "2021-01-31")
    assert counts[("202106010102", "H")] == (0, 0)
    assert counts[("202106010201", "H")] == (1, 1)
    bounds = [-0.2, -0.1, 0.1, 0.2]
    assert w.band_of(0, 3, 0.0, bounds) == 0  # 良の走だけ: x が 0 でも経験なし
    assert w.band_of(2, 3, 0.0, bounds) == 3  # 両方ある: x が 0 なら第 3 分位
    assert w.band_of(2, 3, None, bounds) == -1  # 道悪でも良でもないレースは帯に入れない


def test_q1_is_wet_slope_minus_good_slope():
    """Q1 の向き(道悪 − 良)か傾き(第 5 分位 − 第 1 分位)を取り違えるか、他の帯を混ぜたら落ちる。"""
    cls = np.array([0, 0, 0, 0, 1, 1, 1, 1, 0, 1, -1])
    band = np.array([5, 5, 1, 1, 5, 5, 1, 1, 3, 0, 5])
    r = np.array([0.3, 0.1, -0.1, -0.1, 0.05, 0.05, 0.0, 0.0, 9.0, 9.0, 9.0])
    # 道悪: 第 5 分位 0.2 − 第 1 分位 −0.1 = 0.3、良: 0.05 − 0.0 = 0.05 → Q1 = 0.25
    assert w.q1_point(cls, band, r) == pytest.approx(0.25)


def test_temps_fit_on_a_rows_only():
    """温度を当てる行に W の行(とその結果)が入るように変えたら落ちる(A の結果を替えれば温度が動くことも確かめる)。"""
    keys = ["a", "b", "c", "d", "e"]
    raw = np.array([0.4, 0.3, 0.2, 0.05, 0.05])

    def race(date, y):
        return {"date": date, "surface": "芝", "going": "良", "row": SimpleNamespace(keys=keys), "raw": raw,
                "y": np.array(y, dtype=float)}
    fav, outsiders = [1, 1, 1, 0, 0], [0, 0, 1, 1, 1]
    cal, grid = {"lam2": 1.0, "lam3": 1.0}, (0.8, 1.0, 1.25)
    base = w.fit_temps([race("2022-05-01", fav), race("2016-05-01", fav)], cal, grid)
    w_flip = w.fit_temps([race("2022-05-01", fav), race("2016-05-01", outsiders)], cal, grid)
    a_flip = w.fit_temps([race("2022-05-01", outsiders), race("2016-05-01", fav)], cal, grid)
    assert w_flip["groups"] == base["groups"]
    assert a_flip["groups"] != base["groups"]


def test_g2_gate_lines():
    """◎ の一致の 95%・85% の境で以上/未満を取り違えるか、軸の門 G2a〜c のどれかが外れても ◎ の一致で通すように変えたら落ちる。"""
    ok = {"a_share": 0.999, "b_share": 0.99, "q1_pred_diff_pt": 0.25, "hon_diff_pt_max": 0.5}  # どれも線ちょうど(通る)
    assert w.g2_verdict(**ok, hon_same_share=0.95)["name"] == w.NAME1
    assert w.g2_verdict(**ok, hon_same_share=0.9499)["name"] == w.NAME2
    assert w.g2_verdict(**ok, hon_same_share=0.85)["name"] == w.NAME2
    assert not w.g2_verdict(**ok, hon_same_share=0.8499)["ok"]
    for k, bad in (("a_share", 0.9989), ("b_share", 0.9899), ("q1_pred_diff_pt", 0.2501), ("hon_diff_pt_max", 0.5001),
                   ("hon_diff_pt_max", None)):
        v = w.g2_verdict(**{**ok, k: bad}, hon_same_share=1.0)
        assert not v["ok"] and v["name"] is None, k


def test_w_gates_stop_on_one_column():
    """欠けの率の「2pt 以上」をちょうど 2pt で止めないように変えるか、W の値の門で 1 つだけ線を越えた列・年や計算できない値を素通りさせたら落ちる。"""
    a = {"2021": {"c": 0.010}, "2022": {"c": 0.030}}
    assert not w.miss_gate({"2015": {"c": 0.050}, "2016": {"c": 0.0}}, a, ["c"])["ok"]  # A の最大 3% より 2pt ちょうど高い
    assert w.miss_gate({"2015": {"c": 0.049}, "2016": {"c": 0.0}}, a, ["c"])["ok"]
    assert not w.miss_gate({"2015": {"c": float("nan")}, "2016": {"c": 0.0}}, a, ["c"])["ok"]
    base = {"z_w": {"2015": {"f1": 0.5, "f2": 0.1}, "2016": {"f1": 0.0, "f2": -0.4}}, "z_a": {"f1": 0.0, "f2": 0.1},
            "or_w": {"2015": 1.27, "2016": 1.25}, "or_a": 1.25, "hon_w": {"2015": 63.0, "2016": 60.0}, "hon_a": 60.0}
    assert w.g3_gate(**base)["ok"]  # 線ちょうど(0.5 標準偏差・0.02・3pt)は「より離れる」でないので止まらない
    for change in ({"z_w": {"2015": {"f1": 0.5, "f2": 0.1}, "2016": {"f1": 0.0, "f2": -0.41}}},
                   {"z_w": {"2015": {"f1": 0.5, "f2": 0.1}, "2016": {"f1": float("nan"), "f2": 0.1}}},
                   {"or_w": {"2015": 1.2701, "2016": 1.25}}, {"hon_w": {"2015": 63.0, "2016": 56.99}}):
        assert not w.g3_gate(**{**base, **change})["ok"], change


def test_gate_acceptance_tied_to_counts():
    """止まりの受け入れを counts.json のハッシュ・止まりの一覧と照らさないように変えるか、形・突き合わせの門の止まりも越えられるように変えたら落ちる。"""
    fails = ["◎ の見込みの平均 2014: A から 4.76pt"]
    counts = {"gates": {"all_ok": False, "G1": True, "G2": True, "fails": fails}}
    acc = {"counts_sha256": "abc", "accepted_fails": fails}
    assert w.gates_cleared(counts, acc, "abc")[0]
    assert not w.gates_cleared(counts, None, "abc")[0]
    assert not w.gates_cleared(counts, acc, "xyz")[0]
    assert not w.gates_cleared(counts, {**acc, "accepted_fails": []}, "abc")[0]
    assert not w.gates_cleared({"gates": {**counts["gates"], "G2": False}}, acc, "abc")[0]
