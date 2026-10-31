"""phase171 馬連の土台(T−10)。合成の DB と Race だけ。"""
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase146_retro as pr  # noqa: E402
import umaren_band_roi as ub  # noqa: E402
from jvodds import db_umaren as udb  # noqa: E402


def _row(rid, kind, at, pair, odds, flag="ok"):
    return (rid, kind, at, "2026-10-30T00:00:00+09:00", pair, odds, flag, 1, 16, 16, "7", 100, "f", "s")


def _race(n=6, scratched=(), win=None, pay=None):
    r = pr.Race("202106010101", "2021-01-10", "芝", "", "")
    for i in range(1, n + 1):
        gone = i in scratched
        r.runners[i] = pr.Runner(i, f"h{i}", None if gone else i, None if gone else 5.0, None if gone else i, None)
    r.t10 = win
    r.pay = pay if pay is not None else {"馬連": {"1-2": 450}}
    return r


def test_band_edges():
    assert ub.band_of(4.9) == "<5"
    assert ub.band_of(5.0) == "5-10"
    assert ub.band_of(299.9) == "100-300"
    assert ub.band_of(9999.9) == "300+"


def test_snapshot_latest_before_t_and_window(tmp_path):
    c = udb.connect(tmp_path / "u.db")
    rid = "202106010101"
    c.executemany("INSERT INTO umaren_ts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
        _row(rid, "1", "2021-01-10T15:20:00+09:00", "01-02", 8.0),
        _row(rid, "1", "2021-01-10T15:24:00+09:00", "01-02", 9.0),
        _row(rid, "1", "2021-01-10T15:24:00+09:00", "03-04", None, "scratched_before"),
        _row(rid, "1", "2021-01-10T15:27:00+09:00", "01-02", 99.0),   # T(15:25)より後は使わない
        _row(rid, "4", "2021-01-10T15:40:00+09:00", "01-02", 9.5)])
    t = datetime.fromisoformat("2021-01-10T15:25:00+09:00")
    at, odds = ub.umaren_snapshot(c, rid, t)
    assert at == "2021-01-10T15:24:00+09:00" and odds == {"01-02": 9.0}  # 取消の組は入れない
    assert ub.umaren_snapshot(c, rid, datetime.fromisoformat("2021-01-10T15:30:00+09:00")) is not None
    assert ub.umaren_snapshot(c, rid, datetime.fromisoformat("2021-01-10T15:33:00+09:00")) is None  # 15:27 より 5 分超古い → 欠け


def test_race_bets_bands_and_refund():
    odds = {"01-02": 4.5, "01-03": 12.0, "02-03": 30.0, "03-06": 60.0}
    c = ub.race_bets(_race(scratched=(6,)), odds)  # 6 番は T の後に取消 → 03-06 は返還
    assert c["bands"] == {"<5": [1, 450, 1], "10-20": [1, 0, 0], "20-50": [1, 0, 0]}
    assert c["s1"] is None


def test_race_bets_excludes():
    odds = {"01-02": 4.5}
    assert ub.race_bets(_race(n=5, scratched=(5,)), odds) is None  # 取消を除いて 4 頭
    assert ub.race_bets(_race(pay={"単勝": {"1": 200}}), odds) is None  # 馬連の払戻の行なし


def test_s1_pairs_tie_by_number():
    assert ub.s1_pairs({3: 1.4, 1: 5.0, 2: 5.0, 4: 8.0, 5: 9.0}) == ["01-03", "02-03", "03-04"]
    assert ub.s1_pairs({1: 1.5, 2: 3.0}) == []
    assert ub.s1_pairs(None) == []


def test_race_bets_s1_and_payout_key():
    odds = {"01-02": 3.0, "01-03": 9.0, "01-04": 15.0, "02-03": 20.0}
    pay = {"馬連": {"3-1": 900}}  # payouts の "3-1" → "01-03"
    c = ub.race_bets(_race(win={1: 1.3, 2: 6.0, 3: 7.0, 4: 9.0, 5: 20.0, 6: 30.0}, pay=pay), odds)
    assert c["s1"] == [3, 900, 1]
    assert c["bands"]["5-10"] == [1, 900, 1]


def test_tally_summary():
    r = _race()
    races, snaps = {r.rid: r}, {r.rid: ("x", {"01-02": 4.5, "01-03": 12.0})}
    t = ub.tally(races, snaps)
    assert t["races_used"] == 1 and t["bands"]["<5"]["roi"] == 4.5 and t["bands"]["10-20"]["roi"] == 0.0
    assert t["bands"]["300+"]["n"] == 0 and t["s1"]["races"] == 0
