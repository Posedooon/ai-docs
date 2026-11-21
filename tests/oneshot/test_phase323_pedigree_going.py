"""phase323 血統 × 馬場の表のテスト(設計 6 章の 5 本。作り物のデータだけで、本物の DB は開かない)。11/21 に counts・run とも済んだので tests/oneshot/ に移した(ユーザー 11/21「移す」。全体テストでは集めない)。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase323_pedigree_going as t  # noqa: E402


def test_semi_heavy_not_in_main_wet():
    """馬場の区分か主の道悪の側を変えて稍重が主に混ざったら落ちる(10/09 ユーザーの固定: 主は重・不良だけ)。"""
    g4 = np.array([t.going4(c) for c in ("良", "稍", "稍重", "重", "不良", "不明", None)], dtype=object)
    assert list(g4) == ["良", "稍重", "稍重", "重", "不良", None, None]
    wet, good = t.arm_masks(np.array(["良", "稍重", "重", "不良"]), "重不良")
    assert wet.tolist() == [False, False, True, True] and good.tolist() == [True, False, False, False]
    # 良と稍重だけを走った馬は、主のマスに入らない
    hc = t.horse_cells(np.array(["h1", "h1"]), np.array(["S", "S"]), *t.arm_masks(np.array(["良", "稍重"]), "重不良"),
                       np.array([[0.1], [0.5]]))
    assert len(hc["hid"]) == 0


def test_within_horse_difference_not_pooled_runs():
    """馬の中の差をやめて、良と重・不良を別の馬どうしで比べる形にしたら落ちる(父ごとの産駒の強さが差に混ざる)。"""
    # 父 X: 強い馬 a は道悪ばかり、弱い馬 b は良ばかり走る。どちらの馬も道悪と良で同じ成績(馬の中の差は 0)。
    # 父 Y: 普通の馬 c・d が半々に走り、道悪で +0.2 上がる。
    hid = np.array(["a"] * 5 + ["b"] * 5 + ["c"] * 4 + ["d"] * 4)
    par = np.array(["X"] * 10 + ["Y"] * 8)
    g4 = np.array(["重"] * 4 + ["良"] + ["重"] + ["良"] * 4 + ["重", "重", "良", "良"] * 2)
    v = np.array([0.3] * 5 + [-0.3] * 5 + [0.2, 0.2, 0.0, 0.0] * 2)
    hc = t.horse_cells(hid, par, *t.arm_masks(g4, "重不良"), v[:, None])
    assert sorted(hc["hid"].tolist()) == ["a", "b", "c", "d"]
    up, pi = np.unique(hc["par"], return_inverse=True)
    dp, _vp, _m = t.parent_sums(pi, hc["d"][:, 0], hc["w"], len(up))
    assert dp[list(up).index("X")] == pytest.approx(0.0, abs=1e-12)   # 走を混ぜると X は大きく + に出る
    assert dp[list(up).index("Y")] == pytest.approx(0.2, abs=1e-12)


def test_halves_split_by_horse():
    """再現の 2 つの半分の分け方を走の単位に変えて、同じ馬が両側に入ったら落ちる。"""
    hid = np.array([f"h{i:02d}" for i in range(9)])
    pi = np.array([0, 0, 0, 0, 0, 1, 1, 1, 1])
    half = t.halves(hid, pi)
    assert len(half) == len(hid)                       # 馬ごとに 1 つの側
    for p in (0, 1):
        n0, n1 = int(((pi == p) & (half == 0)).sum()), int(((pi == p) & (half == 1)).sum())
        assert abs(n0 - n1) <= 1                       # 父ごとに交互
    # 馬の中の差を作った後の列(馬 1 頭 1 行)にだけ当てる: 同じ馬 ID が 2 行あれば別々の側に入りうるので、入力で止める
    hc = t.horse_cells(np.array(["a", "a", "a", "b", "b"]), np.array(["S"] * 5),
                       *t.arm_masks(np.array(["重", "良", "良", "重", "良"]), "重不良"), np.zeros((5, 1)))
    assert len(set(hc["hid"].tolist())) == len(hc["hid"])


def test_permute_keeps_horse_and_parent_sizes():
    """帰無の付け替えで、父ごとの馬の数が変わるか、層をまたいで付け替えたら落ちる(馬の d_h と重みは動かさない)。"""
    rng = np.random.default_rng(0)
    pi = np.array([0] * 30 + [1] * 20 + [2] * 10)
    strata = np.array(([0, 1, 2] * 20))
    d = rng.normal(size=60)
    w = rng.random(60) + 0.5
    d0, w0 = d.copy(), w.copy()
    for _ in range(20):
        q = t.permute_labels(pi, rng, strata)
        assert np.array_equal(np.bincount(q, minlength=3), np.bincount(pi, minlength=3))
        for s in (0, 1, 2):
            assert sorted(q[strata == s].tolist()) == sorted(pi[strata == s].tolist())
        q2 = t.permute_labels(pi, rng)
        assert np.array_equal(np.bincount(q2, minlength=3), np.bincount(pi, minlength=3))
    t.null_stats(pi, d, w, 3, np.ones(3, dtype=bool), 5, rng, strata)
    assert np.array_equal(d, d0) and np.array_equal(w, w0)


def test_ledger_guard_needs_exactly_one_start_line():
    """台帳 6 章の開始の行がちょうど 1 つでないのに run が進む形にしたら落ちる。"""
    head = "# 台帳\n## 5. 前\n"
    ch6 = f"{t.LEDGER_CH6}\n"
    line = f"| 2026-11-21 | {t.LEDGER_MARK} |\n"
    t.ledger_guard(head + ch6 + line)
    for bad in (head + ch6, head + ch6 + line + line, head + line + ch6):
        with pytest.raises(SystemExit):
            t.ledger_guard(bad)
