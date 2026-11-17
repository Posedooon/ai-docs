"""phase288・289 当日の天候・馬場の画面(scripts/site_weather.py)のテスト 4 本。JV-Link もページも読まない(置き場は一時の場所)。"""
import json
from datetime import datetime

import pytest

import site_weather as sw
import weather_live_run as wr

D = "2026-11-21"
JST = wr.JST


def _t(hm: str, day: str = D) -> datetime:
    return datetime.fromisoformat(f"{day}T{hm}:00+09:00")


def _snap(slot, hm: str, state: dict) -> dict:
    return {"kind": "result", "slot": slot, "called": True, "called_at": f"{D}T{hm}:00+09:00", "class": "ok", "snapshot": True,
            "state": state}


def _st(weather: str, turf: str, dirt: str) -> dict:
    return {"05": {"weather": {"value": weather}, "turf": {"value": turf}, "dirt": {"value": dirt}}}


@pytest.fixture
def base(tmp_path, monkeypatch):
    cfg = tmp_path / "weather_display.json"
    cfg.write_text(json.dumps({"start": D}), encoding="utf-8")
    monkeypatch.setattr(sw, "CONFIG", cfg)
    sw._CACHE.clear()
    rows = [{"kind": "anchor", "slot0_at": f"{D}T08:40:00+09:00", "every_min": 15},
            _snap(0, "10:00", _st("曇", "良", "稍重")), _snap(1, "12:15", _st("小雨", "稍重", "重"))]
    (tmp_path / f"calls_{D}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    hist = {"05": [{"kind": "初めの状態", "at": None, "now": {"weather": "2", "turf": "1", "dirt": "2"}}]}
    (tmp_path / f"{D}.json").write_text(json.dumps({"day": D, "history": hist}, ensure_ascii=False), encoding="utf-8")
    nar = {"tracks": {"36": {"weather": {"value": "曇"}, "going": {"ダ": {"value": "重"}},
                             "history": {"天候": [{"from": "晴", "to": "曇"}], "馬場 ダ": [{"from": "稍重", "to": "重"}]}}},
           "races": {"202636112101": {"surface": "ダ", "before_post": {"weather": {"value": "晴"}, "going": {"value": "稍重"}},
                                      "result": {"weather": "曇", "going": "重"}},
                     "202636112108": {"surface": "ダ", "before_post": {"weather": {"value": "曇"}, "going": {"value": "重"}}},
                     "202636112105": {"surface": "ダ", "before_post": {"weather": {"value": "確認できない"}, "going": {"value": "稍重"}}}}}
    (tmp_path / f"nar_{D}.json").write_text(json.dumps(nar, ensure_ascii=False), encoding="utf-8")
    yield tmp_path
    sw._CACHE.clear()


def _row(rid: str, post: str, surface: str = "芝") -> dict:
    return {"rid": rid, "date": D, "surface": surface, "post_time": f"{D}T{post}:00+09:00"}


def test_central_going_change_arrow_and_unknown_hidden(base):
    """馬場がその日の初めの値から変わったときに「良→稍重」を出さなかったら、または分からない項目(記録の無い場)を
    晴・良などとして出したら落ちる。"""
    now = _t("13:00")
    assert sw.central_race(_row("202605050411", "15:20"), now, base) == "小雨 · 芝 <b>良→稍重</b>"
    assert sw.central_track(D, "05", now, base) == "小雨 · 芝 <b>良→稍重</b> · ダ <b>稍重→重</b>"
    assert sw.central_race(_row("202608050411", "15:30"), now, base) == "" and sw.central_track(D, "08", now, base) == ""


def test_central_after_post_shows_value_at_post(base):
    """発走の後のレースに、発走より後に取れた写しの値(後の馬場の変化)を出したら落ちる。"""
    assert sw.central_race(_row("202605050402", "11:00"), _t("13:00"), base) == "曇 · 芝 良"


def test_nar_uses_before_post_value_and_track_first(base):
    """地方のレースに結果ページの値を出したら、場のその日の初めの値からの変化を矢印にしなかったら、または「確認できない」を
    そのまま出したら落ちる。"""
    assert sw.nar_race("202636112101", D, base) == "晴 · ダ 稍重"
    assert sw.nar_race("202636112105", D, base) == "ダ 稍重"
    assert sw.nar_race("202636112108", D, base) == "曇 · ダ <b>稍重→重</b>"
    assert sw.nar_track(D, "36", base) == "曇 · ダ <b>稍重→重</b>"


def test_not_shown_before_start(base):
    """始める日(config の start)より前の日に出したら落ちる(戻すときは start を 2099-01-01 にする)。"""
    day = "2026-11-20"
    for name in (f"calls_{D}.jsonl", f"{D}.json", f"nar_{D}.json"):
        (base / name.replace(D, day)).write_bytes((base / name).read_bytes())
    row = {**_row("202605050411", "15:20"), "date": day, "post_time": f"{day}T15:20:00+09:00"}
    assert sw.central_race(row, _t("13:00", day), base) == "" and sw.central_track(day, "05", _t("13:00", day), base) == ""
    assert sw.nar_race("202636112101", day, base) == "" and sw.nar_track(day, "36", base) == ""
