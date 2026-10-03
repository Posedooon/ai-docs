"""地方競馬モデル(phase28)のテスト。合成の DB を使う。ネットワークにはアクセスしない。"""

import math
import sqlite3
import sys
from pathlib import Path

import pytest

from keiba_ai import nar_model as nm
from keiba_ai import storage

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import train_nar as tn  # noqa: E402


def test_prize_and_corner():
    assert nm.prize_log("14回 名古屋 1日目 サラ系一般 C 12頭 本賞金:55.0、19.3、11.0万円") == pytest.approx(math.log1p(55.0))
    assert nm.prize_log("条件なし") is None and nm.prize_log(None) is None
    assert nm.last_corner_ratio("5-4-3-1", 11) == 0.0  # 最後の値(4角)を使う
    assert nm.last_corner_ratio("2-11", 11) == 1.0
    assert nm.last_corner_ratio(None, 10) is None


def _make_db(path, races):
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for rid, d, ents in races:
        storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": rid[4:6], "distance_m": 1400, "track_condition": "良",
                                   "conditions": "サラ系一般 C1 本賞金:50.0、17.5万円"})
        for i, (hid, fin, jid) in enumerate(ents, start=1):
            storage.insert_entry(conn, {"race_id": rid, "horse_id": hid, "horse_number": i, "post_position": i, "jockey_id": jid,
                                        "finish_position": fin, "win_odds": 2.0 + i, "popularity": i, "passing_order": f"{i}-{i}",
                                        "weight_carried": 55.0, "sex_age": "牡4", "time": 90.0 + i})
    conn.commit()
    conn.close()


def test_walk_forward_no_same_day_and_banei_excluded(tmp_path):
    db = tmp_path / "n.db"
    day1 = [("h1", 1, "j1"), ("h2", 2, "j2"), ("h3", 3, "j3")]
    _make_db(db, [
        ("202544010101", "2025-10-01", day1),
        ("202544010102", "2025-10-01", [("h1", 1, "j1"), ("h4", 2, "j2"), ("h5", 3, "j3")]),  # 同じ日の2レース目
        ("202544010201", "2025-10-02", [("h1", 1, "j1"), ("h2", 2, "j2"), ("h3", 3, "j3")]),
        ("202565010201", "2025-10-02", [("b1", 1, "j9"), ("b2", 2, "j9"), ("b3", 3, "j9")]),  # 帯広は除く
    ])
    rows = nm.build_dataset("2025-10-31", nar_db=db, jra_dbs=())
    assert [r.race_id for r in rows] == ["202544010101", "202544010102", "202544010201"]
    nh = nm.FEATURES.index("no_history")
    same_day = rows[1]
    assert same_day.X[same_day.keys.index("h1"), nh] == 1.0  # 同じ日の先のレースの結果は使わない
    nxt = rows[2]
    assert nxt.X[nxt.keys.index("h1"), nh] == 0.0  # 前日の結果は使う


def test_end_date_is_respected(tmp_path):
    db = tmp_path / "n.db"
    _make_db(db, [("202544010101", "2026-06-30", [("h1", 1, "j1"), ("h2", 2, "j2"), ("h3", 3, "j3")]),
                  ("202544070101", "2026-07-01", [("h1", 1, "j1"), ("h2", 2, "j2"), ("h3", 3, "j3")])])
    rows = nm.build_dataset("2026-06-30", nar_db=db, jra_dbs=())
    assert all(r.date <= "2026-06-30" for r in rows)  # 合否の判定の期間を読まない


def test_jra_runs_only_before_race(tmp_path):
    jra = tmp_path / "j.db"
    conn = sqlite3.connect(jra)
    storage.init_db(conn)
    for rid, d in (("202405010101", "2024-05-01"), ("202605010101", "2026-05-01")):
        storage.insert_race(conn, {"race_id": rid, "date": d, "distance_m": 1600})
        for i, hid in enumerate(("h1", "x2", "x3"), start=1):
            storage.insert_entry(conn, {"race_id": rid, "horse_id": hid, "horse_number": i, "finish_position": i, "win_odds": 3.0 * i,
                                        "popularity": i})
    conn.commit()
    conn.close()
    runs = nm.load_jra_runs({"h1"}, (jra,))
    hist = nm.NarHistory(runs, "2025-01-01")
    w = hist._window("h1", "2025-03-01")
    assert [r.date for r in w] == ["2024-05-01"]  # レースより後の中央の走は使わない


def test_save_refuses_central_model_path(tmp_path):
    a = nm.NarArtifact(model={}, calibration={}, periods={}, fitted_at="x")
    with pytest.raises(ValueError):
        nm.save_artifact(a, nm.ROOT / "config" / "model_v2.json")
    nm.save_artifact(a, tmp_path / "m.json")
    assert nm.load_artifact(tmp_path / "m.json").kind == "nar_v1"


def test_decide_periods():
    full = set(tn.months("2023-10-01", "2026-06-30"))
    assert tn.decide_periods(full)["train"] == ("2024-01-01", "2025-12-31")
    partial = set(tn.months("2024-03-01", "2026-06-30"))
    p = tn.decide_periods(partial)
    assert p["warmup"] == ("2024-03-01", "2024-05-31") and p["train"][0] == "2024-06-01"
    with pytest.raises(RuntimeError):
        tn.decide_periods(set(tn.months("2024-09-01", "2026-06-30")))


def test_central_freeze_unchanged():
    tn.check_central_freeze()  # 中央の凍結の対象が変わっていない
