import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase101_jump_return as p  # noqa: E402


def test_classify_last_two():
    h = [("2021-01-01", True), ("2021-02-01", False), ("2021-03-01", False)]
    assert p.classify(h, "2021-01-15") == "J1"
    assert p.classify(h, "2021-02-15") == "J2"
    assert p.classify(h, "2021-03-01") == "J2"  # 当日の走は入れない
    assert p.classify(h, "2021-03-15") is None


def test_classify_undeterminable():
    assert p.classify([], "2021-01-01") == "U"
    assert p.classify([("2020-05-01", False)], "2021-01-01") == "U"
    assert p.classify([("2020-05-01", True)], "2021-01-01") == "J1"  # 前走が障害なら 1 走でも決まる


def test_head_band_and_pop_key():
    assert p.pop_key(1, 10, "1勝") == (1, "<=10", "1勝")
    assert p.pop_key(20, 18, "OP") == (18, "15+", "OP")
    assert p.head_band(14) == "11-14"


def test_class_band_fullwidth():
    assert p.class_band("大須特別", "４回 中京 ３歳以上２勝クラス") == "2勝"
    assert p.class_band("2歳新馬", None) == "未勝利"
    assert p.class_band("3歳以上1勝クラス", None) == "1勝"
    assert p.class_band("天皇賞(秋)", "３歳以上 オープン") == "OP"


def test_expect_table_uses_only_unclassified():
    k = (1, "<=10", "1勝")
    rows = [{"cls": None, "pk": k, "top3": 1, "win": 1},
            {"cls": None, "pk": k, "top3": 0, "win": 0},
            {"cls": "J1", "pk": k, "top3": 0, "win": 0},
            {"cls": "U", "pk": k, "top3": 0, "win": 0}]
    assert p.expect_table(rows)[k] == (0.5, 0.5, 2)


def test_long_rest_excludes_jump_return():
    h = [("2020-01-01", False), ("2021-01-01", False)]
    assert p.long_rest(h, "2021-02-01")
    assert not p.long_rest([("2020-12-01", True)], "2021-07-01")

def test_starters_counts_dnf_not_scratched():
    e = [("r1", 1, 2.0), ("r1", None, 30.0), ("r1", None, None), ("r2", 1, None)]  # 中止・取消・オッズ欠け
    assert p.starters(e) == {"r1": 2, "r2": 1}
    assert p.finishers(e) == {"r1": 1, "r2": 1}


def test_cell_bounds():
    a, b = (1, "<=10", "OP"), (1, "11-14", "OP")
    pairs = [(a, a), (a, a), (b, b), (a, b)]  # 1 行が a → b
    bd = p.cell_bounds(pairs)
    assert bd[a] == 1 / 2 and bd[b] == 1 / 2
    assert p.cell_bounds([(a, a)])[a] == 0


def test_v2_guard():
    import pytest
    hc = {"decision": "C", "main": {"n": 551, "B": float("inf")}}
    v1 = {"rows": 10, "counts": {"main": {"n": 2, "horses": 1}}}
    cnt = {"main": {"n": 2, "horses": 1}}
    p.v2_guard(hc, p._plain(hc), 10, cnt, v1)  # 全部一致なら通る
    with pytest.raises(SystemExit):
        p.v2_guard(hc, {**p._plain(hc), "decision": "B"}, 10, cnt, v1)
    with pytest.raises(SystemExit):
        p.v2_guard({**hc, "main": {"n": 550, "B": 0.0}}, p._plain(hc), 10, cnt, v1)
    with pytest.raises(SystemExit):
        p.v2_guard(hc, p._plain(hc), 11, cnt, v1)
    with pytest.raises(SystemExit):
        p.v2_guard(hc, p._plain(hc), 10, {"main": {"n": 2, "horses": 2}}, v1)


import sqlite3

import site_jump_return as sj  # noqa: E402


def _conn():
    c = sqlite3.connect(":memory:")
    c.execute("create table races(race_id, date, surface)")
    c.execute("create table entries(race_id, horse_id)")
    c.executemany("insert into races values(?,?,?)", [("r1", "2026-04-04", None), ("r2", "2026-09-20", "芝"), ("r3", "2026-05-01", "ダート")])
    c.executemany("insert into entries values(?,?)", [("r1", "h1"), ("r2", "h1"), ("r3", "h2")])
    return c


def test_site_jump_index():
    idx = sj.JumpIndex([_conn()])
    assert idx.prev_is_jump("h1", "2026-09-20")
    assert not idx.prev_is_jump("h1", "2026-04-04")  # 同じ日の走は前走にしない
    assert not idx.prev_is_jump("h1", "2026-10-01")  # 前走は芝
    assert not idx.prev_is_jump("h2", "2026-06-01")


def test_site_jump_hits_turf_only():
    idx = sj.JumpIndex([_conn()])
    row = {"surface": "芝", "date": "2026-09-20", "a1": ({"probs_json": '{"h1": {}, "h2": {}}'}, "pre")}
    assert sj.hits(row, idx) == {"h1"}
    assert sj.hits({**row, "surface": "ダート"}, idx) == set()
