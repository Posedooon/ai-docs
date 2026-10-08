"""連系の買い目B(phase21)のテスト。確率はテスト専用の合成値。"""

import pytest

from keiba_ai.plan_b import build_plan_b, combo_probability, ranking
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.recommend import Bet, build_plan_a, plan_hit_probability


def _fp(n=8):
    raw = {f"h{i}": float(n - i + 1) for i in range(1, n + 1)}
    s = sum(raw.values())
    return compute_finish_probabilities({k: v / s for k, v in raw.items()}, 1.1, 1.2)


def _form(plan, bt, form):
    return next(f for f in plan["forms"] if f["type"] == bt and f["form"] == form)


def test_points_and_shapes():
    fp = _fp()
    plan = build_plan_b(fp)
    s = ranking(fp)
    assert plan["version"] == "plan_b_v1" and plan["honmei"] == s[0]
    expected = {("馬連", "box"): 6, ("馬単", "box"): 6, ("3連複", "box"): 4, ("3連単", "box"): 6,
                ("馬連", "nagashi"): 4, ("馬単", "nagashi"): 4, ("3連複", "nagashi"): 6, ("3連単", "nagashi"): 12}
    for (bt, form), n in expected.items():
        f = _form(plan, bt, form)
        combos = [tuple(b["horses"]) for b in f["bets"]]
        assert len(combos) == n == len(set(combos))
        if form == "nagashi":
            assert all(s[0] in c for c in combos)  # 流しは全点に本命
        else:
            assert {h for c in combos for h in c} == set(s[:len({h for c in combos for h in c})])  # ボックスは上位(本命を含む)
    assert all(b["horses"][0] == s[0] for b in _form(plan, "3連単", "nagashi")["bets"])  # 1着固定
    assert all(b["horses"][0] == s[0] for b in _form(plan, "馬単", "nagashi")["bets"])
    for bt in ("馬連", "馬単", "3連複", "3連単"):
        ps = [b["p"] for b in _form(plan, bt, "top")["bets"]]
        assert len(ps) == 5 and ps == sorted(ps, reverse=True)


def test_hit_probability_matches_exact_and_plan_a_trio():
    fp = _fp()
    plan = build_plan_b(fp)
    for f in plan["forms"]:
        bets = [Bet(f["type"], tuple(b["horses"]), b["p"]) for b in f["bets"]]
        assert f["hit_probability"] == pytest.approx(plan_hit_probability(bets, fp.win, fp))
        assert f["hit_probability"] == pytest.approx(sum(b["p"] for b in f["bets"]))  # 排反
        for b in f["bets"]:
            assert b["p"] == pytest.approx(plan_hit_probability([Bet(f["type"], tuple(b["horses"]), 0)], fp.win, fp))
    a_trio = build_plan_a(fp, disabled_rules=("exacta", "quinella", "place_wide"))
    if a_trio.rule_key == "trio":
        assert {frozenset(b.horses) for b in a_trio.bets} == {frozenset(b["horses"]) for b in _form(plan, "3連複", "nagashi")["bets"]}


def test_small_fields_do_not_crash():
    plan = build_plan_b(_fp(3))
    assert len(_form(plan, "3連複", "box")["bets"]) == 1 and len(_form(plan, "3連単", "nagashi")["bets"]) == 2  # 組める分だけ
    two = build_plan_b(_fp(2))
    assert not _form(two, "3連単", "box")["available"] and _form(two, "3連単", "box")["hit_probability"] is None
    assert _form(two, "馬連", "box")["hit_probability"] == pytest.approx(1.0)
    assert build_plan_b(None) is None


def test_combo_probability_quinella_is_sum_of_orders():
    fp = _fp()
    assert combo_probability(fp, "馬連", ("h1", "h2")) == pytest.approx(
        combo_probability(fp, "馬単", ("h1", "h2")) + combo_probability(fp, "馬単", ("h2", "h1")))
