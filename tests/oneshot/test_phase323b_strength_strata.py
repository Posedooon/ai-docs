"""phase323b 強さの帯をそろえた比べのテスト(設計 4 章の 3 本。作り物のデータだけで、本物の DB は開かない)。11/21 に counts で止めたので tests/oneshot/ に移した(ユーザー 11/21「移す」。全体テストでは集めない)。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase323b_strength_strata as b  # noqa: E402


def test_strength_uses_good_runs_only():
    """馬の強さに道悪の走の見込みを混ぜたら落ちる(市場が道悪の得意を値段に入れた分が強さに混ざる)。"""
    hid = np.array(["a", "a", "a", "b", "b"])
    g4 = np.array(["良", "重", "不良", "良", "稍重"])
    e = np.array([0.2, 0.8, 0.9, 0.4, 0.1])
    s = b.horse_strength(hid, g4, e, np.array(["a", "b", "c"]))
    assert s[0] == pytest.approx(0.2) and s[1] == pytest.approx(0.4) and np.isnan(s[2])


def _strength_world(seed: int) -> tuple[dict, dict]:
    """父ごとの道悪の差は無いが、強い馬ほど道悪で上がり、父ごとに産駒の強さが違う世界。"""
    rng = np.random.default_rng(seed)
    n_sire, n_horse, k = 40, 3000, 0.10
    sire_mu = rng.normal(0, 0.6, n_sire)
    sire_of = rng.integers(0, n_sire, n_horse)
    ab = sire_mu[sire_of] + rng.normal(0, 0.5, n_horse)
    rows = {"hid": [], "sire": [], "g4": [], "e": [], "y": []}
    for h in range(n_horse):
        e = 1 / (1 + np.exp(-(-1.0 + ab[h])))
        for g in ["良"] * 7 + ["重"] * 3:
            p = e + (k * (ab[h] - ab.mean()) if g == "重" else 0.0)
            rows["hid"].append(f"H{h:05d}")
            rows["sire"].append(f"S{sire_of[h]}")
            rows["g4"].append(g)
            rows["e"].append(e)
            rows["y"].append(float(rng.random() < np.clip(p, 0.001, 0.999)))
    cols = {x: np.array(v) for x, v in rows.items()}
    n = len(cols["hid"])
    cols.update({"surface": np.full(n, "ダート"), "band": np.full(n, "1"), "vals": cols["y"].astype(float)[:, None]})
    births = {f"H{h:05d}": "2015" for h in range(n_horse)}
    return cols, births


def test_strength_band_in_strata_removes_strength_by_going():
    """層から強さの帯を外したら落ちる: 強さ × 馬場だけの世界で、強さの帯を外した比べは帰無を越え、入れた比べは越えない。"""
    cols, births = _strength_world(11)
    rng = np.random.default_rng(5)
    old = b.judge(b.cell(cols, births, "sire", "ダート", "重不良", 0, with_strength=False), 300, rng)
    new = b.judge(b.cell(cols, births, "sire", "ダート", "重不良", 0, with_strength=True), 300, rng)
    assert old["over_null"] and not new["over_null"]


def test_ledger_guard_needs_exactly_one_start_line():
    """台帳 6 章の開始の行がちょうど 1 つでないのに run が進む形にしたら落ちる(phase323 の印とは別に数える)。"""
    head = "# 台帳\n"
    ch6 = f"{b.t.LEDGER_CH6}\n"
    line = f"| 2026-11-21 | {b.LEDGER_MARK} |\n"
    b.ledger_guard(head + ch6 + line + f"| {b.t.LEDGER_MARK} |\n")
    for bad in (head + ch6 + f"| {b.t.LEDGER_MARK} |\n", head + ch6 + line + line, head + line + ch6):
        with pytest.raises(SystemExit):
            b.ledger_guard(bad)
