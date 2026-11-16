"""phase217: 騎手・調教師のマスタ(KS・CH)と DIFN の週次(reports/phase217_jockey_trainer_difn_design.md)。JV-Link には行かない。"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

import phase200_race_update as U  # noqa: E402
import phase217_masters as M  # noqa: E402
from keiba_ai import jvdata as J  # noqa: E402
from test_jvdata import um  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _put(buf: bytearray, pos: int, length: int, text: str) -> None:
    """仕様の位置(1 始まり)に cp932 で入れ、足りなければ半角空白で埋める。"""
    b = text.encode("cp932")
    assert len(b) <= length
    buf[pos - 1:pos - 1 + length] = b + b" " * (length - len(b))


def ks(code="01126", kind="2", made="20261008", name="武　豊", short="武豊", retired="0", licensed="19870301", birth="19690315",
       apprentice="0", stable="00000", ew="2") -> bytes:
    b = bytearray(b" " * J.KS_LEN)
    for pos, ln, t in ((1, 2, "KS"), (3, 1, kind), (4, 8, made), (12, 5, code), (17, 1, retired), (18, 8, licensed),
                       (26, 8, "00000000"), (34, 8, birth), (42, 34, name), (110, 30, "ﾀｹ ﾕﾀｶ"), (140, 8, short),
                       (148, 80, "Yutaka Take"), (228, 1, "1"), (229, 1, "1"), (230, 1, apprentice), (231, 1, ew),
                       (252, 5, stable), (257, 8, "")):
        _put(b, pos, ln, t)
    _put(b, 1016, 4, "2026")  # 成績(読まない)
    _put(b, 1020, 10, "0000123456")
    return bytes(b)


def ch(code="01070", kind="2", made="20261008", name="矢作　芳人", short="矢作", retired="0", licensed="20050301",
       birth="19610320", ew="2") -> bytes:
    b = bytearray(b" " * J.CH_LEN)
    for pos, ln, t in ((1, 2, "CH"), (3, 1, kind), (4, 8, made), (12, 5, code), (17, 1, retired), (18, 8, licensed),
                       (26, 8, "00000000"), (34, 8, birth), (42, 34, name), (76, 30, "ﾔﾊｷﾞ ﾖｼﾄ"), (106, 8, short),
                       (114, 80, "Yoshito Yahagi"), (194, 1, "1"), (195, 1, ew)):
        _put(b, pos, ln, t)
    return bytes(b)


def _conn(tmp_path) -> sqlite3.Connection:
    c = sqlite3.connect(tmp_path / "k.db")
    J.init_jv_db(c)
    return c


def _load(c, *recs):
    counts: dict[str, int] = {}
    for r in recs:
        J.load_record(c, r, "TFJ_X.DAT", counts)
    return counts


# ---- 読み方(J1〜J3・reviewer 5) ------------------------------------------------------------------------------
def test_parse_ks_positions_and_now_split():
    p = J.parse_ks(ks(stable="01070") + b"\r\n")
    assert (p["code"], p["kind"], p["made_on"], p["name"], p["name_kana"], p["name_en"], p["sex"], p["birth_date"]) == (
        "01126", "2", "2026-10-08", "武 豊", "ﾀｹ ﾕﾀｶ", "Yutaka Take", "男", "1969-03-15")
    n = p["now"]
    assert (n["name_short_now"], n["licensed_on_now"], n["retired_now"], n["retired_on_now"], n["qual_now"],
            n["east_west_now"], n["stable_trainer_code_now"]) == ("武豊", "1987-03-01", "0", None, "1", "栗東", "01070")
    assert J.parse_ks(ks(stable="00000"))["now"]["stable_trainer_code_now"] is None  # フリー


def test_parse_ch_positions():
    p = J.parse_ch(ch())
    assert (p["code"], p["name"], p["name_kana"], p["name_en"], p["sex"], p["birth_date"]) == (
        "01070", "矢作 芳人", "ﾔﾊｷﾞ ﾖｼﾄ", "Yoshito Yahagi", "男", "1961-03-20")
    assert (p["now"]["name_short_now"], p["now"]["licensed_on_now"], p["now"]["east_west_now"]) == ("矢作", "2005-03-01", "栗東")


def test_wrong_length_or_type_is_error():
    with pytest.raises(J.ParseError):
        J.parse_ks(ks()[:-1])
    with pytest.raises(J.ParseError):
        J.parse_ch(ks()[:J.CH_LEN])


def test_tables_keep_stats_and_now_values_apart(tmp_path):
    c = _conn(tmp_path)
    assert _load(c, ks(), ch()) == {"KS_2": 1, "CH_2": 1}
    cols = {t: {r[1] for r in c.execute(f"PRAGMA table_info({t})")} for t in ("jockeys_jv", "trainers_jv")}
    for t in cols.values():
        assert not ({"name_short", "name_short_now", "licensed_on", "licensed_on_now", "retired_now", "apprentice_now"} & t)
        assert not any("prize" in x or "win" in x or "stat" in x for x in t)  # 成績の累計は入れない(J3)
    assert c.execute("SELECT name, birth_date FROM jockeys_jv").fetchone() == ("武 豊", "1969-03-15")
    assert c.execute("SELECT name_short_now, apprentice_now FROM jockeys_now").fetchone() == ("武豊", "0")
    assert c.execute("SELECT name_short_now FROM trainers_now").fetchone() == ("矢作",)


def test_version_rule_and_delete(tmp_path):
    c = _conn(tmp_path)
    _load(c, ks(made="20261008", short="武豊"))
    _load(c, ks(made="20250101", short="古い"))  # 古い作成日は効かない
    assert c.execute("SELECT name_short_now FROM jockeys_now").fetchone() == ("武豊",)
    _load(c, ks(made="20261101", short="新しい"))
    assert c.execute("SELECT name_short_now, made_on FROM jockeys_now").fetchone() == ("新しい", "2026-11-01")
    _load(c, ks(kind="0", made="20261001"))  # 古い削除は効かない
    assert c.execute("SELECT COUNT(*) FROM jockeys_jv").fetchone() == (1,)
    _load(c, ks(kind="0", made="20261101"))
    assert [c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("jockeys_jv", "jockeys_now")] == [0, 0]


# ---- TARGET の手元から(J5) ---------------------------------------------------------------------------------------
def test_load_target_and_check(tmp_path):
    kisi, chok = tmp_path / "TFJ_KISI.DAT", tmp_path / "TFJ_CHOK.DAT"
    kisi.write_bytes(ks() + b"\r\n" + ks(code="05339", name="ルメール", short="ルメール", ew="1") + b"\r\n")
    chok.write_bytes(ch() + b"\r\n")
    db = tmp_path / "keiba_jv.db"
    out = M.load_target(db, (kisi, chok))
    assert out["by_type"] == {"CH_2": 1, "KS_2": 2} and out["jockeys_jv"] == 2 and out["trainers_now"] == 1
    c = sqlite3.connect(db)
    c.execute("INSERT INTO entries (race_id, horse_number, jockey_id, jockey_name, trainer_name) VALUES ('r1',1,'01126','武豊','矢作')")
    c.execute("INSERT INTO entries (race_id, horse_number, jockey_id, jockey_name) VALUES ('r1',2,'09999','誰か')")
    c.execute("INSERT INTO entries_jv (race_id, horse_number, horse_id, date, kind, made_on, trainer_code, holdout) "
              "VALUES ('r1',1,'2021100001','2026-10-04','7','20261006','01070',0)")
    c.execute("SELECT 1")
    c.commit()
    c.close()
    r = M.check(db)
    assert (r["jockey_codes"], r["jockey_codes_without_master"], r["trainer_codes"], r["trainer_codes_without_master"]) == (2, 1, 1, 0)
    assert (r["jockey_name_pairs"], r["jockey_short_eq"], r["trainer_short_eq"]) == (1, 1, 1)
    assert sqlite3.connect(db).execute("SELECT source FROM load_log").fetchall() == [("target_ks_ch",)]


# ---- DIFN の週次(J6・J7) -----------------------------------------------------------------------------------------
def _fake_run(raw_bytes: bytes | None, summary: dict, calls: list):
    def run(cmd, **_kw):
        calls.append(cmd)
        args = dict(zip(cmd, cmd[1:] + [""]))
        if raw_bytes is not None:
            Path(args["-RawPath"]).write_bytes(raw_bytes)
        Path(args["-SummaryPath"]).write_text(json.dumps(summary), encoding="utf-8")
    return run


OK = {"init_rc": 0, "open_rc": 0, "read_rc": 0, "readcount": 3, "lastfiletimestamp": "20261109140512", "exception": None}


def test_difn_update_keeps_its_own_source_and_fromtime(tmp_path):
    db = tmp_path / "keiba_jv.db"
    raw = b"".join(b"DIFN.dat\t" + r + b"\r\n" for r in (ks(made="20261109"), ch(made="20261109"), um(made="20261109")))
    calls: list = []
    out = U.update(datetime(2026, 11, 9, 21, 1), spec="DIFN", db=db, raw_dir=tmp_path / "raw", guards=False,
                   run=_fake_run(raw, OK, calls), parity=True)
    assert out["ok"] and out["spec"] == "DIFN" and out["fromtime"] == "20261001000000" and "parity" not in out
    cmd = calls[0]
    assert cmd[cmd.index("-DataSpec") + 1] == "DIFN" and cmd[cmd.index("-Keep") + 1] == "UM,KS,CH,RA,SE"
    assert cmd[cmd.index("-Option") + 1] == "1"
    c = sqlite3.connect(db)
    assert c.execute("SELECT source, ok, last_file_ts FROM load_log").fetchall() == [("jvlink_difn", 1, "20261109140512")]
    assert U.plan_fromtime(c, "jvlink_difn", "x") == "20261109140512"
    assert U.plan_fromtime(c) == U.INITIAL_FROMTIME  # RACE の fromtime は動かない
    assert c.execute("SELECT COUNT(*) FROM jockeys_jv").fetchone() == (1,) and c.execute("SELECT COUNT(*) FROM horses_jv").fetchone() == (1,)
    assert sorted(p.name for p in (tmp_path / "raw").iterdir()) == ["difn_20261109210100.summary.json", "difn_20261109210100.txt.gz"]


def test_race_command_has_no_keep_and_race_spec(tmp_path):
    calls: list = []
    U.update(datetime(2026, 11, 9, 21, 0), db=tmp_path / "k.db", raw_dir=tmp_path / "raw", guards=False,
             run=_fake_run(None, {**OK, "open_rc": -1}, calls), parity=False)
    assert calls[0][calls[0].index("-DataSpec") + 1] == "RACE" and "-Keep" not in calls[0]


def test_difn_switch_follows_config_and_main_runs_race_first(monkeypatch):
    sched = json.loads((ROOT / "config" / "jvlink_schedule.json").read_text(encoding="utf-8"))
    flags = [j["enabled"] for j in sched["jobs"] if j["name"].startswith("phase217")]
    assert len(flags) == 1 and isinstance(flags[0], bool) and U.difn_enabled() is flags[0]  # 11/05 に true(試しと本取得の後)
    monkeypatch.setattr(U, "difn_enabled", lambda: False)
    ran, saved = [], []
    monkeypatch.setattr(U, "_guard", lambda now: 3600)
    monkeypatch.setattr(U, "_jv_hold", lambda who, guards: __import__("contextlib").nullcontext())
    monkeypatch.setattr(U.J, "DbLock", lambda who: __import__("contextlib").nullcontext())
    monkeypatch.setattr(U, "update", lambda spec="RACE", fromtime=None: ran.append(spec) or {"ok": True})
    monkeypatch.setattr(U, "_save", lambda out, kind: saved.append(kind))
    assert U.main([]) == 0 and ran == ["RACE"] and saved == ["update"]
    monkeypatch.setattr(U, "difn_enabled", lambda: True)
    ran.clear(), saved.clear()
    assert U.main([]) == 0 and ran == ["RACE", "DIFN"] and saved == ["update", "difn"]  # サイトの行は update_* だけを読む


def test_ps1_splits_comma_keep():
    t = (ROOT / "scripts" / "jvhist" / "fetch_race.ps1").read_text(encoding="utf-8-sig")
    assert '$Keep = @($Keep | ForEach-Object { $_ -split "," }' in t


# ---- 経路が今の値の表を読まない(J8・reviewer 5) ------------------------------------------------------------------
def test_now_tables_are_not_read_by_features_or_research():
    bad = re.compile(r"jockeys_now|trainers_now|name_short_now|licensed_on_now|apprentice_now|qual_now|stable_trainer(_code)?_now"
                     r"|invite_area_now")
    # phase298 は例外(ユーザー 11/16「1」): 免許の日だけで若手を選んだ run 済みの調べ。2020〜24 年デビューの 36 人は初騎乗の減量の印と照合済み、2016〜19 年の 21 人は確認できない(設計書 6 章)
    allow = {"jvdata.py", "phase217_masters.py", "phase298_rookie_jockey.py"}
    files = list((ROOT / "src" / "keiba_ai").glob("*.py")) + list((ROOT / "scripts").glob("*.py"))
    hits = [p.name for p in files if p.name not in allow and bad.search(p.read_text(encoding="utf-8", errors="replace"))]
    assert hits == []
