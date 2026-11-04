"""phase212: 見張りが写して持つ arm の有効の判定(notify/bets.py)が、phase186 の関数と同じ答えかを照らす。
notify のコードは購入のモジュールを import できない(名前も書けない)ので、ここで両方を呼んで比べる。
phase186 の DIR は tmp に差し替える(本物の data/ipat には触らない)。地方の SPAT4 の arm も nar_bet/spat4.py と照らす。"""
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ipat_buy as ib  # noqa: E402
from notify import bets  # noqa: E402

DAY = "2026-11-07"


@pytest.fixture
def env(tmp_path, monkeypatch):
    d = tmp_path / "data" / "ipat"
    d.mkdir(parents=True)
    monkeypatch.setattr(ib, "DIR", d)
    monkeypatch.setattr(ib, "STOP", d / "STOP")
    monkeypatch.setattr(ib, "LOCK", d / "ipat.lock")
    return tmp_path


def both(root: Path, day: str = DAY):
    cfg_ib = ib.load_config(root / "config" / "ipat.json")
    cfg_me = bets.ipat_config(root)
    assert cfg_me == cfg_ib
    return bets.ipat_armed_cap(root, day, cfg_me), ib.armed_cap(day, cfg_ib)


def put(root: Path, raw, day: str = DAY):
    p = root / "data" / "ipat" / f"armed_{day.replace('-', '')}.json"
    if isinstance(raw, bytes):
        p.write_bytes(raw)
    else:
        p.write_text(raw if isinstance(raw, str) else json.dumps(raw), encoding="utf-8")


CASES = [
    {"date": DAY, "day_cap": 100},
    {"date": DAY, "day_cap": 30000},
    {"date": DAY, "day_cap": 30001},
    {"date": DAY, "day_cap": 99},
    {"date": DAY, "day_cap": 0},
    {"date": DAY, "day_cap": -100},
    {"date": DAY, "day_cap": 3000, "at": "2026-11-06T21:00:00+09:00"},
    {"date": DAY, "day_cap": "3000"},
    {"date": DAY, "day_cap": "abc"},
    {"date": DAY, "day_cap": 3000.9},
    {"date": DAY, "day_cap": True},
    {"date": DAY, "day_cap": None},
    {"date": DAY, "day_cap": [3000]},
    {"date": DAY},
    {"day_cap": 3000},
    {"date": "2026-11-08", "day_cap": 3000},
    {"date": "20261107", "day_cap": 3000},
    {"date": DAY + " ", "day_cap": 3000},
    [DAY, 3000],
    "3000",
    3000,
    None,
]


@pytest.mark.parametrize("obj", CASES, ids=[str(i) for i in range(len(CASES))])
def test_same_answer_as_phase186(env, obj):
    put(env, obj)
    mine, theirs = both(env)
    assert mine == theirs


@pytest.mark.parametrize("raw", ["", "{", "not json", "﻿" + json.dumps({"date": DAY, "day_cap": 3000}), "{}",
                                 b"\xff\xfe\x00", json.dumps({"date": DAY, "day_cap": 3000}) + "\n\n"],
                         ids=["empty", "half", "text", "bom", "emptyobj", "badbytes", "newlines"])
def test_same_answer_for_broken_files(env, raw):
    put(env, raw)
    mine, theirs = both(env)
    assert mine == theirs


def test_absent_file_and_other_day(env):
    assert both(env) == (None, None)
    put(env, {"date": "2026-11-08", "day_cap": 3000}, day="2026-11-08")
    assert both(env) == (None, None)
    assert both(env, "2026-11-08") == (3000, 3000)


@pytest.mark.parametrize("cap", [4999, 5000, 5001, 100])
def test_same_answer_with_lowered_ceiling(env, cap):
    (env / "config").mkdir()
    (env / "config" / "ipat.json").write_text(json.dumps({"day_max": 5000, "bet_max": 500, "_note": "x", "unknown": 1}),
                                              encoding="utf-8")
    put(env, {"date": DAY, "day_cap": cap})
    mine, theirs = both(env)
    assert mine == theirs == (cap if cap <= 5000 else None)


def test_file_written_by_phase186_arm_command(env, capsys):
    ib.main(["arm", "--date", DAY, "--day-cap", "3000"])  # ユーザーの arm と同じ書き手(tmp の DIR へ)
    capsys.readouterr()
    real_cfg = bets.ipat_config(ROOT)
    assert bets.ipat_armed_cap(env, DAY, real_cfg) == ib.armed_cap(DAY, ib.load_config()) == 3000
    ib.main(["disarm", "--date", DAY])
    capsys.readouterr()
    assert bets.ipat_armed_cap(env, DAY, real_cfg) is None and ib.armed_cap(DAY, ib.load_config()) is None


# ---- 地方の SPAT4 の arm(nar_bet/spat4.py の armed_cap と照らす)----------------------------------
YMD = "20261107"
SP_CASES = [
    {"date": YMD, "day_cap": 100}, {"date": YMD, "day_cap": 30000}, {"date": YMD, "day_cap": 30001},
    {"date": YMD, "day_cap": 3050}, {"date": YMD, "day_cap": 99}, {"date": YMD, "day_cap": "3000"},
    {"date": YMD, "day_cap": 3000.0}, {"date": YMD, "day_cap": True}, {"date": YMD, "day_cap": None},
    {"date": "2026-11-07", "day_cap": 3000}, {"date": "20261108", "day_cap": 3000}, {"date": YMD}, {"day_cap": 3000},
    [YMD, 3000], "x", 3000, "{", "",
]


@pytest.mark.parametrize("obj", SP_CASES, ids=[str(i) for i in range(len(SP_CASES))])
def test_spat4_copy_same_answer_as_spat4(tmp_path, obj):
    from nar_bet import guard, spat4

    p = tmp_path / "data" / "nar_bet" / f"armed_spat4_{YMD}.json"
    p.parent.mkdir(parents=True)
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")
    cfg = guard.load_cfg(tmp_path)
    assert bets.spat4_armed_cap(tmp_path, YMD, cfg["day_max"]) == spat4.armed_cap(tmp_path, YMD, cfg)


def test_spat4_copy_reads_spat4_arm_writer(tmp_path):
    from nar_bet import guard, spat4

    spat4.arm(tmp_path, "2026-11-07", 2500, lambda: datetime(2026, 11, 7, 8, 0, tzinfo=guard.JST))
    cfg = guard.load_cfg(tmp_path)
    assert bets.spat4_armed_cap(tmp_path, YMD, cfg["day_max"]) == spat4.armed_cap(tmp_path, YMD, cfg) == 2500
    assert bets.spat4_armed_cap(tmp_path, "20261108", cfg["day_max"]) is None


def test_defaults_are_the_same():
    assert bets.IPAT_DEFAULTS == ib.DEFAULTS
    assert set(bets.JRA_VENUES) == set(ib.VENUES) and set(bets.JRA_TYPES) == set(ib.BET_TYPES)
    assert {k for k, (_, ordered) in ib.BET_TYPES.items() if ordered} == set(bets.ORDERED)
