"""過去データでの確かめ直し(phase25 B3)の結合と判定のテスト。合成の DB を使う。"""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import hist_recheck as hr  # noqa: E402
from keiba_ai import storage  # noqa: E402


def _db(path, races):
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for rid, d in races:
        storage.insert_race(conn, {"race_id": rid, "date": d})
        storage.insert_entry(conn, {"race_id": rid, "horse_id": "h", "horse_number": 1, "jockey_id": "j"})
    conn.commit()
    conn.close()


def test_union_is_read_only_and_dedups(tmp_path):
    h, m = tmp_path / "h.db", tmp_path / "m.db"
    _db(h, [("202005010101", "2020-01-05"), ("202305010101", "2023-09-30")])
    _db(m, [("202305010101", "2023-09-30"), ("202405010101", "2024-01-06")])
    before = (h.read_bytes(), m.read_bytes())
    conn = hr.union_connection(h, m)
    assert conn.execute("select count(*) from races").fetchone()[0] == 3  # 同じ race_id は1件
    assert conn.execute("select count(*) from entries").fetchone()[0] == 3
    try:
        conn.execute("insert into h.races (race_id) values ('x')")
        raise AssertionError("書き込めてしまった")
    except sqlite3.OperationalError:
        pass
    conn.close()
    assert (h.read_bytes(), m.read_bytes()) == before


def test_verdict():
    base = {"eligible": True, "dir": +1}
    assert hr.verdict({**base, "diff_ci95": [0.01, 0.05]}) == "過去でも再現"
    assert hr.verdict({**base, "diff_ci95": [-0.05, -0.01]}).startswith("逆")
    assert hr.verdict({**base, "diff_ci95": [-0.01, 0.05]}) == "過去では確認できない"
    assert hr.verdict({"eligible": False}) == "件数不足"
    assert hr.TARGETS == {"C18": "R1", "C23a": "R2", "C27": "C27"} and hr.RECHECK == ("2020-04-01", "2023-09-30")
