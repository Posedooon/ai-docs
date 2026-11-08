"""phase237 ハンデ戦の前走からの斤量の増減 × 前走の着順(reports/phase237_handicap_prev_finish_design.md)。"""

import json

import numpy as np

import phase221_pool_depth as p
import phase237_handicap_prev_finish as g


def test_bands():
    assert [g.pfin_band(v) for v in (None, 1, 2, 3, 4, 9, 10, 18)] == ["着なし", "1着", "2〜3着", "2〜3着", "4〜9着", "4〜9着", "10着以下", "10着以下"]
    assert [g.w_band(v) for v in (-2.0, -0.5, 0.0, 0.5, 3.0)] == ["減", "減", "同じ", "増", "増"]
    assert [g.cchg_band(c, q) for c, q in (("3勝", "2勝"), ("3勝", "3勝"), ("OP", "重賞"), ("2勝", "OP"), ("3勝", None), ("3勝", "other"))] == \
        ["昇級", "同じ", "同じ", "降級", "不明", "不明"]


def _race(rid="r1", date="2022-05-01"):
    r = p.Race(rid, date, "15:00", 11, "05")
    r.runners = {1: {"ab": None, "fin": 2}, 2: {"ab": None, "fin": 1}, 3: {"ab": None, "fin": 3}, 4: {"ab": None, "fin": 4}, 5: {"ab": "中止", "fin": None}}
    r.t10 = {1: 2.5, 2: 4.0, 3: 8.0, 4: 15.0, 5: 30.0}
    r.win_pay, r.place_pay, r.has_pay = {2: 400}, {1: 130, 2: 160, 3: 250}, True
    return r


def test_history_and_rows():
    prev = _race("r0", "2022-04-01")
    cur = _race()
    ent = {(rid, n): {"hid": hid, "hk": hk} for rid, rows in (("r0", ((1, "a", 110), (2, "b", 112), (3, "c", 108), (4, "d", 104), (5, "e", 100))),
                                                           ("r1", ((1, "a", 112), (2, "b", 112), (3, "c", 106), (4, "x", 104), (5, "e", 101))))
           for n, hid, hk in rows}
    attrs = {"r0": {"weight": "ハンデ"}, "r1": {"weight": "ハンデ"}}
    hist = g.build_history([prev, cur], ent, attrs, {"r0": "2勝", "r1": "3勝"})
    assert hist["a"]["runs"][0] == {"date": "2022-04-01", "rid": "r0", "hk": 110, "handicap": True, "fin": 2, "cls": "2勝"}
    assert hist["e"]["runs"][0]["fin"] is None  # 中止は着なし
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    w = {n: ent[("r1", n)]["hk"] for n in cur.t10}
    rows = {x["pop"]: x for x in g.horse_rows(cur, 0, {"cls": "3勝"}, w, ent, hist, [5.0, 7.0], fixed)}
    assert set(rows) == {1, 2, 3, 5}  # 4 番(x)は前走なしで外れる
    assert (rows[1]["d_prev"], rows[1]["wb"], rows[1]["pfin"], rows[1]["cchg"], rows[1]["ptype"]) == (1.0, "増", "2〜3着", "昇級", "ハンデ")
    assert (rows[2]["wb"], rows[2]["pfin"]) == ("同じ", "1着") and rows[2]["win_ret"] == 4.0 and rows[2]["top3"]
    assert (rows[3]["wb"], rows[3]["pfin"]) == ("減", "2〜3着") and (rows[5]["pfin"], rows[5]["d_prev"]) == ("着なし", 0.5)
    blind = g.horse_rows(cur, 0, {"cls": "3勝"}, w, ent, hist, [5.0, 7.0], None)
    assert all(x["pfin"] is None and "top3" not in x for x in blind) and len(blind) == 4  # counts は結果を読まない


def _rows(n=400, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        good = i % 2 == 0  # 前走 1着の群は斤量が増え、結果は群だけで決まる
        d = float(rng.integers(1, 5) / 2 if good else -rng.integers(0, 4) / 2)
        y = (0.6 if good else 0.2) + rng.normal(0, 0.05)
        rows.append({"date": f"202{1 + i % 4}-01-{1 + i % 20:02d}", "year": f"202{1 + i % 4}", "race": i // 10, "cls": "3勝", "pop": 1 + i % 9,
                     "popg": p._group(1 + i % 9, p.POP_GROUPS), "d_prev": d, "wb": g.w_band(d), "ptype": "ハンデ", "cchg": "同じ",
                     "pfin": "1着" if good else "4〜9着", "exp3": 0.0, "top3": False, "win_ret": 0.0, "place_ret": 0.0, "_y": y})
    return rows


def test_slopes_within_groups():
    rows = _rows()
    t = g.Table(rows, p.Boot2([x["date"] for x in rows], n_boot=50))
    y = np.array([x["_y"] for x in rows])
    m_all = np.ones(len(rows), dtype=bool)
    raw = t.slope(m_all, y)
    assert abs(raw["v"] - np.polyfit(t.d, y, 1)[0] * 100) < 1e-3 and raw["v"] > 5  # 群の差がそのまま傾きに出る
    within = t.slope(m_all, y, t.group_of(("pfin",)))
    assert abs(within["v"]) < 2.0  # 着順をそろえると 0 に近い
    xs, ys = t.d.copy(), y.copy()
    for b in ("1着", "4〜9着"):
        k = t.pfin == b
        xs[k] -= xs[k].mean()
        ys[k] -= ys[k].mean()
    assert abs(within["v"] - np.polyfit(xs, ys, 1)[0] * 100) < 1e-3 and len(within["halves"]) == 2
    rep = t.report()
    assert rep["slopes"]["a"]["all"]["top3_pt"]["v"] == 0.0  # 結果が一定なら傾きは 0
    assert rep["by_pfin"]["1着"]["all"]["n"] == 200 and rep["cross"]["1着"]["増"]["all"]["n"] == 200
    page = g.build_html({"report": rep, "rows": len(rows), "made_at": "x", "head": "y"})
    assert "<table" in page and "前走の着順をそろえる" in page
