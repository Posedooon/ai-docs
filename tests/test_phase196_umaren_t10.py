"""phase196 T−10 の馬連の票のずれ(scripts/phase196_umaren_t10_explore.py)のテスト。合成データと一時ファイルの DB だけ(実 DB は読まない)。"""
import copy
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_d_explore as mde  # noqa: E402
import phase194_tm_explore as p194  # noqa: E402
import phase195_votes_explore as p195  # noqa: E402
import phase196_umaren_t10_explore as p196  # noqa: E402
from jvodds import db_umaren as udb  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402

T10 = "2024-01-06T12:15:00+09:00"


def pairs_of(odds: dict, flag="ok"):
    return {f"{a:02d}-{b:02d}": {"odds": o, "flag": flag} for (a, b), o in odds.items()}


def test_umaren_share_by_hand():
    o = {(1, 2): 4.0, (1, 3): 8.0, (2, 3): 2.0, (1, 4): 10.0, (2, 4): 5.0, (3, 4): 20.0}
    pr = pairs_of(o)
    s, why = p196.umaren_share(pr, [1, 2, 3])  # 4 番は T−10 で生きていない → その組は使わない
    tot = 1 / 4 + 1 / 8 + 1 / 2
    assert why == "ok" and np.allclose(s, [(1 / 4 + 1 / 8) / tot, (1 / 4 + 1 / 2) / tot, (1 / 8 + 1 / 2) / tot])
    assert s.sum() == pytest.approx(2.0)
    pr["02-03"] = {"odds": None, "flag": "no_vote"}
    s2, _ = p196.umaren_share(pr, [1, 2, 3])
    assert s2[0] == pytest.approx(1.0) and s2[2] == pytest.approx((1 / 8) / (1 / 4 + 1 / 8))
    assert p196.umaren_share(pairs_of({(1, 2): 3.0}), [1, 2, 3]) == (None, "pair_missing")
    bad = pairs_of(o)
    bad["01-03"] = {"odds": None, "flag": "scratched_after"}
    assert p196.umaren_share(bad, [1, 2, 3]) == (None, "pair_scratched_after")
    assert p196.umaren_share(pairs_of({(1, 2): 9999.9}, flag="cap"), [1, 2])[1] == "ok"


def _db(tmp_path, rows):
    conn = udb.connect(tmp_path / "u.db")
    for rid, at, pair, o in rows:
        conn.execute("INSERT INTO umaren_ts (race_id, data_kind, announced_at, fetched_at, pair, odds, flag, pop, n_entries, n_runners,"
                     " sale_flag, sold, src_file, src_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (rid, "1", at, at, pair, o, "ok", 1, 3, 3, "7", 100, "f", "s"))
    return conn


def test_umaren_t10_latest_and_stale(tmp_path):
    rid = "202406010101"
    conn = _db(tmp_path, [(rid, "2024-01-06T12:08:00+09:00", "01-02", 3.0), (rid, "2024-01-06T12:13:00+09:00", "01-02", 4.0),
                          (rid, "2024-01-06T12:16:00+09:00", "01-02", 9.0)])  # T−10 の後の発表は使わない
    at, pairs, why = p196.umaren_t10(conn, rid, T10, 5)
    assert why == "ok" and at == "2024-01-06T12:13:00+09:00" and pairs["01-02"]["odds"] == 4.0
    rid2 = "202406010102"
    conn2 = _db(tmp_path, [(rid2, "2024-01-06T12:05:00+09:00", "01-02", 3.0)])
    assert p196.umaren_t10(conn2, rid2, T10, 5)[2] == "stale"  # 10 分前の発表は窓 5 分の外
    assert p196.umaren_t10(conn2, "202406010199", T10, 5)[2] == "no_umaren"
    shares, info = p196.attach_umaren([(rid, T10, [1, 2]), (rid2, T10, [1, 2]), ("202406010103", None, [1, 2])], conn, 5)
    assert list(shares) == [rid] and info["reasons"] == {"ok": 1, "stale": 1, "no_t10": 1} and info["lag_min_q0_50_90_99_100"][0] == 2.0


def test_set_masks_t10():
    nums = list(range(1, 9))
    q = np.array([80, 70, 60, 50, 40, 30, 20, 10], float) / 360  # 人気 = 馬番
    share = np.array([80, 70, 10, 50, 40, 30, 60, 20], float)
    m = p196.set_masks(q, share, nums)
    assert list(np.flatnonzero(m["under_umaren_t10"]) + 1) == [7] and list(np.flatnonzero(m["fade_umaren_t10"]) + 1) == [3]
    assert m["pop1to3_all"].sum() == 3 and m["pop6plus_all"].sum() == 3
    assert p196.centered_log(np.array([0.5, 1.0, 0.5])).shape == (3, 1)


def test_persistence_counts():
    nums = list(range(1, 9))
    q = np.array([80, 70, 60, 50, 40, 30, 20, 10], float) / 360
    d = md.DRace("r1", "2024-01-06", nums, [f"k{n}" for n in nums], q, 0, np.zeros((8, 4)), np.zeros((8, 5)), None, None, [None] * 8)
    share = np.array([80, 70, 10, 50, 40, 30, 60, 20], float)  # T−10 で 3 番が fade
    fin = {p: q.copy() for p in p195.POOLS}
    fin["umaren"] = share.copy()
    votes = {"r1": p195.VoteRace("r1", d.date, "ok", nums, q * 1000, fin)}
    assert p196.persistence([d], {"r1": share}, votes) == {"fade_t10": 1, "fade_t10_and_final": 1, "fade_final": 1}
    votes["r1"].nums = nums[:-1]
    assert p196.persistence([d], {"r1": share}, votes) == {"fade_t10_race_not_comparable": 1}


def test_compare_with_umaren_feature_positive():
    cfg, _ = mde.load_config()
    cfg = copy.deepcopy(cfg)
    rng = np.random.default_rng(7)
    drs, ys, feat = [], [], {}
    for i in range(1200):
        n = 10
        s = rng.normal(size=n)
        q = rng.dirichlet(np.ones(n))
        y = 2021 + (i * 4) // 1200
        rid = f"{y}0601{i % 100:02d}{i // 100 % 100:02d}"
        nums = list(range(1, n + 1))
        d = md.DRace(rid, f"{y}-06-01", nums, [f"h{rid}{k}" for k in nums], q, i % 2, np.zeros((n, 4)), np.zeros((n, 5)),
                     None, None, [None] * n)
        pos = md.simulate_order(np.log(q) + 0.8 * s, rng)
        drs.append(d)
        ys.append({k: int(p) for k, p in zip(d.keys, pos)})
        t = q * np.exp(s)
        feat[rid] = p196.centered_log(2 * t / t.sum())
    res = p194.compare(mde.split(drs, ys, cfg), feat, (), cfg)
    assert res["effect_b"]["ci95"][0] > 0 and res["new"]["coef_last"] > 0.4
