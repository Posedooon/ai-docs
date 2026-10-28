"""phase146_retro の合成データのテスト(本物の DB は開かない)。"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase146_retro as pr  # noqa: E402
from jvodds import db as jdb  # noqa: E402


def test_parse_post():
    assert pr.parse_post("<p>15:45発走 / 芝1600m</p>") == ("15:45", 1)
    assert pr.parse_post("9:50発走 ... 10:05発走") == ("09:50", 2)
    assert pr.parse_post(None) == (None, 0)
    assert pr.parse_post("発走時刻なし") == (None, 0)


def _odds_db(tmp_path: Path, rows: list[tuple[str, str, int, float, str]]) -> sqlite3.Connection:
    conn = jdb.connect(tmp_path / "jv.db")
    for rid, at, num, odds, flag in rows:
        conn.execute("INSERT INTO odds_ts (race_id, data_kind, announced_at, fetched_at, horse_number, win_odds, win_flag, "
                     "src_file, src_sha256) VALUES (?, '1', ?, ?, ?, ?, ?, 'f', 's')", (rid, at, at, num, odds, flag))
    return conn


def test_snapshot_one_sided_window(tmp_path):
    rid = "202105010101"
    conn = _odds_db(tmp_path, [(rid, "2021-05-01T14:30:00+09:00", 1, 3.0, "ok"),
                               (rid, "2021-05-01T14:46:00+09:00", 1, 2.8, "ok"),
                               (rid, "2021-05-01T14:51:00+09:00", 1, 2.5, "ok")])
    post = pr.post_dt("2021-05-01", "15:00")
    at, horses = pr.snapshot(conn, rid, post - pr.timedelta(minutes=10), 5)
    assert at == "2021-05-01T14:46:00+09:00"  # 14:50 以前の最新(14:51 は後なので使わない)
    assert horses[1]["win"] == 2.8
    # 窓 5 分: 14:45 より古い行しか無ければ欠け
    conn2 = _odds_db(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path, [(rid, "2021-05-01T14:30:00+09:00", 1, 3.0, "ok")])
    assert pr.snapshot(conn2, rid, post - pr.timedelta(minutes=10), 5) is None
    assert pr.snapshot(conn2, rid, post - pr.timedelta(minutes=10), 30) is not None


def test_alive_and_normalize():
    horses = {1: {"win": 2.0, "win_flag": "ok"}, 2: {"win": 999.9, "win_flag": "cap"}, 3: {"win": None, "win_flag": "no_vote"},
              4: {"win": None, "win_flag": "scratched_before"}, 5: {"win": 5.0, "win_flag": "scratched_after"}}
    al = pr.alive_odds(horses)
    assert set(al) == {1, 2}
    q = pr.normalize(al)
    assert abs(sum(q.values()) - 1.0) < 1e-12 and q[1] > q[2]


def _race(t10: dict, t30: dict | None = None, **kw) -> pr.Race:
    r = pr.Race("202105010101", "2021-05-01", "芝", kw.get("cond", "3歳未勝利"), kw.get("name", "3歳未勝利"), post="15:00", post_n=1)
    r.t10 = dict(t10)
    r.t30 = {5: dict(t30) if t30 else None, 10: dict(t30) if t30 else None}
    return r


def test_c2_marks_band_and_ratio():
    t10 = {1: 12.0, 2: 2.0, 3: 30.0, 4: 60.0, 5: 4.0, 6: 8.0, 7: 9.0, 8: 15.0}
    t30 = {1: 25.0, 2: 2.0, 3: 30.0, 4: 70.0, 5: 4.0, 6: 8.0, 7: 9.0, 8: 15.0}  # 1 は買われた(約 2 倍)
    mk, ct = pr.c2_marks(_race(t10, t30), 1.5, 5)
    assert mk == [1]
    assert 3 in ct and 8 in ct and 4 not in ct and 2 not in ct  # 帯 10〜50 倍だけ
    assert pr.c2_marks(_race(t10, None), 1.5, 5) == ([], [])


def test_roi2_bets_stakes_and_refund():
    pay = {"単勝": {"1": 300}, "複勝": {"1": 150, "2": 200, "3": 400}, "馬連": {"1-2": 800}, "ワイド": {"1-2": 300},
           "3連複": {"1-2-3": 1500}, "3連単": {"1-2-3": 6000}}
    b = pr.roi2_bets([1, 2, 3, 4, 5], pay)
    assert b["単勝 1・2番人気 2点"] == (200.0, 300.0)
    assert b["馬連 1・2番人気→1〜5番人気 7点"] == (700.0, 800.0)
    assert b["3連複 1番人気軸 2〜5番人気 6点"] == (600.0, 1500.0)
    assert b["3連単 1・2番人気2頭軸マルチ 12点"] == (1200.0, 6000.0)
    assert b["総合 中央の形(単2+複1+馬連7)"] == (1000.0, 1250.0)
    r = pr.roi2_bets([1, 2, 3, 4, 5], pay, frozenset({2}))  # 2 は T−10 の後に取消 → 2 を含む組は返還
    assert r["単勝 1・2番人気 2点"] == (100.0, 300.0)
    assert r["馬連 1・2番人気→1〜5番人気 7点"] == (300.0, 0.0)
    assert r["複勝 1番人気"] == (100.0, 150.0)


def test_runner_scratch_vs_dnf():
    assert pr.Runner(1, "h", None, None, None, None).scratched
    assert not pr.Runner(1, "h", None, 12.3, 5, None).scratched  # 競走中止は出走(負け)
    r = _race({1: 3.0, 2: 5.0})
    r.runners = {1: pr.Runner(1, "a", None, 3.1, 1, None), 2: pr.Runner(2, "b", None, None, None, None)}
    assert pr.outcome(r, 1) == (0, 0)
    assert pr.outcome(r, 2) is None


def _sim_races(n_races: int, n: int, seed: int):
    rng = np.random.default_rng(seed)
    items = []
    for _ in range(n_races):
        q = rng.dirichlet(np.full(n, 0.8))
        qd = {i + 1: float(q[i]) for i in range(n)}
        p = q.copy(); order = []
        for _k in range(3):
            k = int(rng.choice(n, p=p / p.sum())); order.append(k + 1); p[k] = 0.0
        flags = {i: (int(i in order), int(i == order[0])) for i in qd}
        items.append((qd, flags, order))
    return items


def test_ma_null_ratio_near_one():
    items = _sim_races(1200, 10, 1)
    par = pr.fit_ma(items)
    raws = par.pop("_raws")
    rng = np.random.default_rng(0)
    rows_all, rows_sub = [], []
    for k, ((q, fl, _o), raw) in enumerate(zip(items, raws)):
        e3, _ew = pr.apply_ma(q, raw, par)
        for n, (t3, _w) in fl.items():
            rows_all.append((f"d{k // 12}", float(t3), e3[n]))
            if n % 3 == 0:
                rows_sub.append((f"d{k // 12}", float(t3), e3[n]))
    a = pr.ratio_ci(rows_all, rng, 300)
    s = pr.ratio_ci(rows_sub, rng, 300)
    assert abs(a["R"] - 1.0) < 0.02
    assert abs(s["R"] - 1.0) < 0.07 and s["ci95"][0] < 1.0 < s["ci95"][1]
    assert 0.5 < par["lam2"] < 1.5


def test_date_cap():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE races (race_id, date, surface, race_name, conditions)")
    with pytest.raises(SystemExit):
        pr.load_races(conn, "2021-01-01", "2024-01-01")
    with pytest.raises(SystemExit):
        pr.load_history(conn, "2023-10-01")


def test_history_marks():
    S = pr.Start
    by_horse = {"me": [S("2021-03-01", "P", 6, "5-5")],
                "Y": [S("2021-03-01", "P", 1, "1-1"), S("2021-03-20", "Q", 1, "2-2")],
                "Z": [S("2021-03-01", "P", 3, "3-3"), S("2021-03-21", "R", 5, "4-4"), S("2021-04-30", "U", 1, "1-1")],
                "W": [S("2021-03-01", "P", 9, "9-9")]}
    by_race = {"P": [("me", 6), ("Y", 1), ("Z", 3), ("W", 9)]}
    prev = by_horse["me"][0]
    assert pr.opponent_runs(prev, "me", by_race, by_horse, "2021-04-10") == (1, 2)  # Z の 4/30 の勝ちは今回(4/10)の後
    assert pr.opponent_runs(prev, "me", by_race, by_horse, "2021-04-10", exclude_winner=True) == (0, 1)
    assert pr.shrunk(1, 2, 0.1, 10) == pytest.approx(2.0 / 12.0)
    assert pr.gap_stratum("2021-03-01", "2021-03-20") == 0 and pr.gap_stratum("2021-03-01", "2021-04-20") == 1
    assert pr.gap_stratum("2021-01-01", "2021-06-01") == 2
    assert pr.winner_again(prev, by_race, by_horse, "2021-04-10") == 1
    assert pr.prior_starts(by_horse["Y"], "2021-03-20") == [by_horse["Y"][0]]
    assert pr.front_win(S("2021-03-01", "P", 1, "1-1-1"), "2021-04-10")
    assert not pr.front_win(S("2021-03-01", "P", 1, "2-1"), "2021-04-10")
    assert not pr.front_win(S("2020-01-01", "P", 1, "1-1"), "2021-04-10")


def test_c3_first_timer_and_band_control():
    r = _race({1: 12.0, 2: 15.0, 3: 3.0, 4: 18.0})
    r.runners = {i: pr.Runner(i, f"h{i}", None, None, None, None) for i in range(1, 5)}
    by_horse = {"h2": [pr.Start("2021-02-01", "X", 5, "5-5")], "h3": [pr.Start("2021-02-01", "X", 2, "2-2")],
                "h4": [pr.Start("2021-06-01", "Y", 2, "2-2")]}  # h4 の出走は今回の後 → 初出走と数える
    first, ctrl = pr.c3_marks(r, by_horse)
    assert sorted(first) == [1, 4]
    assert ctrl == [2]  # 同じ帯(10〜20 倍)の既走だけ。3 は帯が違う
    assert pr.c3_marks(_race({1: 5.0}, cond="2歳新馬", name="2歳新馬"), {}) == ([], [])


def test_power_gate_needed_R():
    g = pr.power_gate([(0.2, 25.0)] * 5000)
    assert g["needed_R"] == pytest.approx(1 / 0.674, rel=1e-3) and g["pass"]
    g2 = pr.power_gate([(0.2, 12.0)] * 50)
    assert g2["needed_R"] == pytest.approx(1 / 0.811, rel=1e-3) and not g2["pass"]
    mix = pr.power_gate([(0.2, 12.0), (0.2, 25.0)])
    assert mix["needed_R"] == pytest.approx(0.4 / (0.2 * 0.811 + 0.2 * 0.674), rel=1e-6)
    assert g["forward_years_at_half_effect"] > g["forward_years_at_needed_R"]


def test_paired_ratio_ci():
    mark = [("d1", 1.0, 0.5), ("d2", 1.0, 0.5)]
    ctrl = [("d1", 1.0, 1.0), ("d2", 1.0, 1.0)]
    r = pr.paired_ratio_ci(mark, ctrl, np.random.default_rng(0), 200)
    assert r["ratio"] == pytest.approx(2.0) and r["ci95"][0] == pytest.approx(2.0)
    assert pr.paired_ratio_ci([], ctrl, np.random.default_rng(0), 10) == {"n_mark": 0, "n_ctrl": 2}


def test_flag_late_by_month():
    races = {}
    for k, last in enumerate(("14:58", "14:57", "14:59", "15:06")):  # 予定 15:00。4 つ目だけ遅れ(中央値 −1.5 分 + 3 分を超える)
        r = pr.Race(f"20210501010{k}", "2021-05-01", "芝", "", "", post="15:00", post_n=1)
        r.last_mid = f"2021-05-01T{last}:00+09:00"
        races[r.rid] = r
    pr.flag_late(races)
    assert [r.late_start for r in races.values()] == [False, False, False, True]
    assert races["202105010100"].main_pop() is False  # T−10 が無ければ母集団に入らない


def test_ratio_ci_exact():
    rows = [("d1", 1.0, 0.5), ("d1", 0.0, 0.5), ("d2", 1.0, 0.4), ("d2", 1.0, 0.6)]
    r = pr.ratio_ci(rows, np.random.default_rng(0), 200)
    assert r["R"] == pytest.approx(3.0 / 2.0) and r["days"] == 2 and r["ci95"][0] <= 1.5 <= r["ci95"][1]
