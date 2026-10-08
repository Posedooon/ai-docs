"""隊列予想の精度と、展開特徴量の効果の判定 (reports/phase7_pace_design.md 5章・8章)。

検証期間は使わない。
1) 隊列予想の精度(訓練期間、ウォームアップ除外): 予想3角/4角位置と実際の Spearman 相関、先頭的中率、
   平均絶対誤差。比較: 補正なし(履歴の平均のみ)、前走の位置。予想ペースと実際のペースの相関・3区分一致率。
2) 展開特徴量の効果: 訓練期間の OOF(ブロック2〜4)で「v2+指数」と「v2+指数+展開」を比較。
   採用条件(事前固定): ①log loss 改善 ≥ 0.005 ②全ブロック正 ③ブートストラップ95%CI下限 > 0
   ④3着内 Brier が悪化しない。6特徴量はまとめて1回だけ判定する。
"""

from __future__ import annotations

import dataclasses
import math
import sqlite3
from datetime import date as _date

import numpy as np

from keiba_ai import storage
from keiba_ai.eval_ranking import _per_race_metrics
from keiba_ai.model_v2 import (
    FEATURE_NAMES,
    FIG_FEATURE_NAMES,
    WARMUP_DAYS,
    HorseHistoryV2,
    _races_by_date,
    build_dataset,
    fit_conditional_logit,
    is_jump_race,
    split_runners,
)
from keiba_ai.pace import corner_positions
from keiba_ai.train_v2 import N_BLOCKS, _blocks, _split_dates

L2 = 0.01
STAGE_WEIGHTS = (1.0, 0.5, 0.25)  # ★2 で選ばれた重み
MIN_GAIN = 0.005
N_BOOTSTRAP = 1000


def _spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra = np.argsort(np.argsort(a)).astype(float)
    rb = np.argsort(np.argsort(b)).astype(float)
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def position_accuracy(conn: sqlite3.Connection, until: str | None = None) -> dict:
    """予想した隊列と実際の通過順位の一致度(訓練期間のみ。until 以降は見ない)。"""
    history = HorseHistoryV2()
    dated = _races_by_date(conn)
    start = _date.fromisoformat(dated[0][0])
    acc = {k: {"rho3": [], "rho4": [], "lead": [], "mae3": []} for k in ("adjusted", "plain", "last_run")}
    pace_pairs = []
    for d, race_ids in dated:
        if until and d >= until:
            break
        loaded = []
        for rid in race_ids:
            race = storage.get_race(conn, rid) or {}
            entries = storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((race, entries, keys))
        if (_date.fromisoformat(d) - start).days >= WARMUP_DAYS:
            for race, entries, keys in loaded:
                if is_jump_race(race.get("conditions")):
                    continue
                runners, _ = split_runners(entries)
                rkeys = [k for k, e in zip(keys, entries) if e in runners]
                n = len(runners)
                actual = [corner_positions(e.get("passing_order"), n) for e in runners]
                idx = [i for i, (p3, _p4) in enumerate(actual) if p3 is not None]
                if len(idx) < 5:
                    continue
                runs_list = [list(history.runs.get(k, [])) for k in rkeys]
                exp = history.pace.expectations(race, runners, runs_list)
                plain = [((sum(r.pos3 for r in rl[-5:] if r.pos3 is not None) + 0.5)
                          / (sum(1 for r in rl[-5:] if r.pos3 is not None) + 1)) for rl in runs_list]
                last = [next((r.pos3 for r in reversed(rl) if r.pos3 is not None), 0.5) for rl in runs_list]
                a3 = [actual[i][0] for i in idx]
                a4 = [actual[i][1] for i in idx]
                for name, pred3, pred4 in (("adjusted", exp.adj_pos3, exp.exp_pos4), ("plain", plain, exp.exp_pos4),
                                           ("last_run", last, exp.exp_pos4)):
                    p3 = [pred3[i] for i in idx]
                    rho3 = _spearman(p3, a3)
                    if rho3 is not None:
                        acc[name]["rho3"].append(rho3)
                    rho4 = _spearman([pred4[i] for i in idx], a4)
                    if rho4 is not None:
                        acc[name]["rho4"].append(rho4)
                    top = min(range(len(p3)), key=lambda j: p3[j])
                    acc[name]["lead"].append(1.0 if a3[top] == min(a3) else 0.0)
                    acc[name]["mae3"].append(float(np.mean([abs(x - y) for x, y in zip(p3, a3)])))
                _raw, actual_z = history.pace.race_pace_z(race, runners)
                if actual_z is not None and history.pace.pressure_stats[0] >= 30:
                    pace_pairs.append((history.pace.pressure_z(exp.pressure), actual_z))
        history.update_day(loaded)
    out = {name: {k: (float(np.mean(v)) if v else None) for k, v in m.items()} | {"races": len(m["lead"])}
           for name, m in acc.items()}
    if pace_pairs:
        pz, az = np.array(pace_pairs).T
        cls = lambda x: np.digitize(x, np.quantile(x, [1 / 3, 2 / 3]))  # noqa: E731
        out["pace"] = {"races": len(pace_pairs), "corr_pred_vs_actual": float(np.corrcoef(pz, az)[0, 1]),
                       "three_class_agreement": float(np.mean(cls(pz) == cls(az)))}
    return out


def evaluate_pace_features(conn: sqlite3.Connection, score_a1, rows=None, seed: int = 0) -> dict:
    rows = rows if rows is not None else build_dataset(conn, score_a1)
    train, _test = _split_dates(rows, 0.7)  # 検証期間は使わない
    base_idx = [FEATURE_NAMES.index(n) for n in FIG_FEATURE_NAMES]

    def sliced(rs):
        return [dataclasses.replace(r, X=r.X[:, base_idx]) for r in rs]

    blocks = _blocks(train, N_BLOCKS)
    per_block, win_diffs, brier_base, brier_pace = {}, [], [], []
    for k in range(1, N_BLOCKS):
        past = [r for b in blocks[:k] for r in b]
        base = fit_conditional_logit(sliced(past), L2, FIG_FEATURE_NAMES, STAGE_WEIGHTS)
        pace = fit_conditional_logit(past, L2, FEATURE_NAMES, STAGE_WEIGHTS)
        mb = _per_race_metrics(base, sliced(blocks[k]))
        mp = _per_race_metrics(pace, blocks[k])
        per_block[k + 1] = {"races": len(blocks[k]), "win_logloss_gain": float(mb[:, 0].mean() - mp[:, 0].mean()),
                            "top3_brier_gain": float(mb[:, 1].mean() - mp[:, 1].mean())}
        win_diffs.append(mb[:, 0] - mp[:, 0])
        brier_base.append(mb[:, 1])
        brier_pace.append(mp[:, 1])
    d = np.concatenate(win_diffs)
    rng = np.random.default_rng(seed)
    boots = np.array([d[rng.integers(0, len(d), len(d))].mean() for _ in range(N_BOOTSTRAP)])
    ci = (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5)))
    b_base, b_pace = float(np.concatenate(brier_base).mean()), float(np.concatenate(brier_pace).mean())
    final = fit_conditional_logit(train, L2, FEATURE_NAMES, STAGE_WEIGHTS)
    checks = {
        "①gain_ge_0.005": float(d.mean()) >= MIN_GAIN,
        "②all_blocks_positive": all(v["win_logloss_gain"] > 0 for v in per_block.values()),
        "③bootstrap_ci_lower_gt_0": ci[0] > 0,
        "④top3_brier_not_worse": b_pace <= b_base,
    }
    return {
        "train_period": (train[0].date, train[-1].date),
        "oof_races": int(len(d)),
        "win_logloss_gain": float(d.mean()),
        "bootstrap_ci95": ci,
        "top3_brier": {"base": b_base, "pace": b_pace},
        "per_block": per_block,
        "pace_coefficients(参考・個別解釈しない)": {n: c for n, c in zip(FEATURE_NAMES, final.coef) if n in
                                               ("pos3_pred", "pos4_pred", "pace_x_pos", "lone_speed", "course_style_adv", "style_fit")},
        "checks": checks,
        "adopted": all(checks.values()),
    }


def until_date_for_training(rows) -> str:
    dates = sorted({r.date for r in rows})
    return dates[max(1, int(len(dates) * 0.7))]


__all__ = ["position_accuracy", "evaluate_pace_features", "until_date_for_training", "math"]
