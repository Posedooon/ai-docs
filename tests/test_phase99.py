"""phase99 隣の馬番 × 2 頭の位置の近さ(探索)の純粋な関数のテスト。手で作った値だけ。"""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase92_adjacent_pairs as p92  # noqa: E402
import phase99_adjacent_proximity as p99  # noqa: E402
from keiba_ai import pace  # noqa: E402
from keiba_ai.nar_formation import Run  # noqa: E402


def test_pair_index_matches_phase92_gaps():
    idx = p99.pair_index(8)
    assert all((j - i) in (1, 2) or (j - i) >= p92.FAR for i, j in idx)
    assert (0, 1) in idx and (0, 3) not in idx and (0, 5) in idx and len(idx) == 7 + 6 + 6  # 間隔 1・2・5〜7


def test_extend_rows_same_pairs_as_phase92():
    class X:
        def __init__(self, h, num, fin, q, corner):
            self.horse_id, self.number, self.finish, self.q, self.corner = h, num, fin, q, corner

    class R:
        race_id, date, surface = "r1", "2024-01-01", "ダート"
        runners = [X(f"h{i}", i + 1, i + 1, 1 / 7, i / 7) for i in range(7)]
    free = {("r1", f"h{i}"): 0.1 * i for i in range(7)}
    rows = p99.extend_rows(R, ("2024-01-01", "2024-01-01"), {}, {}, {}, {}, free)
    base = p92.pair_rows([R], ("2024-01-01", "2024-01-01"), {}, {}, {})
    assert [(x["gap"], x["exp"], x["obs"]) for x in rows] == [(x["gap"], x["exp"], x["obs"]) for x in base]
    first = rows[0]                                                   # 馬番 1・2 の組
    assert abs(first["d_free"] - 0.1) < 1e-12 and abs(first["m_free"] - 0.05) < 1e-12 and first["d_prev"] is None
    assert abs(first["d_act"] - 1 / 7) < 1e-12


def test_free_pos_drops_gate_term():
    runs = [Run("2024-01-01", 0.2, 0.3, True), Run("2024-01-08", None, 0.1, True)]
    assert abs(p99.free_pos(runs, 0.1) - ((0.2 + 0.5) / 2 + pace.JOCKEY_WEIGHT * 0.1)) < 1e-12
    assert p99.free_pos([], 0.0) is None


def test_fine_bins_and_class():
    rows = [{"gap": 1, "v": float(i)} for i in range(9)] + [{"gap": "far", "v": 100.0}]
    e = p99.fine_edges(rows, "v")
    assert [p99.prox_class(p99.fine_bin(float(i), e)) for i in range(9)] == ["近い"] * 3 + ["中"] * 3 + ["離れた"] * 3
    assert p99.prox_class(p99.fine_bin(100.0, e)) == "離れた" and p99.prox_class(None) is None


def test_matched_k_reduces_to_phase92_with_band_strata():
    rng = np.random.default_rng(5)

    def rows(n, shift):
        out = []
        for i in range(n):
            ex = float(rng.uniform(0.01, 0.3))
            out.append({"date": f"2024-01-{1 + i % 25:02d}", "exp": ex, "obs": float(rng.uniform() < ex + shift)})
        return out
    g0, g1 = (rows(300, 0.0), rows(600, 0.0)), (rows(300, 0.04), rows(600, 0.0))
    edges = p92.band_edges(g0[0] + g0[1] + g1[0] + g1[1])
    m = p99.matched_k([g0, g1], lambda x: int(np.searchsorted(edges, x["exp"])), np.random.default_rng(0), 50)
    for g, res in zip((g0, g1), m["groups"]):
        assert abs(res["diff"] - p92.matched(g[0], g[1], edges, np.random.default_rng(0), 10)["diff"]) < 1e-12
    assert abs(m["did"]["diff"] - (m["groups"][1]["diff"] - m["groups"][0]["diff"])) < 1e-12
    assert p99.approx_halfwidth([g0, g1]) > 0 and p99.approx_halfwidth([([], g0[1])]) is None
