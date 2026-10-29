"""phase152_drz_place の合成データのテスト(本物の DB は開かない)。"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402
import phase152_drz_place as pz  # noqa: E402

PAR = {"lam2": 1.0, "lam3": 1.0, "calib_top3": [0.0, 1.0], "calib_win": [0.0, 1.0]}


def _race():
    r = pr.Race("202105010101", "2021-05-01", "芝", "", "", post="15:00", post_n=1)
    r.t10 = {1: 2.0, 2: 4.0, 3: 8.0, 4: 16.0, 5: 30.0, 6: 60.0, 7: 80.0, 8: 100.0}
    r.t10_raw = {n: {"win": o, "win_flag": "ok", "place_low": lo, "place_high": hi, "place_flag": "ok"}
                 for n, o, lo, hi in ((1, 2.0, 1.1, 1.3), (2, 4.0, 1.5, 2.0), (3, 8.0, 2.0, 3.0), (4, 16.0, 4.0, 7.0),
                                      (5, 30.0, 6.0, 12.0), (6, 60.0, 10.0, 20.0), (7, 80.0, 15.0, 30.0))}
    r.t10_raw[8] = {"win": 100.0, "win_flag": "ok", "place_low": None, "place_high": None, "place_flag": "no_vote"}
    return r


def test_place_price_flags():
    r = _race()
    assert pz.place_price(r, 1) == (1.1, pytest.approx(math.sqrt(1.1 * 1.3)))
    assert pz.place_price(r, 8) is None  # 無投票は外す
    r.t10_raw[2]["place_flag"] = "scratched_after"
    assert pz.place_price(r, 2) is None


def test_e3_sum_3_and_v():
    r = _race()
    e3 = pz.e3_fixed(r, PAR)
    assert sum(e3.values()) == pytest.approx(3.0, abs=1e-6)
    v = pz.v_values(r, e3)
    assert 8 not in v and len(v) == 7
    assert v[1] == pytest.approx(e3[1] * 1.1)
    vg = pz.v_values(r, e3, geo=True)
    assert vg[1] > v[1]


def test_race_groups_mark_ctrl_and_no_control():
    r = _race()
    e3 = {n: 0.3 for n in r.t10}
    v = {1: 1.2, 2: 0.5, 3: 0.95, 4: 1.1, 5: 0.6, 6: 0.3, 7: 1.5}  # 8 は値段なし
    groups, c = pz.race_groups(r, e3, v, 1.0)
    g = {x.band: x for x in groups}
    # 帯 0(<5): 1 印・2 対照。帯 1(5〜10): 3 は 0.9〜1.0 で印でも対照でもない → 印なし。帯 2(10〜20): 4 印・対照なし → 外す。帯 3(20〜50): 5 対照だけ。帯 4(≥50): 7 印・6 対照
    assert sorted(g) == [0, 4]
    assert g[0].mark == [1] and g[0].ctrl == [2]
    assert g[4].mark == [7] and g[4].ctrl == [6]
    assert c["mark_without_control"] == 1 and c["no_place_price"] == 1 and c["mark"] == 3


def test_weighted_rows_refund_and_under_8():
    r = _race()
    e3 = {1: 0.6, 2: 0.4, 6: 0.1, 7: 0.1}
    groups = [pz.Group(r, 0, mark=[1], ctrl=[2]), pz.Group(r, 4, mark=[7], ctrl=[6])]
    pays = {r.rid: {1: 110.0, 2: 0.0, 6: None, 7: 1500.0}}  # 6 は返還 → 対照 0 頭で 7 の印は外す
    mr, cr, c = pz.weighted_rows(groups, {r.rid: e3}, pays)
    assert mr == [(r.date, 110.0, 100.0)]
    w = 0.6 / 0.4
    assert cr == [(r.date, 0.0, w * 100.0)]
    assert c["refunded"] == 1 and c["mark_without_control"] == 1
    mr2, cr2, c2 = pz.weighted_rows(groups, {r.rid: e3}, pays, real_runners={r.rid: 7})
    assert mr2 == [] and c2["race_under_8_runners"] == 2


def test_keep_rule_needs_point_ge_1_and_ratio_lower_gt_1():
    r = _race()
    e3 = {1: 0.5, 2: 0.5}
    days = [f"2021-05-{d:02d}" for d in range(1, 21)]
    groups = []
    pays = {}
    for i, d in enumerate(days):
        x = pr.Race(f"20210501{i:04d}", d, "芝", "", "", post="15:00", post_n=1)
        x.t10 = {1: 2.0, 2: 4.0}
        groups.append(pz.Group(x, 0, mark=[1], ctrl=[2]))
        pays[x.rid] = {1: 150.0, 2: 50.0}  # 印 150%・対照 50%
    e3s = {g.race.rid: e3 for g in groups}
    s = pz.stats(groups, e3s, pays, np.random.default_rng(0), n_boot=200)
    assert s["keep"] is True and s["mark"]["R"] == pytest.approx(1.5)
    for g in groups:
        pays[g.race.rid] = {1: 95.0, 2: 50.0}  # 比は 1 を超えるが点 < 1
    s2 = pz.stats(groups, e3s, pays, np.random.default_rng(0), n_boot=200)
    assert s2["keep"] is False and s2["mark_over_control"]["ci95"][0] > 1.0


def test_null_simulation_three_hits_geo_payout():
    r = _race()
    w = pz.null_weights(r)
    assert 8 not in w and w[1] == 0.999 and 2.8 < sum(w.values()) <= 3.0  # 上限 0.999 で 1 番人気が切られる分だけ 3 を下回る
    pays = pz.simulate_pays(r, np.random.default_rng(1))
    hits = [n for n, p in pays.items() if p > 0]
    assert len(hits) == 3
    for n in hits:
        assert pays[n] == pytest.approx(pz.place_price(r, n)[1] * 100.0)


def test_top_threshold_and_v_band():
    vals = [0.1 * i for i in range(1, 101)]
    assert pz.top_threshold(vals) == pytest.approx(9.01, abs=0.05)
    assert pz.v_band(0.65) == 0 and pz.v_band(0.95) == 3 and pz.v_band(1.3) == 4


def test_real_pays_refund_and_runners():
    r = _race()
    r.runners = {n: pr.Runner(n, None, None, None, None, None) for n in r.t10}
    r.runners[1] = pr.Runner(1, None, 1, 1.9, 1, None)
    r.runners[2] = pr.Runner(2, None, 5, 4.2, 2, None)
    r.pay = {"複勝": {"1": 110}}
    pays, runners = pz.real_pays(r)
    assert pays[1] == 110.0 and pays[2] == 0.0 and pays[3] is None  # 3 は取消(finish も確定オッズも無い)
    assert runners == 2


def test_build_stops_when_jvlink_lock(monkeypatch):
    def boom():
        raise SystemExit("lock")
    monkeypatch.setattr(pr, "check_jv_free", boom)
    with pytest.raises(SystemExit):
        pz.build(dry=True)
