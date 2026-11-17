"""phase294 馬場の得意・不得意の AI のテスト(設計 5 章の 6 本。作り物のデータだけで、本物の DB は開かない)。11/16 に閉じたので tests/oneshot/ に移した(ユーザー 11/17「移動してよい」。全体テストでは集めない)。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase294_going_ai as g  # noqa: E402

K = {"sire": 10.0, "dam": 10.0, "own": 3.0, "z": 50.0, "c": 50.0}


def race(rid, date, cond, runners, track="05", surface="芝", dist=1600, heads=None):
    """runners = [(馬番, 馬, 着順, 単勝)]。"""
    r = {"date": date, "track": track, "surface": surface, "band": g.p.dist_band(dist), "g3": g.p.going3(cond),
         "heads": heads or len(runners)}
    e = [{"num": n, "hid": h, "fin": f, "started": True, "odds": o} for n, h, f, o in runners]
    return rid, r, e


def build(specs, parents):
    races = {rid: r for rid, r, _ in specs}
    entries = {rid: e for rid, _, e in specs}
    return g.build_runs(races, entries, parents)


def find(R, runs, rid, num):
    gi = R["rids"].index(rid)
    return int(np.flatnonzero((runs["race"] == gi) & (runs["num"] == num))[0])


def fixed_r(R, runs, seed=0):
    """走ごとに決まった r(作り物。馬と日付から作り、走を足しても前の走の値は変わらない)。"""
    out = np.zeros(len(runs["y"]))
    for i in range(len(out)):
        key = f"{R['rids'][int(runs['race'][i])]}:{int(runs['num'][i])}"
        out[i] = (sum(map(ord, key)) * 7919 + seed) % 1000 / 1000.0 - 0.5
    return out


BASE = [
    race("2015A", "2015-05-02", "重", [(1, "H", 2, 3.0), (2, "P1", 1, 2.0), (3, "Q1", 3, 5.0), (4, "Q2", 4, 9.0)]),
    race("2016A", "2016-06-04", "良", [(1, "H", 1, 2.5), (2, "P2", 3, 4.0), (3, "Q3", 2, 3.0), (4, "Q4", 4, 8.0)]),
    race("2016B", "2016-10-01", "稍重", [(1, "P1", 2, 3.0), (2, "P2", 1, 2.0), (3, "H", 3, 6.0), (4, "Q1", 4, 9.0)]),
    race("2017A", "2017-04-08", "不良", [(1, "H", 1, 4.0), (2, "P3", 2, 3.0), (3, "Q2", 3, 2.0), (4, "Q3", 4, 9.0)]),
    race("2017B", "2017-09-02", "重", [(1, "P3", 1, 2.0), (2, "P1", 3, 5.0), (3, "Q4", 2, 3.0), (4, "Q1", 4, 9.0)]),
    race("2018T", "2018-06-02", "重", [(1, "H", 3, 3.0), (2, "Q2", 1, 2.0), (3, "Q3", 2, 4.0), (4, "Q4", 4, 9.0)]),
]
PARENTS = {"H": ("S", "D"), "P1": ("S", "D2"), "P2": ("S", "D"), "P3": ("S2", "D"), "Q1": ("S2", "D2"), "Q2": ("S3", "D3"),
           "Q3": ("S3", "D2"), "Q4": ("S2", "D3")}


def values_of(specs, rid="2018T", num=1):
    R, runs = build(specs, PARENTS)
    r = fixed_r(R, runs)
    T, own = g.build_tables(R, runs, r)
    return g.row_values(find(R, runs, rid, num), R, runs, T, own, K)


def test_components_use_only_runs_before_the_day_and_within_four_years():
    """部品の窓(前日まで・前の年の終わりまで・4 年)を外して、その日以降の走や 4 年より前の走が値に混ざったら落ちる。"""
    v0 = values_of(BASE)
    assert v0 is not None and any(abs(x) > 0 for x in v0)
    extra = BASE + [
        race("2018S", "2018-06-02", "重", [(1, "H", 1, 2.0), (2, "P1", 2, 3.0)]),               # 同じ日の別のレース
        race("2018L", "2018-08-04", "重", [(1, "H", 1, 2.0), (2, "P2", 2, 3.0), (3, "P3", 3, 4.0)]),  # 後の日
        race("2018E", "2018-03-03", "重", [(1, "P1", 1, 2.0), (2, "P2", 2, 3.0), (3, "Q4", 3, 4.0)]),  # 同じ年の前(血統・枠は前の年の終わりまで)
        race("2013O", "2013-09-07", "重", [(1, "P1", 1, 2.0), (2, "P2", 2, 3.0), (3, "Q1", 3, 4.0)]),  # 血統・枠の 4 年より前
        race("2014O", "2014-06-01", "重", [(1, "H", 1, 2.0), (2, "Q1", 2, 3.0)]),               # 馬自身の 4 年より前(前の日まで)
    ]
    assert values_of(extra) == pytest.approx(v0, abs=1e-12)   # 足して引く順の丸めだけを許す(漏れなら 1e-3 の桁で動く)


def _synthetic(seed, flip_eval=False):
    """学び(2016〜2019)・集計だけ(2012〜2015)・評価(2022〜2023)の作り物。勝ち馬はオッズに沿って引く。"""
    rng = np.random.default_rng(seed)
    horses = [f"h{i}" for i in range(60)]
    parents = {h: (f"s{i % 6}", f"d{i % 5}") for i, h in enumerate(horses)}
    specs = []
    for y in list(range(2012, 2020)) + [2022, 2023]:
        for k in range(24):
            date = f"{y}-{1 + k // 2:02d}-{1 + (k % 2) * 14:02d}"
            cond = ("良", "稍重", "重", "不良")[k % 4]
            pick = rng.choice(len(horses), size=8, replace=False)
            odds = np.round(rng.uniform(1.5, 30.0, size=8), 1)
            order = np.argsort(-(np.log(1 / odds) + rng.gumbel(size=8)))
            fin = np.empty(8, dtype=int)
            fin[order] = np.arange(1, 9)
            if flip_eval and y >= 2022:
                fin = fin[::-1].copy()
            runners = [(n + 1, horses[pick[n]], int(fin[n]), float(odds[n])) for n in range(8)]
            specs.append(race(f"{y}{k:02d}", date, cond, runners, track=f"0{1 + k % 3}", surface=("芝", "ダート")[k % 2],
                              dist=(1200, 1600, 2000)[k % 3], heads=8))
    return specs, parents


def test_windows_and_eval_outcomes_do_not_enter_the_fit():
    """学びの窓の切り方を外して評価の窓の結果が物差し・縮める数・重みに入るか、上限より後を開けるようにしたら落ちる。"""
    with pytest.raises(SystemExit):
        g.check_hi("2024-03-30")
    with pytest.raises(SystemExit):
        g.load_db(Path("/nonexistent/keiba_jv.db"), "2020-01-01", "2025-01-01")   # 開く前に止まる
    specs, parents = _synthetic(1)
    a = g.fit_core(*build(specs, parents))
    specs2, _ = _synthetic(1, flip_eval=True)
    b = g.fit_core(*build(specs2, parents))
    learn = a["learn_mask"]
    assert np.array_equal(a["p3"][learn], b["p3"][learn])
    assert a["K"] == b["K"]
    assert a["weights"]["W"] == b["weights"]["W"] and a["weights"]["b"] == b["weights"]["b"]
    assert not np.array_equal(a["r"][~learn & np.isfinite(a["r"])], b["r"][~learn & np.isfinite(b["r"])])  # 評価の窓の結果は実際に違う


def test_seam_between_old_and_new_db_counts_each_run_once():
    """古い年(〜2019)と新しい年(2020〜)のつなぎで、同じレースを 2 回数えるか、つなぎ目の両側の走が履歴から抜けたら落ちる。"""
    old = dict([race("2019Z", "2019-12-28", "重", [(1, "H", 1, 2.0), (2, "Q1", 2, 3.0)])[:2]]), \
        {"2019Z": race("2019Z", "2019-12-28", "重", [(1, "H", 1, 2.0), (2, "Q1", 2, 3.0)])[2]}
    _, r_new1, e_new1 = race("2020A", "2020-01-05", "重", [(1, "H", 2, 2.0), (2, "Q1", 1, 3.0)])
    _, r_new2, e_new2 = race("2020T", "2020-03-01", "重", [(1, "H", 1, 2.0), (2, "Q2", 2, 3.0)])
    new = {"2020A": r_new1, "2020T": r_new2}, {"2020A": e_new1, "2020T": e_new2}
    races, entries = g.join_years(old, new)
    R, runs = g.build_runs(races, entries, PARENTS)
    r = fixed_r(R, runs)
    _, own = g.build_tables(R, runs, r)
    sg, ng, sa, na = g.own_sums(own, "H", g.years_back("2020-03-01", g.DEPTH), "2020-03-01", "芝", "重不良")
    assert (ng, na) == (2, 2)
    with pytest.raises(SystemExit):
        g.join_years(old, ({**new[0], "2019Z": old[0]["2019Z"]}, {**new[1], "2019Z": old[1]["2019Z"]}))
    late_old = ({"2020A": r_new1}, {"2020A": e_new1})
    with pytest.raises(SystemExit):
        g.join_years(late_old, ({}, {}))


def test_unknown_going_gives_no_value_instead_of_zero():
    """今日の馬場が分からない行を 0 で埋めて G を出したら落ちる(「確認できない」の扱い)。"""
    specs = BASE + [race("2018N", "2018-07-07", None, [(1, "H", 1, 2.0), (2, "Q1", 2, 3.0)])]
    R, runs = build(specs, PARENTS)
    r = fixed_r(R, runs)
    T, own = g.build_tables(R, runs, r)
    i = find(R, runs, "2018N", 1)
    assert g.row_values(i, R, runs, T, own, K) is None
    idx = np.array([i, find(R, runs, "2018T", 1)])
    X = g.values_for(idx, R, runs, T, own, K)
    grp = g.groups_of(idx, R, runs)
    w = {"mu": [0.0] * 5, "sd": [1.0] * 5, "W": [[1.0] * 5] * 6, "b": [0.0] * 6}
    G = g.g_values(X, grp, w)
    assert grp[0] == -1 and np.isnan(G[0]) and np.isfinite(G[1])


def test_decision_rules_and_dev_line_boundaries():
    """表示の決め(丙・β ≤ 0・札の群の差 ≤ 0 で出さない、甲かつ下限 > 0 だけ設計へ)と dev へ進む線(20%・3%)の境を取り違えたら落ちる。"""
    assert g.reading_main(-1e-4, -1e-9) == "甲"
    assert g.reading_main(-1e-4, 0.0) == "乙"
    assert g.reading_main(0.0, 1e-4) == "丙"
    assert g.decide("丙", 1.0, 0.02, 0.01)[0] == "no_display"
    assert g.decide("甲", 0.0, 0.02, 0.01)[0] == "no_display"
    assert g.decide("甲", 0.5, 0.0, 0.01)[0] == "no_display"
    assert g.decide("甲", 0.5, 0.02, 0.0)[0] == "ask"
    assert g.decide("甲", 0.5, 0.02, 0.001)[0] == "design"
    assert g.decide("乙", 0.5, 0.02, 0.01)[0] == "ask"
    assert g.dev_go(0.20, 0.03)[0] is True
    assert g.dev_go(0.1999, 0.5)[0] is False
    assert g.dev_go(0.5, 0.0299)[0] is False


def test_dev_runs_once_and_needs_exactly_one_start_line(tmp_path):
    """台帳 6 章の開始の行が 0 個・2 個・6 章の外だけでも dev が動くか、出力があっても 2 回目が動いたら落ちる。"""
    head = "# 台帳\n## 5. 前\n"
    ch6 = f"{g.LEDGER_CH6}・見た物の記録\n"
    row = f"| 2026-11-16 | 探索 | **{g.LEDGER_MARK}** |\n"
    g.ledger_guard(head + ch6 + row)
    for text in (head + ch6, head + ch6 + row + row, head + row + ch6):
        with pytest.raises(SystemExit):
            g.ledger_guard(text)
    out = tmp_path / "dev.json"
    g.once_guard(out)
    out.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        g.once_guard(out)
