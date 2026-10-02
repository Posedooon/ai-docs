"""★1 データ拡充の効果の切り出し (reports/phase6_design.md 検証計画1・7章-4)。

同じ対象レース(元の4場: 東京05・中山06・京都08・阪神09)の訓練期間 OOF で3条件を比べる:
- A 拡充前: 拡充前DB(バックアップ)で特徴量を作り、4場のレースで学習
- B 履歴のみ拡充: 拡充後DBで特徴量を作る(他場の出走歴が履歴に入る)が、学習は4場のレースのみ
- C 学習も拡充: 拡充後DBで特徴量を作り、全場のレースで学習
ブロック境界と訓練/検証の境界は、拡充前データの日付から決めた同じ日付を全条件で使う(検証期間は使わない)。
採用条件(事前固定、設計): 3着内 Brier が改善し、勝率 log loss の悪化が 0.005 以内。CI とブロック別符号を併記。
"""

from __future__ import annotations

import sqlite3

import numpy as np

from keiba_ai.eval_ranking import _per_race_metrics
from keiba_ai.model_v2 import FEATURE_NAMES, build_dataset, fit_conditional_logit

ORIGINAL_TRACKS = frozenset({"05", "06", "08", "09"})
L2 = 0.01
N_BLOCKS = 4
N_BOOTSTRAP = 1000


def _track(race_id: str) -> str:
    return race_id[4:6]


def evaluate_expansion(conn_before: sqlite3.Connection, conn_after: sqlite3.Connection, score_a1,
                       stage_weights=(1.0, 0.5, 0.25), seed: int = 0) -> dict:
    rows_a = build_dataset(conn_before, score_a1)
    rows_after = build_dataset(conn_after, score_a1)
    dates_a = sorted({r.date for r in rows_a})
    test_cut = dates_a[max(1, int(len(dates_a) * 0.7))]  # 拡充前と同じ訓練/検証の境界
    train_dates = [d for d in dates_a if d < test_cut]
    bounds = [train_dates[int(len(train_dates) * i / N_BLOCKS)] for i in range(1, N_BLOCKS)]

    def block_of(d: str) -> int:
        return sum(1 for b in bounds if d >= b)

    def train_only(rows):
        return [r for r in rows if r.date < test_cut]

    conds = {
        "A_拡充前": (train_only(rows_a), train_only(rows_a)),
        "B_履歴のみ拡充": (train_only([r for r in rows_after if _track(r.race_id) in ORIGINAL_TRACKS]),
                      train_only([r for r in rows_after if _track(r.race_id) in ORIGINAL_TRACKS])),
        "C_学習も拡充": (train_only(rows_after), train_only([r for r in rows_after if _track(r.race_id) in ORIGINAL_TRACKS])),
    }
    # 3条件で共通に評価できる対象レース(元4場、ブロック2〜4)
    common = None
    for _fit_rows, eval_rows in conds.values():
        ids = {r.race_id for r in eval_rows if block_of(r.date) >= 1}
        common = ids if common is None else common & ids

    metrics: dict = {}
    per_block: dict = {}
    for name, (fit_rows, eval_rows) in conds.items():
        by_id = {}
        per_block[name] = {}
        for k in range(1, N_BLOCKS):
            past = [r for r in fit_rows if block_of(r.date) < k]
            target = [r for r in eval_rows if block_of(r.date) == k and r.race_id in common]
            model = fit_conditional_logit(past, L2, FEATURE_NAMES, stage_weights)
            m = _per_race_metrics(model, target)
            per_block[name][k + 1] = {"races": len(target), "win_logloss": float(m[:, 0].mean()),
                                      "top3_brier": float(m[:, 1].mean())}
            by_id.update({r.race_id: row for r, row in zip(target, m)})
        metrics[name] = by_id

    ids = sorted(common)
    arr = {name: np.array([metrics[name][i] for i in ids]) for name in conds}
    rng = np.random.default_rng(seed)
    summary = {}
    for name in ("B_履歴のみ拡充", "C_学習も拡充"):
        gain = arr["A_拡充前"][:, 1] - arr[name][:, 1]
        boots = np.array([gain[rng.integers(0, len(gain), len(gain))].mean() for _ in range(N_BOOTSTRAP)])
        win_change = float(arr[name][:, 0].mean() - arr["A_拡充前"][:, 0].mean())
        block_gain = {k: per_block["A_拡充前"][k]["top3_brier"] - per_block[name][k]["top3_brier"] for k in per_block[name]}
        summary[name] = {
            "top3_brier_gain": float(gain.mean()),
            "top3_brier_gain_ci95": (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))),
            "win_logloss_change": win_change,
            "block_top3_brier_gain": block_gain,
            "adopted": float(gain.mean()) > 0 and win_change <= 0.005,
        }
    return {
        "common_races": len(ids),
        "test_cut(この日以降は使っていない)": test_cut,
        "means": {name: {"win_logloss": float(a[:, 0].mean()), "top3_brier": float(a[:, 1].mean())} for name, a in arr.items()},
        "per_block": per_block,
        "summary": summary,
        "rows": {"before": len(rows_a), "after": len(rows_after)},
    }
