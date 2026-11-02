"""phase41 H003 を前走の中身で説明できるかの部品のテスト(合成データ)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import h003_content_check as hc  # noqa: E402


def test_margin_and_class():
    assert hc.margin_lengths("クビ") == 0.2 and hc.margin_lengths("1/2") == 0.5 and hc.margin_lengths("1.1/2") == 1.5
    assert hc.margin_lengths("3/4") == 0.75 and hc.margin_lengths("2") == 2.0 and hc.margin_lengths("大差") == 10.0
    assert hc.margin_lengths(None) is None and hc.margin_lengths("同着") == 0.0
    assert hc.class_of("3歳以上1勝クラス") == "1勝" and hc.class_of(None, "2歳新馬") == "新馬" and hc.class_of("オープン") == "オープン"


def _e(hid, fin, time=72.0, f3=36.0, po="1-1", odds=3.0, mg=None):
    return {"horse_id": hid, "finish": fin, "time": time, "f3": f3, "passing": po, "win_odds": odds, "margin": mg}


RACE = {"race_id": "r", "date": "2024-05-01", "track": "05", "surface": "ダート", "distance": 1400, "condition": "良",
        "conditions": "1勝クラス", "name": None}


def test_race_facts_self_excluded_and_winner_margin():
    ents = [_e("a", 1, po="1-1"), _e("b", 2, po="2-2", mg="1/2"), _e("c", 3, po="5-5", mg="クビ"), _e("d", 4, po="3-3"), _e("e", 5, po="4-4")]
    f = hc.race_facts(RACE, ents, {})
    assert f["a"]["F1"] == 0.5 and f["b"]["F1"] is None  # 勝ち馬は2着の着差
    # 本人を除いた前残り: 本人(a)の4角の位置を変えても a の F4 は変わらない
    ents2 = [dict(x) for x in ents]
    ents2[0]["passing"] = "5-5"
    assert hc.race_facts(RACE, ents2, {})["a"]["F4"] == pytest.approx(f["a"]["F4"])
    # 1着の同着は差 0
    tie = [_e("a", 1), _e("b", 1, mg="同着"), _e("c", 3), _e("d", 4)]
    assert hc.race_facts(RACE, tie, {})["a"]["F1"] == 0.0
    # 相手の強さは本人を除いて正規化(本人のオッズを変えても変わらない)
    ents3 = [dict(x) for x in ents]
    ents3[0]["win_odds"] = 1.5
    assert hc.race_facts(RACE, ents3, {})["a"]["F6"] == pytest.approx(f["a"]["F6"])


def test_timebase_uses_only_earlier_days():
    tb = hc.TimeBase()
    snap0 = tb.snapshot()
    assert snap0 == {}
    tb.add(RACE, [_e(f"h{i}", i + 1, time=70.0 + i * 0.1) for i in range(40)])
    s = tb.snapshot()
    k = ("05", "ダート", 1400, "良")
    assert s[k][0] == 40 and s[k][1] == pytest.approx(71.95)
    f = hc.race_facts(RACE, [_e("x", 1, time=71.0), _e("y", 2, time=72.0, mg="1")], s)
    assert f["x"]["F3"] > 0 > f["y"]["F3"]  # 速いほどプラス


def _rows(rng, n, corr):
    rows = []
    for i in range(n):
        flag = rng.random() < 0.3
        f1 = rng.normal() + (corr * -1.0 if flag else 0.0)
        exp3 = 0.3
        rows.append({"date": f"2024-{1 + i % 12:02d}-{1 + i % 28:02d}", "horse_id": f"h{i}", "flag": flag, "exp3": exp3,
                     "pop_band": 0, "prev_class": "1勝", "cur_class": "2勝", "head_band": 1,
                     "F1": f1, "F2": rng.random(), "F3": rng.normal(), "F4": rng.normal(), "F6": rng.random()})
    return rows


def test_delta_beta_synthetic():
    rng = np.random.default_rng(0)
    rows = _rows(rng, 6000, corr=1.0)
    edges = hc.quintile_edges(rows)
    dec = np.linspace(0.1, 0.9, 9)
    # (b) e が F1 だけで決まり、flag は F1 を通してだけ e と関係する → Δβ ≈ β_A
    y = np.array([0.05 * r["F1"] for r in rows]) + rng.normal(0, 0.3, len(rows))
    r = hc.delta_beta(rows, y, edges, dec, None, 0, linear=True)
    assert r["beta_A"] < -0.03 and r["delta"] == pytest.approx(r["beta_A"], abs=0.015)
    # (a) F が flag と無関係なら Δβ ≈ 0
    rows2 = _rows(np.random.default_rng(1), 6000, corr=0.0)
    y2 = np.array([-0.04 * r["flag"] for r in rows2]) + np.random.default_rng(2).normal(0, 0.3, 6000)
    r2 = hc.delta_beta(rows2, y2, hc.quintile_edges(rows2), dec, None, 0)
    assert abs(r2["delta"]) < 0.01 and r2["beta_A"] < -0.02


def test_class_of_fixed_fullwidth():
    assert hc.class_of_fixed("サラ系３歳以上 ２勝クラス", "茨城新聞杯") == "2勝"
    assert hc.class_of_fixed("サラ系４歳以上 1600万下", None) == "3勝"
    assert hc.class_of_fixed("サラ系２歳 新馬", None) == "新馬"
    assert hc._class_of_original("サラ系３歳以上 ２勝クラス", "茨城新聞杯") == "オープン"  # 元の判定の誤り(記録)
