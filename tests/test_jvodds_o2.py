"""phase155 O2(時系列オッズ 馬連)の読み取り・間引き・keiba_jv_umaren.db の守り。合成のレコードだけ(実データ・ネットワーク・JV-Link なし)。"""
import gzip
from pathlib import Path

import pytest

from jvodds import db_umaren as udb
from jvodds import fetch_o2, o1, o2


def _rec(kind="1", mmddhhmm="10251420", pairs=(("0102", "000025", "001"), ("0103", "001234", "002"), ("0104", "------", "---"),
                                                 ("0105", "099999", "090"), ("0106", "000000", "091")), sold="00000123456"):
    body = "".join(["O2", kind, "20261025", "2026", "1025", "05", "04", "08", "11", mmddhhmm, "16", "15", "7"])
    assert len(body) == 40
    pp = "".join(f"{num}{odds}{pop}" for num, odds, pop in pairs)
    pp += " " * (1989 - len(pp))
    rec = body + pp + sold
    assert len(rec) == 2040
    return rec


def test_parse_o2_fields_and_flags():
    r = o2.parse_o2(_rec() + "\r\n")
    assert r.data_kind == "1" and r.race_id == "202605040811" and r.race_date == "2026-10-25" and r.sale_flag == "7"
    assert r.announced_at == "2026-10-25T14:20:00+09:00" and r.n_entries == 16 and r.n_runners == 15 and r.sold == 123456
    assert r.pairs[0] == ("01-02", o1.OddsValue(2.5, "ok"), 1) and r.pairs[1][1].value == 123.4
    assert r.pairs[2] == ("01-04", o1.OddsValue(None, "scratched_before"), None)
    assert r.pairs[3][1] == o1.OddsValue(9999.9, "cap") and r.pairs[4][1].flag == "no_vote"
    assert len(r.pairs) == 5  # 登録なしの組は入れない


def test_parse_o2_errors_and_final():
    r = o2.parse_o2(_rec(kind="4", mmddhhmm="        "))
    assert r.data_kind == "4" and r.announced_at is None
    with pytest.raises(o1.ParseError):
        o2.parse_o2(_rec()[:-1])
    with pytest.raises(o1.ParseError):
        o2.parse_o2("O1" + _rec()[2:])
    with pytest.raises(o1.ParseError):
        o2.parse_o2(_rec(pairs=(("0201", "000025", "001"),)))  # 組番は小さい方が先
    assert o2.parse_pair_odds("******").flag == "scratched_after" and o2.parse_pair_odds("      ").flag == "blank"


def test_thin_keeps_last_45_minutes_and_finals():
    recs = [o2.parse_o2(_rec(mmddhhmm=t)) for t in ("10251000", "10251300", "10251340", "10251420")] + [o2.parse_o2(_rec(kind="4", mmddhhmm="        "))]
    kept, dropped = fetch_o2.thin(recs)
    assert dropped == 2 and [r.announced_at for r in kept] == ["2026-10-25T13:40:00+09:00", "2026-10-25T14:20:00+09:00", None]
    assert fetch_o2.thin([recs[-1]]) == ([recs[-1]], 0)


def test_ingest_dedupe_gzip_as_of_and_triggers(tmp_path):
    raw = tmp_path / "r.txt"
    raw.write_text("f1\t" + _rec(mmddhhmm="10251000") + "\nf1\t" + _rec(mmddhhmm="10251400") + "\nf1\t" + _rec(mmddhhmm="10251420") + "\nf1\t"
                   + _rec(kind="4", mmddhhmm="        ") + "\n", encoding="cp932")
    conn = udb.connect(tmp_path / "t.db")
    fetch_o2.ROOT = tmp_path
    ing = fetch_o2.ingest_file(conn, raw, "2026-10-26T21:00:00+09:00")
    assert ing["parsed"] == 4 and ing["thinned"] == 1 and ing["inserted"] == 15 and ing["dup_ignored"] == 0 and ing["kinds"] == {"1": 2, "4": 1}
    assert not raw.exists() and (tmp_path / "r.txt.gz").exists()
    with gzip.open(tmp_path / "r.txt.gz", "rb") as g:
        assert b"O2" in g.read()
    # 同じ本文をもう一度
    raw.write_bytes(gzip.open(tmp_path / "r.txt.gz", "rb").read())
    again = fetch_o2.ingest_file(conn, raw, "2026-10-26T22:00:00+09:00")
    assert again["inserted"] == 0 and again["dup_ignored"] == 15
    at, rows = udb.as_of_umaren(conn, "202605040811", "2026-10-25T14:25:00+09:00")
    assert at == "2026-10-25T14:20:00+09:00" and rows["01-02"]["odds"] == 2.5 and rows["01-04"]["flag"] == "scratched_before"
    assert udb.as_of_umaren(conn, "202605040811", "2026-10-25T14:10:00+09:00")[0] == "2026-10-25T14:00:00+09:00"
    assert udb.as_of_umaren(conn, "202605040811", "2026-10-25T10:30:00+09:00") is None  # 間引かれた 10:00 は無い、確定(区分 4)は返さない
    assert udb.retained_from(conn, "202605040811") == "2026-10-25T13:20:00+09:00" and ing["cut_at"] == "2026-10-25T13:20:00+09:00"
    assert udb.as_of_umaren(conn, "202605040811", "2026-10-25T13:30:00+09:00") is None  # 保持の中だが時点が無い(13:20〜14:00 の間)
    assert udb.retained_from(conn, "999999999999") is None
    assert ing["flags"] == {"ok": 6, "scratched_before": 3, "cap": 3, "no_vote": 3}  # 残した 3 レコード × 5 組
    with pytest.raises(Exception):
        conn.execute("UPDATE umaren_ts SET odds=1 WHERE pair='01-02'")
    with pytest.raises(Exception):
        conn.execute("DELETE FROM umaren_ts")
    conn.close()


def test_ingest_is_one_transaction_and_gz_verified(tmp_path, monkeypatch):
    raw = tmp_path / "r.txt"
    raw.write_text("f1\t" + _rec(mmddhhmm="10251420") + "\n", encoding="cp932")
    conn = udb.connect(tmp_path / "t.db")
    fetch_o2.ROOT = tmp_path

    def boom(*a, **k):
        raise RuntimeError("途中で落ちる")
    monkeypatch.setattr(fetch_o2, "thin", boom)
    with pytest.raises(RuntimeError):
        fetch_o2.ingest_file(conn, raw, "2026-10-26T21:00:00+09:00")
    assert conn.execute("SELECT count(*) FROM umaren_ts").fetchone()[0] == 0 and raw.exists()  # 何も入らず、生も消えない
    monkeypatch.undo()
    with pytest.raises(RuntimeError):
        fetch_o2.gzip_raw(raw, "0" * 64)  # gz の読み戻しが一致しなければ生を消さない
    assert raw.exists()
    conn.close()


def test_low_space_puts_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_o2, "BASE", tmp_path / "u")
    monkeypatch.setattr(fetch_o2, "STOP", tmp_path / "u" / "STOP")
    monkeypatch.setattr(fetch_o2, "free_gb", lambda path=None: 5.0)
    assert fetch_o2.stop_if_low_space(10.0) is True and (tmp_path / "u" / "STOP").exists()
    monkeypatch.setattr(fetch_o2, "free_gb", lambda path=None: 50.0)
    assert fetch_o2.stop_if_low_space(10.0) is False


def test_weekly_clears_only_own_low_space_stop(tmp_path, monkeypatch, capsys):
    """phase250 R10: 0B42 の週次の始めに、自分で置いた空き不足の STOP だけを C の空きが 15 GB 以上なら移す。"""
    import json

    stop = tmp_path / "u" / "STOP"
    monkeypatch.setattr(fetch_o2, "BASE", tmp_path / "u")
    monkeypatch.setattr(fetch_o2, "STOP", stop)
    monkeypatch.setattr(fetch_o2, "free_gb", lambda path=None: 9.0)
    assert fetch_o2.stop_if_low_space() is True
    d = json.loads(stop.read_text(encoding="utf-8"))
    assert d["set_by"] == "scripts/jvodds/fetch_o2.py" and d["self_placed"] is True and d["free_gb"] == 9.0
    assert fetch_o2.f0.clear_own_low_space_stop(stop, fetch_o2.f0.SELF_STOP_BY, lambda: 99.0) is None  # 0B41 の側の印ではない
    monkeypatch.setattr(fetch_o2.f0, "list_races", lambda a, b: [])
    seen = []
    monkeypatch.setattr(fetch_o2, "run_many", lambda races, mode, *a, **k: seen.append((mode, stop.exists())) or {"stopped": None})
    monkeypatch.setattr(fetch_o2, "free_gb", lambda path=None: 14.0)  # 15 GB 未満なら残す
    assert fetch_o2.main(["weekly"]) == 0 and seen[-1] == ("o2_weekly", True)
    monkeypatch.setattr(fetch_o2, "free_gb", lambda path=None: 16.0)
    assert fetch_o2.main(["weekly"]) == 0 and seen[-1] == ("o2_weekly", False)
    assert "STOP.cleared." in json.loads(capsys.readouterr().out.strip().splitlines()[-1])["stop_cleared"]
    stop.write_text("ユーザー", encoding="utf-8")  # ユーザーの STOP は外さない
    assert fetch_o2.main(["weekly"]) == 0 and seen[-1] == ("o2_weekly", True) and stop.read_text(encoding="utf-8") == "ユーザー"


def test_run_ps_passes_0b42_and_bufsize(tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        Path(cmd[cmd.index("-SummaryPath") + 1]).write_text('{"init_rc": 0, "open_rc": 0, "read_rc": 0, "records": 1}', encoding="utf-8")
    s = fetch_o2.run_ps("2026102505040811", tmp_path / "a" / "r.txt", tmp_path / "a" / "s.json", run=fake_run)
    cmd = seen["cmd"]
    assert cmd[cmd.index("-DataSpec") + 1] == "0B42" and cmd[cmd.index("-BufSize") + 1] == "2200" and s["records"] == 1


def test_db_path_is_separate_from_0b41():
    assert udb.DB_PATH.name == "keiba_jv_umaren.db" and fetch_o2.BASE.name == "umaren_ts" and fetch_o2.STOP.parent == fetch_o2.BASE
