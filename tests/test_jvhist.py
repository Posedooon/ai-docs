"""phase163 蓄積系 RACE の読み取り・取り込み・R の規則・列の許可リスト(合成のレコードだけ。実データ・JV-Link なし)。"""
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jvhist import fetch as F  # noqa: E402
from jvhist import load as L  # noqa: E402
from jvhist import records as R  # noqa: E402
from jvhist import rules as RU  # noqa: E402


def _put(buf: bytearray, pos1: int, text: str, width: int | None = None, fill: bytes = b" ") -> None:
    """1 始まりの位置に cp932 で置く。"""
    b = text.encode("cp932")
    if width is not None:
        b = b + fill * (width - len(b)) if len(b) < width else b[:width]
    buf[pos1 - 1:pos1 - 1 + len(b)] = b


def _blank(n: int) -> bytearray:
    return bytearray(b" " * n)


def ra(kind="7", date="20210110", jj="06", kk="01", hh="02", rr="05", made="20210111", track="24", type_code="12", cond="703",
       dist="1800", post="1235", n_ent="16", n_run="15", name="サラ系３歳未勝利"):
    b = _blank(R.RA_LEN)
    _put(b, 1, "RA" + kind + made + date[:4] + date[4:] + jj + kk + hh + rr)
    _put(b, 33, name, 60, b"\x81\x40")
    _put(b, 615, " ")
    _put(b, 617, type_code)
    _put(b, 619, "000")
    _put(b, 622, "1")
    _put(b, 623, "000000000000")
    _put(b, 635, cond)
    _put(b, 698, dist)
    _put(b, 706, track)
    _put(b, 710, "A ")
    _put(b, 874, post)
    _put(b, 882, n_ent + n_run + n_run)
    _put(b, 888, "122")
    _put(b, 982, "11" + "3,4,(1,2)")
    return bytes(b)


def se(kind="7", date="20210110", jj="06", kk="01", hh="02", rr="05", made="20210111", num="03", hid="2018104567", fin="01",
       raw_fin="01", corners=("01", "01", "02", "01"), odds="0025", pop="01", tdiff="-003", abnormal="0", time="1486", bw="480",
       bwd="+004"):
    b = _blank(R.SE_LEN)
    _put(b, 1, "SE" + kind + made + date[:4] + date[4:] + jj + kk + hh + rr)
    _put(b, 28, "2" + num + hid)
    _put(b, 41, "テストホース", 36, b"\x81\x40")
    _put(b, 79, "1")
    _put(b, 83, "03")
    _put(b, 86, "01234")
    _put(b, 91, "調教師", 8, b"\x81\x40")
    _put(b, 289, "560")
    _put(b, 295, "0")
    _put(b, 297, "05678")
    _put(b, 307, "騎手", 8, b"\x81\x40")
    _put(b, 325, bw + bwd[0] + bwd[1:])
    _put(b, 332, abnormal + raw_fin + fin + "00")
    _put(b, 339, time)
    _put(b, 343, "112")
    _put(b, 352, "".join(corners))
    _put(b, 360, odds + pop)
    _put(b, 532, tdiff)
    _put(b, 553, "2")
    return bytes(b)


def hr(kind="2", date="20210110", jj="06", kk="01", hh="02", rr="05", made="20210111", refund_num=None):
    b = _blank(R.HR_LEN)
    _put(b, 1, "HR" + kind + made + date[:4] + date[4:] + jj + kk + hh + rr + "1615")
    _put(b, 32, "0" * 27)
    ref = ["0"] * 28
    if refund_num:
        ref[refund_num - 1] = "1"
    _put(b, 59, "".join(ref) + "0" * 16)
    _put(b, 103, "03" + "000000250" + "01")                 # 単勝 3 → 250 円
    _put(b, 142, "03" + "000000110" + "01" + "07" + "000000340" + "04")  # 複勝 3・7
    _put(b, 246, "0307" + "000001230" + "005")              # 馬連 3-7
    _put(b, 454, "0703" + "000002460" + "012")              # 馬単 7→3(順のまま)
    _put(b, 550, "030712" + "000003210" + "008")            # 3連複
    return bytes(b)


def test_parse_ra_fields():
    r = R.parse_ra(ra())
    assert r.race_id == "202106010205" and r.date == "2021-01-10" and r.kind == "7" and r.made_on == "2021-01-11"
    assert r.track_code == "06" and r.kai == 1 and r.day == 2 and r.race_number == 5
    assert r.name == "サラ系３歳未勝利" and r.cond_code == "703" and r.distance == 1800 and r.surface == "ダート" and not r.is_jump
    assert r.post_time == "12:35" and r.n_entries == 16 and r.n_runners == 15 and r.weather == "1"
    assert r.passing[0].startswith("11")
    j = R.parse_ra(ra(track="54", type_code="18"))
    assert j.is_jump and j.surface is None
    assert R.parse_ra(ra(track="17")).surface == "芝"


def test_parse_ra_errors():
    with pytest.raises(R.ParseError):
        R.parse_ra(ra()[:-1])
    with pytest.raises(R.ParseError):
        R.parse_ra(ra(kind="X"))


def test_parse_se_fields():
    s = R.parse_se(se())
    assert s.race_id == "202106010205" and s.horse_number == 3 and s.horse_id == "2018104567" and s.horse_name == "テストホース"
    assert s.finish == 1 and s.finish_raw == 1 and s.corners == (1, 1, 2, 1) and s.win_odds == 2.5 and s.win_pop == 1
    assert s.time_diff == -0.3 and s.time == 108.6 and s.weight_carried == 56.0 and not s.blinker and s.abnormal is None
    assert s.body_weight == 480 and s.body_weight_diff == 4 and s.running_style == "2"
    t = R.parse_se(se(fin="00", raw_fin="00", abnormal="1", odds="0000", pop="00", tdiff="9999", time="0000", bw="000", bwd="   "))
    assert t.finish is None and t.abnormal == "取消" and t.win_odds is None and t.win_pop is None and t.time_diff is None and t.time is None
    assert t.body_weight is None and t.body_weight_diff is None
    u = R.parse_se(se(corners=("00", "00", "05", "04"), tdiff="+021", fin="07"))
    assert u.corners == (None, None, 5, 4) and u.time_diff == 2.1 and u.finish == 7


def test_parse_hr_payouts():
    h = R.parse_hr(hr(refund_num=5))
    assert h.race_id == "202106010205" and h.kind == "2" and h.n_entries == 16 and h.n_runners == 15 and h.refunded == (5,)
    pays = {(p.bet_type, p.combination): (p.payout_yen, p.popularity_rank) for p in h.payouts}
    assert pays[("単勝", "3")] == (250, 1) and pays[("複勝", "3")] == (110, 1) and pays[("複勝", "7")] == (340, 4)
    assert pays[("馬連", "3-7")] == (1230, 5) and pays[("馬単", "7-3")] == (2460, 12) and pays[("3連複", "3-7-12")] == (3210, 8)
    assert len(pays) == 6  # 空の繰返し・発売なし(0)は入らない


def _o1(kind="4", date="20210110", jj="06", kk="01", hh="02", rr="05", made="20210111"):
    body = "O1" + kind + made + date[:4] + date[4:] + jj + kk + hh + rr + " " * 8 + "16" + "15" + "7" + "7" + "7" + "3"
    assert len(body) == 43
    win = "".join(f"{n:02d}{o}{p}" for n, o, p in ((3, "0025", "01"), (7, "0123", "04")))
    win += " " * (224 - len(win))
    place = "".join(f"{n:02d}{lo}{hi}{p}" for n, lo, hi, p in ((3, "0011", "0013", "01"), (7, "0034", "0051", "04")))
    place += " " * (336 - len(place))
    rec = body + win + place + " " * 324 + "00000123456" + "00000654321" + "00000000000"
    assert len(rec) == 960
    return rec.encode("cp932")


def _raw(tmp_path: Path, name: str, lines: list[tuple[str, bytes]]) -> Path:
    p = tmp_path / name
    p.write_bytes(b"".join(f.encode() + b"\t" + rec + b"\r\n" for f, rec in lines))
    return p


def test_load_keeps_range_and_best_kind(tmp_path):
    raw = _raw(tmp_path, "dev_1.txt", [
        ("RACE1.jvd", ra(kind="2", made="20210109")),            # 出馬表(先に来る)
        ("RACE1.jvd", ra(kind="7", made="20210111")),            # 成績 → こちらを残す
        ("RACE1.jvd", ra(kind="6", made="20210112")),            # 速報は成績に負ける(区分の順位)
        ("RACE1.jvd", se()),
        ("RACE1.jvd", se(num="07", hid="2018100001", fin="02", corners=("03", "03", "03", "02"), odds="0123", pop="04", tdiff="+003")),
        ("RACE1.jvd", hr(kind="1", made="20210110")),
        ("RACE1.jvd", hr(kind="2", made="20210111")),
        ("RACE1.jvd", _o1(kind="4")),
        ("RACE1.jvd", _o1(kind="1")),                            # 中間は捨てる
        ("RACE2.jvd", ra(date="20251210", made="20251211")),     # 範囲の外
        ("RACE2.jvd", se(date="20251210", made="20251211")),
        ("RACE2.jvd", b"H1" + b"0" * 100),                       # 要らない種別
        ("RACE2.jvd", b"SE7bad"),                                # 壊れた行
    ])
    db = tmp_path / "h.db"
    conn = L.connect(db)
    st = L.load_file(conn, raw, "2021-01-01", "2024-12-31")
    assert st["lines"] == 13 and st["kept"] == 8 and st["out_of_range"] == 2 and st["dropped_type"] == 2 and st["bad"] == 1  # kept は読めた行(置き換えなくても数える)
    assert st["jv_files"] == 2
    assert conn.execute("SELECT kind, made_on FROM races").fetchall() == [("7", "2021-01-11")]
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2
    assert conn.execute("SELECT kind FROM payout_heads").fetchone()[0] == "2"
    assert conn.execute("SELECT COUNT(*) FROM payouts").fetchone()[0] == 6
    assert conn.execute("SELECT data_kind, COUNT(*) FROM odds_final GROUP BY 1").fetchall() == [("4", 2)]
    c = L.counts(conn)
    assert c["races"] == 1 and c["runs"] == 2 and c["payout_races"] == 1 and c["odds_final_races"] == 1 and c["loads"][0]["ok"] == 1
    assert c["jra_races_without_payout"] == 0 and c["flat_jra_by_year"] == {"2021": 1}
    with pytest.raises(SystemExit):
        L.load_file(conn, raw, "2021-01-01", "2024-12-31")  # 同じ sha は 2 回取り込まない
    conn.close()


def test_load_rolls_back_whole_file_on_error(tmp_path, monkeypatch):
    raw = _raw(tmp_path, "dev_2.txt", [("RACE1.jvd", ra()), ("RACE1.jvd", se())])
    db = tmp_path / "h.db"
    conn = L.connect(db)

    def boom(*a, **k):
        raise RuntimeError("途中で落ちる")
    monkeypatch.setattr(L, "put_se", boom)
    with pytest.raises(RuntimeError):
        L.load_file(conn, raw, "2021-01-01", "2024-12-31")
    assert conn.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 0 and conn.execute("SELECT COUNT(*) FROM load_log").fetchone()[0] == 0


def _index():
    runs = {
        "A": [RU.Run("2021-01-10", "r1", "7", 1, 1, -0.3, 1800),      # 逃げ勝ち
              RU.Run("2021-03-01", "r2", "7", 5, 3, 2.3, 1800)],     # 大敗(2.3 ≥ 2.0 × 1800/1600 = 2.25)
        "B": [RU.Run("2020-01-01", "r3", "7", 1, 1, -0.1, 1600)],    # 1 年以上前の逃げ勝ち
        "C": [RU.Run("2021-02-01", "r4", "A", 1, 1, -0.5, 1400)],    # 地方の走(R2・R3 は判定しない、R4 には使う)
        "D": [RU.Run("2021-02-20", "r5", "7", 6, None, 1.0, 1200)],  # 通過順なし・小差
    }
    return RU.Index(runs)


def test_r_flags():
    ix = _index()
    assert ix.r_flags("A", "2021-02-01") == {"R2": True, "R3": False, "R4": False}
    assert ix.r_flags("A", "2021-03-20") == {"R2": False, "R3": True, "R4": False}
    assert ix.r_flags("A", "2021-07-01") == {"R2": False, "R3": True, "R4": True}
    assert ix.r_flags("B", "2021-03-01") == {"R2": False, "R3": False, "R4": True}
    assert ix.r_flags("C", "2021-03-01") == {"R2": None, "R3": None, "R4": False}
    assert ix.r_flags("D", "2021-03-01") == {"R2": None, "R3": False, "R4": False}
    assert ix.r_flags("Z", "2021-03-01") == {"R2": None, "R3": None, "R4": None}
    assert ix.r_flags("A", "2021-01-10") == {"R2": None, "R3": None, "R4": None}  # 同じ日の走は前走にしない
    assert RU.r_sum({"R2": True, "R3": None, "R4": True}) == 2


def test_index_from_db_reads_only_days_before(tmp_path):
    db = tmp_path / "h.db"
    conn = L.connect(db)
    raw = _raw(tmp_path, "d.txt", [("f", ra(date="20210110")), ("f", se(date="20210110")),
                                   ("f", ra(date="20210301", hh="03")), ("f", se(date="20210301", hh="03", fin="05", tdiff="+025")),
                                   ("f", se(date="20210110", num="09", hid="2018100009", abnormal="1", fin="00", raw_fin="00"))])
    L.load_file(conn, raw, "2021-01-01", "2024-12-31")
    ix = RU.Index.from_db(conn, "2021-03-01")
    assert ix.r_flags("2018104567", "2021-03-01") == {"R2": True, "R3": False, "R4": False}
    assert ix.prev_run("2018100009", "2021-06-01") is None  # 取消は走に数えない
    ix2 = RU.Index.from_db(conn, "2021-12-31")
    assert ix2.r_flags("2018104567", "2021-06-01") == {"R2": False, "R3": True, "R4": True}
    conn.close()


def test_check_sql_allowlist():
    RU.check_sql("SELECT race_id, date, post_time, n_runners FROM races WHERE date BETWEEN ? AND ? AND is_jump=0", "pre")
    RU.check_sql("SELECT horse_number, win_odds, win_pop FROM runs WHERE race_id=?", "pre")
    with pytest.raises(ValueError):
        RU.check_sql("SELECT finish FROM runs WHERE race_id=?", "pre")
    with pytest.raises(ValueError):
        RU.check_sql("SELECT payout_yen FROM payouts", "pre")
    with pytest.raises(ValueError):
        RU.check_sql("SELECT win_odds FROM runs", "prev")
    RU.check_sql("SELECT finish, corner_1, time_diff FROM runs u LEFT JOIN races r ON r.race_id=u.race_id WHERE u.date < ?", "prev")
    RU.check_sql("SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id=?", "run")


def test_fetch_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "REG", tmp_path / "registration.json")
    monkeypatch.setattr(F, "LEDGER", tmp_path / "ledger.md")
    assert F.fromtime("2012-01-01", "2012-01-31") == "20120101000000-20120131235959"
    assert not F.overlaps_block("2012-01-01", "2012-01-31") and not F.overlaps_block("2021-01-01", "2024-12-31")
    assert F.overlaps_block("2012-01-01", "2019-12-31")
    assert F.race_day_noon(datetime(2026, 10, 31, 12, 0)) and not F.race_day_noon(datetime(2026, 10, 31, 18, 0))
    assert not F.race_day_noon(datetime(2026, 10, 30, 12, 0))
    with pytest.raises(SystemExit, match="登録が済んでいない"):
        F.fetch("main", now=lambda: datetime(2026, 11, 2, 10, 0))
    with pytest.raises(SystemExit, match="開催日の昼"):
        F.fetch("dev", now=lambda: datetime(2026, 10, 31, 12, 0))
    with pytest.raises(SystemExit, match="option"):
        F.fetch("trial", option=2, now=lambda: datetime(2026, 11, 2, 10, 0))


def test_fetch_trial_calls_ps_with_count_only(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(F, "LOG", tmp_path / "log")
    monkeypatch.setattr(F, "wait_for_training_slot", lambda: 0.0)

    class NoLock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(F, "Lock", NoLock)
    seen = {}

    def fake_run(cmd, **k):
        seen["cmd"] = cmd
        Path(cmd[cmd.index("-SummaryPath") + 1]).write_text('{"open_rc": 0, "readcount": 12, "downloadcount": 3, "count_only": true}', encoding="utf-8")
    out = F.fetch("trial", now=lambda: datetime(2026, 11, 2, 10, 0), run=fake_run)
    assert "-CountOnly" in seen["cmd"] and "20120101000000-20120131235959" in seen["cmd"] and out["jv"]["readcount"] == 12 and out["raw"] is None
