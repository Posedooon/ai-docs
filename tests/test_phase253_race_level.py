"""phase253 のテスト: 相手のその後が前走の翌日〜今回の前日だけで作られること(今回の日と後の着順を変えても変わらない)、
自分を相手に入れない、次の 1〜3 走で切る、取消・除外を数えない、頭数の偶然の分、測れないの境、日数の層の中の三分位、
着差の群、差とオッズの帯をそろえた差が手計算と一致、counts の数、HTML。"""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase253_race_level as q  # noqa: E402


def _hist(runs: dict) -> dict:
    """馬 → [(日付, レース, 着順)] から build_history と同じ形を作る。"""
    out = {}
    for hid, lst in runs.items():
        lst = sorted(lst)
        out[hid] = {"dates": [d for d, _, _ in lst], "runs": [{"date": d, "rid": rid, "fin": f, "cls": "1勝", "track": "05"} for d, rid, f in lst]}
    return out


def _world(fin_today: int = 1, fin_later: int = 1):
    field = {"P": [("me", 1, 1), ("o1", 2, 2), ("o2", 3, 3), ("o4", 5, 4)]}
    heads = {"pre": 8, "P": 4, "a1": 4, "a2": 6, "a3": 3, "a4": 5, "b1": 10, "m1": 8, "today": 5, "later": 5}
    hist = _hist({
        "o1": [("2021-01-01", "pre", 1), ("2021-01-10", "P", 2), ("2021-01-20", "a1", 1), ("2021-02-01", "a2", 4),
               ("2021-02-10", "a3", 2), ("2021-02-20", "a4", 1), ("2021-03-01", "today", fin_today), ("2021-03-10", "later", fin_later)],
        "o2": [("2021-01-10", "P", 3), ("2021-02-05", "b1", 3)],
        "o4": [("2021-01-10", "P", 4)],
        "me": [("2021-01-10", "P", 1), ("2021-02-15", "m1", 1)],
    })
    return field, heads, hist


P_PREV = {"rid": "P", "date": "2021-01-10"}


def test_opponent_sums_window_cut_and_self():
    field, heads, hist = _world()
    K, T, W, E3, E1 = q.opponent_sums(P_PREV, "me", "2021-03-01", field, heads, hist)
    # o1: a1(1 着・4 頭)・a2(4 着・6 頭)・a3(2 着・3 頭)で切る(a4 は 4 走目)。o2: b1(3 着・10 頭)。自分の m1 は数えない
    assert (K, T, W) == (4, 3, 1)
    assert E3 == pytest.approx(3 / 4 + 3 / 6 + 1.0 + 3 / 10)
    assert E1 == pytest.approx(1 / 4 + 1 / 6 + 1 / 3 + 1 / 10)
    # 今回の日・後のレースの着順を変えても変わらない
    for ft, fl in ((9, 9), (1, 12), (14, 1)):
        f2, h2, hi2 = _world(ft, fl)
        assert q.opponent_sums(P_PREV, "me", "2021-03-01", f2, h2, hi2) == (K, T, W, E3, E1)
    # 今回の日と同じ日の走(a3)は数えない
    K2, T2, _, _, _ = q.opponent_sums(P_PREV, "me", "2021-02-10", field, heads, hist)
    assert (K2, T2) == (3, 2)  # o1: a1・a2、o2: b1


def test_opponent_sums_ahead_only():
    field, heads, hist = _world()
    # o4(4 着)から見て前にいた相手 = me(1 着)・o1(2 着)・o2(3 着)
    K, T, W, _, _ = q.opponent_sums(P_PREV, "o4", "2021-03-01", field, heads, hist, ahead_of=4)
    assert (K, T, W) == (5, 4, 2)  # me: m1(1 着)、o1: a1・a2・a3、o2: b1
    K1, _, _, _, _ = q.opponent_sums(P_PREV, "o2", "2021-03-01", field, heads, hist, ahead_of=3)
    assert K1 == 4  # me: m1、o1: a1・a2・a3(o4 は後ろ)


def test_build_field_excludes_scratched():
    r = p.Race("R", "2021-01-10", "15:00", 1, "05")
    r.runners = {1: {"ab": None, "fin": 1}, 2: {"ab": "取消", "fin": None}, 3: {"ab": "中止", "fin": None}, 4: {"ab": "降着", "fin": 5}}
    ent = {("R", 1): {"hid": "a"}, ("R", 2): {"hid": "b"}, ("R", 3): {"hid": "c"}}
    field, heads = q.build_field([r], ent)
    assert field["R"] == [("a", 1, 1), ("c", 3, None), (None, 4, 5)]
    assert heads["R"] == 3


def test_bands_and_score():
    assert [q.gap_stratum(d) for d in (1, 34, 35, 84, 85, 365)] == ["<35", "<35", "35-84", "35-84", "85+", "85+"]
    assert [q.k_band(k) for k in (0, 4, 5, 9, 10, 40)] == ["0-4", "0-4", "5-9", "5-9", "10+", "10+"]
    assert [q.win_margin_band(t) for t in (None, -1, 0, 1, 2, 4, 5, 12)] == ["なし", "0.0-0.1", "0.0-0.1", "0.0-0.1", "0.2-0.4", "0.2-0.4", "0.5+", "0.5+"]
    assert [q.lose_margin_band(t) for t in (None, 0, 2, 3, 5, 6)] == [None, "≤0.2", "≤0.2", "0.3-0.5", "0.3-0.5", None]
    assert [q.prev_fin_band(f) for f in (None, 1, 2, 5, 6, 18)] == [None, "1", "2-5", "2-5", "6+", "6+"]
    assert q.cls_group("OP") == q.cls_group("重賞") == "OP・重賞" and q.cls_group("2勝") == "2勝"
    assert q.level_score(3, 2.55, 4) == pytest.approx(0.45 / 14)
    assert q.level_score(0, 0.0, 0) == 0.0


def test_margins():
    field = {"P": [("me", 1, 1), ("o1", 2, 2), ("o2", 3, 3), ("o4", 5, None)]}
    times = {("P", 1): 94.0, ("P", 2): 94.2, ("P", 3): 94.2, ("P", 5): 99.9}
    assert q.margins("P", "me", field, times) == (2, 0)
    assert q.margins("P", "o1", field, times) == (-2, 2)
    assert q.margins("P", "o4", field, times) == (None, None)  # 着順なし(中止)は自分の時計も使わない
    times[("P", 2)] = 94.0
    assert q.margins("P", "me", field, times) == (0, 0)  # 同タイム
    assert q.margins("P", "me", field, {("P", 2): 94.0}) == (None, None)  # 自分の時計なし


def test_attach_levels_within_stratum():
    rows = [{"gap": "<35", "ok": True, "s": float(i)} for i in range(30)] + [{"gap": "35-84", "ok": True, "s": 0.0} for _ in range(5)]
    rows += [{"gap": "85+", "ok": False, "s": None}]
    edges = q.attach_levels(rows, "s", "ok", "lvl")
    e = np.quantile(np.arange(30, dtype=float), [1 / 3, 2 / 3])
    assert edges["<35"] == [round(float(v), 6) for v in e] and edges["35-84"] is None
    lv = [x["lvl"] for x in rows[:30]]
    assert lv.count("弱い") == 10 and lv.count("中") == 10 and lv.count("強い") == 10
    assert all(x["lvl"] == q.NA for x in rows[30:])  # 30 行に届かない層・測れない行


def _rep_rows():
    base = {"lvl_w": q.NA, "lvl_a": q.NA, "wm": None, "lm": None, "cls_g": "1勝", "pfin": "1", "prev": True, "ok": True, "b1": True, "b2": False,
            "popg": "1-3", "win_ret": 0.0}
    spec = [  # (日付, 群, オッズの帯, 3着内, 見込み, 複勝の払戻)
        ("2021-01-05", "弱い", "<5", True, 0.6, 1.2), ("2021-01-05", "弱い", "5-9.9", False, 0.4, 0.0),
        ("2021-01-12", "弱い", "<5", False, 0.6, 0.0), ("2023-02-01", "弱い", "<5", True, 0.5, 1.1),
        ("2021-01-05", "強い", "<5", True, 0.6, 1.3), ("2021-01-12", "強い", "<5", True, 0.7, 1.1),
        ("2023-02-01", "強い", "5-9.9", True, 0.4, 2.0), ("2023-02-08", "強い", "5-9.9", False, 0.4, 0.0),
    ]
    rows = []
    for i, (d, lvl, ob, t3, e3, pr) in enumerate(spec):
        rows.append({**base, "date": d, "year": d[:4], "race": i, "lvl": lvl, "oband": ob, "top3": t3, "exp3": e3, "place_ret": pr})
    return rows


def test_compare_and_banded_hand():
    rows = _rep_rows()
    rep = q.Report(rows, p.Boot2([x["date"] for x in rows]))
    b1 = rep.b["b1"]
    c = rep.compare(b1 & rep.eq("lvl", "弱い"), b1 & rep.eq("lvl", "強い"), {"study": "本1", "cut": "主", "group": "全体", "expect": -1})
    ex = lambda g: [float(x["top3"]) - x["exp3"] for x in rows if x["lvl"] == g]  # noqa: E731
    assert c["n"] == [4, 4]
    assert c["diff"]["top3_pt"]["v"] == pytest.approx((np.mean(ex("弱い")) - np.mean(ex("強い"))) * 100, abs=1e-3)
    # 帯をそろえた差: <5 は 弱い 3・強い 2、5-9.9 は 弱い 1・強い 2(重み 5 と 3)
    w5 = np.mean([0.4, -0.6, 0.5]) - np.mean([0.4, 0.3])
    w9 = np.mean([-0.4]) - np.mean([0.6, -0.4])
    assert c["banded"]["top3_pt"]["v"] == pytest.approx((5 * w5 + 3 * w9) / 8 * 100, abs=1e-3)
    # 前後半(2021 / 2023)
    h1 = np.mean([0.4, -0.4, -0.6]) - np.mean([0.4, 0.3])
    h2 = np.mean([0.5]) - np.mean([0.6, -0.4])
    assert c["halves"]["top3_pt"] == [pytest.approx(h1 * 100, abs=1e-3), pytest.approx(h2 * 100, abs=1e-3)]
    assert rep.n_cells == 1


def test_counts_body_and_html():
    rows = [{"race": 0, "popg": "1-3", "prev": True, "gap": "<35", "K": 4}, {"race": 0, "popg": "4-7", "prev": True, "gap": "35-84", "K": 7},
            {"race": 1, "popg": "8+", "prev": False, "gap": None, "K": 0}]
    b = q.counts_body(rows)
    assert b["eval_rows"] == 3 and b["eval_races"] == 2 and b["with_prev"] == 2 and b["measurable"] == 1
    assert b["k_band"]["<35"]["0-4"] == 1 and b["k_band"]["35-84"]["5-9"] == 1 and b["measurable_by_pop"] == {"1-3": 0, "4-7": 1, "8+": 0}
    rows = _rep_rows()
    rep = q.Report(rows, p.Boot2([x["date"] for x in rows])).report()
    html = q.build_html({"report": rep, "made_at": "2026-11-09T19:00:00+09:00", "head": "abc"})
    assert "前走の相手のその後" in html and "本1 1〜3 番人気・前走 1 着" in html and html.endswith("</html>")
