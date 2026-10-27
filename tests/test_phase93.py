"""phase93 地方の連番の補正のテスト。"""

import json

import numpy as np

from keiba_ai import nar_display as nd
from keiba_ai.probabilities import compute_finish_probabilities


def _fp():
    win = {"1": 0.3, "2": 0.25, "4": 0.2, "7": 0.15, "9": 0.1}  # 3・5・6・8 は取消 → 出走の順で 2-4・4-7・7-9 も隣
    return compute_finish_probabilities(win, 0.9, 0.85)


def test_apply_adjacent_keeps_win_and_raises_adjacent_pairs():
    fp = _fp()
    adj = nd.apply_adjacent(fp, 1.10)
    assert np.allclose(adj.triple.sum(axis=(1, 2)), fp.triple.sum(axis=(1, 2)))  # 勝率は変えない
    assert np.allclose(adj.pair, adj.triple.sum(axis=2)) and abs(adj.triple.sum() - 1) < 1e-9
    i, j, k = fp.index("1"), fp.index("2"), fp.index("9")
    q = lambda f, a, b: f.pair[a, b] + f.pair[b, a]  # noqa: E731 馬連
    assert q(adj, i, j) > q(fp, i, j)  # 1-2 は隣
    assert q(adj, i, k) < q(fp, i, k)  # 1-9 は隣でない(相対的に下がる)
    assert adj.top3 == fp.top3 and adj.win == fp.win


def test_plan_trial_window(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"versions": [{"from": "2026-10-24", "to": "2026-10-28", "disabled_rules": ["exacta"]}]}), encoding="utf-8")
    assert nd.load_plan_trial("2026-10-23", p) == () and nd.load_plan_trial("2026-10-24", p) == ("exacta",)
    assert nd.load_plan_trial("2026-10-28", p) == ("exacta",) and nd.load_plan_trial("2026-10-29", p) == ()


def test_no_factor_is_identity(tmp_path):
    fp = _fp()
    assert nd.apply_adjacent(fp, None) is fp
    p = tmp_path / "a.json"
    p.write_text(json.dumps({"versions": [{"from": "2026-10-24", "factor": 1.1}]}), encoding="utf-8")
    assert nd.load_adjacent_factor("2026-10-23", p) is None and nd.load_adjacent_factor("2026-10-24", p) == 1.1


def test_factor_one_means_no_adjustment(tmp_path):
    """2026-10-29 から外す版(倍率 1.0)は None = 補正なし。前の日は 1.10 のまま(記録の評価し直し用)。"""
    p = tmp_path / "a.json"
    p.write_text(json.dumps({"versions": [{"from": "2026-10-24", "factor": 1.1}, {"from": "2026-10-29", "factor": 1.0}]}), encoding="utf-8")
    assert nd.load_adjacent_factor("2026-10-28", p) == 1.1 and nd.load_adjacent_factor("2026-10-29", p) is None
    assert nd.load_adjacent_factor("2026-10-29") is None and nd.load_adjacent_factor("2026-10-28") == 1.1
