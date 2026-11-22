"""ばんえいの血統の取得(phase331)。合成のデータを使い、ネットワークにはアクセスしない。"""

import sqlite3
import zlib

import banei_pedigree as bpd

TABLE = """<table class="blood_table"><tr>
<td rowspan="16"><a href="https://db.netkeiba.com/horse/B200000001/">チチ</a></td>
<td rowspan="8"><a href="https://db.netkeiba.com/horse/B200000002/">チチチチ</a></td></tr>
<tr><td rowspan="8"></td></tr>
<tr><td rowspan="16"><a href="https://db.netkeiba.com/horse/B200000003/">ハハ</a></td>
<td rowspan="8"><a href="https://db.netkeiba.com/horse/B200000004/">ハハチチ</a></td></tr>
<tr><td rowspan="8"></td></tr></table>"""


def _dbs(tmp_path, page_ids):
    pc = sqlite3.connect(tmp_path / "p.db")
    pc.execute("create table page (race_id text, body blob)")
    html = "".join(f'<a href="https://db.netkeiba.com/horse/{h}/">x</a>' for h in page_ids)
    pc.execute("insert into page values ('r1', ?)", (zlib.compress(html.encode()),))
    ped = sqlite3.connect(tmp_path / "e.db")
    bpd.init_db(ped)
    return pc, ped


def test_target_ids_skips_saved_and_exhausted_and_non_banei(tmp_path):
    """取得済み・上限まで読めなかった馬を取り直したり、B 以外(中央・地方)の ID を拾ったりすると落ちる。"""
    pc, ped = _dbs(tmp_path, ["B201600001", "B201600002", "B201600003", "2019105219"])
    bpd.save(ped, "B201600001", f'<a href="/horse/B201600001/">本人</a>{TABLE}'.encode())
    for _ in range(bpd.MAX_TRIES):
        bpd.save(ped, "B201600002", b"<html>no table</html>")
    assert bpd.target_ids(pc, ped) == ["B201600003"]


def test_page_without_own_id_is_not_saved_as_unknown(tmp_path):
    """本人の ID の無いページ(案内・別の馬)を「祖先不明」の行として保存すると落ちる。空欄は NULL で残す。"""
    _, ped = _dbs(tmp_path, [])
    assert bpd.save(ped, "B201600009", TABLE.encode()) == "id_mismatch"
    assert ped.execute("select count(*) from pedigree").fetchone()[0] == 0
    assert bpd.save(ped, "B201600009", f'<a href="/horse/B201600009/">本人</a>{TABLE}'.encode()) == "ok"
    row = ped.execute("select dam_name, sire_dam_name, dam_dam_name from pedigree").fetchone()
    assert row == ("ハハ", None, None)
    assert ped.execute("select count(*) from fail").fetchone()[0] == 0
