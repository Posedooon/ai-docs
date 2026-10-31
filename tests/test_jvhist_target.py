"""phase163 §8: TARGET の手元の SE_DATA の写し・守り・登録の時の写し(合成のファイルだけ。C:\\TFJV は触らない)。"""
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


def _target(tmp_path: Path, year: int = 2021, extra_su: bytes = b"") -> Path:
    """TARGET の形: SE_DATA/YYYY/SR*.DAT(RA)・SU*.DAT(SE、空白行つき)・SH*.DAT(HR)。行は CRLF。"""
    d = tmp_path / "SE_DATA" / str(year)
    d.mkdir(parents=True)
    y = str(year)
    (d / f"SR{y}11.DAT").write_bytes(ra(date=y + "0110") + CRLF)
    (d / f"SU{y}11.DAT").write_bytes(se(date=y + "0110") + CRLF + b" " * 553 + CRLF + CRLF
                                     + se(date=y + "0110", num="07", hid="2018100001", fin="02") + CRLF + extra_su)
    (d / f"SH{y}11.DAT").write_bytes(hr(date=y + "0110") + CRLF)
    return tmp_path / "SE_DATA"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(TS, "ROOT", tmp_path)
    monkeypatch.setattr(TS, "SRC", _target(tmp_path))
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
    y = out["years"][0]
    assert y["records"] == 4 and y["blank"] == 1 and y["empty"] == 1 and y["by_type"] == {"RA": 1, "SE": 2, "HR": 1}
    assert [s["name"] for s in y["sources"]] == ["SR202111.DAT", "SU202111.DAT", "SH202111.DAT"] and len(y["sources"][0]["sha256"]) == 64
    raw = env / "raw" / "dev_target_2021.txt"
    lines = raw.read_bytes().split(b"\n")
    assert lines[0].startswith(b"SR202111.DAT\tRA7") and len(lines[0].split(b"\t", 1)[1]) == R.RA_LEN
    assert y["load"].get("bad", 0) == 0 and y["load"]["kept"] == 4 and out["bad_total"] == 0
    assert out["counts"]["races"] == 1 and out["counts"]["runs"] == 2 and out["counts"]["payout_races"] == 1
    assert (env / "log" / "target_dev_20261101100000.json").exists()
    with pytest.raises(SystemExit, match="上書きしない"):
        TS.run("dev", now=lambda: datetime(2026, 11, 1, 11, 0))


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
    assert snap["n_files"] == 3 and set(snap["years"]["2021"]) == {"SR202111.DAT", "SU202111.DAT", "SH202111.DAT"}
    meta = snap["years"]["2021"]["SR202111.DAT"]
    assert set(meta) == {"sha256", "size"} and meta["size"] == R.RA_LEN + 2
    assert (env / "snap" / "2021" / "SU202111.DAT").read_bytes() == (env / "SE_DATA" / "2021" / "SU202111.DAT").read_bytes()
    with pytest.raises(SystemExit, match="登録は 1 回"):
        TS.snapshot(years=(2021,))
    # main は写しからだけ(registration.json に target_snapshot と台帳の行が要る)
    (env / "log").mkdir(exist_ok=True)
    (env / "log" / "registration.json").write_text(json.dumps({"target_snapshot": snap}), encoding="utf-8")
    (env / "ledger.md").write_text("phase163 過去ブロックの登録の行\n", encoding="utf-8")
    out = TS.run("main")
    assert out["source"] == "snap" and out["counts"]["races"] == 1
    conn = L.connect_ro(env / "main.db")
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2
    conn.close()
