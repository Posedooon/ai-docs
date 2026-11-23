"""phase325 本題の道具(設計 reports/phase325_wind_design.md 7.3 のテスト 6 本)。作り物のデータだけで回る。"""

from __future__ import annotations

import sqlite3

import numpy as np
import pytest

import phase325_wind_main as m

LINES = {"H": 3.0, "L": 2.0, "M1": 2.0, "H_gust": 6.0}


def test_material_excludes_same_day_run():
    """1. 前に行きそうな馬の材料に当日の走を入れるように変えたら落ちる(7 章のテスト 4)。5 年より前の走も入れない。"""
    past = {"h": (["2009-05-01", "2015-04-01", "2015-05-02"], [0.9, 0.2, 0.8])}
    assert m.material(past, "h", "2015-05-02") == pytest.approx(0.2)


def test_load_attrs_keeps_w_window_ends(tmp_path):
    """2. 評価のレースの W の端(2014-06-07・2019-12-28)を 1 日ずらして、端の外の日を読むように変えたら落ちる。"""
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("create table races (race_id, date, track_code, distance_m)")
    c.execute("create table races_jv (race_id, type_code, cond_code, grade_code, turf_cond, dirt_cond, kai, post_time, "
              "n_runners, holdout)")
    for i, d in enumerate(["2014-06-06", "2014-06-07", "2019-12-28", "2019-12-29"]):
        rid = f"{d[:4]}0501{i:02d}01"
        c.execute("insert into races values (?, ?, '05', 1600)", (rid, d))
        c.execute("insert into races_jv values (?, '13', '005', '', '1', '1', 1, '15:40', 14, 0)", (rid,))
    c.commit()
    c.close()
    assert sorted(a["date"] for a in m.load_attrs(db).values()) == ["2014-06-07", "2019-12-28"]


def _row(cell, h, speed, date, venue="05"):
    return {"cell_kai": cell, "cell_season": cell, "h": h, "c": 0.0, "speed": speed, "date": date, "venue": venue, "h_gust": None}


def test_q_uses_cells_with_both_sides_weighted_by_strong_side():
    """3. 強い風の側だけのマスは Q に入らず、重みは強い風の側の頭数。重みを弱い風の側にしたら落ちる。"""
    rows = [_row("A", 4.0, 5.0, "2015-05-02"), _row("A", 4.0, 5.0, "2015-05-03"), _row("A", 0.0, 1.0, "2015-05-04"),
            _row("A", 0.0, 1.0, "2015-05-05"), _row("A", 0.0, 1.0, "2015-05-06"),  # A: 強 2・弱 3
            _row("B", 4.0, 5.0, "2015-06-02"), _row("B", 0.0, 1.0, "2015-06-03"),  # B: 強 1・弱 1
            _row("C", 4.0, 5.0, "2015-07-02")]  # C: 強い側だけ(入らない)
    resid = np.array([0.3, 0.3, 0.0, 0.0, 0.0, -0.3, 0.0, 9.0])
    qi = m.QInput(rows, "head", LINES, "kai")
    # 強い側の重み: A 2・B 1 → (2 × 0.3 + 1 × (−0.3)) ÷ 3 = 0.1 → 10 pt(弱い側の重み 3・1 なら (0.9 − 0.3) ÷ 4 = 15 pt)
    assert m.q_stat(qi, resid, n_boot=0)["v"] == pytest.approx(10.0)
    assert m.retention(qi) == pytest.approx(3 / 4)


def test_overall_rules_order_and_conditions():
    """4. 読みの決まり(7.1 の 3 の 1〜5)の順と条件を変えたら落ちる。当て馬が判定できないなら札に進まず、閉じるのは門の重みが足りるときだけ。"""
    ok = {"head": True, "tail": True}
    assert m.overall(m.SIG[0], m.NONE_, m.SIG[1], ok)["rule"] == 1
    assert m.overall(m.SIG[1], m.SIG[1], m.NONE_, ok)["rule"] == 2
    assert m.overall(m.SIG[0], m.NONE_, m.NONE_, ok)["rule"] == 3
    assert m.overall(m.SIG[0], m.NONE_, m.UNDET, ok)["rule"] == 5
    assert m.overall(m.NONE_, m.NONE_, m.UNDET, ok)["rule"] == 4
    assert m.overall(m.NONE_, m.NONE_, m.NONE_, {"head": True, "tail": False})["rule"] == 5


def test_choose_cells_switches_once():
    """5. 残る割合が 50% 未満なら季節に 1 回だけ替え、替えた後も未満なら止める。替えずに進む・2 回替えるように変えたら落ちる。"""
    assert m.choose_cells({"kai": {"head": 0.6, "tail": 0.5}, "season": {"head": 0.9, "tail": 0.9}})["cell"] == "kai"
    sw = m.choose_cells({"kai": {"head": 0.6, "tail": 0.4}, "season": {"head": 0.7, "tail": 0.6}})
    assert sw["cell"] == "season" and sw["stop"] is None
    st = m.choose_cells({"kai": {"head": 0.3, "tail": 0.4}, "season": {"head": 0.45, "tail": 0.6}})
    assert st["cell"] == "season" and st["stop"]


def test_run_stops_without_start_line_or_with_output(tmp_path, monkeypatch):
    """6. run は出力か .partial があるか、台帳にこの道具の開始の行が無ければ止まる。守りを外したら落ちる。"""
    out, part = tmp_path / "run.json", tmp_path / "run.json.partial"
    monkeypatch.setattr(m, "OUT", out)
    monkeypatch.setattr(m, "PARTIAL", part)
    for p in (out, part):
        p.write_text("{}", encoding="utf-8")
        with pytest.raises(SystemExit, match="1 回だけ"):
            m.run_main()
        p.unlink()
    ledger = tmp_path / "ledger.md"
    ledger.write_text("| 2026-11-23 | 記述 | **phase325 主の run の開始の行**(道具 000000000000…) |\n", encoding="utf-8")
    monkeypatch.setattr(m, "LEDGER", ledger)
    monkeypatch.setattr(m, "code_guard", lambda: ("abcdef123456" + "0" * 52, {}))
    with pytest.raises(SystemExit, match="開始の行"):
        m.run_main()
