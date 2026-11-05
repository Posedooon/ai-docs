"""phase220 消し候補 × 騎手の重なり(scripts/phase220_fade_jockey_cross.py)。群の分け方・量 2 の組・騎手の選び(前半だけ)。"""
from __future__ import annotations

import phase220_fade_jockey_cross as p


def test_group_of():
    assert p.group_of(2, -1) == "both"
    assert p.group_of(3, None) == "fade_only"
    assert p.group_of(1, -1) == "minus_only"
    assert p.group_of(0, 1) == "neither"
    assert p.group_of(2, 1) == "fade_only"  # + 騎手は重なりに数えない


def _runner(num, pop, r_sum, place=None, top3=0, exp3=0.3):
    return {"num": num, "pop": pop, "R_sum": r_sum, "add": None, "place_ret": place, "top3": top3, "exp3": exp3}


def test_race_quantities():
    s = {"rid": "r1", "date": "2025-05-01",
         "runners": [_runner(1, 1, 2, 1.0), _runner(2, 2, 0, 1.5), _runner(3, 3, 0, None), _runner(4, 4, 0, 3.0), _runner(5, 5, 1, 2.0)],
         "pays": {("ワイド", "2-3"): 300, ("ワイド", "2-4"): 500}, "have": {"ワイド", "複勝"}}
    signs = {("r1", 1): -1, ("r1", 4): 1, ("r1", 2): 1}
    rq = p.race_quantities(s, lambda rid, num: signs.get((rid, num)))
    assert rq["class"] == "both"
    assert rq["a"] == [(1.0, 1.5)]  # 3 番人気は複勝の払戻が無いので外す
    assert sorted(rq["b"]) == [(1.0, 1.5), (1.0, 3.0)]  # + 騎手 = 2 番人気と 4 番人気
    assert rq["c"] == [(1.0, 3.0)]
    assert rq["d"] == [(1.0, 5.0), (1.0, 0.0)]  # 4 番人気 × 2・3 番人気(2 番人気の + 騎手は除く)


def test_race_quantities_no_wide_and_no_fav():
    s = {"rid": "r2", "date": "2025-05-01", "runners": [_runner(1, 1, 0, 1.0), _runner(2, 2, 0, 1.2)], "pays": {}, "have": {"複勝"}}
    rq = p.race_quantities(s, lambda rid, num: None)
    assert rq["class"] == "neither" and rq["c"] == [] and rq["d"] == []
    assert p.race_quantities({"rid": "r3", "date": "x", "runners": [_runner(1, 2, 0)], "pays": {}, "have": set()}, lambda r, n: None) is None


def test_select_jockeys_uses_first_half_only():
    cells = [{"track": "金沢", "jid": "a", "first": {"n": 400, "ex_top3": 0.05, "se_top3": 0.02}, "second": {"n": 400, "ex_top3": -0.05}},
             {"track": "金沢", "jid": "b", "first": {"n": 400, "ex_top3": -0.05, "se_top3": 0.02}, "second": None},
             {"track": "金沢", "jid": "c", "first": {"n": 100, "ex_top3": 0.2, "se_top3": 0.02}, "second": None},  # 前半 150 未満
             {"track": "金沢", "jid": "d", "first": {"n": 400, "ex_top3": 0.0, "se_top3": 0.02}, "second": None}]
    out = p.select_jockeys(cells)
    assert out == {("46", "a"): 1, ("46", "b"): -1}
