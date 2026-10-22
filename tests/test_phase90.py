"""phase90 減量騎手・連番・騎手の得意条件(探索)の純粋な関数のテスト。"""

import sys
from itertools import permutations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase90_lore_misc as p90  # noqa: E402


def test_apprentice():
    assert p90.is_apprentice("▲小林凌") and not p90.is_apprentice("武豊") and not p90.is_apprentice(None)
    assert p90.jockey_key("☆小林凌") == "小林凌"
    assert p90.j_apprentice(1200, "▲a", True) is True and p90.j_apprentice(1400, "▲a", True) is None
    assert p90.j_apprentice(1400, "武", False) is False and p90.j_apprentice(1300, "武", False) is None


def test_adjacent_any_uses_order_among_starters():
    assert p90.adjacent_any([3, 5, 9], [1, 3, 5, 7, 9])  # 4 番が取消で 3・5 は隣
    assert not p90.adjacent_any([1, 5, 9], [1, 3, 5, 7, 9])


def test_expected_adjacent_uniform():
    """全馬同じ確率なら、3 頭の組の中で隣どうしを含む割合と同じ。"""
    q = {n: 0.2 for n in range(1, 6)}
    combos = list(permutations(range(5), 3))
    share = sum(1 for c in combos if any(b - a == 1 for a, b in zip(sorted(c), sorted(c)[1:]))) / len(combos)
    assert abs(p90.expected_adjacent(q) - share) < 1e-9


def test_persistence_detects_shared_signal():
    rng = np.random.default_rng(0)
    a, b = {}, {}
    for j in range(20):
        for c in range(6):
            s = rng.normal(0, 0.05)
            a[(f"j{j}", f"c{c}")] = (40, 40 * (s + rng.normal(0, 0.01)), 0.0)
            b[(f"j{j}", f"c{c}")] = (40, 40 * (s + rng.normal(0, 0.01)), 0.0)
    r = p90.persistence(a, b, np.random.default_rng(1), 200)
    assert r["corr"] > 0.8 and r["ci95"][0] > 0.5
