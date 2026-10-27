"""phase130 O1(時系列オッズ 単複枠)の読み取りと keiba_jv_odds.db の守り。合成のレコードだけ(実データ・ネットワークなし)。"""
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jvodds import db as jdb  # noqa: E402
from jvodds import fetch, o1  # noqa: E402


def _rec(kind="1", mmddhhmm="10251420", wins=((1, "0025", "01"), (2, "0123", "02"), (3, "----", "  "), (4, "9999", "03")),
         places=((1, "0011", "0013", "01"), (2, "0034", "0051", "02")), sold="00000123456"):
    s = ["O1", kind, "20261025", "2026", "1025", "05", "04", "08", "11", mmddhhmm, "16", "15", "7", "7", "7", "3"]
    body = "".join(s)
    assert len(body) == 43
    win = ""
    for num, odds, pop in wins:
        win += f"{num:02d}{odds}{pop}"
    win += " " * (224 - len(win))
    place = ""
    for num, lo, hi, pop in places:
        place += f"{num:02d}{lo}{hi}{pop}"
    place += " " * (336 - len(place))
    waku = " " * 324
    rec = body + win + place + waku + sold + "00000654321" + "00000000000"
    assert len(rec) == 960
    return rec


def test_parse_o1_fields():
    r = o1.parse_o1(_rec() + "\r\n")
    assert r.data_kind == "1" and r.race_id == "202605040811" and r.race_date == "2026-10-25"
    assert r.announced_at == "2026-10-25T14:20:00+09:00" and r.n_entries == 16 and r.n_runners == 15 and r.place_pay_key == "3"
    assert r.win[0] == (1, o1.OddsValue(2.5, "ok"), 1) and r.win[1][1].value == 12.3
    assert r.win[2][1] == o1.OddsValue(None, "scratched_before") and r.win[2][2] is None
    assert r.win[3][1] == o1.OddsValue(999.9, "cap")
    assert r.place[0] == (1, o1.OddsValue(1.1, "ok"), o1.OddsValue(1.3, "ok"), 1)
    assert r.win_sold == 123456 and r.place_sold == 654321


def test_parse_o1_final_has_no_announced_at_and_errors():
    r = o1.parse_o1(_rec(kind="4", mmddhhmm="        "))
    assert r.data_kind == "4" and r.announced_at is None
    with pytest.raises(o1.ParseError):
        o1.parse_o1(_rec()[:-1])
    with pytest.raises(o1.ParseError):
        o1.parse_o1("O2" + _rec()[2:])
    with pytest.raises(o1.ParseError):
        o1.parse_o1(_rec(mmddhhmm="13991420"))
    assert o1.parse_odds("0000") == o1.OddsValue(None, "no_vote") and o1.parse_odds("****").flag == "scratched_after"
    assert o1.parse_odds("    ").flag == "blank"


def test_rt_key():
    assert o1.rt_key("202605040811", "2026-10-25") == "2026102505040811"
    with pytest.raises(ValueError):
        o1.rt_key("202605040811", "2025-10-25")


def test_db_append_only_dedupe_and_as_of(tmp_path):
    raw = tmp_path / "r.txt"
    raw.write_text("f1\t" + _rec(mmddhhmm="10251400") + "\nf1\t" + _rec(mmddhhmm="10251420") + "\nf1\t" + _rec(kind="4", mmddhhmm="        ") + "\n",
                   encoding="cp932")
    conn = jdb.connect(tmp_path / "t.db")
    fetch.ROOT = tmp_path  # src_file を相対にするため
    ing = fetch.ingest_file(conn, raw, "2026-10-26T21:00:00+09:00")
    assert ing["parsed"] == 3 and ing["inserted"] == 12 and ing["dup_ignored"] == 0 and ing["bad"] == 0 and ing["kinds"] == {"1": 2, "4": 1}
    again = fetch.ingest_file(conn, raw, "2026-10-26T22:00:00+09:00")
    assert again["inserted"] == 0 and again["dup_ignored"] == 12  # 二重に入らない
    # 発走前として読めるのは区分 1 かつ 発表時刻 ≤ 判断時刻
    at, rows = jdb.as_of(conn, "202605040811", "2026-10-25T14:25:00+09:00")
    assert at == "2026-10-25T14:20:00+09:00" and rows[1]["win"] == 2.5 and rows[3]["win_flag"] == "scratched_before"
    at2, _ = jdb.as_of(conn, "202605040811", "2026-10-25T14:10:00+09:00")
    assert at2 == "2026-10-25T14:00:00+09:00"
    assert jdb.as_of(conn, "202605040811", "2026-10-25T13:00:00+09:00") is None  # 確定(区分 4)は返さない
    with pytest.raises(Exception):
        conn.execute("UPDATE odds_ts SET win_odds=1 WHERE horse_number=1")
    with pytest.raises(Exception):
        conn.execute("DELETE FROM odds_ts")
    conn.close()


def test_wait_for_training_slot():
    waited = []
    t = datetime(2026, 10, 28, 14, 5).astimezone()
    assert fetch.wait_for_training_slot(t, sleep=waited.append) == 600.0 and waited == [600.0]
    assert fetch.wait_for_training_slot(datetime(2026, 10, 28, 14, 16).astimezone(), sleep=waited.append) == 0.0
