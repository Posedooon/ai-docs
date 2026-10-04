"""血統の取得(phase29)の読み取りのテスト。合成の HTML を使う。ネットワークにはアクセスしない。"""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backfill_pedigree as bp  # noqa: E402

HTML = """<table class="blood_table detail"><tr>
<td rowspan="16"><a href="https://db.netkeiba.com/horse/2014106083/">スワーヴリチャード</a> 2014 <a href="https://db.netkeiba.com/horse/ped/2014106083/">血統</a></td>
<td rowspan="8"><a href="https://db.netkeiba.com/horse/2001103038/">ハーツクライ</a></td></tr>
<tr><td rowspan="8"><a href="https://db.netkeiba.com/horse/2005110048/">ピラミマ</a></td></tr>
<tr><td rowspan="16"><a href="https://db.netkeiba.com/horse/2012104903/">ロカ</a></td>
<td rowspan="8"><a href="https://db.netkeiba.com/horse/000a011996/">ハービンジャー</a></td></tr>
<tr><td rowspan="8"><a href="https://db.netkeiba.com/horse/2006103163/">ランズエッジ</a></td></tr></table>"""


def test_parse_pedigree():
    p = bp.parse_pedigree(HTML)
    assert p["sire_name"] == "スワーヴリチャード" and p["sire_id"] == "2014106083"
    assert p["dam_name"] == "ロカ" and p["dam_sire_name"] == "ハービンジャー" and p["dam_sire_id"] == "000a011996"
    assert p["sire_sire_name"] == "ハーツクライ" and p["sire_dam_name"] == "ピラミマ"
    assert bp.parse_pedigree("<html></html>") is None


def test_target_ids_skip_done(tmp_path, monkeypatch):
    src = tmp_path / "s.db"
    c = sqlite3.connect(src)
    c.execute("create table entries (horse_id text)")
    c.executemany("insert into entries values (?)", [("a",), ("b",), ("b",), (None,)])
    c.commit()
    monkeypatch.setattr(bp, "SOURCES", (src,))
    extra = sqlite3.connect(tmp_path / "e.db")
    bp.init_db(extra)
    extra.execute("insert into pedigree (horse_id, status) values ('a','ok')")
    assert bp.target_ids(extra) == ["b"]
