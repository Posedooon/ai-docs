"""phase49 調教タイムの取り込みのテスト。実際の JRA-VAN の行は使わない(手で作った行だけ)。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from training import ingest, jvdata  # noqa: E402


def hc(center="0", date="20990105", time="0600", horse="2097100001", f4="0600", l43="150", f3="0450", l32="150",
       f2="0300", l21="150", l1="150"):
    s = center + date + time + horse + f4 + l43 + f3 + l32 + f2 + l21 + l1
    assert len(s) == 47
    return s


def wc(center="1", date="20990105", time="0700", horse="2097100002", course="2", direction="0", totals=None, laps=None, l1="120"):
    totals = totals or ["0000", "0000", "0000", "0000", "0820", "0680", "0540", "0390", "0250"]   # 10F〜2F
    laps = laps or ["000", "000", "000", "000", "140", "140", "150", "140", "130"]
    body = "".join(t + l for t, l in zip(totals, laps))
    s = center + date + time + horse + course + direction + "0" + body + l1
    assert len(s) == 92
    return s


def test_parse_hc_fields_and_units():
    r = jvdata.parse_hc(hc())
    assert r["center"] == 0 and r["date"] == "2099-01-05" and r["time"] == "0600" and r["horse_id"] == "2097100001"
    assert (r["f4"], r["lap4_3"], r["f3"], r["f2"], r["lap1"]) == (60.0, 15.0, 45.0, 30.0, 15.0)
    assert r["sum_mismatch"] == 0


def test_parse_hc_zero_is_null_and_mismatch():
    r = jvdata.parse_hc(hc(f4="0000", l43="000"))
    assert r["f4"] is None and r["lap4_3"] is None and r["sum_mismatch"] == 0
    assert jvdata.parse_hc(hc(l43="170"))["sum_mismatch"] == 1   # 60.0 − 45.0 ≠ 17.0
    assert jvdata.parse_hc(hc(l1="160"))["sum_mismatch"] == 1    # 2F 30.0 ≠ 15.0 + 16.0


def test_parse_wc_fields_over_and_unrun():
    r = jvdata.parse_wc(wc())
    assert r["course"] == "C" and r["direction"] == "右" and r["f10"] is None and r["f6"] == 82.0 and r["lap1"] == 12.0
    assert r["over"] == 0 and r["sum_mismatch"] == 0
    r2 = jvdata.parse_wc(wc(totals=["9999", "0000", "0000", "0000", "0820", "0680", "0540", "0390", "0250"],
                            laps=["999", "000", "000", "000", "140", "140", "150", "140", "130"]))
    assert r2["f10"] is None and r2["lap10_9"] is None and r2["over"] == 1   # 9999 は over、0000 は走っていない
    assert jvdata.parse_wc(wc(l1="130"))["sum_mismatch"] == 1


@pytest.mark.parametrize("line", [hc()[:-1], hc().replace("0600", "06A0", 1), hc(time="2460"), hc(center="2")])
def test_parse_hc_rejects(line):
    with pytest.raises(jvdata.ParseError):
        jvdata.parse_hc(line)


def test_strip_header_matches_target_form():
    body = hc()
    kind, div, made, rest = jvdata.strip_header("HC1" + "20990106" + body + "\r\n")
    assert (kind, div, made, rest) == ("HC", "1", "20990106", body)


def test_file_meta():
    assert jvdata.file_meta("WC120211207.DAT") == ("WC", 1, "2021-12-07")
    with pytest.raises(jvdata.ParseError):
        jvdata.file_meta("XX020210101.DAT")


def write(dirp: Path, name: str, lines: list[str]) -> Path:
    p = dirp / "2099" / "209901" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(("\r\n".join(lines) + "\r\n").encode("cp932"))
    return p


def test_ingest_idempotent_bad_rows_and_filename_mismatch(tmp_path):
    src = tmp_path / "CK"
    write(src, "HC020990105.DAT", [hc(), hc(time="0610", horse="2097100003"), hc(center="1"), "123"])
    write(src, "WC120990105.DAT", [wc()])
    db = tmp_path / "t.db"
    assert ingest.main(["--src", str(src), "--from", "2099-01-01", "--db", str(db)]) == 0
    c = ingest.connect(db)
    assert c.execute("SELECT COUNT(*) FROM training_slope").fetchone()[0] == 2
    assert c.execute("SELECT COUNT(*) FROM training_wood").fetchone()[0] == 1
    log = dict(c.execute("SELECT file, bad FROM training_ingest_log").fetchall())
    assert log["HC020990105.DAT"] == 2   # トレセンの食い違い 1・長さ 1
    c.close()
    assert ingest.main(["--src", str(src), "--from", "2099-01-01", "--db", str(db)]) == 0   # やり直しても同じ
    c = ingest.connect(db)
    assert c.execute("SELECT COUNT(*) FROM training_slope").fetchone()[0] == 2
    assert c.execute("SELECT COUNT(*) FROM training_ingest_log").fetchone()[0] == 2


def test_ingest_conflict_records_and_fails(tmp_path):
    src = tmp_path / "CK"
    p = write(src, "HC020990105.DAT", [hc()])
    db = tmp_path / "t.db"
    assert ingest.main(["--src", str(src), "--from", "2099-01-01", "--db", str(db)]) == 0
    write(src, "HC020990105.DAT", [hc(f4="0610", l43="160"), hc(time="0620")])   # 同じキーで違う中身 + 新しい行
    assert ingest.main(["--src", str(src), "--from", "2099-01-01", "--db", str(db)]) == 1
    c = ingest.connect(db)
    assert c.execute("SELECT COUNT(*) FROM training_conflict").fetchone()[0] == 1
    assert c.execute("SELECT f4 FROM training_slope WHERE time='0600'").fetchone()[0] == 60.0   # 上書きしない
    assert c.execute("SELECT COUNT(*) FROM training_slope").fetchone()[0] == 2
    assert p.exists()


def test_ingest_from_date_filter(tmp_path):
    src = tmp_path / "CK"
    write(src, "HC020990105.DAT", [hc()])
    db = tmp_path / "t.db"
    ingest.main(["--src", str(src), "--from", "2099-01-06", "--db", str(db)])
    assert ingest.connect(db).execute("SELECT COUNT(*) FROM training_slope").fetchone()[0] == 0


def test_ingest_to_date_filter_and_default(tmp_path):
    """phase139: --to は上限の日を含む。付けないときは今までどおり上限なし。"""
    src = tmp_path / "CK"
    write(src, "HC020990105.DAT", [hc()])
    write(src, "HC020990106.DAT", [hc(date="20990106")])
    db = tmp_path / "t.db"
    ingest.main(["--src", str(src), "--from", "2099-01-01", "--to", "2099-01-05", "--db", str(db)])
    assert ingest.connect(db).execute("SELECT date FROM training_slope").fetchall() == [("2099-01-05",)]
    db2 = tmp_path / "t2.db"
    ingest.main(["--src", str(src), "--from", "2099-01-01", "--db", str(db2)])
    assert ingest.connect(db2).execute("SELECT COUNT(*) FROM training_slope").fetchone()[0] == 2


# ---- 照合の比べ方(設計 2.2。合成のレコード) ----
from training import verify  # noqa: E402


def rec(body, div="1", kind=None):
    kind = kind or ("HC" if len(body) == 47 else "WC")
    return kind + div + "20990106" + body


def test_reduce_jv_last_version_and_delete():
    a = hc()
    a2 = hc(f4="0610", l43="160")                        # 同じキーの訂正
    b = hc(time="0610", horse="2097100003")
    recs = [("HCEW2099010520990105103000.jvd", rec(a)), ("HCEW2099010520990105103000.jvd", rec(b)),
            ("HCEW2099010520990106103000.jvd", rec(a2)), ("HCEW2099010520990106103000.jvd", rec(b, div="0"))]
    out, stats = verify.reduce_jv(recs)
    rows = {body for body, _f in out[("HC", 0, "2099-01-05")].values()}
    assert rows == {a2} and stats["deleted"] == 1 and stats["keys_with_versions"] == 2


def test_compare_ok_mismatch_and_late():
    a, b = hc(), hc(time="0610", horse="2097100003")
    jv, _ = verify.reduce_jv([("HCEW2099010520990105103000.jvd", rec(a)), ("HCEW2099010520990105103000.jvd", rec(b))])
    k = ("HC", 0, "2099-01-05")
    assert verify.compare(jv, {k: {a, b}}, "2099-01-01", "2099-01-31")["ok"] == 1
    r = verify.compare(jv, {k: {a}}, "2099-01-01", "2099-01-31")
    assert r["ok"] == 0 and r["only_jv"] == 1 and r["mismatch_days"][0]["date"] == "2099-01-05"
    late = verify.compare(jv, {k: {a}}, "2099-01-01", "2099-01-31", {k: "20990105000000"})   # 提供が TARGET の作成より後
    assert late["ok"] == 1 and late["only_jv_late"] == 1
    none = verify.compare(jv, {k: {a}}, "2099-01-06", "2099-01-31")                         # 範囲の外は比べない
    assert none["days"] == 0 and none["ok"] == 0                                              # 0 日は合格にしない


def test_provided_at():
    assert verify.provided_at("WCEW2026091620260916103013.jvd") == "20260916103013"
    assert verify.provided_at("x.txt") is None
