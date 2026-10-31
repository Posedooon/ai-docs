"""生のファイルの gzip(scripts/jvodds/gz_raw.py)。一時フォルダだけ。"""
import gzip
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jvodds import gz_raw as G  # noqa: E402


def _old(p: Path, hours: float = 2.0) -> None:
    t = time.time() - hours * 3600
    os.utime(p, (t, t))


def test_gzips_old_files_verifies_and_keeps_young(tmp_path):
    d = tmp_path / "odds_ts" / "20220101"
    d.mkdir(parents=True)
    a = d / "a.txt"
    a.write_bytes(b"O1" + b"0" * 5000 + b"\r\n")
    _old(a)
    (d / "a.summary.json").write_text("{}", encoding="utf-8")
    b = d / "b.txt"
    b.write_bytes(b"fresh")  # 更新したばかり → 触らない
    c = d / "c.txt"
    c.write_bytes(b"already")
    _old(c)
    with gzip.open(d / "c.txt.gz", "wb") as g:
        g.write(b"already")  # 正しい gz が既にある → 元を消すだけ
    st = G.run(tmp_path / "odds_ts", min_age_min=60)
    assert st["files"] == 3 and st["gzipped"] == 1 and st["already_gz"] == 1 and st["skipped_young"] == 1 and st["error"] is None
    assert not a.exists() and (d / "a.txt.gz").exists() and b.exists() and not c.exists()
    with gzip.open(d / "a.txt.gz", "rb") as g:
        assert g.read() == b"O1" + b"0" * 5000 + b"\r\n"
    assert (d / "a.summary.json").exists() and st["bytes_before"] == 5004 + 7 and st["bytes_after"] > 0


def test_stops_when_existing_gz_differs(tmp_path):
    d = tmp_path / "x"
    d.mkdir()
    bad = d / "d.txt"
    bad.write_bytes(b"orig")
    _old(bad)
    with gzip.open(d / "d.txt.gz", "wb") as g:
        g.write(b"other")
    e = d / "e.txt"
    e.write_bytes(b"later")
    _old(e)
    st = G.run(d, min_age_min=0)
    assert st["error"] and "消さない" in st["error"] and bad.exists() and e.exists() and st["gzipped"] == 0


def test_dry_counts_only(tmp_path):
    d = tmp_path / "y"
    d.mkdir()
    p = d / "f.txt"
    p.write_bytes(b"x" * 100)
    _old(p)
    st = G.run(d, min_age_min=0, dry=True)
    assert st["files"] == 1 and st["bytes_before"] == 100 and st["gzipped"] == 0 and p.exists() and not (d / "f.txt.gz").exists()


def test_missing_dir(tmp_path):
    with pytest.raises(SystemExit):
        G.run(tmp_path / "none")
