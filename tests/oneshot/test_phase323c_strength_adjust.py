"""phase323c 強さを回帰で引く比べのテスト(設計 4 章の 4 本。作り物のデータだけで、本物の DB は開かない)。11/21 に diag で止めたので tests/oneshot/ に移した(ユーザー 11/21「移す」。全体テストでは集めない)。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase323c_strength_adjust as c  # noqa: E402


def test_residualize_removes_strength_driven_sire_spread():
    """候補の回帰の引き算をやめたら落ちる: d_h が強さだけで決まり父ごとに産駒の強さが違うとき、引いた残りの父の差はほぼ 0。"""
    rng = np.random.default_rng(0)
    n_par, H = 30, 3000
    pi = rng.integers(0, n_par, H)
    s = rng.normal(0, 0.5, n_par)[pi] + rng.normal(0, 0.3, H)
    d = 0.1 * s + 0.05 * s ** 2
    w = rng.random(H) + 0.5
    strata = rng.integers(0, 5, H)
    X = np.column_stack([s, s ** 2, np.zeros(H) + rng.normal(0, 1e-9, H)])
    before, _v, _m = c.t.parent_sums(pi, c.b.center_within(d, w, strata), w, n_par)
    after, _v, _m = c.t.parent_sums(pi, c.residualize(d, w, X, strata), w, n_par)
    assert np.std(before) > 0.02 and np.std(after) < 1e-6


def test_diag_drops_real_outcomes():
    """diag が本物の 3着内か量の列を使う形にしたら落ちる(読み込んだ直後に捨てる)。"""
    cols = {"y": np.ones(3), "vals": np.ones((3, 2)), "e": np.full(3, 0.2), "hid": np.array(["a", "b", "c"])}
    out = c.strip_outcomes(cols)
    assert "y" not in out and "vals" not in out and set(out) == {"e", "hid"}


def test_fast_perm_matches_within_strata_shuffle():
    """速い付け替えが層をまたいだり父ごとの馬の数を変えたりしたら落ちる(phase323 の付け替えと同じ帰無であること)。"""
    rng = np.random.default_rng(1)
    pi = np.array([0] * 30 + [1] * 20 + [2] * 10)
    strata = np.array([0, 1, 2] * 20)
    base = np.argsort(strata, kind="stable")
    for _ in range(20):
        q = c.fast_perm(pi, strata, base, rng)
        assert np.array_equal(np.bincount(q, minlength=3), np.bincount(pi, minlength=3))
        for s in (0, 1, 2):
            assert sorted(q[strata == s].tolist()) == sorted(pi[strata == s].tolist())


def test_ledger_guard_needs_exactly_one_start_line():
    """台帳 6 章の開始の行がちょうど 1 つでないのに run が進む形にしたら落ちる(phase323・323b の印とは別に数える)。"""
    head = "# 台帳\n"
    ch6 = f"{c.t.LEDGER_CH6}\n"
    line = f"| 2026-11-21 | {c.LEDGER_MARK} |\n"
    c.ledger_guard(head + ch6 + line + f"| {c.t.LEDGER_MARK} |\n")
    for bad in (head + ch6 + f"| {c.b.LEDGER_MARK} |\n", head + ch6 + line + line, head + line + ch6):
        with pytest.raises(SystemExit):
            c.ledger_guard(bad)
