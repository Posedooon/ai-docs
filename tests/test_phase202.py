"""phase202 作り直しの前の突き合わせ(phase197_build_jv_db.compare)と UM の取り込みのテスト。"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import phase197_build_jv_db as B  # noqa: E402
import phase202_masters as M  # noqa: E402
from keiba_ai import jvdata as J  # noqa: E402
from test_jvdata import _with_laps, ra, se, um  # noqa: E402


def _make(p: Path, *recs: bytes, add_null_laps_col_only: bool = False) -> Path:
    c = sqlite3.connect(p)
    J.init_jv_db(c)
    counts: dict[str, int] = {}
    for r in recs:
        J.load_record(c, r, "t", counts)
    if add_null_laps_col_only:
        c.execute("UPDATE races_jv SET laps=NULL, first_4f=NULL, last_4f=NULL")
    c.commit()
    c.close()
    return p


def test_compare_same_values_ignores_columns_null_in_old(tmp_path):
    old = _make(tmp_path / "old.db", ra(), se(), add_null_laps_col_only=True)  # 前の版: ラップの列は全部空
    new = _make(tmp_path / "new.db", _with_laps(ra()), se())
    d = B.compare(old, new)
    assert d["mismatch"] == [] and d["tables"]["races_jv"]["same"]


def test_compare_detects_lost_rows_and_changed_values(tmp_path):
    old = _make(tmp_path / "old.db", ra(), se(), se(num="04"))
    new = _make(tmp_path / "new.db", ra(), se())
    assert any(m.startswith("entries") for m in B.compare(old, new)["mismatch"])
    new2 = _make(tmp_path / "new2.db", ra(), se(), se(num="04", fin="05"))
    assert any(m.startswith("entries") for m in B.compare(old, new2)["mismatch"])


def test_load_um_from_dat_files(tmp_path):
    d = tmp_path / "UM_DATA" / "2021"
    d.mkdir(parents=True)
    (d / "UM20211.DAT").write_bytes(um() + b"\r\n" + um(hid="2021104999", name="別の馬") + b"\r\n" + b" " * 10 + b"\r\n")
    db = tmp_path / "keiba_jv.db"
    out = M.load_um(db, M.um_files(tmp_path / "UM_DATA"))
    assert out["horses_jv"] == 2 and out["horses_now"] == 2 and out["by_type"] == {"UM_4": 2}
