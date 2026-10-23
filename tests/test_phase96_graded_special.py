import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import graded_special as gs  # noqa: E402
import phase96_evaluate as ev  # noqa: E402

SIGNS = {"GJ+": "+", "GT-": "-", "Gcar-": "-"}


def test_adjust_amounts_and_cap():
    adj, why = gs.adjust(["GJ+"], SIGNS, True, ("有利", 1.0), "前")
    # +2 −3 +1.0×1.5 −0.7 = −0.2pt
    assert abs(adj - (0.02 - 0.03 + 0.015 - 0.007)) < 1e-9 and "前走逃げ勝ち−" in why and any("前で強め" in w for w in why)
    big, _ = gs.adjust(["GT-", "Gcar-"] * 3, SIGNS, True, ("不利", -2.0), "前")
    assert big == -0.08  # ±8pt で頭打ち
    no_m5, _ = gs.adjust([], SIGNS, False, ("有利", 1.0), "前", drop="M5")
    assert abs(no_m5 - (0.01 - 0.007)) < 1e-9


def test_special_order_and_marks():
    hs = [{"key": "a", "name": "A", "num": 1, "top3": 0.40, "cands": ["GT-"], "front_win": True, "bias": None, "pos": "前"},
          {"key": "b", "name": "B", "num": 2, "top3": 0.38, "cands": ["GJ+"], "front_win": False, "bias": None, "pos": "後"},
          {"key": "c", "name": "C", "num": 3, "top3": None}]
    rows = gs.special(hs, SIGNS)
    assert [x["key"] for x in rows] == ["b", "a"] and rows[0]["mark"] == "◎"  # A1 の確率が無い馬は並べない
    s = gs.section_html(rows, "a", html.escape, False, True)
    assert "重賞特化予想(試験)" in s and "A1 と違う" in s and "当日の偏りの記録が無い" in s


def test_front_set_and_bias():
    rep = [{"num": i, "corners": [i]} for i in range(1, 10)] + [{"num": 10, "no_position": True}]
    pos = gs.front_set(rep)
    assert pos[1] == "前" and pos[9] == "後" and 10 not in pos
    assert gs.bias_deltas({"b_day": 0.1, "horses_json": '[{"number": 3, "side": "有利", "delta_pt": 1.2}]', "excluded": None}) == {3: ("有利", 1.2)}
    assert gs.bias_deltas({"b_day": None}) == {} and gs.bias_deltas(None) == {}


def test_evaluate_shape():
    rows = [{"key": "a", "top3": 0.5, "sp": 0.55}, {"key": "b", "top3": 0.3, "sp": 0.28}]
    races = [{"rid": "r1", "fin": {"a": 1, "b": 5}, "versions": {v: rows for v in ("full", *gs.MATERIALS)}, "has_bias": True, "has_pos": True}]
    out = ev.evaluate(races)
    assert out["full"]["logloss_gain_x1000"] > 0 and out["full"]["top_top3_rate_special"] == 1.0 and out["M3"]["races"] == 1
