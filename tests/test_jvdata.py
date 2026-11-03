"""phase197 jvdata(JV-Data → keiba.db と同じ形)のテスト。合成のレコードは仕様の位置(1 始まり)に置く。"""
from __future__ import annotations

import json
import sqlite3

import pytest

from keiba_ai import jvdata as J

ZS = b"\x81\x40"  # 全角スペース


def _put(buf: bytearray, pos1: int, text: str, width: int | None = None, fill: bytes = b" ") -> None:
    b = text.encode("cp932")
    if width is not None:
        b = (b + fill * width)[:width]
    buf[pos1 - 1:pos1 - 1 + len(b)] = b


def ra(kind="7", date="20240601", jj="05", kk="03", hh="01", rr="02", made="20240603", track="23", type_code="12",
       cond="703", name="", grade=" ", weight="3", n_ent="16", going=("1", "2"), prize1="00005500") -> bytes:
    b = bytearray(b" " * J.RA_LEN)
    _put(b, 1, "RA" + kind + made + date + jj + kk + hh + rr)
    _put(b, 33, name, 60, ZS)
    _put(b, 573, name[:10], 20, ZS)
    _put(b, 615, grade)
    _put(b, 617, type_code)
    _put(b, 619, "A00")
    _put(b, 622, weight)
    _put(b, 635, cond)
    _put(b, 698, "1400")
    _put(b, 706, track)
    _put(b, 714, prize1 + "00002200" + "00001400" + "00000830" + "00000550")
    _put(b, 874, "1005")
    _put(b, 882, n_ent + n_ent + n_ent)
    _put(b, 888, "1" + going[0] + going[1])
    _put(b, 976, "372")
    return bytes(b)


def se(kind="7", date="20240601", jj="05", kk="03", hh="01", rr="02", made="20240603", num="03", waku="2", hid="2021104567",
       abnormal="0", fin="01", time="1245", margin="   ", corners=("00", "00", "03", "02"), odds="0086", pop="05",
       bw="504", sign="+", bwd="004", sex="1", age="04", ew="1", dead="0", l3f="349") -> bytes:
    b = bytearray(b" " * J.SE_LEN)
    _put(b, 1, "SE" + kind + made + date + jj + kk + hh + rr)
    _put(b, 28, waku + num + hid)
    _put(b, 41, "テストホース", 36, ZS)
    _put(b, 79, sex)
    _put(b, 83, age)
    _put(b, 85, ew + "01188")
    _put(b, 91, "伊藤圭", 8, ZS)
    _put(b, 289, "580")
    _put(b, 295, "1")
    _put(b, 297, "01188")
    _put(b, 307, "永野", 8, ZS)
    _put(b, 325, bw + sign + bwd)
    _put(b, 332, abnormal + fin + fin + dead + "0")
    _put(b, 339, time)
    _put(b, 343, margin)
    _put(b, 352, "".join(corners))
    _put(b, 360, odds + pop)
    _put(b, 391, l3f)
    _put(b, 553, "3")
    return bytes(b)


def hr(kind="2", date="20240601", jj="05", kk="03", hh="01", rr="11", made="20240603", refund="") -> bytes:
    b = bytearray(b" " * J.HR_LEN)
    _put(b, 1, "HR" + kind + made + date + jj + kk + hh + rr)
    _put(b, 28, "1616")
    _put(b, 59, "".join("1" if str(i + 1) in refund.split(",") else "0" for i in range(28)))
    _put(b, 103, "11" + "000001910" + "07")  # 単勝 11
    _put(b, 142, "01" + "000000280" + "05")  # 複勝
    _put(b, 155, "11" + "000000490" + "07")
    _put(b, 207, "16" + "000009140" + "28")  # 枠連 1-6
    _put(b, 246, "0111" + "000009980" + "036")  # 馬連
    _put(b, 454, "1101" + "000019890" + "072")  # 馬単 11-1(並びのまま)
    _put(b, 550, "011115" + "000027160" + "101")  # 3連複
    _put(b, 604, "110115" + "000210570" + "0653")  # 3連単 11-1-15
    return bytes(b)


def test_ra_race_row_matches_netkeiba_shape():
    r = J.race_row(J.parse_ra(ra()))
    assert r["race_id"] == "202405030102" and r["date"] == "2024-06-01" and r["track_name"] == "東京"
    assert (r["surface"], r["direction"], r["distance_m"]) == ("ダート", "左", 1400)
    assert (r["weather"], r["track_condition"], r["head_count"]) == ("晴", "稍重", 16)  # ダートはダートの馬場
    assert r["race_name"] == "3歳未勝利" and r["grade"] is None
    assert r["conditions"] == "3回 東京 1日目 サラ系３歳 未勝利 馬齢 16頭 本賞金:55,22,14,8.3,5.5万円"


def test_ra_jump_and_special_names():
    j = J.race_row(J.parse_ra(ra(track="54", type_code="18", cond="999", going=("3", "0"))))
    assert j["surface"] is None and j["direction"] is None and j["race_name"] == "3歳以上障害OP"
    assert "障害３歳以上" in j["conditions"] and "オープン" in j["conditions"] and j["track_condition"] == "重"
    g = J.race_row(J.parse_ra(ra(name="日本ダービー", grade="A", cond="999", track="11")))
    assert g["race_name"] == "日本ダービー" and g["grade"] == "G1" and g["track_condition"] == "良"


def test_conditions_is_read_like_netkeiba_by_model_v2():
    from keiba_ai.model_v2 import class_bucket, extract_prize_log, is_debut_race, is_jump_race
    c = J.race_row(J.parse_ra(ra(cond="701", type_code="11")))["conditions"]
    assert is_debut_race(c) and class_bucket(c) == "debut" and not is_jump_race(c)
    c1 = J.race_row(J.parse_ra(ra(cond="005", type_code="13")))["conditions"]
    assert class_bucket(c1) == "c1" and abs(extract_prize_log(c1) - __import__("math").log1p(55)) < 1e-9


def test_se_entry_row():
    e = J.entry_row(J.parse_se(se()))
    assert (e["post_position"], e["horse_number"], e["horse_id"]) == (2, 3, "2021104567")
    assert (e["sex_age"], e["weight_carried"], e["jockey_id"], e["jockey_name"]) == ("牡4", 58.0, "01188", "永野")
    assert (e["trainer_name"], e["affiliation"]) == ("伊藤圭", "美浦")
    assert (e["body_weight"], e["body_weight_diff"]) == (504, 4)
    assert (e["finish_position"], e["time"], e["margin"], e["passing_order"], e["final_3f"]) == (1, 84.5, None, "3-2", 34.9)
    assert (e["win_odds"], e["popularity"]) == (8.6, 5)


@pytest.mark.parametrize("code,text", [("_12", "1/2"), (" 12", "1/2"), ("112", "1.1/2"), ("3  ", "3"), ("K  ", "クビ"),
                                       ("H  ", "ハナ"), ("A  ", "アタマ"), ("D  ", "同着"), ("T  ", "大"), ("Z  ", "10"),
                                       ("   ", None)])
def test_margin_text(code, text):
    assert J.margin_text(code) == text


def test_scratch_and_dnf_follow_split_runners_contract():
    from keiba_ai.model_v2 import split_runners
    scr = J.entry_row(J.parse_se(se(abnormal="1", fin="00", time="0000", odds="0000", pop="00", bw="   ")))
    dnf = J.entry_row(J.parse_se(se(abnormal="4", fin="00", time="0000", num="04")))
    runners, scratched = split_runners([scr, dnf])
    assert scratched == [scr] and runners == [dnf]
    assert dnf["finish_position"] is None and dnf["win_odds"] == 8.6 and scr["body_weight"] is None
    neg = J.entry_row(J.parse_se(se(sign="-", bwd="008")))
    assert neg["body_weight_diff"] == -8


def test_hr_payouts_shape():
    pays = {(p["bet_type"], p["combination"]): (p["payout_yen"], p["popularity_rank"]) for p in J.parse_hr(hr())["payouts"]}
    assert pays == {("単勝", "11"): (1910, 7), ("複勝", "1"): (280, 5), ("複勝", "11"): (490, 7), ("枠連", "1-6"): (9140, 28),
                    ("馬連", "1-11"): (9980, 36), ("馬単", "11-1"): (19890, 72), ("3連複", "1-11-15"): (27160, 101),
                    ("3連単", "11-1-15"): (210570, 653)}
    assert J.parse_hr(hr(refund="3,12"))["refunded"] == [3, 12]


def test_wrong_length_or_type_is_error():
    with pytest.raises(J.ParseError):
        J.parse_ra(ra()[:-1])
    with pytest.raises(J.ParseError):
        J.parse_se(ra())


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    J.init_jv_db(conn)
    return conn


def _load(conn, *recs):
    counts: dict[str, int] = {}
    for r in recs:
        J.load_record(conn, r, "t", counts)
    return counts


def test_kinds_rank_and_correction():
    conn = _db()
    counts = _load(conn, ra(kind="2"), se(kind="2"))  # 出馬表は入れない
    assert conn.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 0 and counts == {"RA_2": 1, "SE_2": 1}
    _load(conn, ra(kind="5", made="20240601"), se(kind="5", made="20240601", fin="02"))
    _load(conn, ra(kind="7", made="20240603"), se(kind="7", made="20240603", fin="01"))
    _load(conn, se(kind="6", made="20240605", fin="03"))  # 区分の順位が低いので後から来ても上書きしない
    assert conn.execute("SELECT finish_position FROM entries").fetchone()[0] == 1
    _load(conn, se(kind="7", made="20240610", fin="04"))  # 訂正: 同じ区分で新しい作成日
    assert conn.execute("SELECT finish_position FROM entries").fetchone()[0] == 4
    assert conn.execute("SELECT kind FROM races_jv").fetchone()[0] == "7"


def test_delete_kind_zero_and_cancelled():
    conn = _db()
    _load(conn, ra(), se(), se(num="04"), hr(rr="02"))
    _load(conn, se(kind="0", num="04", made="20240604"))
    assert [r[0] for r in conn.execute("SELECT horse_number FROM entries")] == [3]
    _load(conn, hr(kind="0", rr="02", made="20240604"))
    assert conn.execute("SELECT COUNT(*) FROM payouts").fetchone()[0] == 0
    _load(conn, ra(kind="0", made="20240604"))
    assert conn.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    _load(conn, ra(kind="9", made="20240605", rr="03"))
    assert conn.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 0
    assert conn.execute("SELECT cancelled FROM races_jv WHERE race_id='202405030103'").fetchone()[0] == 1


def test_old_delete_does_not_remove_newer():
    conn = _db()
    _load(conn, ra(made="20240603"), ra(kind="0", made="20240602"))
    assert conn.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 1


def test_holdout_flag_and_eval_ids():
    conn = _db()
    _load(conn, ra(date="20260301", made="20260302"), se(date="20260301", made="20260302"),
          ra(date="20251228", made="20251229", jj="06", kk="05", hh="09", rr="11"), se(date="20251228", made="20251229", jj="06", kk="05", hh="09", rr="11"))
    assert dict(conn.execute("SELECT race_id, holdout FROM races_jv").fetchall()) == {"202605030102": 1, "202506050911": 0}
    assert dict(conn.execute("SELECT race_id, holdout FROM entries_jv").fetchall()) == {"202605030102": 1, "202506050911": 0}
    assert J.eval_race_ids(conn, "2025-01-01", "2026-12-31") == ["202506050911"]
    # 過去走として読むのは可(races・entries には入っている)
    assert conn.execute("SELECT COUNT(*) FROM entries WHERE race_id='202605030102'").fetchone()[0] == 1


def test_ext_runs_go_to_ext_tables_with_nar_holdout():
    conn = _db()
    _load(conn, ra(kind="A", date="20260801", made="20260802", jj="44"), se(kind="A", date="20260801", made="20260802", jj="44"),
          se(kind="A", date="20260601", made="20260602", jj="44", rr="05"))
    assert conn.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 0
    assert dict(conn.execute("SELECT race_id, holdout FROM runs_ext").fetchall()) == {"202644030102": 1, "202644030105": 0}
    assert conn.execute("SELECT holdout FROM races_ext").fetchone()[0] == 1


def test_jump_turf_to_dirt_uses_dirt_going_and_prize_before_dead_heat():
    r = J.parse_ra(ra(track="52", type_code="18", going=("2", "3")))
    assert r["going"] == "重"  # 芝→ダートはダートの馬場
    b = bytearray(ra(prize1="00003850"))
    _put(b, 770, "00055000" + "00022000")  # 変更前本賞金(百円。1着同着で変わった 1・2 着だけに値がある)
    _put(b, 714, "00038500" + "00038500" + "00014000" + "00008300" + "00005500")
    assert J.race_row(J.parse_ra(bytes(b)))["conditions"].endswith("本賞金:550,220,140,83,55万円")


def test_demoted_and_disqualified_follow_netkeiba():
    d = J.entry_row(J.parse_se(se(abnormal="7", fin="03")))
    assert d["finish_position"] == 3 and d["margin"] == "3位降着"  # 入線順位(合成では着順と同じ値)
    q = J.entry_row(J.parse_se(se(abnormal="5", fin="00")))
    assert q["finish_position"] is None and q["time"] == 84.5 and q["win_odds"] == 8.6


def test_finalize_copies_partner_margin_for_dead_heat():
    conn = _db()
    _load(conn, ra(), se(num="03", fin="03", dead="1", margin="1  "), se(num="05", fin="03", dead="1", margin="D  "),
          se(num="07", fin="01", margin="   "))
    assert J.finalize(conn) == 1
    assert dict(conn.execute("SELECT horse_number, margin FROM entries").fetchall()) == {3: "1", 5: "1", 7: None}
    conn = _db()  # 1 着同着: JV は 2 頭とも空 → 馬番の大きい方を「同着」
    _load(conn, ra(), se(num="04", fin="01", dead="1"), se(num="07", fin="01", dead="1"), se(num="02", fin="03", margin="K  "))
    assert J.finalize(conn) == 1
    assert dict(conn.execute("SELECT horse_number, margin FROM entries").fetchall()) == {4: None, 7: "同着", 2: "クビ"}


def test_margin_plus_after_disqualified_horse():
    b = bytearray(se(margin="H  "))
    _put(b, 346, "3  ")  # +着差コード
    assert J.entry_row(J.parse_se(bytes(b)))["margin"] == "3+ハナ"


def _with_laps(rec: bytes, laps=("123", "108", "115", "118", "120", "117", "122"), f4="453", l4="475", mile="0000") -> bytes:
    b = bytearray(rec)
    _put(b, 891, "".join(laps).ljust(75, "0"))
    _put(b, 966, mile)
    _put(b, 973, f4)
    _put(b, 979, l4)
    return bytes(b)


def test_laps_and_4f():
    r = J.parse_ra(_with_laps(ra()))
    assert r["laps"] == [12.3, 10.8, 11.5, 11.8, 12.0, 11.7, 12.2] and (r["first_4f"], r["last_4f"]) == (45.3, 47.5)
    assert r["jump_mile"] is None and J.parse_ra(_with_laps(ra(), mile="1572"))["jump_mile"] == 117.2


def test_redelivery_without_laps_keeps_previous_laps():
    conn = _db()
    _load(conn, _with_laps(ra(made="20240603")))
    _load(conn, ra(made="20240610"))  # 訂正の版(同じ区分・新しい作成日)にラップが無い
    laps, f4 = conn.execute("SELECT laps, first_4f FROM races_jv").fetchone()
    assert json.loads(laps)[0] == 12.3 and f4 == 45.3


def um(kind="4", made="20261001", hid="2021104567", sex="3", birth="20210315", name="テストホース",
       sire=("1234567890", "キタサンブラック"), dam=("2345678901", "テストメア"), damsire=("3456789012", "キングカメハメハ")) -> bytes:
    b = bytearray(b" " * J.UM_LEN)
    _put(b, 1, "UM" + kind + made + hid + "0" + "20230601" + "00000000" + birth)
    _put(b, 47, name, 36, ZS)
    _put(b, 199, "00" + sex + "1" + "03")
    peds = [sire, dam, ("", ""), ("", ""), damsire] + [("", "")] * 9
    for i, (pid, pname) in enumerate(peds):
        _put(b, 205 + 46 * i, pid.ljust(10, "0") if pid else "0000000000")
        _put(b, 215 + 46 * i, pname, 36, ZS)
    _put(b, 849, "2" + "01188")
    _put(b, 855, "テスト師", 8, ZS)
    _put(b, 883, "00001234")
    _put(b, 891, "テスト牧場", 72, ZS)
    _put(b, 963, "新ひだか町", 20, ZS)
    _put(b, 983, "123456")
    _put(b, 989, "テスト馬主", 64, ZS)
    _put(b, 1107, "001002003")  # 着回数(読まない)
    return bytes(b)


def test_um_static_and_now_are_split():
    conn = _db()
    counts = _load(conn, um())
    assert counts == {"UM_4": 1}
    h = conn.execute("SELECT birth_date, sire, dam, damsire, breeder, origin, coat FROM horses_jv").fetchone()
    assert h == ("2021-03-15", "キタサンブラック", "テストメア", "キングカメハメハ", "テスト牧場", "新ひだか町", "鹿毛")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(horses_jv)")}
    assert not ({"sex", "sex_now", "trainer_now", "owner_now", "mark"} & cols)  # 今の値は horses_jv に無い
    now = conn.execute("SELECT sex_now, trainer_code_now, owner_now, east_west_now FROM horses_now").fetchone()
    assert now == ("セ", "01188", "テスト馬主", "栗東")
    assert conn.execute("SELECT sex, trainer_id, owner_name, career_record, sire FROM horses").fetchone() == (
        None, None, None, None, "キタサンブラック")


def test_um_version_rules():
    conn = _db()
    _load(conn, um(made="20261001", name="新しい名"), um(made="20250101", name="古い名"))
    assert conn.execute("SELECT horse_name FROM horses_jv").fetchone()[0] == "新しい名"
    _load(conn, um(kind="0", made="20250101"))  # 古い削除は効かない
    assert conn.execute("SELECT COUNT(*) FROM horses_jv").fetchone()[0] == 1
    _load(conn, um(kind="0", made="20261002"))
    assert [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("horses_jv", "horses_now", "horses")] == [0, 0, 0]


def test_db_lock_is_exclusive(tmp_path):
    p = tmp_path / "x.lock"
    with J.DbLock(p):
        with pytest.raises(SystemExit):
            with J.DbLock(p):
                pass
    assert not p.exists()


def test_feature_code_does_not_read_now_or_post_race_columns():
    """特徴量・予想の経路が今の時点の値・レースの後の値(ラップ)を読まない(phase202 reviewer 5)。"""
    import re
    from pathlib import Path
    src = Path(J.__file__).parent
    bad = re.compile(r"horses_now|horses_jv|\b(sex|mark|owner|owner_code|trainer|trainer_code|east_west|retired|retired_on)_now\b"
                     r"|\blaps\b|first_4f|last_4f|jump_mile")
    hits = [p.name for p in src.glob("*.py") if p.name not in ("jvdata.py", "sources.py", "storage.py")
            and bad.search(p.read_text(encoding="utf-8"))]
    assert hits == []


def test_unknown_record_type_is_counted():
    conn = _db()
    counts = _load(conn, b"H1" + b" " * 100)
    assert counts == {"skip_H1": 1}
    assert json.loads(json.dumps(counts)) == counts
