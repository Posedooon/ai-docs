from collections import namedtuple
from datetime import datetime
from pathlib import Path

import pytest

from paddock import guard

Usage = namedtuple("Usage", "total used free")
GB = 1024**3


def cfg(tmp_path):
    return {"bulk_dir": str(tmp_path / "bulk"), "window": ["21:30", "07:30"], "min_free_c_gb": 15,
            "min_free_bulk_gb": 20, "min_commit_free_gb": 4}


def test_window_crosses_midnight():
    w = ["21:30", "07:30"]
    assert guard.in_window(datetime(2026, 11, 4, 21, 30), w)
    assert guard.in_window(datetime(2026, 11, 5, 3, 0), w)
    assert not guard.in_window(datetime(2026, 11, 5, 7, 30), w)
    assert not guard.in_window(datetime(2026, 11, 5, 12, 0), w)
    assert guard.in_window(datetime(2026, 11, 5, 12, 0), ["09:00", "17:00"])


def test_check_stops_on_each_condition(tmp_path):
    c = cfg(tmp_path)
    night = datetime(2026, 11, 4, 23, 0)
    ok_disk = lambda p: Usage(0, 0, 100 * GB)  # noqa: E731
    guard.check(c, night, data=tmp_path, commit=lambda: 10.0, disk=ok_disk)
    with pytest.raises(guard.Stop, match="時間帯"):
        guard.check(c, datetime(2026, 11, 4, 12, 0), data=tmp_path, commit=lambda: 10.0, disk=ok_disk)
    with pytest.raises(guard.Stop, match="確約"):
        guard.check(c, night, data=tmp_path, commit=lambda: 3.0, disk=ok_disk)
    with pytest.raises(guard.Stop, match="C の空き"):
        guard.check(c, night, data=tmp_path, commit=lambda: 10.0, disk=lambda p: Usage(0, 0, 5 * GB))
    (tmp_path / "STOP").write_text("")
    with pytest.raises(guard.Stop, match="STOP"):
        guard.check(c, night, data=tmp_path, commit=lambda: 10.0, disk=ok_disk)


def test_check_waits_for_commit_then_continues_or_stops(tmp_path):
    """確約の残りは止めずに 1 分おきに見直して待つ(11/07)。空けば続く、待ち切れなければ止まる、待つ間も時間帯と STOP を見る。"""
    c = {**cfg(tmp_path), "commit_max_wait_min": 3}
    night = datetime(2026, 11, 4, 23, 0)
    ok_disk = lambda p: Usage(0, 0, 100 * GB)  # noqa: E731
    slept, logs = [], []
    vals = iter([3.0, 3.0, 10.0])  # 2 回足りず、3 回目で空く
    guard.check(c, night, data=tmp_path, commit=lambda: next(vals), disk=ok_disk, sleep=slept.append, clock=lambda: night,
                log=lambda *a, **k: logs.append(a[0]))
    assert slept == [60, 60] and len(logs) == 1 and "最長 3 分" in logs[0]
    slept.clear()
    with pytest.raises(guard.Stop, match="3 分待っても空かない"):
        guard.check(c, night, data=tmp_path, commit=lambda: 3.0, disk=ok_disk, sleep=slept.append, clock=lambda: night, log=lambda *a, **k: None)
    assert slept == [60, 60, 60]
    # 待っている間に時間帯の終わりを越えたら止まる(次の晩に続きから)
    ticks = iter([night, datetime(2026, 11, 5, 7, 30)])
    with pytest.raises(guard.Stop, match="時間帯"):
        guard.check(c, None, data=tmp_path, commit=lambda: 3.0, disk=ok_disk, sleep=lambda s: None, clock=lambda: next(ticks), log=lambda *a, **k: None)
    # 設定に commit_max_wait_min が無ければ従来どおりすぐ止まる(sleep を呼ばない)
    with pytest.raises(guard.Stop, match="確約の残りが 4GB 未満$"):
        guard.check(cfg(tmp_path), night, data=tmp_path, commit=lambda: 3.0, disk=ok_disk, sleep=lambda s: pytest.fail("待たない"))


def test_check_without_window_is_only_for_local_work(tmp_path):
    """時間帯を見ないのは手元の計算(gait・looks)だけ。取得は時間帯を見る(段 3a2 の reviewer の確認)。"""
    c = cfg(tmp_path)
    ok_disk = lambda p: Usage(0, 0, 100 * GB)  # noqa: E731
    noon = datetime(2026, 11, 8, 12, 0)
    guard.check(c, noon, data=tmp_path, commit=lambda: 10.0, disk=ok_disk, window=False)
    with pytest.raises(guard.Stop, match="時間帯"):
        guard.check(c, noon, data=tmp_path, commit=lambda: 10.0, disk=ok_disk)
    (tmp_path / "STOP").write_text("")
    with pytest.raises(guard.Stop, match="STOP"):
        guard.check(c, noon, data=tmp_path, commit=lambda: 10.0, disk=ok_disk, window=False)
    src = (Path(guard.__file__).parent / "fetch.py").read_text(encoding="utf-8")
    assert "window=False" not in src


def test_gpu_lock_one_at_a_time_and_takes_over_stale(tmp_path):
    with guard.gpu_lock(tmp_path, alive=lambda pid: True) as p:
        assert p.exists()
    assert not (tmp_path / guard.GPU_LOCK).exists()
    (tmp_path / guard.GPU_LOCK).write_text("999999 2026-11-08T12:00:00", encoding="utf-8")
    with pytest.raises(guard.GpuBusy, match="999999"):
        with guard.gpu_lock(tmp_path, alive=lambda pid: True):
            pass
    with guard.gpu_lock(tmp_path, alive=lambda pid: False):  # 持ち主が落ちた古い lock は取り直す
        assert (tmp_path / guard.GPU_LOCK).read_text(encoding="utf-8").split()[0] != "999999"
    assert not (tmp_path / guard.GPU_LOCK).exists()


def test_real_config_has_commit_wait():
    c = guard.ops()
    assert c["commit_max_wait_min"] == 60 and c["min_commit_free_gb"] == 1.5


def test_check_stops_when_drive_missing(tmp_path):
    c = cfg(tmp_path)
    c["bulk_dir"] = "Q:/keiba_paddock"  # ふだん無いドライブ
    if Path("Q:/").exists():
        pytest.skip("Q: がある")
    with pytest.raises(guard.Stop, match="外れている"):
        guard.check(c, datetime(2026, 11, 4, 23, 0), data=tmp_path, commit=lambda: 10.0,
                    disk=lambda p: Usage(0, 0, 100 * GB))


def test_day_dir_keeps_c_days_and_sends_new_days_to_bulk(tmp_path):
    c = cfg(tmp_path)
    (tmp_path / "raw" / "20261101").mkdir(parents=True)
    assert guard.day_dir("raw", "20261101", c, data=tmp_path) == tmp_path / "raw" / "20261101"
    assert guard.day_dir("raw", "20251004", c, data=tmp_path) == tmp_path / "bulk" / "raw" / "20251004"
    assert guard.day_dir("pose", "20251004", None, data=tmp_path) == tmp_path / "pose" / "20251004"
