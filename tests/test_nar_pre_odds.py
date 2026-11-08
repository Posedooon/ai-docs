"""phase235 地方のオッズのページ(nar_pre が予想の保存の後に 1 レース 1 回)とサイトの読み取り。"""
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import nar_pre as npre  # noqa: E402
import nar_predict as npd  # noqa: E402
import site_signals  # noqa: E402

JST = timezone(timedelta(hours=9))
DAY = "2026-11-08"


def _html(rows_win, rows_place, forecast=False):
    def table(rows):
        head = "予想オッズ" if forecast else "オッズ"
        return (f"<table class='RaceOdds_HorseList_Table'><tr><th>枠</th><th>馬番</th><th>馬名</th><th>{head}</th></tr>"
                + "".join(f"<tr><td>1</td><td>{n}</td><td class='Horse_Name'>{name}</td><td class='Odds'>{o}</td></tr>" for n, name, o in rows)
                + "</table>")
    return "<html><body>" + table(rows_win) + table(rows_place) + "</body></html>"


PAGE = _html([(1, "A", "2.5"), (2, "B", "8.0"), (3, "C", "取消")], [(1, "A", "1.1 - 1.4"), (2, "B", "2.0 - 3.5"), (3, "C", "取消")])


class FakeRunner:
    def __init__(self, page=PAGE, exc=None):
        self.page, self.exc, self.urls, self.net_max_wait, self.seen_wait = page, exc, [], 300.0, None

    def get(self, url, cache):
        self.urls.append(url)
        self.seen_wait = self.net_max_wait
        if self.exc:
            raise self.exc
        return self.page


def _clock(h, m):
    return lambda: datetime(2026, 11, 8, h, m, tzinfo=JST)


def test_parse_odds_page():
    st, why, q = npre.parse_odds_page(PAGE)
    assert st == "ok" and why is None
    assert q == {"1": {"win": 2.5, "place_low": 1.1, "place_high": 1.4}, "2": {"win": 8.0, "place_low": 2.0, "place_high": 3.5}}  # 取消は入れない
    assert npre.parse_odds_page("<html></html>")[0] == "no_table"
    assert npre.parse_odds_page(_html([(1, "A", "2.5")], [(1, "A", "1.1 - 1.4")]))[0] == "no_values"
    assert npre.parse_odds_page(_html([(1, "A", "2.5"), (2, "B", "3.0")], [], forecast=True))[0] == "forecast"


def test_fetch_odds_once_after_predictions(tmp_path):
    conn = sqlite3.connect(tmp_path / "n.db")
    r = FakeRunner()
    races = [("202644110801", "2026-11-08T12:00:00+09:00"), ("202644110802", "2026-11-08T11:33:00+09:00")]
    s = npre.fetch_odds(conn, r, DAY, races, _clock(11, 30), tmp_path, stop_files=())
    assert s == {"odds_fetched": 1, "odds_ok": 1, "odds_skipped": 1}  # 2 つ目は発走の 5 分前を過ぎた
    assert r.urls == [npre.ODDS_URL.format(race_id="202644110801")]
    assert r.seen_wait == npre.ODDS_NET_MAX_WAIT and r.net_max_wait == 300.0  # 取る間だけ通信の待ちを短く、終わったら戻す
    row = conn.execute("select status, source, quotes_json, body is not null, odds_as_of from nar_odds_pre").fetchone()
    assert row[0] == "ok" and row[1] == npre.ODDS_SOURCE and json.loads(row[2])["2"]["place_low"] == 2.0 and row[3] and row[4] is None
    j = npre.odds_journal(DAY, tmp_path)
    assert [x["result"] for x in j] == ["ok", "skipped"] and j[0]["n_place"] == 2
    s2 = npre.fetch_odds(conn, r, DAY, races, _clock(11, 31), tmp_path, stop_files=())  # 1 レース 1 回
    assert s2["odds_fetched"] == 0 and len(r.urls) == 1
    with pytest.raises(sqlite3.Error):  # 追記だけ
        conn.execute("delete from nar_odds_pre")
    with pytest.raises(sqlite3.Error):
        conn.execute("update nar_odds_pre set status='x'")


def test_fetch_odds_stops_and_limits(tmp_path):
    from keiba_ai.fetcher import RobotsDisallowedError
    conn = sqlite3.connect(tmp_path / "n.db")
    stop = tmp_path / "ODDS_STOP"
    stop.write_text("x", encoding="utf-8")
    r = FakeRunner()
    s = npre.fetch_odds(conn, r, DAY, [("r1", "2026-11-08T12:00:00+09:00")], _clock(11, 30), tmp_path, stop_files=(stop,))
    assert s["odds_skipped"] == 1 and r.urls == []  # 停止の印があれば待たずにやめる
    stop.unlink()
    r2 = FakeRunner(exc=npd.bf.Stop(2, "bot"))
    with pytest.raises(npd.bf.Stop):  # Bot 対策などの Stop はそのまま上へ(出馬表と同じ止まり方)
        npre.fetch_odds(conn, r2, DAY, [("r2", "2026-11-08T12:00:00+09:00")], _clock(11, 30), tmp_path, stop_files=())
    assert r2.net_max_wait == 300.0
    r3 = FakeRunner(exc=RobotsDisallowedError("no"))
    s3 = npre.fetch_odds(conn, r3, DAY, [("r3", "2026-11-08T12:00:00+09:00"), ("r4", "2026-11-08T12:00:00+09:00")], _clock(11, 30), tmp_path,
                         stop_files=(), odds_stop=stop)
    assert stop.exists() and len(r3.urls) == 1 and s3["odds_skipped"] == 1  # robots の不許可 → 印を置いてオッズの側だけ止める
    b = npre.Budget(DAY, limit=1, log_dir=tmp_path, name="odds_budget_test")
    r5 = FakeRunner()
    s5 = npre.fetch_odds(conn, r5, DAY, [("r5", "2026-11-08T12:00:00+09:00"), ("r6", "2026-11-08T12:00:00+09:00")], _clock(11, 30), tmp_path,
                         budget=b, stop_files=())
    assert s5["odds_fetched"] == 1 and s5["odds_skipped"] == 1 and len(r5.urls) == 1  # 1 日の上限
    assert (tmp_path / f"odds_budget_test_{DAY}.json").exists() and npre.ODDS_DAILY_PAGES == 80


def test_site_reads_pre_odds(tmp_path):
    db = tmp_path / "n.db"
    conn = sqlite3.connect(db)
    npre.ensure_odds_schema(conn)
    q = json.dumps({"1": {"win": 2.5, "place_low": 1.1, "place_high": 1.4}})
    for at, st in (("2026-11-08T10:50:00+09:00", "ok"), ("2026-11-08T11:30:00+09:00", "ok"), ("2026-11-08T11:40:00+09:00", "no_table"),
                   ("2026-11-08T12:01:00+09:00", "ok")):
        conn.execute("insert into nar_odds_pre (race_id, fetched_at, source, status, quotes_json) values (?,?,?,?,?)", ("r1", at, "x", st, q))
    conn.commit()
    conn.close()
    ro = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    got, at = site_signals.nar_pre_odds(ro, "r1", "2026-11-08T12:00:00+09:00")
    assert at == "2026-11-08T11:30:00+09:00" and got[1]["place_low"] == 1.1  # 60 分前〜発走の ok の最後
    assert site_signals.nar_pre_odds(ro, "r2", "2026-11-08T12:00:00+09:00") == ({}, None)
    assert site_signals.nar_pre_odds(sqlite3.connect(tmp_path / "empty.db"), "r1", "2026-11-08T12:00:00+09:00") == ({}, None)  # 表が無い
    assert site_signals.nar_pre_odds(ro, "r1", None) == ({}, None)
