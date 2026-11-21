"""phase324 fav_mix(福島の 1 番人気をクラス・芝ダ・頭数でそろえて比べる 1 回だけの数え)のテスト。合成の入力だけ。2 本(標準化の式 1・使う層の線の境目 1)。"""
import importlib.util
from pathlib import Path

import numpy as np

_P = Path(__file__).resolve().parents[2] / "reports" / "phase324_logs" / "fav_mix.py"
_spec = importlib.util.spec_from_file_location("phase324_fav_mix", _P)
fm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fm)


def _sums(cells: dict[int, tuple[float, float]]) -> np.ndarray:
    """層 → (レース数, 見込みの和) から [N_CELLS, len(K)] の和を作る(他の量は 0)。"""
    s = np.zeros((fm.N_CELLS, len(fm.K)))
    for c, (n, e3) in cells.items():
        s[c, fm.K.index("cnt")] = n
        s[c, fm.K.index("exp3")] = e3
    return s


def test_mixed_diff_zero_when_only_composition_differs():
    """層の中の率は全場で同じで、福島だけ低い率の層に寄っているとき、そろえた差が 0 にならなければ落ちる(標準化の式を壊したとき)。素の差は負のまま。"""
    S = {v: _sums({0: (90, 90 * 0.7), 1: (10, 10 * 0.5)}) for v in fm.VENUES}
    S["福島"] = _sums({0: (20, 20 * 0.7), 1: (80, 80 * 0.5)})
    used = {v: np.ones(fm.N_CELLS, dtype=bool) for v in fm.VENUES}
    raw, mixed = fm.mix_compare(S, used, "exp3")["福島"]
    assert raw < -0.1
    assert abs(mixed) < 1e-12


def test_used_cells_line_at_30_and_excluded_count():
    """他の 9 場が 29 レースの層を使ってしまう・30 レースの層を外してしまう・外したレースが数えから漏れると落ちる。"""
    rc = {v: np.zeros(fm.N_CELLS, dtype=np.int64) for v in fm.VENUES}
    others = [v for v in fm.VENUES if v != "福島"]
    rc[others[0]][0], rc[others[1]][0] = 20, 9   # 層 0: 他の 9 場 29
    rc[others[0]][1], rc[others[1]][1] = 20, 10  # 層 1: 他の 9 場 30
    rc["福島"][0], rc["福島"][1] = 5, 7
    used = fm.used_cells(rc)
    assert not used["福島"][0] and used["福島"][1]
    assert int(rc["福島"][~used["福島"]].sum()) == 5
