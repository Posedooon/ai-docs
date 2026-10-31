"""phase163 §8: TARGET の手元の SE_DATA・ES_DATA の写し・守り・登録の時の写し(合成のファイルだけ。C:\\TFJV は触らない)。"""
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from jvhist import load as L  # noqa: E402
from jvhist import records as R  # noqa: E402
from jvhist import target_src as TS  # noqa: E402
from test_jvhist import hr, ra, se  # noqa: E402

CRLF = b"\r\n"


def _target(tmp_path: Path, year: int = 2021) -> tuple[Path, Path]:
    """TARGET の形: SE_DATA/YYYY/SR*(RA)・SU*(SE、空白行つき)・SH*(HR)、ES_DATA/YYYY/LR*(RA 区分 A)・LU*(SE 区分 A)・FS*(区分 B)。行は CRLF。"""
    y = str(year)
    d = tmp_path / "SE_DATA" / y
    d.mkdir(parents=True)
    (d / f"SR{y}11.DAT").write_bytes(ra(date=y + "0110") + CRLF)
    (d / f"SU{y}11.DAT").write_bytes(se(date=y + "0110") + CRLF + b" " * 553 + CRLF + CRLF
                                     + se(date=y + "0110", num="07", hid="2018100001", fin="02") + CRLF)
    (d / f"SH{y}11.DAT").write_bytes(hr(date=y + "0110") + CRLF)
    e = tmp_path / "ES_DATA" / y
    e.mkdir(parents=True)
    (e / f"LR{y}0136.DAT").write_bytes(ra(kind="A", date=y + "0105", jj="42", rr="01") + CRLF)
    (e / f"LU{y}0136.DAT").write_bytes(se(kind="A", date=y + "0105", jj="42", rr="01", hid="2018100001") + CRLF)
    (e / f"FSR{y}.DAT").write_bytes(ra(kind="B", date=y + "0106", jj="A2", rr="01") + CRLF)
    return tmp_path / "SE_DATA", tmp_path / "ES_DATA"


@pytest.fixture
def env(tmp_path, monkeypatch):
    src, src_es = _target(tmp_path)
    monkeypatch.setattr(TS, "ROOT", tmp_path)
    monkeypatch.setattr(TS, "SRC", src)
    monkeypatch.setattr(TS, "SRC_ES", src_es)
    monkeypatch.setattr(TS, "SNAPSHOT", tmp_path / "snap")
    monkeypatch.setattr(TS, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(TS, "LOG", tmp_path / "log")
    monkeypatch.setattr(TS, "REG", tmp_path / "log" / "registration.json")
    monkeypatch.setattr(TS, "LEDGER", tmp_path / "ledger.md")
    monkeypatch.setattr(TS, "MODES", {"dev": {"years": (2021,), "db": "dev.db", "from_snapshot": False},
                                      "main": {"years": (2021,), "db": "main.db", "from_snapshot": True}})
    monkeypatch.setattr(TS, "target_running", lambda run=None: False)
    return tmp_path


def test_records_accept_data_length_and_crlf():
    assert R.RA_LEN == 1270 and R.SE_LEN == 553 and R.HR_LEN == 717
    assert R.parse_ra(ra()).race_id == R.parse_ra(ra() + CRLF).race_id
    assert R.parse_se(se() + CRLF).horse_id == "2018104567" and R.parse_hr(hr() + CRLF).kind == "2"
    with pytest.raises(R.ParseError, match="長さ"):
        R.parse_ra(ra()[:-1])


def test_convert_and_load(env):
    out = TS.run("dev", now=lambda: datetime(2026, 11, 1, 10, 0))
    assert [(e["year"], e["part"]) for e in out["years"]] == [(2021, "se"), (2021, "es")]
    y, es = out["years"]
    assert y["records"] == 4 and y["blank"] == 1 and y["empty"] == 1 and y["by_type"] == {"RA7": 1, "SE7": 2, "HR2": 1}
    assert [s["name"] for s in y["sources"]] == ["SR202111.DAT", "SU202111.DAT", "SH202111.DAT"] and len(y["sources"][0]["sha256"]) == 64
    assert es["by_type"] == {"RAA": 1, "RAB": 1, "SEA": 1} and es["raw"].endswith("dev_target_2021_es.txt")
    raw = env / "raw" / "dev_target_2021.txt"
    lines = raw.read_bytes().split(b"\n")
    assert lines[0].startswith(b"SR202111.DAT\tRA7") and len(lines[0].split(b"\t", 1)[1]) == R.RA_LEN
    assert y["load"].get("bad", 0) == 0 and y["load"]["kept"] == 4 and es["load"]["kept"] == 3 and out["bad_total"] == 0
    c = out["counts"]
    assert c["races"] == 3 and c["runs"] == 3 and c["payout_races"] == 1 and c["runs_by_kind"] == {"7": 2, "A": 1}
    assert c["flat_jra_by_year"] == {"2021": 1}
    assert (env / "log" / "target_dev_20261101100000.json").exists()
    with pytest.raises(SystemExit, match="上書きしない"):
        TS.run("dev", now=lambda: datetime(2026, 11, 1, 11, 0))
    with pytest.raises(SystemExit, match="上書きしない"):
        TS.run("dev", parts=("es",), now=lambda: datetime(2026, 11, 1, 12, 0))


def test_part_es_alone_adds_to_existing_db(env):
    TS.run("dev", parts=("se",), now=lambda: datetime(2026, 11, 1, 10, 0))
    out = TS.run("dev", parts=("es",), now=lambda: datetime(2026, 11, 1, 11, 0))
    assert out["parts"] == ["es"] and out["counts"]["runs_by_kind"] == {"7": 2, "A": 1} and out["counts"]["races"] == 3


def test_convert_stops_on_unreadable_line(env):
    (env / "SE_DATA" / "2021" / "SU202111.DAT").write_bytes(se() + CRLF + b"XX junk" + CRLF)
    with pytest.raises(SystemExit, match="読めない行が 1 行"):
        TS.run("dev", do_load=False)
    assert not (env / "raw" / "dev_target_2021.txt").exists()


def test_guards(env, monkeypatch):
    monkeypatch.setattr(TS, "target_running", lambda run=None: True)
    with pytest.raises(SystemExit, match="TFJV"):
        TS.run("dev", do_load=False)
    monkeypatch.setattr(TS, "target_running", lambda run=None: None)
    with pytest.raises(SystemExit, match="TFJV"):
        TS.run("dev", do_load=False)
    monkeypatch.setattr(TS, "target_running", lambda run=None: False)
    monkeypatch.setitem(TS.MODES, "dev", {"years": (2015,), "db": "dev.db", "from_snapshot": False})
    with pytest.raises(SystemExit, match="ブロックの年"):
        TS.run("dev", do_load=False)
    with pytest.raises(SystemExit, match="登録が済んでいない"):
        TS.run("main", do_load=False)


def test_snapshot_copies_bytes_and_returns_sha_only(env):
    snap = TS.snapshot(years=(2021,))
    assert snap["n_files"] == 6 and set(snap["parts"]) == {"se", "es"}
    assert set(snap["parts"]["se"]["2021"]) == {"SR202111.DAT", "SU202111.DAT", "SH202111.DAT"}
    assert set(snap["parts"]["es"]["2021"]) == {"LR20210136.DAT", "LU20210136.DAT", "FSR2021.DAT"}
    meta = snap["parts"]["se"]["2021"]["SR202111.DAT"]
    assert set(meta) == {"sha256", "size"} and meta["size"] == R.RA_LEN + 2
    assert (env / "snap" / "se" / "2021" / "SU202111.DAT").read_bytes() == (env / "SE_DATA" / "2021" / "SU202111.DAT").read_bytes()
    with pytest.raises(SystemExit, match="登録は 1 回"):
        TS.snapshot(years=(2021,))
    # main は写しからだけ(registration.json に target_snapshot と台帳の行が要る)
    (env / "log").mkdir(exist_ok=True)
    (env / "log" / "registration.json").write_text(json.dumps({"target_snapshot": snap}), encoding="utf-8")
    (env / "ledger.md").write_text("phase163 過去ブロックの登録の行\n", encoding="utf-8")
    out = TS.run("main")
    assert out["sources"] == {"se": "snap\\se", "es": "snap\\es"} and out["counts"]["races"] == 3
    conn = L.connect_ro(env / "main.db")
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 3
    conn.close()
