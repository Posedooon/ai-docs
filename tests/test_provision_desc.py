"""provision_desc のテスト(手で作ったデータだけ)。"""
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from training import daily, provision_desc as pd  # noqa: E402


def _db(rows):
    con = sqlite3.connect(":memory:")
    con.executescript(daily.SCHEMA)
    for kind, ce, d, t, h, jf, ff in rows:
        con.execute("INSERT INTO training_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (kind, ce, d, t, h, "1", d.replace("-", ""), "", jf, ff, "raw"))
    return con


def test_parse_file():
    p = pd.parse_file("HCEW2026101620261016113022.jvd")
    assert p["kind"] == "HC" and p["c2"] == "E" and p["date"] == "2026-10-16" and p["provided"].hour == 11
    assert pd.parse_file("abc.txt") is None


def test_classify_and_summary_and_order():
    rows = [("HC", 0, "2026-10-12", "0600", "A", "HCEW2026101220261012105938.jvd", "2026-10-12T11:00:00+09:00"),
            ("HC", 0, "2026-10-12", "0601", "B", "HCMW2026101220261012184538.jvd", "2026-10-12T23:30:00+09:00"),   # 後のファイルで記録が増えた
            ("HC", 0, "2026-10-14", "0600", "A", "HCEW2026101420261014112958.jvd", "2026-10-15T08:00:00+09:00"),   # 翌日に取得
            ("HC", 0, "2026-10-15", "0600", "A", "HCEW2026101520261014090000.jvd", "2026-10-15T11:00:00+09:00")]   # 前の日より先に提供(逆転)
    days = pd.load(_db(rows))
    cls = pd.classify_days(days, date(2026, 10, 12), date(2026, 10, 16))
    assert cls[("2026-10-12", "HC", 0)] == "provided"
    assert cls[("2026-10-13", "HC", 0)] == "unknown_later_arrived"            # 記録の無い日は推測で提供済みにしない
    assert cls[("2026-10-16", "HC", 0)] == "unknown_nothing_later"
    assert cls[("2026-10-12", "WC", 1)] == "unknown_nothing_later"
    s = pd.summarize(days, cls)
    mon = s["月"]["美浦の坂路"]                                                  # 2026-10-12 は月曜
    assert mon["provided_days"] == 1 and mon["days_with_later_added_keys"] == 1 and mon["files_per_day"] == {2: 1}
    assert mon["in_hand_by_next_midnight_trial"] == 1 and mon["later_file_provided_hour"]["n"] == 1
    wed = s["水"]["美浦の坂路"]                                                  # 10-14 は翌日 08:00 に取得
    assert wed["in_hand_by_next_midnight_trial"] == 0 and wed["trial_days"] == 1
    assert pd.provision_order(days)["美浦の坂路"]["inversions"] == 1


def test_empty_file_signals(tmp_path):
    raw = tmp_path / "SLOP_1.txt"
    raw.write_bytes("F1\trec\nF1\trec\nF2\trec\n".encode("cp932"))
    log = [{"type": "end", "class": "ok", "raw": raw.name, "summary": {"files": 3}},
           {"type": "end", "class": "no_data", "raw": "x", "summary": {"files": 0}}]
    r = pd.empty_file_signals(log, tmp_path)
    assert r == {"fetches": 1, "files_in_summary": 3, "file_names_in_raw": 2, "fetches_with_more_files_than_names": 1}


def test_main_refuses_overwrite(tmp_path):
    out = tmp_path / "o.json"
    out.write_text(json.dumps({}), encoding="utf-8")
    try:
        pd.main(["--out", str(out)])
    except SystemExit as e:
        assert "上書きしない" in str(e)
