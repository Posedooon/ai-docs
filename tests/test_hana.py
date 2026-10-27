"""phase137 ハナのモデル: 特徴の定義・目的変数・当てはめとサイトの計算が同じ特徴になること。"""
from __future__ import annotations

import math
import sqlite3
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import hana  # noqa: E402
import phase137_hana_fit as fitmod  # noqa: E402


def test_parse_run_positions():
    r = hana.parse_run("2026-01-01", "1-2-3-4", 9, 1600)
    assert r.first == 0.0 and r.third == 2 / 8 and r.led and r.dist == 1600  # 3 角 = 後ろから 2 つ目
    r2 = hana.parse_run("2026-01-01", "5", 9, 1000)  # 値が 1 つ: 3 角もその値
    assert r2.first == r2.third == 0.5 and not r2.led
    assert hana.parse_run("2026-01-01", "", 9, 1000) is None
    assert hana.parse_run("2026-01-01", "1-1", 1, 1000) is None


def test_recent_window_and_order():
    runs = [hana.Run(f"2025-{m:02d}-01", 0.1 * m, 0.1 * m, False, 1200) for m in range(1, 13)]
    out = hana.recent(runs, "2025-12-01")
    assert [r.date for r in out] == ["2025-11-01", "2025-10-01", "2025-09-01", "2025-08-01", "2025-07-01"]
    assert hana.recent(runs, "2027-01-01") == []  # 365 日より前は読まない
    assert all(r.date < "2025-03-01" for r in hana.recent(runs, "2025-03-01"))  # 当日は含まない


def test_horse_features():
    past = [hana.Run("2025-02-01", 0.0, 0.2, True, 1400), hana.Run("2025-01-01", 0.5, 0.4, False, 1600)]
    f = dict(zip(hana.NAMES, hana.horse_features(past, 4, 8, 1200, 0.07)))
    assert math.isclose(f["exp3"], 0.3) and math.isclose(f["sd3"], 0.1) and math.isclose(f["best3"], 0.2)
    assert f["lead_rate"] == 0.5 and math.isclose(f["exp1"], 0.25) and f["nohist"] == 0.0
    assert f["gate"] == 0.0 and f["jlead"] == 0.07 and f["dshort"] == 1.0 and f["dlong"] == 0.0  # 前走 1400 → 1200
    n = dict(zip(hana.NAMES, hana.horse_features([], 8, 8, 1200, 0.07)))
    assert n["nohist"] == 1.0 and n["exp3"] == 0.5 and n["gate"] == 0.5 and n["lead_rate"] == 0.0


def test_softmax_sums_to_one():
    coef = {n: 0.3 for n in hana.NAMES}
    p = hana.softmax_probs([[0.1] * 10, [0.5] * 10, [0.9] * 10], coef)
    assert math.isclose(sum(p), 1.0) and p[0] < p[1] < p[2]


def test_target_requires_single_leader():
    ok = {"ents": [("a", "j", 1, "1-1", 1), ("b", "j", 2, "2-2", 2), ("c", "j", 3, None, None)]}
    assert fitmod.target(ok)[1] == 0  # 着順の無い馬は選択肢から外す
    two = {"ents": [("a", "j", 1, "1-1", 1), ("b", "j", 2, "1-2", 2)]}
    none = {"ents": [("a", "j", 1, "2-1", 1), ("b", "j", 2, "3-2", 2)]}
    miss = {"ents": [("a", "j", 1, "1-1", 1), ("b", "j", 2, "", 2)]}
    assert fitmod.target(two) is None and fitmod.target(none) is None and fitmod.target(miss) is None


def _db(nar: bool) -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.execute("create table races (race_id text, date text, track_code text, surface text, distance_m int, head_count int)")
    c.execute("create table entries (race_id text, horse_id text, jockey_id text, horse_number int, passing_order text, "
              "finish_position int)")
    rng = np.random.default_rng(0)
    dates = [f"2025-{m:02d}-{d:02d}" for m in range(1, 13) for d in (5, 19)]
    for k, d in enumerate(dates):
        for rr in range(2):
            rid = f"R{k:03d}{rr}"
            tc, sf = ("65" if (nar and rr == 1 and k % 5 == 0) else "30"), (None if (not nar and rr == 1 and k % 7 == 0) else "ダート")
            c.execute("insert into races values (?,?,?,?,?,?)", (rid, d, tc, sf, int(rng.choice([1200, 1400, 1600])), None))
            horses = rng.choice(12, size=6, replace=False)
            order = rng.permutation(6)
            for i, h in enumerate(horses):
                p = int(order[i]) + 1
                c.execute("insert into entries values (?,?,?,?,?,?)",
                          (rid, f"h{h}", f"j{rng.integers(4)}", i + 1, f"{p}-{p}-{p}", p))
    return c


def test_fit_features_match_site_features():
    """当てはめ(collect)とサイト(load_history → horse_features)が同じレースで同じ特徴を作る。"""
    for nar in (False, True):
        c = _db(nar)
        data = fitmod.collect(c, nar, "2025-06-01", "2025-12-31")
        X = fitmod.with_jlead(data, 0.1)
        rows = c.execute(f"select r.race_id, r.date, r.distance_m from races r where r.date >= '2025-06-01' "
                         f"and {hana.eligible_sql(nar)} order by r.date, r.race_id").fetchall()
        k = 0
        for rid, d, dist in rows:
            ents = c.execute("select horse_id, jockey_id, horse_number from entries where race_id=? order by horse_number", (rid,)).fetchall()
            runs, jst = hana.load_history(c, [e[0] for e in ents], [e[1] for e in ents], d, nar)
            for hid, jid, num in ents:
                r_, l_ = jst.get(jid, (0, 0))
                want = hana.horse_features(hana.recent(runs[hid], d), num, len(ents), dist, hana.jockey_rate(r_, l_, 0.1))
                assert np.allclose(X[k], want), (rid, hid)
                k += 1
        assert k == len(X) and data["races"] > 0


def test_fit_recovers_direction():
    rng = np.random.default_rng(1)
    gid = np.repeat(np.arange(400), 8)
    X = rng.normal(size=(len(gid), 2))
    b = np.array([1.5, -0.8])
    p = fitmod.race_probs(X, gid, b)
    y = np.zeros(len(gid), dtype=bool)
    for g in range(400):
        idx = np.flatnonzero(gid == g)
        y[rng.choice(idx, p=p[idx] / p[idx].sum())] = True
    bh = fitmod.fit(X, y, gid)
    assert bh[0] > 0.8 and bh[1] < -0.3
    m = fitmod.evaluate(fitmod.race_probs(X, gid, bh), y, gid)
    assert m["races"] == 400 and math.isclose(sum(b_["n"] for b_ in m["bands"]), len(gid))


def test_top_line_and_site_line():
    p = {3: 0.34, 7: 0.21, 11: 0.12, 1: 0.04, 5: 0.29}
    assert hana.top_line(p) == [(3, 0.34), (5, 0.29), (7, 0.21)]
    assert hana.top_line({1: 0.5, 2: 0.04, 3: 0.03}) == [(1, 0.5)]  # 5% 未満は出さない
    import build_site as bs
    html = bs.formation_groups({3: 1, 7: 2}, 2, {}, [], hana_p=p, nar=True)
    assert "<b>ハナ</b>" in html and ">34%<" in html and ">4%<" not in html
    assert "<b>ハナ</b>" not in bs.formation_groups({3: 1, 7: 2}, 2, {}, [])


def test_race_probs_respects_show_flag():
    c = _db(True)
    hs = [{"horse_number": n, "horse_id": f"h{n}", "jockey_id": "j1"} for n in range(1, 5)]
    cfg = {"nar": {"show": False, "coef": {n: 0.1 for n in hana.NAMES}, "p0": 0.1}}
    assert hana.race_probs(c, hs, "2025-12-31", 1400, True, cfg) == {}
    cfg["nar"]["show"] = True
    p = hana.race_probs(c, hs, "2025-12-31", 1400, True, cfg)
    assert set(p) == {1, 2, 3, 4} and math.isclose(sum(p.values()), 1.0)
