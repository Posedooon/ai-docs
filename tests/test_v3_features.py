"""v3 の追加の特徴量(phase29)のテスト。合成の DB を使う。"""

import math
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_features as v3f  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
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


def _going_db(path):
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    # h1: 1/06 芝良 2着(2頭) → 1/07 芝重 1着 → 1/08 芝重(ここの値を見る)→ 1/09 ダート重(芝と混ざらない)
    races = [("r1", "2024-01-06", "芝", "良"), ("r2", "2024-01-07", "芝", "重"), ("r3", "2024-01-08", "芝", "重"),
             ("r4", "2024-01-08", "芝", "重"), ("r5", "2024-01-09", "ダート", "重")]
    for rid, d, s, c in races:
        storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": "05", "surface": s, "distance_m": 1600,
                                   "track_condition": c})
    for rid, hid, fin in (("r1", "h1", 2), ("r1", "x1", 1), ("r2", "h1", 1), ("r2", "x2", 2), ("r3", "h1", 1),
                          ("r3", "x3", 2), ("r4", "h2", 1), ("r4", "x4", 2), ("r5", "h1", 1), ("r5", "x5", 2)):
        storage.insert_entry(conn, {"race_id": rid, "horse_id": hid, "horse_number": 1 if hid[0] == "h" else 2,
                                    "finish_position": fin, "win_odds": 3.0})
    conn.commit()
    return conn


def test_going_walk_forward_and_surface(tmp_path):
    conn = _going_db(tmp_path / "g.db")
    f = v3f.going_features(conn, "2024-12-31", {"h1": ("S", None), "h2": ("S", None)}, {})
    g = {n: i for i, n in enumerate(v3f.GOING_FEATURES)}
    a = f[("r3", "h1")]
    # 芝の平均 m = 0.5、重 [1, 1] → (1 + 1.5) / 4 = 0.625、良 [0, 1] → 0.375
    assert math.isclose(a[g["own_sc_apt"]], 0.125)
    assert math.isclose(a[g["wet_diff_today"]], 0.25)  # 今日は道悪なので +1 の向き
    assert math.isclose(a[g["own_sc_runs_log"]], math.log(2)) and math.isclose(a[g["wet_runs_log"]], math.log(2))
    assert a[g["fig_wet_missing"]] == 1.0  # fig を渡していない
    assert f[("r4", "h2")][g["ped_sire_sc"]] > 0.0  # 前日までの父 S の芝重の1着が入る
    # 同じ日の r3(h1 の1着)は r4 には入らない: 前日の r2 だけ(2頭立てなので2頭とも3着内)
    assert math.isclose(f[("r4", "h2")][g["ped_sire_sc"]], v3f._ped_rate(
        {("s", "S", "芝", "重"): [1, 1], ("all", "芝", "重"): [2, 2]}, ("s", "S", "芝", "重"), ("all", "芝", "重")))
    assert list(f[("r5", "h1")][:4]) == [0.0, 0.0, 0.0, 0.0]  # ダートの履歴は無い(芝と混ざらない)


def test_going_proxy_first(tmp_path):
    conn = _going_db(tmp_path / "g.db")
    conn.execute("UPDATE races SET track_condition='良' WHERE race_id='r3'")  # その日の最初は良、r4 は重
    conn.commit()
    f = v3f.going_features(conn, "2024-12-31", {}, {}, proxy="first")
    g = v3f.GOING_FEATURES.index("own_sc_runs_log")
    assert f[("r4", "h2")][g] == 0.0
    i = v3f.GOING_FEATURES.index("wet_diff_today")
    r = v3f.going_features(conn, "2024-12-31", {}, {})
    assert f[("r3", "h1")][i] == r[("r3", "h1")][i]  # r3 自身が最初のレース


def _fig_db(path, days):
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for di in range(days):
        d = f"2024-02-{di + 1:02d}"
        for ri in range(2):
            rid = f"2024050{di + 1:02d}{ri:02d}"
            storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": "05", "surface": "芝", "distance_m": 1600,
                                       "track_condition": "良", "conditions": "3歳未勝利"})
            for hn in range(1, 9):
                storage.insert_entry(conn, {"race_id": rid, "horse_id": f"h{(di * 3 + ri * 8 + hn) % 40}", "horse_number": hn,
                                            "finish_position": hn, "time": 96.0 + 0.2 * hn + 0.1 * di + 0.05 * ri,
                                            "win_odds": 2.0 + hn})
    conn.commit()
    return conn


def test_collect_figs_matches_and_no_future(tmp_path):
    conn = _fig_db(tmp_path / "f.db", 6)
    early = v3f.collect_figs(conn, "2024-02-05")
    full = v3f.collect_figs(conn, "2024-02-06")
    assert early and all(math.isclose(full[k], v) for k, v in early.items())  # 後の日を足しても前の fig は変わらない
    assert any(k[0].startswith("2024050060") for k in full)
    h = v3f._FigRecorder()
    for _d, rids in m2._races_by_date(conn):
        h.update_day([(storage.get_race(conn, r), storage.get_entries_for_race(conn, r),
                       [e["horse_id"] for e in storage.get_entries_for_race(conn, r)]) for r in rids])
    runs = {(run.date, k): run.fig for k, rs in h.runs.items() for run in rs}
    dates = dict(conn.execute("SELECT race_id, date FROM races").fetchall())
    assert all(math.isclose(runs[(dates[rid], k)], v) for (rid, k), v in h.figs.items())  # PastRun.fig と一致


def test_dist_band_and_lore_ids():
    assert [v3f.dist_band(d) for d in (1200, 1400, 1600, 2000, 2400, None)] == ["S", "S", "M", "I", "L", "?"]
    assert len(v3f.LORE_IDS) == 47 and "C29" not in v3f.LORE_IDS and v3f.LORE_FEATURES[-1] == "lore_score"
