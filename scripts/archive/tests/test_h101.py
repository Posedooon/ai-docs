"""phase138(H101)のテスト。手で作ったデータだけ(成績・実データを読まない)。"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import h101_training_open_explore as m  # noqa: E402


def rec(d, kind, ce, f4, l1=12.0, l21=12.5, co=None, t="0600", z=0.0):
    return (d, t, kind, ce, co, f4, l1, l21, z)


def test_bin_label_edges():
    e = [50.0, 52.0, 54.0]
    assert m.bin_label(49.9, e) == "<50"
    assert m.bin_label(50.0, e) == "50-52"
    assert m.bin_label(51.99, e) == "50-52"
    assert m.bin_label(52.0, e) == "52-54"
    assert m.bin_label(54.0, e) == ">=54"


def test_edges_ignore_2024():
    rows = [{"year": "2022", "center": 1, "S_f4": 50 + i * 0.1} for i in range(100)]
    base = m.edges_from(rows)
    more = rows + [{"year": "2024", "center": 1, "S_f4": 40.0} for _ in range(500)]
    assert m.edges_from(more) == base
    e = base["S_f4_1"]
    assert e[0] == 50.0 and all(abs(b - a - 2.0) < 1e-9 for a, b in zip(e, e[1:]))
    assert e[-1] > 50 + 99 * 0.1 * 0.95


def test_features_fastest_and_acc():
    D = date(2022, 6, 12)
    recs = [rec("2022-06-01", "S", 1, 51.0), rec("2022-06-08", "S", 1, 52.5), rec("2022-06-09", "S", 1, 50.8, l1=12.4, l21=12.2),
            rec("2022-06-09", "W", 1, 52.0, co="CW-R", l1=11.5, l21=11.9), rec("2022-06-12", "S", 1, 49.0)]
    f = m.features(recs, D, {1: "CW-R"})
    assert f["S_f4"] == 50.8 and f["S_acc"] == 0          # D 当日の 49.0 は含めない
    assert f["W_f4"] == 52.0 and f["W_acc"] == 1
    assert f["n_wk1"] == 3 and f["wk2"] == 1 and f["kind"] == "両方"


def test_features_null_periods():
    # 美浦の坂路の無い期間(2023-05-29〜09-27)にかかる → 坂路の特徴は無い
    D = date(2023, 7, 10)
    f = m.features([rec("2023-07-05", "S", 0, 52.0)], D, {0: "W-R"})
    assert "S_f4" not in f and "n_wk1" not in f
    # ウッドの始まり(栗東 2021-12-07)より前 → ウッドの特徴は無い
    f2 = m.features([rec("2021-11-01", "S", 1, 52.0), rec("2021-11-25", "W", 1, 53.0, co="CW-R")], date(2021, 11, 28), {1: "CW-R"})
    assert "W_f4" not in f2 and f2["S_f4"] is None


def test_wood_other_course_excluded():
    D = date(2022, 6, 12)
    f = m.features([rec("2022-06-08", "W", 1, 50.0, co="DP-R"), rec("2022-06-01", "S", 1, 52.0)], D, {1: "CW-R"})
    assert f["W_f4"] is None and f["W_other_only"] == 1


def test_never_reads_after_2024():
    with pytest.raises(RuntimeError):
        m.load_training(last="2025-01-01")
    with pytest.raises(RuntimeError):
        m.rows_of("2025-01-01")


def _cell(n, ex, lo, years):
    return {"n": n, "excess_pt": ex, "excess_ci95_pt": [lo, lo + 5], "by_year_pt": years}


def test_select_b_rule_and_user_limit():
    good = {"2021": (4.0, 60), "2022": (2.0, 60), "2023": (-1.0, 60)}
    a = {"cells": {"A": _cell(200, 4.0, 1.0, good), "B": _cell(200, 5.0, 2.0, good), "C": _cell(149, 9.0, 5.0, good),
                   "D": _cell(300, 3.5, 0.5, good), "E": _cell(300, 6.0, 3.0, {"2021": (9, 1), "2022": (-1, 1), "2023": (-1, 1)}),
                   "F": _cell(300, 3.2, -0.1, good), "参考z_x": _cell(900, 9.0, 8.0, good)}}
    got = m.select_b(a, [])
    assert [x["key"] for x in got] == ["B", "A", "D"]
    got2 = m.select_b(a, ["C", "E"])
    assert [x["how"] for x in got2][-2:] == ["結果を見てから選んだ(ユーザー)"] * 2
    with pytest.raises(RuntimeError):
        m.select_b(a, ["C", "E", "F"])
    with pytest.raises(RuntimeError):
        m.select_b(a, ["無い"])


def test_stage_c_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "OUT_DIR", tmp_path)
    (tmp_path / "c.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="1 回だけ"):
        m.run_c()
    (tmp_path / "c.json").unlink()
    with pytest.raises(RuntimeError, match="コミット"):
        m.run_c()                       # c_conditions.json が無い
    cp = tmp_path / "c_conditions.json"
    cp.write_text(json.dumps({"conditions": [{"key": "x"}]}), encoding="utf-8")
    monkeypatch.setattr(m, "committed_clean", lambda p: True)
    (tmp_path / "counts.json").write_text(json.dumps({"edges": {"S_f4_1": [50, 52]}, "main_course": {"1": "CW-R"}}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="境目"):
        m.run_c()                       # 境目を書いていない条件のファイル


def test_grade_from_prize():
    assert m.grade_of("2回 東京 6日目 サラ系３歳 オープン (国際) 定量 18頭 本賞金:13000,5200,3300,2000,1300万円") == "重賞"
    assert m.grade_of("サラ系４歳以上 オープン 本賞金:3000,1200万円") == "重賞"
    assert m.grade_of("サラ系４歳以上 オープン 本賞金:2600,1000,650万円") == "OP・L"
    assert m.grade_of(None) == "不明"


def test_match_layer():
    edges = {"S_f4_1": [50.0, 52.0, 54.0]}
    rw = {"center": 1, "S_f4": 51.0, "surface": "芝"}
    assert m.match(rw, {"key": "坂路4F|栗東|50-52"}, edges)
    assert m.match(rw, {"key": "坂路4F|栗東|50-52", "layer": "芝ダ", "value": "芝"}, edges)
    assert not m.match(rw, {"key": "坂路4F|栗東|50-52", "layer": "芝ダ", "value": "ダート"}, edges)
