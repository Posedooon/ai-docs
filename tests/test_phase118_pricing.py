"""phase118(scripts/phase118_pricing_explore.py)の確率・組の種類・種類の分け方・差と SE のテスト。DB は読まない。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase118_pricing_explore as p  # noqa: E402


def test_probabilities_sum_to_one_and_match_phase92():
    import phase92_adjacent_pairs as p92
    q = np.array([0.4, 0.3, 0.2, 0.1])
    Q, T = p.quinella_prob(q), p.trio_prob(q)
    assert abs(Q.sum() / 2 - 1.0) < 1e-9  # 全部の組の馬連の確率の和 = 1
    assert abs(T.sum() / 6 - 1.0) < 1e-9  # 全部の 3 頭の組の和 = 1
    assert np.allclose(Q, Q.T) and np.allclose(T, T.transpose(1, 0, 2))
    # 2 頭とも 3着内 = phase92 の pair_top3_prob と一致(T を 3 頭目で足す)
    pair3 = T.sum(2)
    assert np.allclose(pair3, p92.pair_top3_prob(q))


def test_kinds():
    assert p.pair_gap_kind(0, 1) == "adj" and p.pair_gap_kind(0, 5) == "far" and p.pair_gap_kind(0, 3) is None
    assert p.trio_kind(0, 1, 9) == "adj" and p.trio_kind(0, 5, 10) == "far" and p.trio_kind(0, 3, 9) == "mid"
    assert p.trio_kind(0, 4, 9) == "mid"  # 差 4 は far でない


def test_race_type_and_pop():
    assert p.race_type("jra", "芝", "3歳未勝利", None, 16, "05", 1600) == "芝|新馬未勝利|15+"
    assert p.race_type("jra", "ダート", "4歳以上2勝クラス", None, 12, "05", 1800) == "ダート|1-3勝|11-14"
    assert p.race_type("jra", "芝", "4歳以上オープン", "〇〇ステークス", 9, "05", 2000) == "芝|オープン|<=10"
    assert p.race_type("nar", "ダート", None, None, 11, "44", 1400) == "44|11-12|<=1400"
    assert p.race_type("nar", "ダート", None, None, 14, "44", 1600) == "44|13+|1401+"
    assert p.pop_ranks([2.0, 1.5, 2.0], [7, 3, 2]) == [3, 1, 2]


def test_diff_se_and_count_k():
    ds = np.array([[3, 2.4, 5, 2.0], [3, 2.7, 5, 3.0], [3, 2.1, 5, 2.5]], dtype=float)
    diff, se = p.diff_se(ds)
    assert abs(diff - (7.2 / 9 - 7.5 / 15)) < 1e-9 and se > 0
    tbl = {"a": (0.10, 0.02, 100, 400), "b": (0.30, 0.02, 100, 400), "c": (0.05, 0.02, 100, 100)}
    assert p.count_k(tbl, 0.30) == 1  # a だけ(c は人気薄 300 未満)


def test_combo_rows_payout_and_missing():
    import horse_aptitude as ha
    r = ha.RaceRec("R", "2026-01-05", "44", "ダート", 1400, "良", [])
    for i, (fin, odds) in enumerate([(1, 2.0), (2, 4.0), (3, 6.0), (4, 8.0), (5, 10.0), (6, 20.0)], start=1):
        r.runners.append(ha.Runner(f"h{i}", i, fin, None, None, None, odds))
    s = sum(1 / x.odds for x in r.runners)
    for x in r.runners:
        x.q = (1 / x.odds) / s
    pays = {("馬連", "1-2"): 600, ("3連複", "1-2-3"): 1200}
    pairs, trios = p.combo_rows(r, pays, {"馬連", "3連複"})
    hit_pairs = [x for x in pairs if x["obs"]]
    assert len(hit_pairs) == 1 and hit_pairs[0]["pay"] == 600 and hit_pairs[0]["kind"] == "adj"
    hit_trios = [x for x in trios if x["obs"]]
    assert len(hit_trios) == 1 and hit_trios[0]["pay"] == 1200 and hit_trios[0]["kind"] == "adj"
    assert all(x["pay"] == 0 for x in pairs if not x["obs"])
    pairs2, _ = p.combo_rows(r, {}, set())  # 払戻の記録が無い → None(補わない)
    assert all(x["pay"] is None for x in pairs2)
    assert len(trios) == 20 and {x["kind"] for x in trios} == {"adj", "mid"}  # 6 頭では far(どの 2 頭も差 5 以上)は作れない


def test_periods():
    assert p.NAR_PERIOD[1] == "2026-06-30" and p.NAR_UNTIL == "2026-07-01" and p.JRA_PERIOD == ("2021-01-01", "2024-12-31")
    assert p.NAR_OUT_OF_FIT == ("2025-07-01", "2026-06-30")
