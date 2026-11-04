"""phase211 v1.2 モデルの印の流しと割安の相手(scripts/phase211_model_nagashi.py)。合成のデータだけ。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase211_model_nagashi as pn  # noqa: E402


def _runners(t3: dict[int, float | None], win: dict[int, float | None] | None = None, R: dict[int, dict] | None = None) -> list[dict]:
    win, R = win or {}, R or {}
    return [{"num": n, "hid": f"h{n}", "odds": 2.0 + n, "fin": n, "p_top3": p, "p_win": win.get(n), "R": R.get(n, {}),
             "R_sum": sum(1 for v in R.get(n, {}).values() if v)} for n, p in t3.items()]


def test_marks_order_and_missing():
    assert pn.marks(_runners({1: 0.8, 2: 0.3, 3: 0.5, 4: 0.5, 5: 0.1})) == [1, 3, 4, 2, 5]
    assert pn.marks(_runners({1: 0.8, 2: None})) is None


def test_nagashi_and_forms():
    assert pn.nagashi(3, [1, 4, 5]) == [("ワイド", (3, 1)), ("ワイド", (3, 4)), ("ワイド", (3, 5))]
    pts = pn.forms_for([1, 2, 3, 4, 5, 6], [1, 4, 2, 6, 3], [4, 2, 6, 3], [5, 3])
    assert pts["W2_345"] == [("ワイド", (2, 3)), ("ワイド", (2, 4)), ("ワイド", (2, 5))]
    assert pts["N2_345"] == [("ワイド", (4, 2)), ("ワイド", (4, 6)), ("ワイド", (4, 3))]  # ○ = 4 軸 → ▲2・△6・☆3
    assert pts["N2_345x"] == pts["N2_345"]  # ◎ が市場の 1 番人気なら同じ
    assert pts["V23"] == [("ワイド", (5, 3))]
    assert set(pn.forms_for([1, 2, 3, 4, 5], None, None, None)) == {"W2_345", "W23"}


def test_value_order_uses_market_2_to_8():
    order = list(range(1, 11))
    q = {n: 0.1 for n in order}
    win = {n: 0.1 for n in order}
    win.update({9: 0.9, 4: 0.3, 6: 0.2})  # 9 は市場の 9 番人気なので候補の外
    rs = _runners({n: 0.1 for n in order}, win)
    assert pn.value_order(rs, order, q)[:2] == [4, 6]
    win[3] = None
    assert pn.value_order(_runners({n: 0.1 for n in order}, win), order, q) is None


def test_tally_groups_diffs_and_honmei():
    s = {"rid": "r1", "date": "2026-02-01",
         "runners": _runners({1: 0.9, 2: 0.4, 3: 0.5, 4: 0.6, 5: 0.2}, {1: 0.5, 2: 0.1, 3: 0.12, 4: 0.2, 5: 0.08}, {1: {"R1": True, "R4": True}})}
    pay = {"ワイド": {"1-2": 150, "1-4": 200, "2-4": 700}}
    t = pn.Tally("nar")
    t.add(s, [1, 2, 3, 4, 5], {1: 1.3, 2: 5.0, 3: 7.0, 4: 9.0, 5: 30.0}, pay, {1, 2, 3, 4, 5})
    out = t.out()
    assert {"standout", "standout_model", "R>=2 yes", "R>=3 no"} <= set(out["groups"])
    # 印 = [1, 4, 3, 2, 5] → ○ 4 軸 → 3・2・5: 2-4 だけ当たり 700 / 300
    assert out["groups"]["standout_model"]["N2_345"]["roi"] == pytest.approx(700 / 300, abs=1e-4)  # 回収率は小数 4 桁
    assert out["groups"]["standout_model"]["W2_345"]["roi"] == pytest.approx(700 / 300, abs=1e-4)  # 2 軸 → 3・4・5 も 2-4 だけ
    assert out["honmei_is_market_fav"] == {"races": 1, "share": 1.0}
    t.add(s, [1, 2, 3, 4, 5], {1: 2.0, 2: 5.0, 3: 7.0, 4: 9.0, 5: 30.0}, pay, {1, 2, 3, 4, 5})  # 地方で 2.0 倍は抜けていない
    assert t.out()["counts"]["standout"] == 1
