"""scripts/backfill_blinker.py(phase35)の解析・保存のテスト(ネットワークなし、合成の HTML)。"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import backfill_blinker as bb  # noqa: E402

ROW = """<tr><td class="place">{place}</td><td class="waku"><img alt="枠1白"></td><td class="num">{num}</td>
<td class="horse"><div class="horse"><a href="/JRADB/accessU.html?CNAME=pw01dud002019102632/59">{name}</a>{icon}</div></td>
<td class="age">牡7</td></tr>"""
ICON = '<div class="icon blinker"><img src="/JRADB/img/kigo/icon_blinker.png" alt="ブリンカー着用"></div>'


def _page(rows):
    return "<table class='basic narrow-xy striped'><tr><th class='horse'>馬名</th></tr>" + "".join(rows) + "</table>"


def test_race_id_conversion():
    assert bb.race_id_of("pw01sde0105202604021120261004/81") == ("202605040211", "2026-10-04")
    assert bb.race_id_of("pw01srl00052026040220261004/96") is None
    assert bb.kaisai_date("pw01srl10082026040120261003/6D") == "2026-10-03"


def test_links_from_page():
    html = ("doAction('/JRADB/accessS.html', 'pw01skl10202510/1E'); doAction('/JRADB/accessS.html','pw01skl10202609/3B');"
            "doAction('/JRADB/accessO.html', 'pw15oli00/6D')")
    assert bb.month_links(html) == {"202510": "pw01skl10202510/1E", "202609": "pw01skl10202609/3B"}
    kaisai = '<a href="/JRADB/accessS.html?CNAME=pw01sde1004202504010120251018/98">1R</a>'
    assert bb.cnames_in(kaisai) == ["pw01sde1004202504010120251018/98"]
    assert bb.race_id_of("pw01sde1004202504010120251018/98") == ("202504040101", "2025-10-18")


def test_parse_result_blinker_dead_heat_and_scratch():
    html = _page([ROW.format(place="1", num=3, name="アルファ", icon=ICON),
                  ROW.format(place="1", num=7, name="ベータ", icon=""),  # 1着同着
                  ROW.format(place="取消", num=5, name="ガンマ", icon=ICON)])
    rows = bb.parse_result(html)
    assert [(r["num"], r["blinker"], r["place"]) for r in rows] == [(3, 1, "1"), (7, 0, "1"), (5, 1, "取消")]


def test_save_race_checks_date_and_names(tmp_path):
    extra = bb.open_extra(tmp_path / "extra.db")
    known = {"202605040211": ("2026-10-04", {3: "アルファ", 7: "ベータ(外)"})}
    rows = [{"num": 3, "name": "アルファ", "place": "1", "blinker": 1}, {"num": 7, "name": "ベータ", "place": "2", "blinker": 0}]
    assert bb.save_race(extra, "202605040211", "2026-10-04", rows, known) == "ok"
    assert extra.execute("SELECT n_rows, n_blinker, n_name_mismatch FROM blinker_races").fetchone() == (2, 1, 0)
    assert bb.save_race(extra, "202605040211", "2026-10-05", rows, known) == "date_mismatch"
    assert bb.save_race(extra, "209905040211", "2099-10-04", rows, known) == "not_in_db"
    assert extra.execute("SELECT count(*) FROM blinker").fetchone()[0] == 2  # 照合に失敗したレースの行は保存しない
    tables = {r[0] for r in extra.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"blinker", "blinker_races", "blinker_links", "blinker_kaisai"}
