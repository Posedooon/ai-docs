"""phase314 線と温度の当て直しの道具の守り(1 回だけ。設計 5 章の 2 本。全体テストからは外れる: pytest tests/oneshot/...)。
合成の DB だけを使う。"""
import sqlite3

import pytest

import phase314_refit as rf
from keiba_ai import storage


def _db(path, races):
    """races = [(race_id, date, [(horse_id, jockey, finish, odds)])]。払戻は単勝の行を 1 つ(値は道具が写さないことを見る)。"""
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for rid, d, rows in races:
        conn.execute("INSERT INTO races (race_id, date, track_code, surface, distance_m, direction, track_condition, conditions) "
                     "VALUES (?, ?, '05', '芝', 1600, '左', '良', 'オープン')", (rid, d))
        for i, (hid, jn, fin, odds) in enumerate(rows, 1):
            conn.execute("INSERT INTO entries (race_id, horse_id, post_position, horse_number, jockey_name, weight_carried, "
                         "finish_position, time, passing_order, win_odds) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (rid, hid, i, i, jn, 55.0, fin, 96.0 + (fin or 9) * 0.2, f"{i}-{i}", odds))
        conn.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, '単勝', '1', 350)", (rid,))
    conn.commit()
    return conn


ROWS = [("h1", "ルメー", 1, 2.0), ("h2", "武豊", 2, 3.0), ("h3", "川田将", 3, 4.0)]


def test_window_never_reads_outside_or_payout_values(tmp_path):
    """読み込みは 2020-01-01〜2023-12-31 だけで、2019 年・2024 年(予約の窓)・2026 年(取り置き)の行と払戻の値は写さない。
    窓か読み込みの終わりを 2024 年に延ばすか、払戻の列を写す形に変えたら落ちる。"""
    hist, main = tmp_path / "h.db", tmp_path / "m.db"
    _db(hist, [("201905010101", "2019-12-29", ROWS), ("202005010101", "2020-02-01", ROWS), ("202305010101", "2023-09-30", ROWS)]).close()
    _db(main, [("202305020101", "2023-10-01", ROWS), ("202405010101", "2024-01-06", ROWS), ("202605010101", "2026-02-01", ROWS)]).close()
    conn = rf.load(hist, main)
    assert {r[0] for r in conn.execute("SELECT date FROM races")} == {"2020-02-01", "2023-09-30", "2023-10-01"}
    assert [r[1] for r in conn.execute("PRAGMA table_info(payouts)")] == ["race_id", "bet_type"]
    with pytest.raises(RuntimeError):
        rf.check_bounds(("2020-01-01", "2024-03-31"), ("2021-01-01", "2023-12-31"))


def test_fixed_updates_by_day_but_window_by_race():
    """直した手順では、同じ日の 2 レース目の材料が 1 レース目の結果で変わらない(本番と同じく日ごとの更新)。
    窓の対照(凍結の手順)は 1 レースごとの更新なので変わる。再現を 1 レースごとの更新に戻したら落ちる。"""
    day0 = [("h1", "ルメー", 1, 2.0), ("h2", "武豊", 2, 3.0), ("h3", "川田将", 3, 4.0), ("h4", "Ｃデム", 4, 5.0)]
    ra = [("h1", "ルメー", 1, 2.0), ("h2", "武豊", 2, 3.0), ("h3", "川田将", 3, 4.0)]
    ra_rev = [("h1", "ルメー", 3, 2.0), ("h2", "武豊", 2, 3.0), ("h3", "川田将", 1, 4.0)]
    rb = [("h4", "ルメー", 1, 2.0), ("h5", "武豊", 2, 3.0), ("h6", "川田将", 3, 4.0)]
    fit = ("2021-01-10", "2021-01-10")

    def scores(ra_rows, how):
        conn = _db(":memory:", [("202105010101", "2021-01-09", day0), ("202105010201", "2021-01-10", ra_rows),
                                ("202105010202", "2021-01-10", rb)])
        cases = (rf.cases_fixed if how == "fixed" else rf.cases_window)(conn, rf.score_fn(), fit)
        return next(c.scores for c in cases if c.race_id == "202105010202")

    assert scores(ra, "fixed") == scores(ra_rev, "fixed")
    assert scores(ra, "window") != scores(ra_rev, "window")
