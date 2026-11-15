"""phase288 当日の中央の天候・馬場(設計 reports/phase288_weather_live_design.md 5 章)。今は 1・2 本目(WE の読みとたたみ方)。
3・4 本目(取れた時刻の写しの選び方・守る窓)は開催日の常駐(run)と一緒に足す。JV-Link は呼ばない。"""
from __future__ import annotations

from datetime import datetime

import weather_live as wl

D = "2026-11-15"


def we(jyo: str, hhmm: str, kind: str, w: str, t: str, d: str, pw: str = "0", pt: str = "0", pd: str = "0",
       kubun: str = "1", day: str = "20261115", order: int = 0) -> dict:
    """仕様 102 の並びで WE の 1 行(40 バイト)を作って読む。"""
    rec = f"WE{kubun}{day}{day[:4]}{day[4:]}{jyo}0504{day[4:]}{hhmm}{kind}{w}{t}{d}{pw}{pt}{pd}".encode("ascii")
    assert len(rec) == 40
    return wl.parse_we(rec, order)


def test_change_rows_do_not_erase_and_fold_by_announced_time():
    """変更識別 2 の行(馬場 0)で芝・ダートの今の値を消したら、または発表時刻でなく行の順でたたんだら落ちる。"""
    rows = [we("03", "0830", "1", "1", "1", "1", order=0),                 # 初め: 晴・芝 良・ダ 良
            we("03", "1130", "2", "2", "0", "0", "3", order=1),            # 11:30 天候の変更: 雨 → 曇(馬場は 0)
            we("03", "1015", "2", "3", "0", "0", "1", order=2),            # 10:15 天候の変更: 晴 → 雨。応答の中では後ろ
            we("03", "1210", "3", "0", "2", "2", "0", "1", "1", order=3)]  # 12:10 馬場の変更: 稍重・稍重(天候は 0)
    st, flags = wl.fold(rows, D)
    assert flags == []
    assert (st["03"]["weather"]["value"], st["03"]["turf"]["value"], st["03"]["dirt"]["value"]) == ("曇", "稍重", "稍重")
    mid, _ = wl.fold(rows, D, until=datetime.fromisoformat(f"{D}T11:00:00+09:00"))
    assert (mid["03"]["weather"]["value"], mid["03"]["turf"]["value"]) == ("雨", "良")


def test_zero_codes_stay_unknown_and_bad_rows_are_flagged():
    """コード 0 の項目を晴・良として出したら、またはデータ区分が 1 でない行・別の日の行を読んだら落ちる(確認できない)。"""
    rows = [we("05", "0900", "2", "1", "0", "0", order=0),                    # 天候だけ分かる(馬場は 0)
            we("08", "0900", "1", "2", "3", "3", kubun="0", order=1),         # データ区分 0
            we("08", "0905", "1", "2", "3", "3", day="20261114", order=2)]    # 別の日
    st, flags = wl.fold(rows, D)
    assert st["05"]["weather"]["value"] == "晴"
    assert st["05"]["turf"] is None and st["05"]["dirt"] is None
    assert "08" not in st and len(flags) == 2
