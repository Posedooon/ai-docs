import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import features as F  # noqa: E402

FPS = 29.97


def spread(cadence: float, seconds: float) -> np.ndarray:
    """両後脚の開き: 1 完歩で 2 回山になる。"""
    t = np.arange(int(seconds * FPS)) / FPS
    return np.abs(np.cos(2 * np.pi * cadence / 2 * t * 2)) + 0.05 * np.sin(2 * np.pi * 3.1 * t)


def test_step_freq_finds_fundamental_not_double_lag():
    for c in (0.75, 0.9, 1.1):
        got = F._step_freq(spread(c, 6.0), FPS)
        assert got is not None and abs(got - c) < 0.03, (c, got)


def test_step_freq_none_on_flat_or_short():
    assert F._step_freq(np.ones(100), FPS) is None
    assert F._step_freq(np.array([1.0]), FPS) is None


def test_fill_short_gaps_only():
    v = np.arange(30, dtype=float)
    v[5:9] = np.nan  # 4 コマ → 埋める
    v[15:25] = np.nan  # 10 コマ → 残す
    out = F._fill(v)
    assert not np.isnan(out[5:9]).any() and np.allclose(out[5:9], [5, 6, 7, 8])
    assert np.isnan(out[15:25]).all()


def test_near_people_counts_handler_not_spectators():
    cats = ["__background__", "person", "horse"]
    boxes = np.array([
        [100, 100, 500, 400],  # 馬(幅 400・高さ 300)
        [80, 150, 160, 410],  # 引く人: 足元が馬の脚の高さ、横に重なる
        [300, 0, 360, 180],  # 柵の向こうの観客: 足元が高い
        [900, 100, 950, 400],  # 離れた所の人
        [20, 20, 600, 420],  # 確からしさの低い馬(選ばない)
    ], dtype=float)
    labels = np.array([2, 1, 1, 1, 2])
    scores = np.array([0.99, 0.9, 0.9, 0.9, 0.3])
    horse, near = F.near_people(boxes, labels, scores, cats)
    assert horse == [100, 100, 500, 400]
    assert near == [[80, 150, 160, 410]]
    assert F.near_people(boxes[1:4], labels[1:4], scores[1:4], cats) == (None, [])


def test_near_people_v2_drops_double_box_tail_side_and_small():
    cats = ["__background__", "person", "horse"]
    boxes = np.array([
        [100, 100, 500, 400],  # 馬(頭は左)
        [80, 150, 160, 410],  # 頭の側の引く人
        [95, 200, 150, 405],  # 同じ人の二重の枠(大きい枠にほぼ収まる)
        [170, 160, 240, 405],  # 頭の側のもう 1 人(二人引き)
        [420, 150, 500, 410],  # 尻尾の側を歩く人(係員)
        [200, 300, 230, 395],  # 遠くの人(小さい)
    ], dtype=float)
    labels = np.array([2, 1, 1, 1, 1, 1])
    scores = np.full(6, 0.9)
    _, near = F.near_people(boxes, labels, scores, cats, head_left=True)
    assert near == [[80, 150, 160, 410], [170, 160, 240, 405]]
    _, near_r = F.near_people(boxes, labels, scores, cats, head_left=False)
    assert near_r == [[420, 150, 500, 410]]


def test_longest_run():
    assert F._longest_run([False, True, True, False, True, True, True]) == (4, 7)
    assert F._longest_run([False, False]) == (0, 0)
