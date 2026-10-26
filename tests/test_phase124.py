"""phase124 逃げ候補の数と荒れ方(純粋な関数だけ。DB は読まない)。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase124_front_count_upset as m  # noqa: E402


def _runners(n, tops=(), fronts=None):
    fronts = fronts or {}
    return [{"num": i + 1, "odds": float(i + 2), "exp3": 0.3, "top3": (i + 1) in tops, "front": fronts.get(i + 1)} for i in range(n)]


def test_battle_bands():
    assert [m.battle(k) for k in range(5)] == ["few", "few", None, "many", "many"]
    assert [m.heads_band(k) for k in (10, 11, 14, 15)] == ["<=10", "11-14", "11-14", "15+"]


def test_race_record_favs_and_skip():
    assert m.race_record("r", "2024-01-01", _runners(5), 0, None, False) is None  # 5 頭以下は外す
    r = m.race_record("r", "2024-01-01", _runners(8, tops=(1, 5, 6), fronts={1: True, 2: False}), 3, 12000, True)
    # 人気はオッズの昇順 = 馬番 1, 2, 3。3着内は 1 番人気だけ
    assert r["grp"] == "many" and r["heads"] == 8
    assert r["f"] == pytest.approx(((1 - 0.3) + (0 - 0.3) + (0 - 0.3)) / 3)
    assert r["fav1_top3"] is True and r["fav1_e"] == pytest.approx(0.7)
    assert [x["front"] for x in r["favs"]] == [True, False, None]
    assert r["pay3"] == 12000
    assert m.race_record("r", "2024-01-01", _runners(8), 0, 5000, False)["pay3"] is None  # 3連複の記録が無い


def test_race_record_tie_odds_by_number():
    rs = _runners(6)
    rs[3]["odds"] = rs[0]["odds"]  # 馬番 1 と 4 が同じオッズ → 馬番の小さい 1 が上
    r = m.race_record("r", "2024-01-01", rs, 0, None, False)
    assert len(r["favs"]) == 3


def test_strat_diff_removes_heads_confounding():
    # 頭数ごとの平均は many・few で同じ、頭数の分布だけ違う → D = 0
    rows = []
    for i in range(40):
        d = f"2024-01-{i % 20 + 1:02d}"
        rows += [(d, "many", 16, -0.1), (d, "many", 16, -0.1), (d, "many", 8, 0.1)]
        rows += [(d, "few", 16, -0.1), (d, "few", 8, 0.1), (d, "few", 8, 0.1), (d, "few", 8, 0.1)]
    out = m.strat_diff(rows, np.random.default_rng(0), 200)
    assert out["diff"] == pytest.approx(0.0, abs=1e-12)
    assert out["ci95"][0] <= 0 <= out["ci95"][1]


def test_strat_diff_detects_shift_and_drops_unmatched_heads():
    rows = [(f"2024-02-{i % 20 + 1:02d}", "many", 12, -0.05) for i in range(50)]
    rows += [(f"2024-02-{i % 20 + 1:02d}", "few", 12, 0.0) for i in range(50)]
    rows += [("2024-02-01", "many", 18, 5.0)]  # 同じ頭数の few が無い → 外す
    out = m.strat_diff(rows, np.random.default_rng(0), 200)
    assert out["diff"] == pytest.approx(-0.05)
    assert out["dropped_many"] == 1 and out["n_many"] == 50


def test_fav_rows_strata_use_front_count():
    r = m.race_record("r", "2024-01-01", _runners(8, fronts={1: True, 2: True, 3: False}), 4, None, False)
    assert m.fav_rows([r], False) == [("2024-01-01", "many", (8, 2), pytest.approx(-0.3))]
    assert len(m.fav_rows([r], True)) == 2
    dist = m.fav_front_dist([r])
    assert dist["many"]["2"] == 1.0 and dist["few"]["0"] is None


def test_strat_diff_tuple_strata():
    rows = [("2024-03-01", "many", (10, 1), -0.2), ("2024-03-02", "few", (10, 1), 0.0), ("2024-03-02", "few", (10, 0), 9.0)]
    out = m.strat_diff(rows, np.random.default_rng(0), 50)
    assert out["diff"] == pytest.approx(-0.2)  # (10, 0) の few は many に無いので重み 0


def test_by_nfront_and_big_pay():
    recs = [m.race_record(f"r{k}", "2024-01-01", _runners(8, tops=(1,)), k, p, p is not None)
            for k, p in ((0, 500), (4, 20000), (5, None))]
    d = m.by_nfront(recs)
    assert d["0"]["pay3_big_share"] == 0.0 and d["4+"]["races"] == 2 and d["4+"]["pay3_missing"] == 1
    assert m.big_pay_rows(recs) == [("2024-01-01", "few", 8, 0.0), ("2024-01-01", "many", 8, 1.0)]


def test_run_refuses_when_output_exists(tmp_path, monkeypatch):
    out = tmp_path / "explore.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(m, "OUT", out)
    with pytest.raises(SystemExit):
        m.run()
