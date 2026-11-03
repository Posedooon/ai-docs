import sys
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import guard  # noqa: E402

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
