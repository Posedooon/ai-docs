"""騎手補正(phase25 A)のテスト。確率はテスト専用の合成値。"""

import pytest

from keiba_ai.jockey_adj import K_MAX, apply_jockey_adj, boost
from keiba_ai.probabilities import compute_finish_probabilities, validate_finish_probabilities


def _fp(n=10):
    raw = {f"h{i}": float(n - i + 1) for i in range(1, n + 1)}
    s = sum(raw.values())
    return compute_finish_probabilities({k: v / s for k, v in raw.items()}, 1.1, 1.2)


def test_boost_reaches_delta_and_keeps_consistency():
    fp = _fp()
    after, k, capped = boost(fp, "h3", "top3", 0.033)
    assert not capped and 1 < k < K_MAX
    assert after.top3["h3"] == pytest.approx(fp.top3["h3"] + 0.033, abs=1e-6)
    assert sum(after.win.values()) == pytest.approx(1.0)
    validate_finish_probabilities(after)
    ratio = {h: after.win[h] / fp.win[h] for h in fp.win if h != "h3"}
    assert max(ratio.values()) == pytest.approx(min(ratio.values()))  # 他の馬は比例して縮む


def test_boost_cap():
    fp = _fp()
    after, k, capped = boost(fp, "h10", "win", 0.5)
    assert capped and k == pytest.approx(K_MAX) and after.win["h10"] == pytest.approx(fp.win["h10"] * K_MAX)


def test_rules_apply_only_to_targets():
    fp = _fp()
    jockeys = {h: None for h in fp.win} | {"h2": "01122", "h5": "01102", "h1": "01174"}
    pop = {f"h{i}": i for i in range(1, 11)}
    race = {"surface": "ダート", "track_code": "05", "race_name": "3歳以上1勝クラス"}
    out = apply_jockey_adj(fp, race, jockeys, pop, {h: f"馬{h}" for h in fp.win})
    assert [x["rule"] for x in out["applied"]] == ["R1"]  # 三浦・ダート・2番人気だけ(新馬でない、東京)
    assert out["applied"][0]["after"] == pytest.approx(out["applied"][0]["before"] + 0.033, abs=1e-6)
    out2 = apply_jockey_adj(fp, {"surface": "芝", "track_code": "08", "race_name": "2歳新馬"}, jockeys, pop)
    assert {x["rule"] for x in out2["applied"]} == {"R2", "R3"}
    assert apply_jockey_adj(fp, {"surface": "芝", "track_code": "05", "race_name": "x"}, jockeys, pop) is None


def test_missing_popularity_skips_popularity_rules():
    fp = _fp()
    jockeys = {h: None for h in fp.win} | {"h2": "01122"}
    out = apply_jockey_adj(fp, {"surface": "ダート", "track_code": "05"}, jockeys, {"h2": 2})  # 全頭そろっていない
    assert not out["applied"] and out["skipped"][0]["reason"] == "人気を確認できない"
    assert apply_jockey_adj(None, {}, {}, None) is None
