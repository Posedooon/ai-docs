"""phase119 消し候補(scripts/graded_elim.py)の判定・選抜・記録の守りのテスト。DB は読まない。"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_elim as ge  # noqa: E402
import graded_trends as gt  # noqa: E402


def _idx(prev=None, prev_race=None, prun=None):
    """conds() が使う物だけの偽の Index。prev = (日付, rid, 着順)。"""
    races = {prev_race.rid: prev_race} if prev_race else {}
    return SimpleNamespace(prev_of=lambda hid, d: prev, races=races, grades={"R0": "G3"} if prev_race else {},
                           ext={"X0": ("x", "条件", "ダート", 1800)}, prun=prun or {})


def test_bands():
    assert ge.margin_band("0.0") is None and ge.margin_band("0.1") == "前走0.1〜0.5秒負け"
    assert ge.margin_band(1.04) == "前走0.6〜1.0秒負け" and ge.margin_band("1.6") == "前走1.6秒以上負け"
    assert ge.margin_band(None) is None and ge.margin_band("abc") is None
    assert ge.finish_band(1) == "前走1着" and ge.finish_band(10) == "前走10着以下" and ge.finish_band(None) is None
    assert ge.interval_band(7) == "連闘" and ge.interval_band(28) == "中3週以内" and ge.interval_band(71) == "中10週以上"
    assert ge.dist_band(400) == "延長400m以上" and ge.dist_band(-200) == "短縮200〜300m" and ge.dist_band(100) == "同じ距離"


def test_conds_do_not_take_popularity_or_result():
    params = inspect.signature(ge.conds).parameters
    assert not any(p in params for p in ("pop", "popularity", "fin", "finish", "body_weight", "odds"))
    params = inspect.signature(ge.hits).parameters
    assert "pop" not in params


def test_conds_age_class_margin_jockey():
    prev_race = gt.Race("R0", "2019-10-01", "毎日王冠", "芝", 1800, None)
    idx = _idx(prev=("2019-10-01", "R0", 5), prev_race=prev_race, prun={("H", "R0"): ("J1", "3-3", 16, 2, "0.7")})
    c = ge.conds(idx, "H", "2019-10-27", "G1", "芝", 2000, 8, "J2", sex="牝", age=7, wc=58.0, aff="美浦", prev_wc=56.0)
    assert {"A:6歳以上", "A:7歳以上", "S:牝馬(混合)", "W:7〜8枠", "K:斤量58kg以上", "K:前走から+2kg以上", "E:美浦",
            "C:前走G3", "U:前走は2段以上下の格", "F:前走4〜5着", "I:中3週以内", "T:前走と同じ面", "D:延長200〜300m",
            "P:前走2〜3番人気", "M:前走0.6〜1.0秒負け", "J:乗り替わり"} == set(c)
    # 牡馬だけのレースでは牝の条件を作らない。8歳なら 6・7・8 すべて
    c2 = ge.conds(idx, "H", "2019-10-27", "G1", "芝", 2000, 1, "J1", sex="牝", age=8, mixed_sex=False)
    assert "S:牝馬(混合)" not in c2 and "A:8歳以上" in c2 and "J:前走と同じ騎手" in c2


def test_conds_without_prev_and_winner_has_no_margin():
    assert "C:前走なし(地方・海外・初出走)" in ge.conds(_idx(), "H", "2019-01-01", "G3", "芝", 1600, 1, None, age=4)
    idx = _idx(prev=("2019-01-01", "X0", 1), prun={("H", "X0"): ("J1", "1-1", 14, 1, "-0.3")})
    c = ge.conds(idx, "H", "2019-01-20", "G3", "芝", 1600, 1, "J1", age=4)
    assert "F:前走1着" in c and not any(x.startswith("M:") for x in c) and "C:前走条件" in c and "U:前走は2段以上下の格" in c
    assert "T:芝ダ替わり" in c and "D:短縮200〜300m" in c


def test_keys_of_pairs_only_across_factors():
    ks = ge.keys_of(["A:6歳以上", "A:7歳以上", "F:前走10着以下"], True)
    assert "A:6歳以上|F:前走10着以下" in ks and "A:6歳以上|A:7歳以上" not in ks
    assert ge.label("A:6歳以上|F:前走10着以下") == "6歳以上・前走10着以下"


def test_graded_races_stop_at_max_date():
    races = {f"R{i}": gt.Race(f"R{i}", d, "x", "芝", 2000, None) for i, d in enumerate(["2024-12-28", "2025-01-05", "2026-10-01"])}
    idx = SimpleNamespace(races=races, grades={r: "G1" for r in races})
    assert [r.date for r in ge.graded_races(idx, ("2021-01-01", "2030-12-31"))] == ["2024-12-28"]


def test_select_common_rules():
    old = {"A:6歳以上": {"n": 500, "diff": -0.06, "ci": [-0.09, -0.03], "rate": 0.08},
           "F:前走10着以下": {"n": 500, "diff": -0.03, "ci": [-0.05, -0.01], "rate": 0.09},  # 差が浅い
           "W:1〜3枠": {"n": 500, "diff": -0.07, "ci": [-0.1, -0.01], "rate": 0.08},  # 上端が浅い
           "A:6歳以上|F:前走10着以下": {"n": 300, "diff": -0.07, "ci": [-0.1, -0.04], "rate": 0.05},  # 単独より 1pt しか低くない
           "A:6歳以上|W:1〜3枠": {"n": 300, "diff": -0.10, "ci": [-0.14, -0.06], "rate": 0.04},
           "M:前走1.6秒以上負け": {"n": 500, "diff": -0.09, "ci": [-0.12, -0.06], "rate": 0.05}}
    assert ge.select_common(old, dropped_margin={"M:前走1.6秒以上負け"}) == ["A:6歳以上|W:1〜3枠", "A:6歳以上"]


def test_record_refuses_post_hoc_and_without_fixed(tmp_path, monkeypatch):
    monkeypatch.setattr(ge, "FIXED", tmp_path / "none.json")
    ge._ok = None
    row = {"rid": "R", "date": "2026-11-01", "a1": ({"predicted_at": "x"}, "pre"), "post_hoc": False}
    assert ge.record(row, {"H": {"common": ["E01"], "race": []}}, {"H": 3}, {}) is False  # 固定が無い
    (tmp_path / "none.json").write_text('{"start": "2026-10-27", "end": "2027-05-06", "hashes": {}}', encoding="utf-8")
    ge._ok = None
    assert ge.record({**row, "post_hoc": True}, {"H": {"common": ["E01"], "race": []}}, {"H": 3}, {}) is False
    assert ge.record({**row, "a1": ({"predicted_at": "x"}, "batch")}, {"H": {"common": ["E01"], "race": []}}, {"H": 3}, {}) is False
    ge._ok = None
