"""馬場差補正タイム指数の効果判定 (reports/phase5_speed_figure_design.md 5・7章)。

検証期間は使わない(既に2回使用済みのため)。訓練期間を時系列4ブロックに分け、拡張ウィンドウの
OOF(ブロック2〜4)で「v2(既存特徴量)」と「v2+指数」を比較する。

採用条件(事前固定): ①OOF log loss 改善 ≥ 0.005 ②ブロック2〜4の改善がすべて正
③レース単位ブートストラップ(1000回)の改善95%CI下限 > 0 ④指数の係数が正(fig_best3 または fig_mean3)
"""

from __future__ import annotations

import dataclasses
import math
import sqlite3

import numpy as np

from keiba_ai.model_v2 import BASE_FEATURE_NAMES, build_dataset, fit_conditional_logit
from keiba_ai.model_v2 import FIG_FEATURE_NAMES as FEATURE_NAMES  # 指数の判定は展開特徴量なしで比較
from keiba_ai.train_v2 import N_BLOCKS, _blocks, _split_dates

L2 = 0.01  # フェーズ4で選択済みの値を固定(追加のチューニングはしない)
MIN_GAIN = 0.005
N_BOOTSTRAP = 1000


def _race_losses(model, rows) -> np.ndarray:
    out = []
    for r in rows:
        p = model.win_probabilities(r.X)
        w = r.keys.index(next(k for k in r.keys if r.finish[k] == 1))
        out.append(-math.log(max(float(p[w]), 1e-12)))
    return np.array(out)


def _top3_brier(model, rows) -> float:
    from keiba_ai.probabilities import compute_finish_probabilities

    total, n = 0.0, 0
    for r in rows:
        fp = compute_finish_probabilities(dict(zip(r.keys, model.win_probabilities(r.X).tolist())))
        for k in r.keys:
            total += (fp.top3[k] - (r.finish[k] <= 3)) ** 2
            n += 1
    return total / n


def evaluate_speed_figure(conn: sqlite3.Connection, score_a1, seed: int = 0) -> dict:
    rows = build_dataset(conn, score_a1)
    train, _test = _split_dates(rows, 0.7)  # 検証期間は使わない
    base_idx = [FEATURE_NAMES.index(n) for n in BASE_FEATURE_NAMES]
    fig_idx = list(range(len(FEATURE_NAMES)))  # データセットの列は全特徴量。指数ありモデルは展開特徴量を除いた列だけ使う
    train = [dataclasses.replace(r, X=r.X[:, fig_idx]) for r in train]

    def sliced(rs):
        return [dataclasses.replace(r, X=r.X[:, base_idx]) for r in rs]

    blocks = _blocks(train, N_BLOCKS)
    per_block = {}
    diffs = []
    brier = {"base": [], "fig": []}
    for k in range(1, N_BLOCKS):
        past = [r for b in blocks[:k] for r in b]
        base = fit_conditional_logit(sliced(past), L2, BASE_FEATURE_NAMES)
        fig = fit_conditional_logit(past, L2, FEATURE_NAMES)
        lb = _race_losses(base, sliced(blocks[k]))
        lf = _race_losses(fig, blocks[k])
        per_block[k + 1] = {"races": len(blocks[k]), "base": float(lb.mean()), "fig": float(lf.mean()),
                            "gain": float(lb.mean() - lf.mean())}
        diffs.append(lb - lf)
        brier["base"].append(_top3_brier(base, sliced(blocks[k])))
        brier["fig"].append(_top3_brier(fig, blocks[k]))
    d = np.concatenate(diffs)
    rng = np.random.default_rng(seed)
    boots = np.array([d[rng.integers(0, len(d), len(d))].mean() for _ in range(N_BOOTSTRAP)])
    ci = (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5)))

    final = fit_conditional_logit(train, L2, FEATURE_NAMES)
    coef = dict(zip(FEATURE_NAMES, final.coef))

    # 既存 time_index との相関・指数の分布(訓練期間、指数あり馬のみ)
    fi = FEATURE_NAMES.index
    pts = np.vstack([r.X for r in train])
    has = pts[:, fi("fig_missing")] == 0
    corr = float(np.corrcoef(pts[has, fi("fig_mean3")], pts[has, fi("time_index")])[0, 1]) if has.sum() > 2 else None
    raw_q = np.percentile(pts[has, fi("fig_last")], [1, 50, 99]).tolist() if has.any() else None

    checks = {
        "①gain_ge_0.005": float(d.mean()) >= MIN_GAIN,
        "②all_blocks_positive": all(v["gain"] > 0 for v in per_block.values()),
        "③bootstrap_ci_lower_gt_0": ci[0] > 0,
        "④fig_coef_positive": coef["fig_best3"] > 0 or coef["fig_mean3"] > 0,
    }
    return {
        "train_period": (train[0].date, train[-1].date),
        "oof_races": int(len(d)),
        "oof_logloss_gain": float(d.mean()),
        "bootstrap_ci95": ci,
        "per_block": per_block,
        "top3_brier_oof": {k: float(np.mean(v)) for k, v in brier.items()},
        "fig_coefficients": {n: coef[n] for n in ("fig_last", "fig_best3", "fig_mean3", "fig_missing")},
        "corr_fig_mean3_vs_time_index": corr,
        "fig_last_soft_clipped_quantiles_1_50_99": raw_q,
        "fig_coverage_share": float(has.mean()),
        "checks": checks,
        "adopted": all(checks.values()),
    }
