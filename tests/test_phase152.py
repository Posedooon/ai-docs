"""phase152 K2・K3 の合成データのテスト(本物の DB は開かない)。"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402
import phase151_blinker_t10 as pb  # noqa: E402
import phase152_k2_sasakawa as k2  # noqa: E402
import phase152_k3_jockey as k3  # noqa: E402
from db_window import WindowError  # noqa: E402
from db_window_nar import NAR_LIMIT, load_window_nar  # noqa: E402


# ---- K3 ---------------------------------------------------------------------------------
def _race3():
    r = pr.Race("202105010101", "2021-05-01", "芝", "", "", post="15:00", post_n=1)
    r.t10 = {1: 2.0, 2: 4.0, 3: 6.0, 4: 8.0, 5: 30.0, 6: 9.0}
    return r


def test_t10_rank_ties_by_number():
    r = _race3()
    r.t10 = {3: 3.0, 1: 3.0, 2: 5.0}
    assert k3.t10_rank(r) == {1: 1, 3: 2, 2: 3}


def test_k3_groups_marks_and_controls():
    r = _race3()
    j = {(r.rid, 1): "01140", (r.rid, 2): "09999", (r.rid, 3): "01174", (r.rid, 4): "08888", (r.rid, 5): "01140"}
    groups, c = k3.race_groups(r, j)
    g = {x.band: x for x in groups}
    assert sorted(g) == [0, 1]
    assert g[0].mark == [1] and g[0].ctrl == [2]
    assert g[1].mark == [3] and g[1].ctrl == [4]  # 6 は騎手が分からないので外す
    assert c["mark"] == 2 and c["k3_rank_gt3"] == 1 and c["no_jockey"] == 1


def test_k3_needed_R_is_place_band():
    gate = pr.power_gate([(0.5, 3.0), (0.6, 2.0)])
    assert gate["needed_R"] == pytest.approx(1 / 0.811, abs=1e-4)


def test_k3_boost_factor_reaches_target():
    r = _race3()
    g = pb.Group(r, 0, mark=[3], ctrl=[2])
    bf = k3.boost_factor([g], 1.2)
    assert bf["reached"] and bf["factor"] > 1.0
    assert bf["ratio"] == pytest.approx(1.2, abs=1e-3)
    assert not k3.boost_factor([g], 10.0)["reached"]  # 3着内は 1 を超えられない


def test_k3_boosted_draws_follow_factor():
    r = _race3()
    g = pb.Group(r, 1, mark=[3], ctrl=[4])
    bf = k3.boost_factor([g], 1.2)
    rng = np.random.default_rng(0)
    base = pr.harville_top3(pr.normalize(r.t10))[3]
    hits = sum(pb.boosted(r, rng, {3}, bf["factor"])["flags"][3][0] for _ in range(6000))
    assert hits / 6000 == pytest.approx(1.2 * base, abs=0.03)


def test_k3_marks_sha_stable():
    r = _race3()
    g = [pb.Group(r, 0, mark=[1], ctrl=[2])]
    assert k3.marks_sha(g) == k3.marks_sha([pb.Group(r, 0, mark=[1], ctrl=[2])])


# ---- K2 ---------------------------------------------------------------------------------
def _nar_db() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT, surface TEXT, track_condition TEXT, conditions TEXT, race_name TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INT, jockey_id TEXT, win_odds REAL, popularity INT)")
    races = [("A", "2024-05-01", "44", "ダート", "良", "", "一般"),      # 3 人がそろう
             ("B", "2024-05-02", "44", "ダート", "良", "", "一般"),      # 笹川だけ
             ("C", "2024-05-03", "65", "ダート", "良", "", "一般"),      # ばんえい
             ("D", "2024-05-04", "44", "芝", "良", "", "一般"),          # 芝
             ("E", "2024-05-05", "44", "ダート", "良", "新馬", "新馬"),   # 新馬
             ("F", "2023-09-30", "44", "ダート", "良", "", "一般"),      # 対象の期間の前
             ("G", "2024-05-06", "44", "ダート", "良", "", "一般")]      # 単勝のある馬が 4 頭
    c.executemany("INSERT INTO races VALUES (?,?,?,?,?,?,?)", races)
    rows = []
    for rid in "ABCDEFG":
        jids = {"A": [k2.SASAKAWA, k2.YANO, k2.OMIKAMOTO, "x1", "x2"], "B": [k2.SASAKAWA, k2.YANO, "x1", "x2", "x3"]}.get(
            rid, [k2.SASAKAWA, "x1", "x2", "x3", "x4"])
        for i, j in enumerate(jids, start=1):
            odds = None if (rid == "G" and i == 5) else 2.0 + i
            rows.append((rid, f"{rid}h{i}", i, j, odds, i))
    c.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?)", rows)
    return c


def test_k2_population_filters():
    popn = k2.population(_nar_db())
    assert sorted(popn) == ["A", "B"]


def test_k2_rows_mark_and_control():
    popn = k2.population(_nar_db())
    rows = k2.k2_rows(popn)
    assert [(x["rid"], x["mark"], x["pop"]) for x in rows] == [("A", True, 1), ("B", False, 1)]
    others = k2.k2_rows(popn, others=True)  # 同じレースの笹川以外の確定人気 ≤ 5
    assert [(x["rid"], x["mark"], x["pop"]) for x in others] == [("A", True, p) for p in (2, 3, 4, 5)] + [("B", False, p) for p in (2, 3, 4, 5)]


def test_k2_pre_tables_do_not_copy_results():
    cols = " ".join(k2.PRE_TABLES.values())
    for name in ("finish_position", "time", "margin", "passing_order", "final_3f"):
        assert name not in cols
    assert "payouts" not in k2.PRE_TABLES


def test_k2_window_guard():
    assert k2.END <= NAR_LIMIT
    with pytest.raises(WindowError):
        load_window_nar("2024-01-01", "2026-07-01")


def _k2_hrows(main_drop: float, sub_drop: float, n: int = 600, seed: int = 0):
    """i % 3 == 0 は main(2024)、それ以外は sub(2025・2026 上半期)。"""
    rng = np.random.default_rng(seed)
    rows, vals = [], {}
    for i in range(n):
        y = ("2024", "2025", "2026")[i % 3]
        d = f"{y}-0{1 + i % 6}-{1 + (i // 6) % 28:02d}"
        mark = i % 4 == 0
        e = 0.3 + 0.4 * rng.random()
        drop = main_drop if y == "2024" else sub_drop
        t = float(rng.random() < (e - drop if mark else e))
        x = {"rid": f"R{i}", "date": d, "track": "44", "hid": f"H{i}", "num": 1, "pop": 1 + i % 5, "mark": mark}
        rows.append(x)
        vals[(x["rid"], x["hid"])] = (e, 0.1, t, 0.0, float("nan"), float("nan"))
    return k2.to_rows(rows, vals)


def test_k2_windows():
    assert k2.MAIN[1] < "2025-01-01" <= k2.SUB[0]  # 判定は勘(2025〜)より前だけ
    assert k2.START == k2.MAIN[0] and k2.SUB[1] == k2.END


def test_k2_judge_keeps_a_large_drop():
    j = k2.judge(_k2_hrows(0.35, 0.35), 1, 500)
    assert j["main"]["excess_top3"]["diff"] < -0.2 and j["main"]["n"] == 50  # main の印だけで判定
    assert j["keep"] and j["main_pass"] and j["diff_sub"] < 0


def test_k2_judge_unstable_when_sub_reverses():
    j = k2.judge(_k2_hrows(0.35, -0.25), 1, 500)
    assert j["main_pass"] and j["diff_sub"] > 0 and not j["keep"]  # P-不安定の案


def test_k2_judge_ignores_sub_only_effect():
    j = k2.judge(_k2_hrows(0.0, 0.35, seed=5), 1, 500)
    assert not j["main_pass"] and not j["keep"]  # 勘と重なる期間だけの差では残さない


def test_k2_judge_null_does_not_keep():
    j = k2.judge(_k2_hrows(0.0, 0.0, seed=3), 1, 500)
    ci = j["main"]["excess_top3"]["ci95"]
    assert ci[0] <= 0.0 <= ci[1] and not j["keep"]
