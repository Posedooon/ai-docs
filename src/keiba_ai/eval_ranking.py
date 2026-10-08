"""★2 着順全体(Plackett-Luce 上位3着)の効果判定 (reports/phase6_design.md ★2・7章-5)。

検証期間は使わない。訓練期間を時系列4ブロックに分け:
- 重みの選択: ブロック1〜3で学習 → ブロック4の「3着内 log loss」最小の候補(候補は固定の3つ)
- 比較: ブロック2〜4の OOF(拡張ウィンドウ)で、(1,0,0) と選ばれた重みを比べる
  (ブロック4は選択と比較の両方に使っている。開示事項)
採用条件(事前固定、phase6 設計): 3着内 Brier が改善し、勝率 log loss の悪化が 0.005 以内。
ブートストラップ 95%CI とブロック別の符号を併記する。
"""

from __future__ import annotations

import math
import sqlite3

import numpy as np

from keiba_ai.model_v2 import FEATURE_NAMES, build_dataset, fit_conditional_logit
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.train_v2 import N_BLOCKS, _blocks, _split_dates

L2 = 0.01
CANDIDATES: tuple[tuple[float, float, float], ...] = ((1.0, 0.0, 0.0), (1.0, 0.5, 0.25), (1.0, 1.0, 1.0))
MAX_WIN_LOGLOSS_WORSEN = 0.005
N_BOOTSTRAP = 1000


def _per_race_metrics(model, rows):
    """レースごとの (勝率 log loss, 3着内 Brier 合計/頭数, 3着内 log loss/頭数)。"""
    out = []
    for r in rows:
        p = model.win_probabilities(r.X)
        probs = dict(zip(r.keys, p.tolist()))
        w = r.keys.index(next(k for k in r.keys if r.finish[k] == 1))
        fp = compute_finish_probabilities(probs)
        brier = ce = 0.0
        for k in r.keys:
            y = 1.0 if r.finish[k] <= 3 else 0.0
            q = min(max(fp.top3[k], 1e-12), 1 - 1e-12)
            brier += (q - y) ** 2
            ce -= y * math.log(q) + (1 - y) * math.log(1 - q)
        out.append((-math.log(max(float(p[w]), 1e-12)), brier / len(r.keys), ce / len(r.keys)))
    return np.array(out)


def evaluate_ranking(conn: sqlite3.Connection, score_a1, rows=None, seed: int = 0) -> dict:
    rows = rows if rows is not None else build_dataset(conn, score_a1)
    train, _test = _split_dates(rows, 0.7)  # 検証期間は使わない
    blocks = _blocks(train, N_BLOCKS)
    inner = [r for b in blocks[:-1] for r in b]
    selection = {}
    for cand in CANDIDATES:
        m = fit_conditional_logit(inner, L2, FEATURE_NAMES, cand)
        selection[str(cand)] = float(_per_race_metrics(m, blocks[-1])[:, 2].mean())
    best = min(CANDIDATES, key=lambda c: selection[str(c)])

    base_m, best_m, per_block = [], [], {}
    for k in range(1, N_BLOCKS):
        past = [r for b in blocks[:k] for r in b]
        mb = _per_race_metrics(fit_conditional_logit(past, L2, FEATURE_NAMES, CANDIDATES[0]), blocks[k])
        mr = _per_race_metrics(fit_conditional_logit(past, L2, FEATURE_NAMES, best), blocks[k])
        base_m.append(mb)
        best_m.append(mr)
        per_block[k + 1] = {
            "races": len(blocks[k]),
            "win_logloss_change": float(mr[:, 0].mean() - mb[:, 0].mean()),
            "top3_brier_gain": float(mb[:, 1].mean() - mr[:, 1].mean()),
        }
    mb = np.vstack(base_m)
    mr = np.vstack(best_m)
    gain = mb[:, 1] - mr[:, 1]
    rng = np.random.default_rng(seed)
    boots = np.array([gain[rng.integers(0, len(gain), len(gain))].mean() for _ in range(N_BOOTSTRAP)])
    win_change = float(mr[:, 0].mean() - mb[:, 0].mean())
    checks = {
        "①top3_brier_improves": float(gain.mean()) > 0,
        "②win_logloss_worsen_le_0.005": win_change <= MAX_WIN_LOGLOSS_WORSEN,
    }
    return {
        "train_period": (train[0].date, train[-1].date),
        "selection_block4_top3_logloss": selection,
        "selected_weights": best,
        "oof_races": int(len(gain)),
        "top3_brier": {"base": float(mb[:, 1].mean()), "selected": float(mr[:, 1].mean())},
        "top3_logloss": {"base": float(mb[:, 2].mean()), "selected": float(mr[:, 2].mean())},
        "win_logloss": {"base": float(mb[:, 0].mean()), "selected": float(mr[:, 0].mean()), "change": win_change},
        "top3_brier_gain_ci95": (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))),
        "per_block": per_block,
        "checks": checks,
        "adopted": best != CANDIDATES[0] and all(checks.values()),
        "note": "ブロック4は重みの選択と比較の両方に使用(開示)。",
    }
