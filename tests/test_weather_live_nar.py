"""phase289 地方の当日の天候・馬場の記録(設計 reports/phase289_nar_weather_live_design.md 4 章)。5 本。DB と取得は使わない。"""
from __future__ import annotations

from datetime import datetime

import pytest

import weather_live_nar as wn

D = "2026-11-14"


def page(text: str) -> str:
    return f'<html><body><div class="RaceData01">{text}</div></body></html>'


def obs(rid: str, kind: str, known: str, text: str) -> dict:
    return wn.observe(D, rid, kind, f"{D}T{known}:00+09:00", page(text))


def at(hm: str) -> datetime:
    return datetime.fromisoformat(f"{D}T{hm}:00+09:00")


def test_page_without_value_keeps_previous_and_unknown_when_none():
    """「馬場:−」や欄の無いページで前の値を消したら、または一度も値が無いのに値を出したら落ちる。"""
    o = [obs("202650111401", "shutuba", "10:10", "10:45発走 / ダ1400m (右) / 天候:曇 / 馬場:稍"),
         obs("202650111402", "shutuba", "10:40", "11:15発走 / ダ1400m (右) / 馬場:−")]
    assert wn.pick(o, at("11:00"), "weather", "50")["weather"] == "曇"
    assert wn.pick(o, at("11:00"), "going", "50", "ダ")["going"] == "稍重"
    only_dash = [obs("202650111401", "shutuba", "08:34", "10:45発走 / ダ1400m (右) / 馬場:−")]
    assert wn.pick(only_dash, at("09:00"), "weather", "50") is None
    assert wn.pick(only_dash, at("09:00"), "going", "50", "ダ") is None


def test_going_words_normalized_and_unknown_not_defaulted():
    """「稍」「不」を稍重・不良に直さなかったら、または知らない語を良・晴にしたら落ちる。"""
    v = wn.parse_data01("15:35発走 / ダ1300m (右) / 天候:小雨 / 馬場:稍")
    assert (v["weather"], v["going"], v["surface"], v["post"]) == ("小雨", "稍重", "ダ", "15:35")
    assert wn.parse_data01("15:35発走 / ダ1300m (右) / 天候:曇 / 馬場:不")["going"] == "不良"
    odd = wn.parse_data01("15:35発走 / ダ1300m (右) / 天候:霧 / 馬場:泥")
    assert odd["weather"] is None and odd["going"] is None and len(odd["unknown"]) == 2


def test_asof_ignores_pages_known_after_t():
    """時刻 t の値に、t の後に取れたページを使ったら落ちる。"""
    o = [obs("202655111401", "shutuba", "12:00", "12:35発走 / ダ900m (右) / 天候:曇 / 馬場:良"),
         obs("202655111402", "shutuba", "12:30", "13:05発走 / ダ900m (右) / 天候:雨 / 馬場:良")]
    assert wn.pick(o, at("12:15"), "weather", "55")["weather"] == "曇"
    assert wn.pick(o, at("12:30"), "weather", "55")["weather"] == "雨"


def test_late_result_page_does_not_overwrite_newer_shutuba_and_surfaces_separate():
    """後から取れた前のレースの結果ページが新しい出馬表の値を上書きしたら、または芝の馬場でダートの馬場を上書きしたら落ちる。"""
    o = [obs("202635111401", "result", "11:20", "11:00発走 / ダ1000m (左) / 天候:曇 / 馬場:良"),
         obs("202635111402", "shutuba", "11:10", "11:30発走 / ダ1400m (左) / 天候:雨 / 馬場:稍"),
         obs("202635111403", "shutuba", "11:25", "12:00発走 / 芝1600m (左) / 天候:雨 / 馬場:重")]
    assert wn.pick(o, at("11:30"), "weather", "35")["weather"] == "雨"
    assert wn.pick(o, at("11:30"), "going", "35", "ダ")["going"] == "稍重"
    assert wn.pick(o, at("11:30"), "going", "35", "芝")["going"] == "重"


def test_reserved_window_not_read(tmp_path):
    """取り置きの窓(2026-07〜09)の日を読んだり、その窓にかかる期間を数えたりしたら落ちる。"""
    with pytest.raises(ValueError):
        wn.load_pages("2026-08-01", db=tmp_path / "none.db")
    with pytest.raises(SystemExit):
        wn.counts("2026-09-25", "2026-10-05", db=tmp_path / "none.db")
