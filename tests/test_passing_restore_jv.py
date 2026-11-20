"""phase318 通過順位を 1 回だけ戻す道具のテスト(4 本)。fixture は test_passing_fill と同じ結果ページ(テスト専用)。"""

import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

import passing_fill as pf  # noqa: E402
import passing_restore_jv_once as pr  # noqa: E402
from keiba_ai import cli, parser, storage  # noqa: E402
from keiba_ai.cache import TwoStageCache  # noqa: E402

RID = "202605040301"
HTML = (ROOT / "tests" / "fixtures" / "jra_result_sameday_202605040301.html").read_text(encoding="utf-8")


def _dbs():
    """keiba 側は 1 番だけ値がある途中の形、JV 側は表から作った値が全頭にある。15 番は着順なし(テスト専用の想定)。"""
    res = parser.parse_race_result(HTML, race_id=RID)
    nums = sorted(e["horse_number"] for e in res["entries"] if e["horse_number"] != 15)
    vals, why = pf.derive(HTML, nums)
    assert vals is not None, why
    conn, jv = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
    for db, with_values in ((conn, False), (jv, True)):
        storage.init_db(db)
        storage.insert_race(db, {**res["race"], "race_id": RID, "date": "2026-10-10", "track_code": "05"})
        for e in res["entries"]:
            storage.insert_entry(db, {**e, "race_id": RID, "passing_order": vals.get(e["horse_number"]) if with_values else None})
        db.execute("update entries set finish_position=null where race_id=? and horse_number=15", (RID,))
        db.commit()
    conn.execute("update entries set passing_order=? where race_id=? and horse_number=1", (vals[1], RID))
    conn.commit()
    TwoStageCache(conn).put_provisional(cli.NETKEIBA_RESULT_URL.format(race_id=RID), HTML)
    return conn, jv, vals


def _rows(conn):
    return dict(conn.execute("select horse_number, passing_order from entries where race_id=?", (RID,)))


def _paths(tmp_path):
    return {"lock": tmp_path / "wb.lock", "out": tmp_path / "out", "journal": tmp_path / "j.jsonl"}


def test_stops_without_writing_when_jv_differs_from_table(tmp_path):
    """「表から作った値 = JV の値」の確かめを外したら落ちる(食い違う元の値を keiba.db に書いてしまう)。"""
    conn, jv, _ = _dbs()
    jv.execute("update entries set passing_order='9-9' where race_id=? and horse_number=3", (RID,))
    before, p = _rows(conn), _paths(tmp_path)
    with pytest.raises(pr.Stop):
        pr.run(conn, jv, [RID], {}, True, **p)
    assert _rows(conn) == before and not p["journal"].exists() and not p["lock"].exists()


def test_writes_only_null_rows_and_named_horse_and_stays_out_of_verify(tmp_path):
    """名指しなしの置き換え・着順の無い馬への書き込み・記録の名前を filled にする変更(次の一括で取り直しが増える)で落ちる。"""
    conn, jv, vals = _dbs()
    conn.execute("update entries set passing_order='9-9' where race_id=? and horse_number=2", (RID,))
    conn.commit()
    before, p = _rows(conn), _paths(tmp_path)
    with pytest.raises(pr.Stop):  # 2 番は今の値が JV と違う。名指ししなければ全部止まる
        pr.run(conn, jv, [RID], {}, True, **p)
    assert _rows(conn) == before
    res = pr.run(conn, jv, [RID], {RID: {2}}, True, **p)
    after = _rows(conn)
    assert after.pop(15) is None and after == vals
    assert (res["fill"], res["replace"]) == (len(vals) - 2, 1)
    rec = pf.journal(p["journal"])[-1]
    assert rec["replaced"] == {"2": ["9-9", vals[2]]} and "1" not in rec["values"]
    assert RID not in pf.to_verify(rec["at"][:10], p["journal"])


def test_keep_leaves_the_differing_horse_as_is(tmp_path):
    """「残す」と決めた馬の値を書き換えたら落ちる(補完でなく値の変更になり、逃げの判定が替わりうる)。"""
    conn, jv, vals = _dbs()
    conn.execute("update entries set passing_order='9-9' where race_id=? and horse_number=2", (RID,))
    conn.commit()
    pr.run(conn, jv, [RID], {}, True, keep={RID: {2}}, **_paths(tmp_path))
    after = _rows(conn)
    assert after[2] == "9-9" and after[3] == vals[3]


def test_does_not_write_while_batch_lock_exists(tmp_path):
    """鍵の確かめを外したら落ちる(夜の一括の取り直しと同時に書く)。持ち主の鍵を消しても落ちる。"""
    conn, jv, _ = _dbs()
    before, p = _rows(conn), _paths(tmp_path)
    p["lock"].write_text("")
    with pytest.raises(pr.Stop):
        pr.run(conn, jv, [RID], {}, True, **p)
    assert _rows(conn) == before and p["lock"].exists()
