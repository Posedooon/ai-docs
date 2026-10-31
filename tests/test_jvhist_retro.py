"""phase163 H115・H116 の共通の部品と counts / run の守り(合成の DB だけ。実データ・JV-Link なし)。"""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from jvhist import load as L  # noqa: E402
from jvhist import retro_common as rc  # noqa: E402
from jvhist import retro_io as io  # noqa: E402
from jvhist import rules as RU  # noqa: E402
from test_jvhist import _o1, _raw, hr, ra, se  # noqa: E402

import h115_s1_floor as h115  # noqa: E402
import h116_danger_retro as h116  # noqa: E402


def _db(tmp_path: Path) -> Path:
    """2 レース: X(2021-03-01 ダート 1800、6 頭、1 番人気 3 番 1.4 倍 = S1)と、前走(2021-01-10)。重賞と障害と地方は対象の外。"""
    lines = []
    # 前走(2021-01-10): 3 番の馬が逃げ勝ち、7 番の馬は 5 着・大敗、9 番の馬は 2 着
    lines += [("f", ra(date="20210110", hh="01")), ("f", hr(date="20210110", hh="01"))]
    lines += [("f", se(date="20210110", hh="01", num="03", hid="2018100003", fin="01", corners=("01", "01", "01", "01"), tdiff="-003")),
              ("f", se(date="20210110", hh="01", num="07", hid="2018100007", fin="05", corners=("06", "06", "05", "05"), tdiff="+028")),
              ("f", se(date="20210110", hh="01", num="09", hid="2018100009", fin="02", corners=("04", "04", "03", "02"), tdiff="+002"))]
    # 対象 X(2021-03-01): 6 頭、3 番 1.4 倍(R2 逃げ勝ち = R 1)、7 番 4.0 倍(R3 大敗)、9 番 6.0 倍、他
    d, hh = "20210301", "03"
    lines += [("g", ra(date=d, hh=hh, n_ent="06", n_run="06", post="1540")), ("g", hr(date=d, hh=hh)), ("g", _o1(kind="4", date=d, hh=hh))]
    ents = [("03", "2018100003", "0014", "01", "01"), ("07", "2018100007", "0040", "02", "03"), ("09", "2018100009", "0060", "03", "02"),
            ("01", "2018100001", "0120", "04", "04"), ("02", "2018100002", "0250", "05", "05"), ("05", "2018100005", "0300", "06", "06")]
    for num, hid, odds, pop, fin in ents:
        lines.append(("g", se(date=d, hh=hh, num=num, hid=hid, odds=odds, pop=pop, fin=fin, raw_fin=fin, tdiff="+000")))
    # 重賞(G3)・障害・地方は対象の外
    lines += [("g", ra(date=d, hh=hh, rr="11")), ("g", ra(date=d, hh=hh, rr="12", track="54", type_code="18")), ("g", ra(kind="A", date=d, jj="42", rr="01"))]
    raw = _raw(tmp_path, "dev.txt", lines)
    db = tmp_path / "dev.db"
    conn = L.connect(db)
    conn.execute("BEGIN")
    conn.execute("COMMIT")
    L.load_file(conn, raw, "2021-01-01", "2024-12-31")
    conn.execute("UPDATE races SET grade='C' WHERE race_id='202106010311'")
    conn.close()
    return db


def test_target_races_and_collect_final(tmp_path):
    db = _db(tmp_path)
    conn = rc.ro(db)
    t = rc.target_races(conn, ("2021-01-01", "2024-12-31"))
    assert [r["rid"] for r in t] == ["202106010105", "202106010305"]
    recs, reasons = rc.collect(conn, ("2021-02-01", "2024-12-31"), "final")
    assert len(recs) == 1 and reasons == {"no_runners": 0, "few_runners": 0, "no_odds": 0, "no_post": 0, "no_t10": 0, "t10_outside_window": 0}
    r = recs[0]
    assert r["rid"] == "202106010305" and r["s1"] and r["s1_num"] == 3 and r["n"] == 6 and r["ranks"]["3"] == 1 and r["ranks"]["7"] == 2
    assert r["R"]["3"] == {"R2": True, "R3": False, "R4": False} and r["rsum"]["3"] == 1
    assert r["R"]["7"] == {"R2": False, "R3": True, "R4": False}  # 2.8 ≥ 2.0 × 1800/1600 = 2.25
    assert r["R"]["9"] == {"R2": False, "R3": False, "R4": False}
    assert r["R"]["1"] == {"R2": None, "R3": None, "R4": None}
    # 前走のレース(2021-01-10)は 3 頭だけなので few_runners
    recs2, reasons2 = rc.collect(conn, ("2021-01-01", "2024-12-31"), "final")
    assert len(recs2) == 1 and reasons2["few_runners"] == 1
    conn.close()


def test_collect_counts_path_reads_only_pre_and_prev(tmp_path, monkeypatch):
    db = _db(tmp_path)
    conn = rc.ro(db)
    roles = []
    orig = RU.q

    def spy(c, sql, role, params=()):
        roles.append(role)
        return orig(c, sql, role, params)
    monkeypatch.setattr(RU, "q", spy)
    rc.collect(conn, ("2021-02-01", "2024-12-31"), "final")
    assert roles and set(roles) <= {"pre", "prev"}
    conn.close()


def test_t10_odds_window(tmp_path):
    from jvodds import db as jdb
    jv = jdb.connect(tmp_path / "jv.db")
    row = lambda at, n, w: (  # noqa: E731
        "202106010305", "1", at, "2026-10-30T00:00:00+09:00", n, w, "ok", None, None, None, None, None, 6, 6, None, None, "f", "s")
    jv.executemany("INSERT INTO odds_ts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   [row("2021-03-01T15:27:00+09:00", 3, 1.4), row("2021-03-01T15:27:00+09:00", 7, 4.1), row("2021-03-01T15:35:00+09:00", 3, 1.3)])
    odds, why = rc.t10_odds(jv, "202106010305", "2021-03-01", "15:40")
    assert odds == {3: 1.4, 7: 4.1} and why is None  # T−10 = 15:30 以前の最新(15:27、窓 5 分の中)
    assert rc.t10_odds(jv, "202106010305", "2021-03-01", "16:40") == (None, "t10_outside_window")
    assert rc.t10_odds(jv, "202106010305", "2021-03-01", None) == (None, "no_post")
    assert rc.t10_odds(jv, "209906010305", "2021-03-01", "15:40") == (None, "no_t10")


def test_payout_rows_and_finish(tmp_path):
    db = _db(tmp_path)
    conn = rc.ro(db)
    recs, _ = rc.collect(conn, ("2021-02-01", "2024-12-31"), "final")
    r = {**recs[0], "marks": [3, 7], "ctrl": [9]}
    rows, st = rc.payout_rows(conn, [r], "marks")
    assert st == {"bets": 2, "refunded": 0, "no_result": 0, "no_payout_row": 0}
    assert rows[0] == ("2021-03-01", 1, 100.0, 110.0) and rows[1] == ("2021-03-01", 2, 100.0, 340.0)  # 複勝 3 → 110 円、7 → 340 円
    fin = rc.finish_map(conn, "202106010305")
    assert fin["2018100003"] == 1 and fin["2018100009"] == 2
    conn.close()


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = _db(tmp_path)
    monkeypatch.setattr(rc, "DEV_DB", db)
    monkeypatch.setattr(rc, "HIST_DB", tmp_path / "none.db")
    monkeypatch.setattr(rc, "LOG", tmp_path / "log")
    monkeypatch.setattr(rc, "REG", tmp_path / "log" / "registration.json")
    monkeypatch.setattr(rc, "DEV", ("2021-02-01", "2024-12-31"))
    monkeypatch.setattr(rc, "head", lambda: "HEAD")
    monkeypatch.setattr(rc, "dirty", lambda paths: [])
    return tmp_path


def test_h115_counts_and_run_dry(env):
    c = h115.run_counts(True, "final")
    assert c["s1_races"] == 1 and c["marks"] == 1 and c["ctrl"] == 0 and c["by_rsum"] == {"0": 0, "1": 1, "2": 0, "3": 0}
    assert c["gate"]["pass"] is False and c["note"].startswith("件数だけ")
    with pytest.raises(SystemExit, match="counts は 1 回"):
        h115.run_counts(True, "final")
    p = io.Paths("h115", True)
    # dry では門を外して run の形を確かめる
    d = json.loads(p.counts.read_text(encoding="utf-8"))
    d["gate"]["pass"] = True
    p.counts.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    out = h115.run_judge(True)
    assert out["main"]["n_mark"] == 1 and out["main"]["roi_mark"] == 1.1 and out["status"]["mark"]["bets"] == 1
    assert out["reading"]["axis2"] == "100% より良い" and p.run.exists()  # 1 行だけなので区間が点(1.1)に潰れる
    with pytest.raises(SystemExit, match="run は 1 回"):
        h115.run_judge(True)


def test_h116_marks_and_counts_dry(env):
    c = h116.run_counts(True, "final")
    assert c["races"] == 1 and c["marks"] == 0 and c["ctrl"] == 3 and c["by_material"] == {"R2": 0, "R3": 0, "R4": 0}
    recs = [json.loads(x) for x in io.Paths("h116", True).records.read_text(encoding="utf-8").splitlines()]
    assert recs[0]["ctrl"] == [3, 7, 9]
    r = {**recs[0], "rsum": {**recs[0]["rsum"], "7": 2}}
    assert h116.mark_records([r])[0]["marks"] == [7] and h116.mark_records([r])[0]["ctrl"] == [3, 9]
    assert h116.reading({"diff": -0.02, "ci95": [-0.03, -0.01], "flag": 0.5, "control": 0.52}) == {"axis": "差は 0 より悪い(R ≥ 2 は 3着内が少ない)", "keep": True}
    assert h116.reading({"diff": -0.01, "ci95": [-0.03, -0.001], "flag": 0.5, "control": 0.51})["keep"] is False  # 点が M に届かない
    assert h116.reading({})["keep"] is False


def test_h116_run_dry_builds_market_rows(env):
    h116.run_counts(True, "final")
    p = io.Paths("h116", True)
    d = json.loads(p.counts.read_text(encoding="utf-8"))
    d["gate"]["pass"] = True
    p.counts.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    out = h116.run_judge(True)
    assert out["meta"] == {"races": 1, "runners": 6, "no_finish": 0} and out["n_mark"] == 0 and out["reading"]["keep"] is False
    assert out["secondary"]["by_n_pop3"]["N1"]["n"] == 2 and p.run.exists()  # 3 番(R2)と 7 番(R3)


def test_real_counts_need_registration(env):
    with pytest.raises(SystemExit, match="が無い"):
        h115.run_counts(False, None)
    # 登録の前のブロックの counts は HIST_DB が無いので始まらない
    rc.REG.parent.mkdir(parents=True, exist_ok=True)
    rc.REG.write_text(json.dumps({"version": "final", "modules": {}, "fixed_files": {}, "python": "0", "head": "x"}), encoding="utf-8")
    with pytest.raises(SystemExit, match="none.db が無い"):
        h115.run_counts(False, None)


def test_run_guards_need_ledger_and_pins(env, monkeypatch):
    h115.run_counts(True, "final")
    p = io.Paths("h115", True)
    p2 = io.Paths("h115", False)
    p2.dir.mkdir(parents=True, exist_ok=True)
    p2.records.write_bytes(p.records.read_bytes())
    d = json.loads(p.counts.read_text(encoding="utf-8"))
    d["gate"]["pass"] = True
    p2.counts.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(rc, "LEDGER", env / "ledger.md")
    (env / "ledger.md").write_text("台帳\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="台帳に"):
        io.check_run(p2)
    (env / "ledger.md").write_text("台帳\nphase163 h115 run の開始の行\n", encoding="utf-8")
    monkeypatch.setattr(rc, "dirty", lambda paths: ["scripts/jvhist/rules.py"])
    with pytest.raises(SystemExit, match="未コミット"):
        io.check_run(p2)
    monkeypatch.setattr(rc, "dirty", lambda paths: [])
    with pytest.raises(SystemExit, match="registration.json が無い"):
        io.check_run(p2)


def test_mix_list_reads_only_race_ids(tmp_path, monkeypatch):
    g = tmp_path / "g.db"
    c = sqlite3.connect(g)
    c.execute("CREATE TABLE horse_runs (race_id TEXT, date TEXT, finish INTEGER)")
    c.executemany("INSERT INTO horse_runs VALUES (?,?,?)", [("201506010101", "2015-01-05", 1), ("202006010101", "2020-01-05", 2),
                                                             ("201546010101", "2015-01-05", 3), ("201506010101", "2015-01-05", 4)])
    c.commit()
    c.close()
    monkeypatch.setattr(rc, "ROOT", tmp_path)
    out = rc.mix_list(dbs=(("g.db", ("horse_runs",)), ("missing.db", None)))
    assert out["race_ids"] == ["201506010101"] and out["n"] == 1 and out["by_db"] == {"g.db": 1, "missing.db": 0} and len(out["sha"]) == 64


def test_register_refuses_when_block_db_exists(env, monkeypatch):
    from jvhist import target_src as TS
    src, src_es = env / "SE_DATA", env / "ES_DATA"
    for y in TS.SNAPSHOT_YEARS:  # 登録の時の写しの元(合成。部ごとに 1 年 1 ファイル)
        (src / str(y)).mkdir(parents=True)
        (src / str(y) / f"SR{y}11.DAT").write_bytes(ra(date=f"{y}0110") + b"\r\n")
        (src_es / str(y)).mkdir(parents=True)
        (src_es / str(y) / f"LR{y}0136.DAT").write_bytes(ra(kind="A", date=f"{y}0105", jj="42") + b"\r\n")
    monkeypatch.setattr(TS, "SRC", src)
    monkeypatch.setattr(TS, "SRC_ES", src_es)
    monkeypatch.setattr(TS, "SNAPSHOT", env / "snap")
    monkeypatch.setattr(rc, "mix_list", lambda: {"race_ids": [], "n": 0, "sha": "0", "by_db": {}, "block": list(rc.BLOCK)})
    monkeypatch.setattr(rc, "jv_cache_listing", lambda: {"exists": False})
    (env / "none.db").write_bytes(b"")
    with pytest.raises(SystemExit, match="登録の前にブロック"):
        rc.register("final", {})
    (env / "none.db").unlink()
    reg = rc.register("final", {"x": 1})
    assert reg["version"] == "final" and reg["block"] == list(rc.BLOCK) and rc.REG.exists() and (rc.LOG / "mix_race_ids.txt").exists()
    snap = json.loads(rc.REG.read_text(encoding="utf-8"))["target_snapshot"]  # 写しは登録の直後、sha とサイズだけ
    assert snap["n_files"] == 16 and set(snap["parts"]["se"]) == {str(y) for y in TS.SNAPSHOT_YEARS}
    assert (env / "snap" / "se" / "2015" / "SR201511.DAT").exists() and (env / "snap" / "es" / "2015" / "LR20150136.DAT").exists()
    assert set(snap["parts"]["se"]["2015"]["SR201511.DAT"]) == {"sha256", "size"}
    with pytest.raises(SystemExit, match="登録は 1 回"):
        rc.register("final", {})
