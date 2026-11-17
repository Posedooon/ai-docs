"""phase311 5d の比べの道具の守り(1 回だけの調べ。run して閉じたら tests/oneshot/ へ移す候補)。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase311_a1_rule_compare as rc  # noqa: E402
from keiba_ai.features import FeatureHistory  # noqa: E402

RACE = {"race_id": "202105010101", "date": "2021-01-05", "track_code": "05", "surface": "芝", "distance_m": 1600,
        "direction": "左", "track_condition": "良", "conditions": "未勝利"}
# (key, jockey, post, weight, finish, time, passing, odds): 3 頭が走り、1 頭は中止(着順なし・オッズあり)、1 頭は取消(どちらも無し)
ROWS = [("h1", "j1", 1, 55.0, 1, 96.0, "1-1", 2.0), ("h2", "j2", 2, 55.0, 2, 96.5, "2-2", 3.0),
        ("h3", "j3", 3, 55.0, None, None, None, 9.0), ("h4", "j4", 4, 55.0, None, None, None, None)]


def test_rules_differ_only_on_races_with_empty_finish():
    """今の決まりは着順の空いた馬がいるレースを丸ごと外し、直した決まりは取消だけ外して中止を最下位で入れる。取り違えたら落ちる。"""
    h_skip, h_fix = FeatureHistory(), FeatureHistory()
    rc.update_rule(h_skip, ROWS, RACE, "skip")
    rc.update_rule(h_fix, ROWS, RACE, "fix")
    assert not h_skip.has_history("h1")
    assert h_fix.has_history("h1") and h_fix.has_history("h3") and not h_fix.has_history("h4")


def test_skip_arm_matches_production_history():
    """道具の「今の決まり」の腕が本番の backtest.build_feature_history と同じ材料を作らなければ、比べの片側が本番と違う → 落ちる。"""
    import sqlite3

    from keiba_ai import storage
    from keiba_ai.backtest import build_feature_history
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    races = [("202105010101", "2021-01-05", ROWS), ("202105010201", "2021-01-06", ROWS[:2] + [("h5", "j5", 3, 54.0, 3, 97.0, "3-3", 5.0)]),
             ("202105010301", "2021-01-07", [("h1", "j2", 1, 56.0, 2, 95.0, "2-1", 2.5), ("h5", "j1", 2, 54.0, 1, 94.8, "1-2", 3.5)])]
    for rid, d, rows in races:
        conn.execute("INSERT INTO races (race_id, date, track_code, surface, distance_m, direction, track_condition, conditions) "
                     "VALUES (?, ?, '05', '芝', 1600, '左', '良', '未勝利')", (rid, d))
        for i, (key, jn, pp, wc, fin, t, pas, odds) in enumerate(rows, 1):
            conn.execute("INSERT INTO entries (race_id, horse_id, post_position, horse_number, jockey_name, weight_carried, "
                         "finish_position, time, passing_order, win_odds) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (rid, key, pp, i, jn, wc, fin, t, pas, odds))
    prod = build_feature_history(conn, before_date="2021-01-08")
    mine = FeatureHistory()
    for rid, d, rows in races:
        rc.update_rule(mine, rows, dict(RACE, race_id=rid, date=d), "skip")
    for key in ("h1", "h2", "h3", "h5"):
        kw = dict(post_position=1, surface="芝", date="2021-01-08", head_count=3, distance_m=1600, direction="左",
                  track_condition="良", weight_carried=55.0)
        assert prod.get_features(key, "j1", "05", **kw) == mine.get_features(key, "j1", "05", **kw)


def test_window_must_not_reach_gate_window():
    """読み込みか窓の終わりを 2024 年に延ばすと、phase312 の門の窓の結果を先に読んでしまう → 止まる。"""
    rc.check_bounds()
    with pytest.raises(RuntimeError):
        rc.check_bounds(("2020-01-01", "2024-03-31"), ("2021-01-01", "2023-12-31"))
