"""phase190 地方の市場の土台 M0*(scripts/nar_market_base.py)。合成のデータと合成の DB だけ。"""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import nar_market_base as mb  # noqa: E402
from db_window import WindowError  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from test_db_window import DDL  # noqa: E402


def _races(n_races: int = 300, seed: int = 0) -> list[dict]:
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n_races):
        n = int(rng.integers(5, 13))
        z = rng.normal(0, 1.2, n)
        q = np.exp(z) / np.exp(z).sum()
        p = q ** 1.1 / (q ** 1.1).sum()
        order = rng.choice(n, size=n, replace=False, p=p)
        fin = np.empty(n, dtype=int)
        fin[order] = np.arange(1, n + 1)
        hn = np.arange(1, n + 1)
        pop = np.empty(n, dtype=int)
        pop[sorted(range(n), key=lambda k: (-q[k], hn[k]))] = np.arange(1, n + 1)
        out.append({"rid": f"2024440101{i:04d}", "date": f"2024-{1 + i % 12:02d}-01", "q": q, "n": n, "w": int(order[0]),
                    "fin": fin, "hn": hn, "pop": pop, "place": None})
    return out


def test_knots_are_on_log_q():
    races = _races()
    pos = mb.KNOT_SETS["k5"]
    k = mb.knots_from(races, pos)
    lq = np.concatenate([np.log(r["q"]) for r in races])
    assert np.allclose(k, np.quantile(lq, pos)) and (k < 0).all()
    X = mb.design_flat(mb.flat(races), k)
    assert X.shape[1] == len(pos) and np.abs(X[:, 1:-1]).max() > 0  # 非線形の列が生きている
    # q の上の節(nar_v4_explore の誤り)だと非線形の列は全部 0 になる。knots_from はそれを作らない
    k_bug = np.quantile(np.concatenate([r["q"] for r in races]), pos)
    assert np.abs(mb.design_flat(mb.flat(races), k_bug)[:, 1:-1]).max() == 0.0
    with pytest.raises(ValueError):
        mb.knots_from([{"q": np.exp(np.array([0.5, 1.0, 2.0]))}], pos)  # log q が正 = q の上の値を渡した印


def _db(path: Path) -> Path:
    c = sqlite3.connect(path)
    for s in DDL:
        c.execute(s)
    races = (("202644062901", "2026-06-29", 5), ("202644063001", "2026-06-30", 6), ("202665063001", "2026-06-30", 8),  # 帯広
             ("202644063002", "2026-06-30", 4), ("202644070101", "2026-07-01", 7))
    for rid, d, n in races:
        c.execute("INSERT INTO races (race_id, date) VALUES (?, ?)", (rid, d))
        for h in range(1, n + 1):
            c.execute("INSERT INTO entries (race_id, horse_id, horse_number, finish_position, win_odds) VALUES (?, ?, ?, ?, ?)",
                      (rid, f"h{rid}{h}", h, h, 1.5 + h))
        c.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, '複勝', '1', 110)", (rid,))
    # 取消(オッズ無し)と中止(着順無し・オッズあり)を 1 頭ずつ足す
    c.execute("INSERT INTO entries (race_id, horse_id, horse_number, finish_position, win_odds) VALUES ('202644063001', 'hx', 7, NULL, NULL)")
    c.execute("INSERT INTO entries (race_id, horse_id, horse_number, finish_position, win_odds) VALUES ('202644063001', 'hy', 8, NULL, 50.0)")
    c.commit()
    c.close()
    return path


def test_loader_never_returns_rows_after_limit(tmp_path):
    db = _db(tmp_path / "nar.db")
    races, info = mb.load_races("2026-06-01", "2026-06-30", nar_db=db)
    assert [r["rid"] for r in races] == ["202644062901", "202644063001"]  # 帯広と 4 頭のレースは除く、07-01 は読まない
    assert max(r["date"] for r in races) <= "2026-06-30"
    assert info["dropped"]["banei"] == 1 and info["dropped"]["lt5"] == 1
    r = races[1]
    assert r["n"] == 7 and r["fin"][-1] == nm.DNF_POSITION and abs(r["q"].sum() - 1) < 1e-12  # 取消は除き、中止は 99 で残す
    assert r["place"] == {1: 110.0}
    for end in ("2026-07-01", "2026-09-30"):
        with pytest.raises(WindowError):
            mb.load_races("2026-06-01", end, nar_db=db)


def test_win_probabilities_sum_to_one():
    races = _races()
    k = mb.knots_from(races, mb.KNOT_SETS["k4"])
    f = mb.flat(races)
    X = mb.design_flat(f, k)
    for mono in (None, (k, (float(f["lq"].min()), float(f["lq"].max())), (5, 12))):
        m, info = mb.fit_win(X, f, 1e-4, mono)
        assert info["converged"]
        cfg = {"model": m, "knots": k.tolist()}
        for r in races[:50]:
            p = mb.race_win_probs(cfg, r["q"])
            assert p.shape == (r["n"],) and (p > 0).all() and abs(p.sum() - 1) < 1e-12
        s = mb.softmax_by_race(mb.model_scores(m, X), f)
        assert np.allclose(np.add.reduceat(s, f["starts"]), 1.0)
        if mono is not None:
            assert mb.is_monotone(m, k, mono[1], mono[2])


def test_harville_batch_matches_nar_model():
    races = _races(40)
    cal = {"method": nm.METHOD_LAMBDA, "lam2": 0.9, "lam3": 0.8}
    t2, t3 = mb.top23([r["q"] for r in races], cal["lam2"], cal["lam3"])
    ref = np.concatenate([nm.top3_from_win(r["q"], cal) for r in races])
    assert np.abs(t3 - ref).max() < 1e-10 and (t2 <= t3 + 1e-12).all()
