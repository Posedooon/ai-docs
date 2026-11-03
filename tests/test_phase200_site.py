"""phase200: サイトの「自動の更新」の表に JRA-VAN の週次の更新の 1 行(ユーザーの許可 11/03)。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_site as bs  # noqa: E402

OK_PAR = {"races": {"jv": 48, "nk": 48, "both": 48, "only_jv": 0, "only_nk": 0}, "entries_only": [0, 0],
          "rare": {"中止": {"n": 1, "ok": 1}}, "payouts_amount_diff": 0, "fields_below_999": []}


def _w(d: Path, stamp: str, rec: dict) -> None:
    (d / f"update_{stamp}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")


def test_no_records_no_row(tmp_path):
    assert bs.jv_update_row(tmp_path) == ""


def test_ok_with_parity(tmp_path):
    _w(tmp_path, "20261109210312", {"ok": True, "max_race_date": "2026-11-08", "counts": {"RA_7": 72}, "parity": OK_PAR})
    row = bs.jv_update_row(tmp_path)
    assert "JRA-VAN の週次の更新" in row and "11/09 21:03" in row and "11/08 のレースまで · netkeiba と一致" in row


def test_mismatch_counted(tmp_path):
    par = {**OK_PAR, "payouts_amount_diff": 2, "rare": {"同着": {"n": 3, "ok": 2}}}
    _w(tmp_path, "20261109210312", {"ok": True, "max_race_date": "2026-11-08", "counts": {"RA_7": 72}, "parity": par})
    assert "netkeiba と 3 件ずれ" in bs.jv_update_row(tmp_path)


def test_failure_shows_last_success(tmp_path):
    _w(tmp_path, "20261102210000", {"ok": True, "max_race_date": "2026-11-01", "counts": {}, "parity": None})
    _w(tmp_path, "20261109210000", {"ok": False, "error": "x"})
    row = bs.jv_update_row(tmp_path)
    assert "<td>11/02 21:00</td>" in row and "11/09 21:00 に失敗" in row


def test_status_section_includes_row(tmp_path):
    st = tmp_path / "status.json"
    st.write_text(json.dumps({"updated_at": "2026-11-09T21:10:00", "jobs": {"jra_races": {"last_ok": "x", "last_result": "ok"}}}),
                  encoding="utf-8")
    _w(tmp_path, "20261109210312", {"ok": True, "max_race_date": "2026-11-08", "counts": {"RA_7": 1}, "parity": OK_PAR})
    html = bs.status_section(st, jv_dir=tmp_path)
    assert "JRA-VAN の週次の更新" in html and "jra_races" in html
