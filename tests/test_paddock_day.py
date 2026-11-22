"""phase330 パドック段 3b の昼の回(scripts/paddock/pose_daytime.py、設計 reports/phase330_paddock_speedup_design.md 4 章)。
GPU・JV-Link・本物の動画は使わない。2 本。"""
from __future__ import annotations

import os
import types

import pytest

from paddock import guard
from paddock import pose_daytime as pd


def test_child_patch_stays_in_process_and_stops_on_memory_or_day_stop(tmp_path):
    """子の時間帯の差し替えが子の中だけで config/paddock.json に漏れず、物理メモリが線未満か DAY_STOP で止まる。
    どれかを壊したら落ちる(取得の時間帯まで昼に開く形・live の予想を待たせる形・ゲームのときに止められない形)。"""
    before = guard.CONFIG.read_bytes()
    g = types.SimpleNamespace(CONFIG=guard.CONFIG, Stop=guard.Stop, ops=guard.ops, check=lambda cfg, *a, **k: None)
    free = {"gb": 5.0}
    off = tmp_path / "DAY_STOP"
    pd.patch_guard(g, window=("07:45", "21:00"), min_avail=2.0, off=off, avail=lambda: free["gb"])
    assert g.ops()["window"] == ["07:45", "21:00"] and guard.ops()["window"] != ["07:45", "21:00"]
    assert guard.CONFIG.read_bytes() == before
    g.check({})  # 空きがあり DAY_STOP が無ければ通る
    free["gb"] = 1.9
    with pytest.raises(guard.Stop):
        g.check({})
    free["gb"] = 5.0
    off.write_text("x", encoding="utf-8")
    with pytest.raises(guard.Stop):
        g.check({})


def test_waits_while_live_process_holds_gpu_lock(tmp_path):
    """GPU の鍵を他の生きた処理(夜の回)が持っている間は始めず、最長まで待って False。持ち主が死んでいるか鍵が無ければ始める。
    壊したら落ちる(夜の回と同時に GPU を使う形)。"""
    (tmp_path / guard.GPU_LOCK).write_text(f"{os.getpid()} 2026-11-23T07:40:00", encoding="utf-8")
    slept: list = []
    assert pd.wait_gpu_free(tmp_path, alive=lambda pid: True, sleep=slept.append, max_min=3) is False and len(slept) == 3
    assert pd.wait_gpu_free(tmp_path, alive=lambda pid: False, sleep=slept.append, max_min=3) is True
    (tmp_path / guard.GPU_LOCK).unlink()
    assert pd.wait_gpu_free(tmp_path, alive=lambda pid: True, sleep=slept.append, max_min=3) is True
