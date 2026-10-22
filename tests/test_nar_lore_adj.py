"""地方の経験則の補正(H044、phase84 7 章)のテスト。合成データ、DB を使わない。"""
import json

import pytest

from keiba_ai import nar_lore_adj as la

RULE = {"id": "H044", "label": "転入・シルバーステート産駒", "sire": "シルバーステート", "require_jra_before": True, "d_top3": -0.02}
INFO = {"シルバーステート": {"ss1": "2022-05-01", "ss2": "2026-11-01"}}


def _h(n, hid, win, top2, top3, **kw):
    return {"horse_number": n, "horse_id": hid, "win": win, "top2": top2, "top3": top3, "scratched": False, "top3_max": False, **kw}


def test_load_rules_by_date(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"versions": [{"from": "2026-10-23", "rules": [RULE]}]}), encoding="utf-8")
    assert la.load_rules("2026-10-22", p) == [] and la.load_rules("2026-10-23", p) == [RULE]
    assert la.load_rules("2026-10-23", tmp_path / "none.json") == []


def test_apply_reduces_top3_and_scales_win_keeps_order():
    hs = [_h(1, "ss1", 0.20, 0.33, 0.45, top3_max=True), _h(2, "x", 0.18, 0.30, 0.44), _h(3, "ss2", 0.1, 0.2, 0.3)]
    out = la.apply(hs, "2026-10-25", [RULE], INFO)
    a = out[0]
    assert a["top3"] == pytest.approx(0.43) and a["top3_pre_adj"] == 0.45
    assert a["win"] == pytest.approx(0.20 * 0.43 / 0.45) and a["top2"] == pytest.approx(0.33 * 0.43 / 0.45)
    assert a["win"] <= a["top2"] <= a["top3"] and a["lore_adj"][0]["id"] == "H044"
    assert "lore_adj" not in out[2]  # 中央の初出走がレースより後 → 転入馬ではない
    assert out[1]["top3_max"] and not out[0]["top3_max"]  # ◎を選び直す(0.43 < 0.44)
    assert hs[0]["top3"] == 0.45 and hs[0]["top3_max"]  # 元の行は変えない


def test_apply_no_rules_or_no_hit_returns_same_object():
    hs = [_h(1, "x", 0.2, 0.3, 0.4)]
    assert la.apply(hs, "2026-10-25", [], INFO) is hs
    assert la.apply(hs, "2026-10-25", [RULE], INFO) is hs


def test_apply_floor_and_scratched():
    hs = [_h(1, "ss1", 0.005, 0.01, 0.015), _h(2, "ss1", 0.1, 0.2, 0.3, scratched=True)]
    out = la.apply(hs, "2026-10-25", [RULE], INFO)
    assert out[0]["top3"] == la.T3_MIN and out[0]["win"] <= out[0]["top3"]
    assert "lore_adj" not in out[1]
