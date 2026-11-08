"""phase236 ハンデ戦のハンデ差 × 人気帯(reports/phase236_handicap_diff_design.md)。"""

import json

import numpy as np

import phase221_pool_depth as p
import phase236_handicap_diff as h


def test_bands():
    assert [h.top_band(v) for v in (0, 1, 4, 5, 8, 9, 12, 13, 30)] == ["0", "0.5〜2", "0.5〜2", "2.5〜4", "2.5〜4", "4.5〜6", "4.5〜6", "6.5+", "6.5+"]
    got = [h.mean_band(v) for v in (-5.0, -3.0, -2.99, -1.0, -0.99, 0.0, 0.99, 1.0, 2.99, 3.0, 6.0)]
    assert got == ["−3 以下", "−3 以下", "−3〜−1", "−3〜−1", "−1〜+1", "−1〜+1", "−1〜+1", "+1〜+3", "+1〜+3", "+3 以上", "+3 以上"]
    assert h.mean_band(-1.0000000001) == "−3〜−1" and h.mean_band(1 - 1e-12) == "+1〜+3"  # 小数の誤差は境に丸める
    assert [h.half_band(v) for v in (108, 109, 115)] == ["整数", "x.5", "x.5"]
    assert h.hk(54.5) == 109 and h.hk(None) is None


def _hist(*runs):
    lst = [{"date": d, "rid": f"r{i}", "hk": w, "handicap": hand} for i, (d, w, hand) in enumerate(runs)]
    return {"dates": [x["date"] for x in lst], "runs": lst}


def test_prev_and_regime():
    hs = _hist(("2022-03-01", 110, True), ("2022-06-01", 112, False), ("2022-06-05", 108, True))
    assert h.prev_of(hs, "2022-06-05")["date"] == "2022-06-01"  # 同じ日の走りは前走にしない
    assert h.prev_of(hs, "2022-07-01")["hk"] == 108
    assert h.prev_of(hs, "2023-06-06") is None  # 365 日を越える
    assert h.prev_of(hs, "2022-03-01") is None and h.prev_of(None, "2022-01-01") is None
    prev = {"date": "2022-12-25", "hk": 110, "handicap": True}
    assert h.prev_band(prev, "2023-01-08", 112) == (h.PREV_CROSS, None)  # 基礎重量の変更の境をまたぐ
    assert h.prev_band({**prev, "date": "2023-01-01"}, "2023-01-08", 112) == ("+0.5〜+1.5", 1.0)
    assert h.prev_band(prev, "2022-12-31", 106) == ("−2 以下", -2.0)
    assert h.prev_band(prev, "2022-12-31", 107) == ("−1.5〜−0.5", -1.5)
    assert h.prev_band(prev, "2022-12-31", 110) == ("0", 0.0)
    assert h.prev_band(prev, "2022-12-31", 114) == ("+2 以上", 2.0)
    assert h.prev_band(None, "2022-12-31", 110) == (h.PREV_NONE, None)
    assert h.prev_band({**prev, "hk": None}, "2022-12-31", 110) == (h.PREV_NONE, None)


def test_width_borders_and_bands():
    b = h.width_borders([8, 10, 12, 14, 16, 18])  # 4〜9 kg
    assert b == [float(np.quantile([4, 5, 6, 7, 8, 9], 1 / 3)), float(np.quantile([4, 5, 6, 7, 8, 9], 2 / 3))]
    assert [h.width_band(v, [5.5, 7.5]) for v in (10, 11, 12, 15, 16)] == ["狭い", "狭い", "中", "中", "広い"]


def _race():
    r = p.Race("r1", "2022-05-01", "15:00", 11, "05")
    r.runners = {1: {"ab": None, "fin": 2}, 2: {"ab": None, "fin": 1}, 3: {"ab": None, "fin": 3}, 4: {"ab": None, "fin": 4},
                 5: {"ab": None, "fin": 5}, 6: {"ab": "取消", "fin": None}}
    r.t10 = {1: 2.5, 2: 4.0, 3: 8.0, 4: 15.0, 5: 30.0}
    r.win_pay, r.place_pay, r.has_pay = {2: 400}, {1: 130, 2: 160, 3: 250}, True
    return r


def test_horse_axes_and_rows():
    r = _race()
    ent = {("r1", 1): {"hid": "a", "hk": 116}, ("r1", 2): {"hid": "b", "hk": 112}, ("r1", 3): {"hid": "c", "hk": 109},
           ("r1", 4): {"hid": "d", "hk": 104}, ("r1", 5): {"hid": "e", "hk": 100}, ("r1", 6): {"hid": "f", "hk": None}}
    w = h.race_weights(r, ent)
    assert w == {1: 116, 2: 112, 3: 109, 4: 104, 5: 100}  # 取消の 6 は T−10 に居ないので斤量なしでも止まらない
    assert h.race_weights(r, {**ent, ("r1", 3): {"hid": "c", "hk": None}}) is None
    hist = {"a": _hist(("2022-04-01", 114, True)), "b": _hist(("2021-12-01", 112, False)), "c": _hist(("2022-05-01", 100, True))}
    hx = h.horse_axes(r, w, ent, hist, [5.0, 7.0])
    assert [hx[n]["A"] for n in range(1, 6)] == ["0", "0.5〜2", "2.5〜4", "4.5〜6", "6.5+"]
    assert hx[1]["d_top"] == 0.0 and hx[5]["d_top"] == 8.0 and hx[1]["width"] == 8.0 and hx[1]["E"] == "広い"
    assert hx[1]["B"] == "+3 以上" and hx[3]["B"] == "−1〜+1" and hx[5]["B"] == "−3 以下"  # 平均 54.1
    assert (hx[1]["C"], hx[1]["d_prev"], hx[1]["Cp"]) == ("+0.5〜+1.5", 1.0, "+0.5〜+1.5")
    assert (hx[2]["C"], hx[2]["Cp"]) == ("0", h.NA)  # 前走はハンデ戦でない
    assert (hx[3]["C"], hx[3]["Cp"]) == (h.PREV_NONE, h.NA)  # 同じ日の走りは前走にしない
    assert hx[3]["D"] == "x.5" and hx[1]["D"] == "整数"
    early = p.Race("r0", "2020-03-01", "15:00", 11, "05")
    early.t10 = {1: 2.0}
    hx0 = h.horse_axes(early, {1: 110}, {("r0", 1): {"hid": "a", "hk": 110}}, {"a": _hist(("2020-02-01", 108, True))}, [5.0, 7.0])
    assert hx0[1]["C"] == h.NA and hx0[1]["Cp"] == h.NA and hx0[1]["d_prev"] is None  # 2020 は C の評価の外
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    rows = h.race_rows(r, 3, fixed, "3勝", hx)
    by = {x["pop"]: x for x in rows}
    assert by[2]["win_ret"] == 4.0 and by[2]["top3"] and by[1]["place_ret"] == 1.3 and not by[5]["top3"] and by[3]["A"] == "2.5〜4"


def test_slope_matches_polyfit():
    rng = np.random.default_rng(1)
    x = rng.integers(0, 16, 200) / 2.0
    y = 0.03 * x + rng.normal(0, 0.1, 200)
    s = {"n": 200.0, "sx": x.sum(), "sy": y.sum(), "sxy": (x * y).sum(), "sxx": (x * x).sum()}
    assert abs(h.slope_stats(s) - np.polyfit(x, y, 1)[0]) < 1e-12


def _rows(n_days=6):
    rows = []
    for d in range(n_days):
        for k in range(10):
            top = k % 4 == 0
            rows.append({"date": f"2022-01-{d + 1:02d}", "year": "2022" if d < 3 else "2023", "race": d, "cls": "3勝" if k < 5 else "OP",
                         "pop": k % 9 + 1, "popg": p._group(k % 9 + 1, p.POP_GROUPS), "exp3": 0.3, "top3": top, "win_ret": 0.0,
                         "place_ret": 1.5 if top else 0.0, "A": "0" if k < 5 else "2.5〜4", "B": "−1〜+1", "C": "0", "Cp": "0" if k % 2 else h.NA,
                         "D": "整数", "E": "中", "d_top": 0.0 if k < 5 else 3.0, "d_prev": 0.0, "width": 6.0})
    return rows


def test_table_report_and_html():
    rows = _rows()
    t = h.Table(rows, p.Boot2([x["date"] for x in rows], n_boot=50))
    rep = t.report()
    assert rep["all"]["all"]["n"] == 60 and set(rep["axis"]["A"]) == {"0", "2.5〜4"}
    s = rep["axis"]["A"]["0"]["all"]
    assert s["n"] == 30 and abs(s["vs_all"]["top3_pt"]["v"] - (t._pt(t.ax["A"] == "0", t.ex3) - t._pt(t.base["all"], t.ex3))) < 1e-3
    assert rep["axis"]["Cp"]["0"]["all"]["n"] == 30 and abs(rep["axis"]["Cp"]["0"]["all"]["vs_all"]["top3_pt"]["v"]) < 1e-9  # 基準は前走もハンデの行
    sl = rep["slopes"]["d_top"]["all"]["top3_pt"]
    assert sl["n"] == 60 and abs(sl["v"] - np.polyfit(t.d_top, t.ex3, 1)[0] * 100) < 1e-3
    assert rep["slopes"]["d_top"]["all"]["top3_pt_class"] is None  # クラスの中で x が一定なら傾きなし
    assert rep["candidates"]["n_cells"] == 0  # 頭数 300 未満は見ない
    page = h.build_html({"report": rep, "window": list(p.WINDOW), "rows": 60, "target_races": 6, "made_at": "x", "head": "y"})
    assert "<table" in page and "条件を満たす組なし" in page and "トップとの差" in page


def test_screen_rules():
    def cell(where, v, lo, hi, halves, n=500, pv=None):
        return {"where": where, "n": n, "top3_pt": {"v": v, "ci95": [lo, hi], "halves": halves}, "place_roi": pv}

    cells = [cell("ok", -3.0, -5.0, -1.0, [-2.0, -4.0]), cell("区間が 0 を含む", -3.0, -5.0, 0.5, [-2.0, -4.0]),
             cell("小さい", -1.5, -2.5, -0.5, [-1.0, -2.0]), cell("後半が逆", 3.0, 1.0, 5.0, [3.0, -1.0]), cell("頭数", -3.0, -5.0, -1.0, [-2.0, -4.0], n=200),
             cell("複勝で", 0.5, -1.0, 2.0, [0.4, 0.6], pv={"v": 8.0, "ci95": [1.0, 15.0], "halves": [6.0, 10.0]})]
    out = h.screen(cells)
    assert [c["where"] for c in out["cells"]] == ["ok", "複勝で"] and out["n_cells"] == 5 and out["n_excl0"] == 4
