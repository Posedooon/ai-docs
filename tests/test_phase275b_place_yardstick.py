"""phase275b 物差しを単勝 + 複勝に(設計 reports/phase275_three_views_design.md 9.5 の 4 の 4 本だけ)。本物の DB・結果は使わない。"""
from __future__ import annotations

import numpy as np
import pytest

import phase275b_place_yardstick as q


def _high_odds(x: np.ndarray, k: int) -> np.ndarray:
    """取り分 x(合計 1)→ 高いほうの複勝のオッズ(ほかの的中馬 = 自分を除いて取り分の小さい k − 1 頭。9.2 の式の元、丸めない)。"""
    order = np.argsort(x)
    out = np.empty(len(x))
    for i in range(len(x)):
        others = [j for j in order if j != i][:k - 1]
        out[i] = 0.8 * (1.0 + (1.0 - x[i] - x[others].sum()) / (k * x[i]))
    return out


def test_share_formula_recovers_shares():
    """share_x の式(1.25 × k × オッズ −(k − 1))か、頭数から着数を決める k_of(8 頭以上 = 3、7 頭以下 = 2)を取り違えると、
    下位 k − 1 頭を除いた馬で取り分の比が元に戻らず落ちる。"""
    rng = np.random.default_rng(0)
    for n, k in ((8, 3), (7, 2)):
        x = rng.dirichlet(np.ones(n))
        xh = q.share_x(_high_odds(x, k), q.k_of(np.full(n, float(n))))
        top = np.argsort(x)[k - 1:]
        r = xh[top] / x[top]
        assert np.allclose(r, r[0], rtol=1e-9, atol=0)


def _toy_P() -> dict:
    return {"rids": ["R1"], "n": np.array([5]), "num": np.arange(1, 6), "odds": np.array([2.0, 3.5, 6.0, 12.0, 30.0]),
            "n_alive": np.array([5.0]), "gid": np.zeros(5, dtype=int), "y": np.zeros(5)}


def _rec(win, t: str = "T10") -> dict:
    return {"R1": {"t": t, "want": "T10", "at": "A", "h": {n: (w, "ok", 1.2 + n / 10, "ok") for n, w in zip(range(1, 6), win)}}}


def test_place_column_comes_from_the_same_publication():
    """place_cols の「呼んだ時刻が発走 10 分前・その行の単勝が市場の列の単勝と全馬で同じ」の守りを外して、
    単勝と別の発表の行の複勝が混ざっても通ると落ちる。"""
    P = _toy_P()
    q.place_cols(P, _rec(P["odds"].tolist()))
    other = P["odds"].copy()
    other[2] = 6.2
    with pytest.raises(SystemExit):
        q.place_cols(P, _rec(other.tolist()))
    with pytest.raises(SystemExit):
        q.place_cols(P, _rec(P["odds"].tolist(), t="T15"))


class _Reached(Exception):
    pass


def test_mismatch_with_run1_stops_before_new_numbers(monkeypatch):
    """compute の「元の物差しの 4 本を run.json と照合してから市場2 を当てはめる」順を崩すか照合を外すと、
    6 桁目で合わないときに市場2 の当てはめへ進んで落ちる。fit_market2 の「反復が上限に達したら止まる」を外しても落ちる。"""
    best = {"2022": "B", "2023": "B", "2024": "B"}
    run1 = {"compare": {k: {"diff_per_horse": -0.001, "ci95": [-0.002, 0.0]} for k in q.ORIG4},
            "agree_table": {"cells": {}, "simple_index": {}, "learned_full": {}, "note": ""}}
    run1["compare"]["main"]["best_by_fold"] = best
    got = {"compare": {k: {"diff_per_horse": v["diff_per_horse"], "ci95": list(v["ci95"])} for k, v in run1["compare"].items()},
           "best": dict(best)}
    D = {"P": {"y": np.zeros(1), "win": np.zeros(1)}, "BP": {}, "bpar": {}, "place_pay": {},
         "E": {"pidx": np.array([0]), "rids": ["R1"], "gid": np.array([0]), "num": np.array([1])}}
    reached = []

    def mkt2(*a, **k):
        reached.append(1)
        raise _Reached

    monkeypatch.setattr(q.p, "stage1_all", lambda *a, **k: {})
    monkeypatch.setattr(q, "original_four", lambda S, E, y: got)
    monkeypatch.setattr(q, "original_table", lambda *a, **k: run1["agree_table"])
    monkeypatch.setattr(q, "stage1_mkt2", mkt2)
    got["compare"]["main"]["diff_per_horse"] = -0.001 + 1e-6
    with pytest.raises(SystemExit):
        q.compute(D, {}, run1)
    assert not reached
    got["compare"]["main"]["diff_per_horse"] = -0.001
    with pytest.raises(_Reached):
        q.compute(D, {}, run1)

    rng = np.random.default_rng(0)
    X = rng.normal(size=(400, 3))
    yy = (X[:, 0] + rng.normal(size=400) > 0).astype(float)
    assert q.fit_market2(X, yy)["n_iter"] < q.MAX_ITER2
    monkeypatch.setattr(q, "MAX_ITER2", 2)
    with pytest.raises(SystemExit, match="収束しない"):
        q.fit_market2(X, yy)


@pytest.mark.parametrize("case", ["out_exists", "mark0", "mark2", "mark_outside_ch6", "mark1"])
def test_run_stops_on_ledger_mark_or_existing_output(monkeypatch, tmp_path, case):
    """guard_run2 の「run2.json があれば止まる・台帳 6 章に開始の印がちょうど 1 つ」を外すと、
    出力があるとき・印が 0 個・2 個・6 章の外のときに先へ進んで落ちる(1 個なら台帳の守りは通る)。"""
    led, out, run1 = tmp_path / "ledger.md", tmp_path / "run2.json", tmp_path / "run.json"
    run1.write_text("{}", encoding="utf-8")
    m = q.LEDGER_MARK2
    head, ch6 = "# 台帳\n## 5. 地方\n| x |\n", "## 6. 表示が登録\n| a |\n"
    text = {"out_exists": head + ch6 + f"| {m} |\n", "mark0": head + ch6, "mark2": head + ch6 + f"| {m} |\n| {m} |\n",
            "mark_outside_ch6": head + f"| {m} |\n" + ch6, "mark1": head + ch6 + f"| {m} |\n"}[case]
    led.write_text(text, encoding="utf-8")
    if case == "out_exists":
        out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(q, "LEDGER", led)
    monkeypatch.setattr(q, "OUT2", out)
    monkeypatch.setattr(q, "RUN1", run1)
    want = {"out_exists": "run2.json がある", "mark1": "DEPS"}.get(case, "開始の印")
    with pytest.raises(SystemExit, match=want):
        q.guard_run2()
