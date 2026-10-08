"""過去データの取得(phase25 B)の安全装置のテスト。ネットワークにはアクセスしない。"""

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backfill_hist as bh  # noqa: E402


def test_output_is_not_main_db():
    assert bh.DB_PATH.name == "keiba_hist.db" and bh.DB_PATH.resolve() != bh.MAIN_DB.resolve()


class _Runner(bh.HistRunner):
    def __init__(self):  # ネットワークの準備をしない
        self.pause_window = ((8, 30), (19, 0))
        self.jra_days = set()
        self.jra_loaded_on = "x"
        self.jra_pause = True

    def refresh_jra_days_daily(self):
        pass


def test_stop_file(monkeypatch, tmp_path):
    monkeypatch.setattr(bh, "STOP_FILE", tmp_path / "stop")
    monkeypatch.setattr(bh, "PAUSE_FILE", tmp_path / "pause")
    monkeypatch.setattr(bh, "BATCH_LOCK", tmp_path / "lock")
    r = _Runner()
    r.wait_if_paused()  # 何もなければすぐ戻る
    (tmp_path / "stop").write_text("")
    with pytest.raises(bh.bn.Stop):
        r.wait_if_paused()


def test_batch_lock_pauses(monkeypatch, tmp_path):
    monkeypatch.setattr(bh, "STOP_FILE", tmp_path / "stop")
    monkeypatch.setattr(bh, "PAUSE_FILE", tmp_path / "pause")
    monkeypatch.setattr(bh, "BATCH_LOCK", tmp_path / "lock")
    (tmp_path / "lock").write_text("")
    calls = []

    def fake_sleep(sec):
        calls.append(sec)
        (tmp_path / "lock").unlink()  # 1回待ったら一括処理が終わったことにする

    monkeypatch.setattr(bh.time, "sleep", fake_sleep)
    _Runner().wait_if_paused()
    assert calls == [60]


def test_quality_check_on_empty(tmp_path):
    from keiba_ai import storage

    conn = sqlite3.connect(tmp_path / "h.db")
    storage.init_db(conn)
    storage.insert_race(conn, {"race_id": "202005010101", "date": "2020-01-05"})
    q = bh.check_quality(conn, ["202005010101"])
    assert q["races"] == 1 and q["races_without_payouts"] == 1
