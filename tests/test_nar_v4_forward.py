"""phase122 地方 v4 の Forward(境界・見切り・出馬表の窓・除外)のテスト。合成の入力だけ、DB は読まない。"""

import sqlite3
import sys
import zlib
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import nar_v4_forward as fw  # noqa: E402


def test_spending_function():
    assert abs(fw.spend(1.0, 0.025) - 0.025) < 1e-9
    assert fw.spend(0.33, 0.025) < 0.001  # OBF 型: 早い時点はほとんど使わない
    assert fw.spend(0.5, 0.025) < fw.spend(0.8, 0.025) < 0.025


def test_boundaries_known_values():
    # Lan–DeMets(OBF 型)、3 回等間隔、片側 0.025 の既知の値 3.71 / 2.51 / 1.99
    b = fw.boundaries([1 / 3, 2 / 3, 1.0], 0.025)
    assert abs(b[0] - 3.71) < 0.03 and abs(b[1] - 2.51) < 0.03 and abs(b[2] - 1.99) < 0.03
    one = fw.boundaries([1.0], 0.025)
    assert abs(one[0] - 1.96) < 0.02  # 1 回だけなら普通の片側 0.025
    assert fw.boundaries([0.2, 0.6, 1.0])[0] > fw.boundaries([0.5, 0.8, 1.0])[0]  # 早いほど高い壁


def test_final_spends_all_when_short():
    b_short = fw.boundaries([0.3, 0.6, 0.8], 0.025)  # 件数が足りずに終わるとき、最後は残りを全部使う
    b_full = fw.boundaries([0.3, 0.6, 1.0], 0.025)
    assert b_short[2] < b_full[2] + 0.1 and b_short[:2] == b_full[:2]


def test_conditional_power_monotone():
    assert fw.conditional_power(0.0, 0.5, 2.0) < 0.2
    assert fw.conditional_power(2.0, 0.5, 2.0) > fw.conditional_power(1.0, 0.5, 2.0)
    assert fw.conditional_power(1.0, 1.0, 2.0) is None


def test_decide():
    assert fw.decide(0.004, 2.5, 2.4, 0.5, 0.003, False, 0.2) == "採用"
    assert fw.decide(0.002, 2.5, 2.4, 0.5, 0.003, False, 0.2) == "続ける"  # z は越えたが点推定 < M
    assert fw.decide(-0.001, -0.5, 2.4, 0.5, 0.003, False, 0.2) == "見切り(不通過)"
    assert fw.decide(0.001, 0.5, 2.4, 0.1, 0.003, False, 0.2) == "見切り(不通過)"
    assert fw.decide(0.002, 1.5, 2.0, None, 0.003, True, 0.2) == "不採用"
    assert fw.decide(0.004, 1.5, 2.0, 0.5, 0.003, False, 0.2) == "続ける"


def test_add_months():
    assert fw.add_months(date(2026, 11, 30), 6) == date(2027, 5, 30)
    assert fw.add_months(date(2026, 10, 31), 4) == date(2027, 2, 28)
    assert fw.add_months(date(2026, 12, 1), 2) == date(2027, 2, 1)


def _snapshot_db():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE nar_shutuba (race_id TEXT, fetched_at TEXT, sha256 TEXT, body BLOB)")
    c.execute("CREATE TABLE nar_predictions (prediction_id INTEGER PRIMARY KEY, race_id TEXT, race_date TEXT, post_time TEXT)")
    c.execute("INSERT INTO nar_predictions (race_id, race_date, post_time) VALUES ('r1', '2026-12-01', '2026-12-01T15:00:00+09:00')")
    for at, s in (("2026-12-01T08:30:00+09:00", "morning"), ("2026-12-01T14:30:00+09:00", "pre1"), ("2026-12-01T14:40:00+09:00", "pre2"),
                  ("2026-12-01T14:50:00+09:00", "late")):
        c.execute("INSERT INTO nar_shutuba VALUES ('r1', ?, ?, ?)", (at, s, zlib.compress(s.encode())))
    return c


def test_snapshot_window_picks_last_in_window():
    c = _snapshot_db()
    row = fw.snapshot_for(c, "r1", "2026-12-01T15:00:00+09:00")
    assert row[1] == "pre2"  # −35〜−15 分の最後(−10 分の late は使わない、朝も使わない)
    assert fw.post_times(c, ("2026-12-01", "2026-12-01")) == {"r1": ("2026-12-01", "2026-12-01T15:00:00+09:00")}
    assert fw._html(zlib.compress(b"abc")) == "abc"


def test_runners_exclusion_reasons(monkeypatch):
    ents = [{"horse_id": "a", "horse_number": 1, "scratched": False}, {"horse_id": "b", "horse_number": 2, "scratched": False},
            {"horse_id": "c", "horse_number": 3, "scratched": True}, {"horse_id": "d", "horse_number": 4, "scratched": False}]
    monkeypatch.setattr(fw.nar, "parse_nar_shutuba", lambda html, rid: {"entries": ents})
    monkeypatch.setattr(fw.ex, "parse", lambda html: {1: {"odds": 2.0}, 2: {"odds": 3.0}, 3: {"odds": None}, 4: {"odds": 9.0}})
    runners, why = fw.runners_from_html("x", "r1")
    assert why is None and [r["horse_number"] for r in runners] == [1, 2, 4]  # 取消は出走から外す
    monkeypatch.setattr(fw.ex, "parse", lambda html: {1: {"odds": 2.0}, 2: {"odds": None}, 4: {"odds": 9.0}})
    assert fw.runners_from_html("x", "r1")[1] == "odds_missing"
    monkeypatch.setattr(fw.nar, "parse_nar_shutuba", lambda html, rid: {"entries": ents[:2]})
    assert fw.runners_from_html("x", "r1")[1] == "few_runners"


def test_to_row_uses_snapshot_odds_and_results():
    rec = {"rid": "202644120101", "date": "2026-12-01", "runners": [{"horse_id": "a", "horse_number": 1, "odds": 2.0}, {"horse_id": "b", "horse_number": 2, "odds": 4.0},
                                                                   {"horse_id": "c", "horse_number": 3, "odds": 8.0}],
           "finish": {"a": 2, "b": 1, "c": None}, "final_odds": {"a": 2.5, "b": 3.5, "c": None}}
    r = fw.to_row(rec)
    assert r.win_odds["a"] == 2.0 and r.finish["b"] == 1 and r.finish["c"] == fw.DNF_POSITION
    q = fw.v4.market_q(r)
    assert abs(q.sum() - 1) < 1e-9
    assert fw.to_row(rec, "final").win_odds["a"] == 2.5


def test_block_boot_shape():
    b = fw.block_boot(np.array([0.1, 0.2, -0.1, 0.0]), ["d1", "d1", "d2", "d2"], 200, 0)
    assert b.shape == (200,) and abs(b.mean() - 0.05) < 0.1
