"""phase330 パドック段 3b の昼の回(scripts/paddock/pose_daytime.py、設計 reports/phase330_paddock_speedup_design.md 4 章)。
GPU・JV-Link・本物の動画は使わない。3 本。"""
from __future__ import annotations

import os
import types
from datetime import datetime, timedelta, timezone

import pytest

from paddock import guard
from paddock import pose_daytime as pd

JST = timezone(timedelta(hours=9))


def test_child_patch_stays_in_process_and_stops_on_memory_or_day_stop(tmp_path):
    """子の時間帯の差し替えが子の中だけで config/paddock.json に漏れず、物理メモリが線未満か DAY_STOP で止まる。
    どれかを壊したら落ちる(取得の時間帯まで昼に開く形・live の予想を待たせる形・ゲームのときに止められない形)。"""
    before = guard.CONFIG.read_bytes()
    g = types.SimpleNamespace(CONFIG=guard.CONFIG, Stop=guard.Stop, ops=guard.ops, check=lambda cfg, *a, **k: None)
    free = {"gb": 5.0}
    off = tmp_path / "DAY_STOP"
    pd.patch_guard(g, window=("07:45", "20:45"), min_avail=2.0, off=off, avail=lambda: free["gb"])
    assert g.ops()["window"] == ["07:45", "20:45"] and guard.ops()["window"] != ["07:45", "20:45"]
    assert guard.CONFIG.read_bytes() == before
    g.check({})  # 空きがあり DAY_STOP が無ければ通る
    free["gb"] = 1.9
    with pytest.raises(guard.Stop):
        g.check({})
    free["gb"] = 5.0
    off.write_text("x", encoding="utf-8")
    with pytest.raises(guard.Stop):
        g.check({})


def test_waits_while_night_task_runs_or_live_process_holds_gpu_lock(tmp_path):
    """夜の回のタスクが動いている間と、GPU の鍵を他の生きた処理が持っている間は始めず、最長まで待って False。どちらも空けば始める。
    壊したら落ちる(夜の回の関節・数値・消す段と同時に動く形。確認役の指摘 2)。"""
    (tmp_path / guard.GPU_LOCK).write_text(f"{os.getpid()} 2026-11-23T07:40:00", encoding="utf-8")
    slept: list = []
    assert pd.wait_free(tmp_path, alive=lambda pid: True, night=lambda: False, sleep=slept.append, max_min=3) is False and len(slept) == 3
    assert pd.wait_free(tmp_path, alive=lambda pid: False, night=lambda: True, sleep=slept.append, max_min=2) is False
    assert pd.wait_free(tmp_path, alive=lambda pid: False, night=lambda: False, sleep=slept.append, max_min=2) is True


def test_race_day_starts_after_last_post_and_plain_day_starts_now():
    """中央の開催日は、発走時刻が朝のうちに一部しか読めず後から増えても、最後の発走 + 15 分まで関節を始めない。開催の無い日は
    08:15 で始める。出馬表の写しだけで発走時刻が読めない日は 17:00 から。壊したら落ちる(開催日の昼に live と並ぶ形。確認役の指摘 3)。"""
    t = {"now": datetime(2026, 11, 23, 7, 45, tzinfo=JST)}
    tick = lambda s: t.update(now=t["now"] + timedelta(seconds=s))  # noqa: E731
    early = {"r1": datetime(2026, 11, 23, 10, 5, tzinfo=JST)}
    full = {**early, "r2": datetime(2026, 11, 23, 15, 25, tzinfo=JST), "r3": datetime(2026, 11, 23, 16, 30, tzinfo=JST)}

    def growing(day):  # 1 回目は読めない、2 回目は朝の 1 レースだけ、3 回目から全部
        growing.n += 1
        return {} if growing.n == 1 else early if growing.n == 2 else full
    growing.n = 0
    st = pd.start_time("2026-11-23", growing, lambda d: True, lambda: t["now"], sleep=tick)
    assert st >= datetime(2026, 11, 23, 16, 45, tzinfo=JST) and st - datetime(2026, 11, 23, 16, 45, tzinfo=JST) < timedelta(minutes=5)
    t["now"] = datetime(2026, 11, 24, 7, 45, tzinfo=JST)
    assert pd.start_time("2026-11-24", lambda d: {}, lambda d: False, lambda: t["now"], sleep=tick) == datetime(2026, 11, 24, 8, 15, tzinfo=JST)
    t["now"] = datetime(2026, 11, 28, 7, 45, tzinfo=JST)
    assert pd.start_time("2026-11-28", lambda d: {}, lambda d: True, lambda: t["now"], sleep=tick).hour == 17
