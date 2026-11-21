"""phase325 気象庁の 10 分値の取得と読み解き(設計 reports/phase325_wind_design.md 7 章のテスト 1・2・6)。"""

from __future__ import annotations

from datetime import datetime

import pytest
import requests_mock

import phase325_jma_fetch as j

NIGHT = "2026-11-21"
NOW = datetime(2026, 11, 21, 21, 0, tzinfo=j.JST)


def test_label_after_post_time_takes_next_interval():
    """1. 発走時刻から 10 分値の行を選ぶとき、1 つ前の行(札は区間の終わりなので 15:40 の行は 15:30〜15:40)を選ぶように変えたら落ちる。"""
    assert j.label_after("15:40") == "15:50"
    assert j.label_after("15:39") == "15:40"


def test_unreadable_wind_tokens_are_none_not_zero():
    """2. 欠測の記号(]・×・///・空白・#・--)を 0 m/s と読むように変えたら落ちる。静穏だけは 0 m/s・向き無し、「)」の値は使う。"""
    for speed, direction in [("]", "北"), ("3.5]", "北"), ("×", "北"), ("///", "北"), ("", "北"), ("3.5#", "北"),
                             ("--", "北"), ("3.5", "×")]:
        assert j.read_wind(speed, direction) == (None, None, False), (speed, direction)
    assert j.read_wind("0.1", "静穏") == (0.0, None, True)
    assert j.read_wind("3.5 )", "北東") == (3.5, 45.0, False)


@pytest.mark.parametrize("status, body", [(429, b""), (503, b""), (404, b""), (500, b""), (403, b""),
                                          (200, b"<html><body>no table</body></html>")])
def test_error_stops_whole_fetch_without_next_request(tmp_path, status, body):
    """6. 429・503 を打ち直す、ほかの HTTP エラー・Bot 対策・形の違う 200 のページで FETCH_STOP を置かずに次の日へ進む、
    形の違うページを保存する(保存済みの日は二度と取らないので誤りが残る)、のどれかに変えたら落ちる。"""
    paths = j.Paths(tmp_path)
    targets = [("05", "2014-06-07"), ("05", "2014-06-08")]
    with requests_mock.Mocker() as m:
        m.get("https://www.data.jma.go.jp/robots.txt", status_code=404)
        m.get(j.page_url(*targets[0]), status_code=status, content=body)
        m.get(j.page_url(*targets[1]), status_code=200, content=b"")
        fetcher = j.make_fetcher(paths, lambda: NOW, NIGHT, sleep=lambda s: None)
        out = j.run_night(targets, fetcher, paths, NIGHT, lambda: NOW)
    pages = [r for r in m.request_history if "10min_" in r.url]
    assert out["ended"] == "FETCH_STOP" and paths.stop.exists()
    assert len(pages) == 1
    assert not any(paths.raw("1133", d).exists() for _, d in targets)
