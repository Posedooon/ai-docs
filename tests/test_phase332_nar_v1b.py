"""phase332 地方の予想1 を直した別の版(設計 reports/phase332_nar_v1b_design.md 6 章の 6 本だけ)。本物の DB は開かない。"""
from __future__ import annotations

import json
import math
import sqlite3

import numpy as np
import pytest

import phase332_nar_v1b as p
from db_window import WindowError
from keiba_ai import nar_model as nm
from keiba_ai import nar_v1b as nv


# ---- 作り物のデータ ---------------------------------------------------------------------------------
def _race(rid, d, tc, dist=1400):
    return {"race_id": rid, "date": d, "track_code": tc, "distance_m": dist, "track_condition": "良", "conditions": None,
            "race_name": None}


def _runner(hid, num, fin):
    return {"horse_id": hid, "horse_number": num, "post_position": num, "jockey_id": None, "trainer_name": None,
            "weight_carried": None, "finish_position": fin, "passing_order": None, "final_3f": None, "win_odds": 2.0 + num,
            "popularity": num, "sex_age": "牡4", "time": None}


def _field(rid, d, tc, horses, dist=1400):
    """horses は着順の並び。None の所は、そのレースだけの埋め草の馬。"""
    hs = [h if h else f"fill_{rid}_{i}" for i, h in enumerate(horses)]
    return _race(rid, d, tc, dist), [_runner(h, i + 1, i + 1) for i, h in enumerate(hs)]


def _run(stream, jra=None, rows_from=None):
    hist = nv.NarHistoryV1b(jra or {}, stream[0][0]["date"])
    rows, _ = nv.build_rows_from_stream(sorted(stream, key=lambda x: x[0]["date"]), hist, rows_from)
    return {r.race_id: r for r in rows}


def _val(rows, rid, hid, col):
    r = rows[rid]
    return float(r.X[r.keys.index(hid), nv.ALL_COLS.index(col)])


def _jra(d, fn):
    return nm.Run(d, "jra", fn, 0, None, None, None, None, 1600)


# ---- 1. 先読み ---------------------------------------------------------------------------------------
def test_no_same_day_or_future_runs_in_new_columns():
    """日付が変わるときだけ更新する順(build_rows_from_stream)か中央の走の「d より前」の絞りを崩すと、当日・後の走が新しい列に入って落ちる。"""
    past = [_field("r1", "2024-05-01", "42", ["P", "Q", None]), _field("r2", "2024-05-10", "43", ["Q", None, "P"])]
    query = _field("R", "2024-05-20", "43", ["X", "P", "Q"])
    leak_same_day = _field("R0", "2024-05-20", "44", ["P", None, None])      # 同じ日の別のレース(R より先に並べる)
    future = _field("r9", "2024-06-01", "44", ["Q", "P", None])
    base = _run(past + [query], jra={"Q": [_jra("2024-04-01", 0.2)]})
    mixed = _run(past + [leak_same_day, query, future],
                 jra={"Q": [_jra("2024-04-01", 0.2), _jra("2024-05-20", 0.9), _jra("2024-06-10", 0.9)]})
    idx = [nv.ALL_COLS.index(c) for c in nv.FIXED_COLS]
    assert np.array_equal(base["R"].X[:, idx], mixed["R"].X[:, idx])


# ---- 2. 移動の事例 -------------------------------------------------------------------------------------
def test_move_case_enters_day_after_third_run_and_needs_three_in_a_row():
    """事例を 3 走目の当日から数える・2 走で別の場へ出た事例を数えるように変えると、移動した馬の列の値が変わって落ちる。"""
    stream = [
        _field("a1", "2024-03-01", "42", ["H", "G", "P", "Q"]),                 # H は A で 1 着(規格化 0)
        _field("b1", "2024-03-10", "43", ["G", None, "H"]),                     # H は B で 3 走とも最下位(規格化 1)
        _field("b2", "2024-03-20", "43", ["G", None, "H"]),
        _field("b3", "2024-03-30", "43", ["P", None, "H"]),                     # H の 3 走目の日。P は A → B に移った日
        _field("c1", "2024-03-30", "44", ["G", None, None]),                    # G は B で 2 走して別の場へ(未完了)
        _field("b4", "2024-04-05", "43", ["Q", None, None]),                    # Q は翌日より後に A → B
    ]
    rows = _run(stream)
    assert _val(rows, "b3", "P", "move_track") == 0.0
    assert _val(rows, "b4", "Q", "move_track") == pytest.approx((1.0 - 0.0) / (1 + nv.MOVE_SHRINK))


# ---- 3. 休み明け -----------------------------------------------------------------------------------
def test_long_rest_horse_is_not_no_history_and_days_are_true():
    """最後の走の日を 365 日の窓から取るように戻すと、400 日前の走だけの馬が「観測履歴なし」・日数 0 になって落ちる。"""
    stream = [_field("a1", "2024-01-10", "42", ["H", None, None]),
              _field("m1", "2024-12-01", "42", [None, None, None]),               # 間の日(親が 366 日より古い走を捨てる)
              _field("q1", "2025-02-13", "42", [None, "H", None])]              # 2024-01-10 から 400 日
    rows = _run(stream)
    assert _val(rows, "q1", "H", "v1:no_history") == 1.0                         # 今の列は「履歴なし」のまま(基準は変えない)
    assert _val(rows, "q1", "H", "no_obs_history") == 0.0
    assert _val(rows, "q1", "H", "days_since_log") == pytest.approx(math.log1p(400))
    assert _val(rows, "q1", "H", "rest_1y") == 1.0


# ---- 4. 縮め ---------------------------------------------------------------------------------------
def test_zero_count_gives_zero_and_flags_never_both():
    """件数 0 の組・条件に 0 以外を入れるか、「初めての場」から「走がある」の条件を外すと落ちる。"""
    stream = [_field("a1", "2024-03-01", "42", ["M", None, None]),
              _field("q1", "2024-03-15", "43", ["N", "M", None])]                # N は走が無い馬、M は 42 だけ
    rows = _run(stream)
    for col in ("move_track", "track_rel"):
        assert _val(rows, "q1", "M", col) == 0.0
        assert _val(rows, "q1", "N", col) == 0.0
    assert (_val(rows, "q1", "M", "first_track"), _val(rows, "q1", "M", "no_obs_history")) == (1.0, 0.0)
    assert (_val(rows, "q1", "N", "first_track"), _val(rows, "q1", "N", "no_obs_history")) == (0.0, 1.0)
    i, j = nv.ALL_COLS.index("first_track"), nv.ALL_COLS.index("no_obs_history")
    assert not any(((r.X[:, i] == 1) & (r.X[:, j] == 1)).any() for r in rows.values())


# ---- 5. 期間 ---------------------------------------------------------------------------------------
def test_learning_rows_exclude_2026_and_reading_stops_after_limit(tmp_path):
    """当てはめ・校正の行の 2026 年の確かめか、読み込みの 2026-06-30 の上限を外すと落ちる。"""
    rows = [type("R", (), {"date": d})() for d in ("2024-02-01", "2025-08-01", "2026-01-10")]
    with pytest.raises(WindowError):
        p.split_periods(rows, cal=("2025-07-01", "2026-01-31"))
    db = tmp_path / "nar.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE races (race_id, date, track_code, distance_m, track_condition, conditions, race_name)")
    conn.execute(f"CREATE TABLE entries (race_id, {', '.join(nm.ENTRY_COLS)})")
    for rid, d in (("202642010101", "2026-06-30"), ("202642070101", "2026-07-01")):
        conn.execute("INSERT INTO races VALUES (?,?,?,?,?,?,?)", (rid, d, "42", 1400, "良", None, None))
    conn.commit()
    conn.close()
    with pytest.raises(WindowError):
        nv.build_rows(db, (), "2026-07-01", "2024-01-01")
    with pytest.raises(WindowError):
        nv.build_rows(db, (), "2026-06-30", "2024-01-01")


# ---- 6. run の守り ---------------------------------------------------------------------------------
def test_run_stops_before_any_eval_value(tmp_path):
    """run の守り(既にある出力・.partial・台帳の開始の行の数・コードと入力のハッシュ・counts と木の本数の照らし)の 1 つを外すと、
    評価の関数が呼ばれるか出力が書かれて落ちる。"""
    mark = "phase332 run の開始の行"
    checks = {"tree_rounds": 20, "common_races": 5, "calib": {"tree": {"tau": 1.01}}}
    counts = tmp_path / "counts.json"
    counts.write_text(json.dumps({"sha256": {"code": {"a.py": "1"}, "inputs": {"nar": "x"}}, "checks": checks}), encoding="utf-8")
    ledger = tmp_path / "ledger.md"
    out = tmp_path / "run.json"
    calls = []

    def go(code="1", inputs="x", rounds=20, ledger_text=f"- {mark}\n"):
        ledger.write_text(ledger_text, encoding="utf-8")
        return p.run_pipeline(out, counts, ledger, mark, lambda: {"sha256": {"nar": inputs}},
                              lambda d: {"checks": {**checks, "tree_rounds": rounds}},
                              lambda d, rb: calls.append(1) or {"common_races": 5, "value": 0.7},
                              check_git=False, code_sha_fn=lambda: {"a.py": code})

    for kw in ({"code": "2"}, {"inputs": "y"}, {"rounds": 21}, {"ledger_text": ""}, {"ledger_text": f"{mark}\n{mark}\n"}):
        with pytest.raises(SystemExit):
            go(**kw)
        assert not calls and not out.exists() and not p.partial_of(out).exists(), kw
    for pre in (out, p.partial_of(out)):
        pre.write_text("{}", encoding="utf-8")
        with pytest.raises(SystemExit):
            go()
        assert not calls
        pre.unlink()
    go()
    assert calls == [1] and json.loads(out.read_text(encoding="utf-8"))["value"] == 0.7 and not p.partial_of(out).exists()
