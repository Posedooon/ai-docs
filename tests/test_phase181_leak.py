"""phase181 B1: 対象の日より後(同じ日を含む)の結果を書き換えても、特徴が 1 つも変わらないことの確かめ(合成のデータ)。

対象は予想と学習の経路の 4 つ(reports/phase181_ceiling_leak_design.md 1 章 B1):
backtest.build_feature_history(A1 の部品)、model_v2.build_history + features_for_race(v2)、
model_v2.build_dataset(学習の walk-forward)、nar_model.build_history・build_dataset(地方、中央の過去走の DB を含む)。
陽性の対照: 対象の日より前のレースを書き換えると特徴が変わる(テストが効いていることの確かめ)。
"""

import random
import sqlite3
from datetime import date, timedelta

import numpy as np

from keiba_ai import nar_model as nm
from keiba_ai import storage
from keiba_ai.backtest import build_feature_history
from keiba_ai.model_v2 import build_dataset, build_history

# ---- 中央 ---------------------------------------------------------------------------------------
C_START = date(2024, 1, 6)
C_WEEKS = 36
C_TARGET_WEEK = 30  # model_v2 の慣らし(180 日)の後
C_COURSES = (("05", "芝", 1600, "左", 1), ("05", "芝", 1600, "左", 2), ("06", "ダート", 1200, "右", 1))  # 1 日 3 レース
C_HORSES = [f"h{i:02d}" for i in range(14)]


def _c_rid(week: int, tc: str, r: int) -> str:
    return f"2024{tc}{week // 8 + 1:02d}{week % 8 + 1:02d}{r:02d}"


def _c_date(week: int) -> str:
    return (C_START + timedelta(days=7 * week)).isoformat()


def _central_race(conn, rid, d, course, horses, rng):
    tc, surf, dist, direc, _r = course
    storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": tc, "surface": surf, "distance_m": dist, "direction": direc,
                               "track_condition": "良", "conditions": "サラ系３歳以上 1勝クラス 本賞金:800万円",
                               "race_name": "合成", "head_count": len(horses)})
    order, by_odds = horses[:], horses[:]
    rng.shuffle(order)
    rng.shuffle(by_odds)
    n = len(horses)
    for num, h in enumerate(horses, start=1):
        pos, pop, i = order.index(h) + 1, by_odds.index(h) + 1, int(h[1:])
        p3 = min(n, max(1, pos + rng.randint(-2, 2)))
        storage.insert_entry(conn, {
            "race_id": rid, "horse_id": h, "horse_name": h, "horse_number": num, "post_position": (num + 1) // 2,
            "sex_age": "牝4" if i % 2 else "牡5", "weight_carried": 54.0 + i % 3, "jockey_name": f"j{rng.randrange(4)}",
            "trainer_name": f"t{i % 3}", "body_weight": 470 + i, "body_weight_diff": 0, "finish_position": pos,
            "time": round(dist / 1000 * 60 + pos * 0.15 + rng.random(), 1), "final_3f": round(34.0 + pos * 0.1 + rng.random(), 1),
            "passing_order": f"{p3}-{p3}-{pos}-{pos}", "win_odds": round(1.5 + pop * 2.3, 1), "popularity": pop,
        })


def _central_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    rng = random.Random(181)
    for week in range(C_WEEKS):
        for course in C_COURSES:
            _central_race(conn, _c_rid(week, course[0], course[4]), _c_date(week), course, rng.sample(C_HORSES, 10), rng)
    conn.commit()
    return conn


def _scramble(conn, where: str, params: tuple) -> int:
    """結果の列を書き換える(着順を逆、タイム・上がり・通過・単勝・人気・馬体重を変える)。1 着が 1 頭のままになるようにする。"""
    rids = [r[0] for r in conn.execute(f"SELECT race_id FROM races WHERE {where}", params)]
    for rid in rids:
        n = conn.execute("SELECT count(*) FROM entries WHERE race_id=?", (rid,)).fetchone()[0]
        conn.execute("UPDATE entries SET finish_position = ? + 1 - finish_position, popularity = ? + 1 - popularity, "
                     "time = time + 1.7, final_3f = 70.0 - final_3f, win_odds = win_odds * 3 + 1, "
                     "passing_order = '1-1-1-1', body_weight = coalesce(body_weight, 0) + 12 WHERE race_id = ?", (n, n, rid))
    conn.commit()
    return len(rids)


def _central_snapshot(conn) -> dict:
    d, target = _c_date(C_TARGET_WEEK), _c_rid(C_TARGET_WEEK, "05", 2)  # 同じ日の 05 の 1R の後のレース
    race = storage.get_race(conn, target)
    entries = storage.get_entries_for_race(conn, target)
    keys = [e["horse_id"] for e in entries]
    fh = build_feature_history(conn, before_date=d, exclude_race_ids={target})
    v1 = {e["horse_id"]: fh.get_features(e["horse_id"], e.get("jockey_name"), race["track_code"], post_position=e.get("post_position"),
                                         surface=race["surface"], date=d, head_count=len(entries), distance_m=race["distance_m"],
                                         direction=race["direction"], track_condition=race["track_condition"],
                                         weight_carried=e.get("weight_carried"))
          for e in entries}
    v2 = build_history(conn, d, exclude_race_ids={target}).features_for_race(race, entries, keys)
    ds = {r.race_id: (r.keys, r.X.tolist(), r.a1_scores) for r in build_dataset(conn, lambda f: sum(f.values())) if r.date <= d}
    return {"v1": v1, "v2": v2, "dataset": ds}


def test_central_features_ignore_results_on_or_after_target_day():
    conn = _central_db()
    before = _central_snapshot(conn)
    d = _c_date(C_TARGET_WEEK)
    assert any(v for v in before["v1"].values()) and len(before["v2"]) == 10
    assert {_c_rid(C_TARGET_WEEK, c[0], c[4]) for c in C_COURSES} <= before["dataset"].keys()  # 対象の日の行も比べる
    assert _scramble(conn, "date >= ?", (d,)) == 3 * (C_WEEKS - C_TARGET_WEEK)  # 対象のレース・同じ日の前後のレースを含む
    conn.execute("UPDATE races SET track_condition = '不良' WHERE date > ?", (d,))
    rng = random.Random(7)
    for week in range(C_WEEKS, C_WEEKS + 2):  # 対象の日より後のレースを足す
        for course in C_COURSES:
            _central_race(conn, _c_rid(week, course[0], course[4]), _c_date(week), course, rng.sample(C_HORSES, 10), rng)
    conn.commit()
    after = _central_snapshot(conn)
    assert after["v1"] == before["v1"]
    assert after["v2"] == before["v2"]
    assert after["dataset"].keys() == before["dataset"].keys()
    for rid, row in before["dataset"].items():
        assert after["dataset"][rid] == row, rid


def test_central_positive_control_past_results_change_features():
    conn = _central_db()
    before = _central_snapshot(conn)
    assert _scramble(conn, "date = ?", (_c_date(C_TARGET_WEEK - 1),)) == 3
    after = _central_snapshot(conn)
    assert after["v1"] != before["v1"]
    assert after["v2"] != before["v2"]
    d = _c_date(C_TARGET_WEEK)
    changed = [rid for rid, row in before["dataset"].items() if after["dataset"][rid] != row]
    assert changed and all(storage.get_race(conn, rid)["date"] >= d for rid in changed)  # 変わるのは書き換えた日の後の行だけ


# ---- 地方(中央の過去走の DB を含む)----------------------------------------------------------------
N_START = date(2024, 3, 1)
N_DAYS = 60  # 2 日おき
N_TARGET_DAY = 45
N_COURSES = (("44", 1400, 1), ("44", 1400, 2), ("45", 1600, 1))
N_HORSES = [f"n{i:02d}" for i in range(14)]


def _n_date(k: int) -> str:
    return (N_START + timedelta(days=2 * k)).isoformat()


def _n_rid(k: int, tc: str, r: int) -> str:
    d = N_START + timedelta(days=2 * k)
    return f"{d.year}{tc}{d.month:02d}{d.day:02d}{r:02d}"


def _nar_race(conn, rid, d, tc, dist, horses, rng):
    storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": tc, "distance_m": dist, "track_condition": "良",
                               "conditions": "サラ系一般 C1 本賞金:50.0、17.5万円", "race_name": "合成"})
    order, by_odds = horses[:], horses[:]
    rng.shuffle(order)
    rng.shuffle(by_odds)
    for num, h in enumerate(horses, start=1):
        pos, pop, i = order.index(h) + 1, by_odds.index(h) + 1, int(h[1:])
        storage.insert_entry(conn, {
            "race_id": rid, "horse_id": h, "horse_number": num, "post_position": (num + 1) // 2, "jockey_id": f"j{rng.randrange(4)}",
            "trainer_name": f"t{i % 3}", "weight_carried": 54.0 + i % 3, "finish_position": pos, "passing_order": f"{pos}-{pos}",
            "final_3f": round(38.0 + pos * 0.1 + rng.random(), 1), "win_odds": round(1.5 + pop * 2.3, 1), "popularity": pop,
            "sex_age": "牡4" if i % 2 else "牝5", "time": round(dist / 1000 * 62 + pos * 0.2 + rng.random(), 1),
        })


def _jra_race(conn, rid, d, horses, rng):
    storage.insert_race(conn, {"race_id": rid, "date": d, "distance_m": 1600})
    order = horses[:]
    rng.shuffle(order)
    for num, h in enumerate(horses, start=1):
        pos = order.index(h) + 1
        storage.insert_entry(conn, {"race_id": rid, "horse_id": h, "horse_number": num, "finish_position": pos,
                                    "final_3f": round(34.0 + pos * 0.1, 1), "popularity": pos, "win_odds": 2.0 + pos,
                                    "passing_order": f"{pos}-{pos}"})


def _connect_fast(path) -> sqlite3.Connection:
    """一時の DB 用。storage._upsert が 1 行ごとに commit するので、同期とジャーナルのファイルを省いて速くする(中身は同じ)。"""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA journal_mode=MEMORY")
    return conn


def _nar_dbs(tmp_path):
    nar, jra = tmp_path / "nar.db", tmp_path / "jra.db"
    rng = random.Random(1810)
    cn, cj = _connect_fast(nar), _connect_fast(jra)
    storage.init_db(cn)
    storage.init_db(cj)
    for k in range(N_DAYS):
        for tc, dist, r in N_COURSES:
            _nar_race(cn, _n_rid(k, tc, r), _n_date(k), tc, dist, rng.sample(N_HORSES, 10), rng)
        if k % 5 == 0:  # 中央の走(転入の前後の両方。対象の日より後の走も混ぜる)
            _jra_race(cj, f"2024050{k // 10 + 1}{k % 10 + 1:02d}01", _n_date(k), rng.sample(N_HORSES[:8], 6), rng)
    for c in (cn, cj):
        c.commit()
        c.close()
    return nar, jra


def _nar_snapshot(nar, jra) -> dict:
    d, target = _n_date(N_TARGET_DAY), _n_rid(N_TARGET_DAY, "44", 2)
    hist, _info = nm.build_history(d, nar_db=nar, jra_dbs=(jra,))
    conn = sqlite3.connect(f"file:{nar.as_posix()}?mode=ro", uri=True)
    row = conn.execute("SELECT race_id, date, track_code, distance_m, track_condition, conditions, race_name FROM races WHERE race_id=?",
                       (target,)).fetchone()
    [(race, runners)] = list(nm._iter_races(conn, [row]))  # 学習と予想で同じ読み方(nar_model._iter_races)
    conn.close()
    feats = hist.features_for_race(race, runners)
    ds = {r.race_id: (r.keys, r.X.tolist()) for r in nm.build_dataset(_n_date(N_DAYS + 5), nar_db=nar, jra_dbs=(jra,)) if r.date <= d}
    return {"features": feats, "dataset": ds}


def _scramble_file(path, where, params) -> int:
    conn = _connect_fast(path)
    n = _scramble(conn, where, params)
    conn.close()
    return n


def test_nar_features_ignore_results_on_or_after_target_day(tmp_path):
    nar, jra = _nar_dbs(tmp_path)
    before = _nar_snapshot(nar, jra)
    d = _n_date(N_TARGET_DAY)
    assert len(before["features"]) == 10 and len(before["dataset"]) >= 3 * N_TARGET_DAY
    assert _scramble_file(nar, "date >= ?", (d,)) == 3 * (N_DAYS - N_TARGET_DAY)
    assert _scramble_file(jra, "date >= ?", (d,)) >= 2  # 対象の日より後の中央の走
    rng = random.Random(9)
    cn, cj = _connect_fast(nar), _connect_fast(jra)
    for k in range(N_DAYS, N_DAYS + 2):
        for tc, dist, r in N_COURSES:
            _nar_race(cn, _n_rid(k, tc, r), _n_date(k), tc, dist, rng.sample(N_HORSES, 10), rng)
        _jra_race(cj, f"2024060{k % 10 + 1}0101", _n_date(k), rng.sample(N_HORSES[:8], 6), rng)
    for c in (cn, cj):
        c.commit()
        c.close()
    after = _nar_snapshot(nar, jra)
    assert after["features"] == before["features"]
    assert after["dataset"].keys() == before["dataset"].keys()
    for rid, row in before["dataset"].items():
        assert after["dataset"][rid] == row, rid


def test_nar_positive_control_past_results_change_features(tmp_path):
    nar, jra = _nar_dbs(tmp_path)
    before = _nar_snapshot(nar, jra)
    assert _scramble_file(nar, "date = ?", (_n_date(N_TARGET_DAY - 1),)) == 3
    assert _scramble_file(jra, "date < ?", (_n_date(N_TARGET_DAY),)) >= 2
    after = _nar_snapshot(nar, jra)
    assert after["features"] != before["features"]
    changed = [rid for rid, row in before["dataset"].items() if after["dataset"][rid] != row]
    assert changed


def test_scramble_keeps_one_winner():
    conn = _central_db()
    _scramble(conn, "date >= ?", (_c_date(0),))
    for (rid,) in conn.execute("SELECT race_id FROM races").fetchall():
        fins = sorted(r[0] for r in conn.execute("SELECT finish_position FROM entries WHERE race_id=?", (rid,)))
        assert fins == list(range(1, len(fins) + 1))
    assert np.isfinite([r[0] for r in conn.execute("SELECT time FROM entries")]).all()
