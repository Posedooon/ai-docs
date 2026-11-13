"""phase275 3 つの見方の組み合わせ(設計 reports/phase275_three_views_design.md 5 章の 5 本だけ)。本物の DB・結果は使わない。"""
from __future__ import annotations

import numpy as np
import pytest

import phase275_three_views as p


def _run(rid, date, hid, s, going="良", surface="芝", band=1, track="05", num=1):
    return p.CRun(rid, date, num, hid, surface, going, band, track, "左", "中", p.season_of(int(date[5:7])), True, s)


def test_c_columns_use_only_the_past():
    """build_c・build_wet の「今回の日より前の走だけ・血統は前の年の終わりで固定」を緩めて、今回の日以降の走や同じ年の産駒の走が混ざると落ちる。"""
    parents = {"h1": ("S", "DS"), "h2": ("S", None), "h3": ("S", "DS")}
    base = [_run("r1", "2021-03-01", "h1", 1.0), _run("r2", "2021-05-01", "h1", 0.2, going="重不良", track="06"),
            _run("r3", "2021-10-01", "h1", 0.6, going="稍重"), _run("r4", "2021-04-01", "h2", 0.9),
            _run("r5", "2021-06-01", "h2", 0.1, surface="ダート", band=2), _run("r6", "2021-07-01", "h3", 0.5),
            _run("r7", "2022-02-01", "h1", 0.8)]
    target = _run("rT", "2022-06-01", "h1", 0.3, going="重不良", track="06")
    future = [_run("r8", "2022-07-01", "h1", 0.0), _run("r9", "2022-03-01", "h2", 0.0), _run("r10", "2022-09-01", "h2", 1.0),
              _run("r11", "2022-04-01", "h3", 0.0, going="重不良")]
    a = p.build_c(base + [target], parents)[("rT", 1)]
    b = p.build_c(base + [target] + future, parents)[("rT", 1)]
    assert any(abs(v) > 1e-9 for v in a[:6]) and any(abs(v) > 1e-9 for v in a[7:])  # 比べる値が 0 だけでない
    assert np.allclose(a, b)

    rows = [("rT", 1, "2022-06-01", "h1", "芝", "重不良")]
    rides = [("2021-04-01", "h2", "芝", "良", 0.3), ("2021-07-01", "h3", "芝", "重不良", -0.2), ("2021-05-01", "h1", "芝", "重不良", 0.9)]
    more = [("2022-03-01", "h2", "芝", "重不良", 0.9), ("2022-04-01", "h3", "芝", "良", -0.8), ("2022-08-01", "h2", "芝", "重不良", 1.0)]
    w1 = p.build_wet(rows, rides, parents)[0][("rT", 1)]
    w2 = p.build_wet(rows, rides + more, parents)[0][("rT", 1)]
    assert abs(w1) > 1e-9 and w1 == w2


def test_reading_windows_stop(monkeypatch):
    """check_eval・load_jv の上限の守りを外して、評価の行に 2024-03-30 以降が入る・2025 年を開く読み込みが通ると落ちる。"""
    p.check_eval(["2022-01-01", "2024-03-29"])
    with pytest.raises(SystemExit):
        p.check_eval(["2024-03-29", "2024-03-30"])

    def opened(*_a, **_k):
        raise AssertionError("2025 年を読む前に止まっていない(DB を開いた)")

    monkeypatch.setattr(p.yf, "ro", opened)
    with pytest.raises(SystemExit):
        p.load_jv(hi="2025-01-01")
    with pytest.raises(SystemExit):
        p.check_loaded(["2024-12-31", "2025-01-01"])


def test_outer_fold_rows_never_feed_their_own_scores():
    """fold_plan・stage1_scores の年の外し方を変えて、外の塊 Y の年が Y の点の 1 段目・2 段目の行の点の 1 段目に入るか、Y の行が 2 段目の当てはめに入ると落ちる。"""
    years = np.repeat(np.array(p.FIT_YEARS), 3)
    e2p = np.flatnonzero(np.isin(years, p.FOLDS))
    e_fold = years[e2p]
    code = {y: 2 ** i for i, y in enumerate(p.FIT_YEARS)}

    def fit_fn(mask):
        return tuple(sorted(set(years[mask])))

    def score_fn(ys):
        return np.full(len(years), float(sum(code[y] for y in ys)))

    def decode(v):
        return {y for y in p.FIT_YEARS if int(v) & code[y]}

    S = p.stage1_scores(fit_fn, score_fn, years, e2p, e_fold, p.FIT_YEARS)
    for i, Y in enumerate(e_fold):
        assert Y not in decode(S["outer"][i])
    for Y in p.FOLDS:
        for i, Z in enumerate(e_fold):
            if Z == Y:
                assert np.isnan(S["inner"][Y][i])
            else:
                assert not ({Y, Z} & decode(S["inner"][Y][i]))
    # 2 段目: Y の行を当てはめの行に混ぜると、内の点が欠けて止まる(黙って外の点を使わない)
    St = {c: S for c in ("mkt", "A", "B")}
    gid = np.arange(len(e2p)) // 3
    with pytest.raises(ValueError):
        p.design2(St, ("A", "B"), np.arange(len(e2p)), "train", "2023", gid)


def _toy(seed=0):
    rng = np.random.default_rng(seed)
    folds = np.array(["2022"] * 1200 + ["2023"] * 6000 + ["2024"] * 1200)   # 外の塊 2023 を大きく
    n = len(folds)
    gid = np.arange(n) // 8
    S = {}
    for c in ("mkt", "A", "B", "C0"):
        v = rng.normal(size=n)
        S[c] = {"outer": v, "inner": {Y: v for Y in p.FOLDS}}
    E = {"fold": folds, "gid": gid}
    return S, E, rng


def _y(z, rng):
    return (rng.random(len(z)) < 1 / (1 + np.exp(-z))).astype(float)


def test_best_one_ignores_outer_fold_outcomes():
    """select_best が外の塊 Y の結果も見るように変えると、Y の結果を入れ替えたときに「一番良い 1 つ」の選びが変わって落ちる。"""
    S, E, rng = _toy()
    mkt = S["mkt"]["outer"]
    y = _y(mkt + 1.5 * (S["A"]["outer"] - mkt), rng)          # 当てはめの行(2022・2024)は A が効く
    in_y = E["fold"] == "2023"
    y_swap = y.copy()
    y_swap[in_y] = _y(mkt + 3.0 * S["C0"]["outer"], rng)[in_y]  # 外の塊 2023 の結果だけ C が効く形に入れ替える
    b1 = p.select_best(S, E, y, "2023")[0]
    b2 = p.select_best(S, E, y_swap, "2023")[0]
    assert b1 == b2 == "A"


def test_gate_keeps_c1_away_from_real_outcomes():
    """c1_section の門(50% 未満なら止める)を外すと、見つけられる割合 49% で C1 を本物の結果と合わせて 2 本を出して落ちる。"""
    called = []

    def run_c1():
        called.append(1)
        return {"all": {}, "heavy": {}}

    r = p.c1_section({"gate": {"iii_rate": 0.49}}, run_c1)
    assert not called and r["run"] is False and "all" not in r and "heavy" not in r
    r = p.c1_section({"gate": {"iii_rate": 0.50}}, run_c1)
    assert called and r["run"] is True
