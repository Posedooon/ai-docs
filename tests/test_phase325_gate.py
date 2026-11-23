"""phase325 門の道具(設計 reports/phase325_wind_design.md 7.2 のテスト 6 本)。作り物のデータだけで回る。"""

from __future__ import annotations

import sqlite3

import pytest

import phase325_gate as g


def _make_db(path, dates):
    """races と races_jv だけの一時の DB(entries・オッズの表は作らない)。どのレースも東京のダート 1600m・1勝・良・15:40 発走。"""
    c = sqlite3.connect(path)
    c.execute("create table races (race_id, date, track_code, surface, distance_m)")
    c.execute("create table races_jv (race_id, type_code, cond_code, grade_code, turf_cond, dirt_cond, kai, post_time, last_3f, "
              "holdout)")
    for i, d in enumerate(dates):
        rid = f"{d[:4]}0501{i:02d}01"
        c.execute("insert into races values (?, ?, '05', 'ダート', 1600)", (rid, d))
        c.execute("insert into races_jv values (?, '13', '005', '', '1', '1', 1, '15:40', 36.0, 0)", (rid,))
    c.commit()
    c.close()


def test_head_wind_sign_uses_wind_from_direction():
    """1. 風向を「吹いて行く先」と読むように変えて向かい風の符号が逆になったら落ちる(直線が西向き 270° のとき、西から来る風が向かい風)。"""
    assert g.head_wind(5.0, 270.0, False, 270.0) == pytest.approx(5.0)
    assert g.head_wind(5.0, 90.0, False, 270.0) == pytest.approx(-5.0)
    assert g.head_wind(0.0, None, True, 270.0) == 0.0


def test_load_races_keeps_w_window_ends(tmp_path):
    """2. W の端(2014-06-07・2019-12-28)を 1 日ずらして、2014-06-06 か 2019-12-29 のレースを読むように変えたら落ちる。"""
    db = tmp_path / "old.db"
    _make_db(db, ["2014-06-06", "2014-06-07", "2019-12-28", "2019-12-29"])
    assert sorted(r["date"] for r in g.load_races(db)) == ["2014-06-07", "2019-12-28"]


def test_slope_is_within_cell_with_h_demeaned():
    """3. マスの中では傾き 0.1・マスの間では逆向きの作り物で、傾きが 0.1 になる。h からマスの平均を引き忘れたら(分母が Σh² になり)落ちる。"""
    rows = []
    for k, (hbar, ybar) in enumerate([(1.0, 37.0), (6.0, 35.0)]):  # 風の強いマスほど上がりが速い(マスの間は逆向き)
        for j, dh in enumerate((-1.0, 0.0, 1.0)):
            rows.append({"venue": "05", "block": ("05", f"2015-0{k + 1}-0{j + 1}"), "cell": ("05", k),
                         "y": ybar + 0.1 * dh, "h": hbar + dh, "race_id": f"r{k}{j}"})
    assert g.venue_slope(rows, n_boot=20)["slope"] == pytest.approx(0.1)


def test_single_race_cells_are_dropped():
    """4. 1 レースだけのマスを傾きに入れるように変えたら落ちる(残る行と落とした数が変わる)。"""
    rows = [{"cell": ("05", 1), "race_id": "a"}, {"cell": ("05", 1), "race_id": "b"}, {"cell": ("05", 2), "race_id": "c"}]
    kept, dropped = g.keep_cells(rows)
    assert [r["race_id"] for r in kept] == ["a", "b"]
    assert dropped == 1


def test_compute_reads_only_race_tables_and_outputs_fixed_keys(tmp_path):
    """5. entries(着順)の表が無い一時の DB でも動き、出力の鍵が決めた物だけ。着順などを読む・出すように変えたら落ちる。"""
    db = tmp_path / "old.db"
    _make_db(db, ["2015-05-02", "2015-05-02", "2015-05-03", "2015-05-03"])
    wind = {("05", "2015-05-02", "15:50"): (4.0, 270.0, False), ("05", "2015-05-03", "15:50"): (1.0, 270.0, False)}
    out = g.compute(g.load_races(db), wind, n_boot=50)
    assert set(out) <= g.OUT_KEYS
    assert all(set(v) <= g.VENUE_KEYS for v in out["venues"].values())
    assert out["venues"]["05"]["races_used"] == 4


def test_run_stops_when_output_exists(tmp_path, monkeypatch):
    """6. gate.json か gate.json.partial があっても動くように変えたら落ちる(門は 1 回だけ)。"""
    out, part = tmp_path / "gate.json", tmp_path / "gate.json.partial"
    monkeypatch.setattr(g, "OUT", out)
    monkeypatch.setattr(g, "PARTIAL", part)
    monkeypatch.setattr(g, "OLD_DB", tmp_path / "none.db")
    for p in (out, part):
        p.write_text("{}", encoding="utf-8")
        with pytest.raises(SystemExit, match="1 回だけ"):
            g.run()
        p.unlink()
