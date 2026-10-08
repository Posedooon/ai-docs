"""v3 の追加の特徴量(phase29)のテスト。合成の DB を使う。"""

import math
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_features as v3f  # noqa: E402
from keiba_ai import storage  # noqa: E402


def _db(path):
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    races = [("r1", "2024-01-06"), ("r2", "2024-01-06"), ("r3", "2024-01-07")]
    for rid, d in races:
        storage.insert_race(conn, {"race_id": rid, "date": d, "surface": "芝", "distance_m": 1600, "track_condition": "良"})
    # r1 で父 S の子 h1 が1着。同じ日の r2 の h2(父 S)には反映されず、翌日の r3 の h3(父 S)には反映される
    for rid, hid, fin in (("r1", "h1", 1), ("r1", "x1", 2), ("r2", "h2", 5), ("r2", "x2", 1), ("r3", "h3", 3), ("r3", "x3", 1)):
        storage.insert_entry(conn, {"race_id": rid, "horse_id": hid, "horse_number": 1 if hid[0] == "h" else 2,
                                    "finish_position": fin, "win_odds": 3.0})
    conn.commit()
    return conn


def test_pedigree_walk_forward(tmp_path):
    conn = _db(tmp_path / "k.db")
    ped = {"h1": ("S", "D"), "h2": ("S", "D"), "h3": ("S", "D")}
    f = v3f.pedigree_features(conn, "2024-12-31", ped)
    i = v3f.PED_FEATURES.index("ped_sire_surf")
    assert f[("r2", "h2")][i] == 0.0  # 同じ日の先のレースの結果は使わない(履歴なし → 全体の率と同じ = 0)
    assert f[("r3", "h3")][i] > 0.0  # 前日の1着が反映される
    assert f[("r1", "x1")][v3f.PED_FEATURES.index("ped_missing")] == 1.0  # 血統が無い馬
    assert f[("r3", "h3")][v3f.PED_FEATURES.index("own_surf_runs_log")] == 0.0
    assert math.isfinite(f[("r3", "h3")].sum())


def test_dist_band_and_lore_ids():
    assert [v3f.dist_band(d) for d in (1200, 1400, 1600, 2000, 2400, None)] == ["S", "S", "M", "I", "L", "?"]
    assert len(v3f.LORE_IDS) == 47 and "C29" not in v3f.LORE_IDS and v3f.LORE_FEATURES[-1] == "lore_score"
