"""model_v2 の学習・評価・採用判定 (reports/phase4_model_design.md 5〜7章)。

手順:
1. build_dataset(日付単位更新・障害除外・取消除外/中止は最下位扱い・ウォームアップ除外)
2. 開催日単位で 70/30 に分割(訓練/検証)。
3. 訓練期間を時系列4ブロックに分け、L2 をブロック1-3学習→ブロック4評価で選ぶ。
4. 拡張ウィンドウで OOF 予測(ブロック2〜4)を作る。
5. 確率補正(6.1節・必須A/B): τ はブロック4のOOFのみで推定 → λ2・λ3 は τ 適用後の全OOFで推定。
   A1 も同じ手順(β→τ→λ)で補正して公平に比較する。
6. 見送り分位点・ルール無効化(二項検定)を、補正後のOOFで決める(推定と検定でOOFが重なる点は制約)。
7. 最終モデル = 訓練期間全体で学習 + 補正。検証期間で比較し、採用条件①〜⑤を判定する。
   検証期間は既に2回評価に使っているため、結果は「暫定採用」とし、CONFIRM_FROM 以降の
   新しいレースを確認期間として固定する(必須C)。
"""

from __future__ import annotations

import logging
import math
import sqlite3

import numpy as np

from keiba_ai.backtest_bets import RaceCase, _evaluate, _quantile, bet_payout_units
from keiba_ai.betting import scores_to_win_probabilities
from keiba_ai.calibration import RaceSample, fit_beta
from keiba_ai.model_v2 import (
    FEATURE_NAMES,
    WARMUP_DAYS,
    ModelV2Artifact,
    RaceRow,
    build_dataset,
    fit_conditional_logit,
    race_logloss,
)
from keiba_ai.odds import now_jst_iso
from keiba_ai.probabilities import apply_temperature, compute_finish_probabilities, fit_place_lambdas, fit_temperature
from keiba_ai.recommend import RULE_ORDER, SKIP_QUANTILE, BettingRules, build_plan_a, confidence_score

logger = logging.getLogger(__name__)

L2_CANDIDATES = (0.001, 0.01, 0.1, 1.0)
RULE_MIN_COUNT = 100
RULE_P_VALUE = 0.05
ADOPT_MIN_LOGLOSS_GAIN = 0.03
CALIBRATION_RATIO_RANGE = (0.85, 1.15)  # 採用条件⑤: 実績÷予測
N_BLOCKS = 4
CONFIRM_FROM = "2026-10-03"  # 確認期間の開始(DB末尾 2026-09-27 より後。必須C)


def _split_dates(rows: list[RaceRow], fraction: float) -> tuple[list[RaceRow], list[RaceRow]]:
    dates = sorted({r.date for r in rows})
    cut = dates[max(1, int(len(dates) * fraction))]
    return [r for r in rows if r.date < cut], [r for r in rows if r.date >= cut]


def _blocks(rows: list[RaceRow], n: int) -> list[list[RaceRow]]:
    dates = sorted({r.date for r in rows})
    bounds = [dates[int(len(dates) * i / n)] for i in range(1, n)]
    out: list[list[RaceRow]] = [[] for _ in range(n)]
    for r in rows:
        out[sum(1 for b in bounds if r.date >= b)].append(r)
    return out


class _V2:
    def __init__(self, model):
        self.model = model

    def raw(self, row: RaceRow) -> dict[str, float]:
        return dict(zip(row.keys, self.model.win_probabilities(row.X).tolist()))


class _A1:
    def __init__(self, beta: float):
        self.beta = beta

    def raw(self, row: RaceRow) -> dict[str, float]:
        return scores_to_win_probabilities(dict(zip(row.keys, row.a1_scores)), beta=self.beta)


def _fit_a1(rows: list[RaceRow]) -> _A1:
    samples = [RaceSample(r.race_id, r.date, r.a1_scores, [1 if r.finish[k] == 1 else 0 for k in r.keys],
                          [1.0] * len(r.keys), [r.finish[k] for k in r.keys]) for r in rows]
    return _A1(fit_beta(samples))


def _winner(row: RaceRow) -> str:
    return next(k for k in row.keys if row.finish[k] == 1)


def _top3(row: RaceRow) -> list[str]:
    return sorted(row.keys, key=lambda k: row.finish[k])[:3]


def _to_case(row: RaceRow, payouts: dict) -> RaceCase:
    return RaceCase(
        race_id=row.race_id, date=row.date, head_count=len(row.keys), conditions=row.conditions,
        race_name=row.race_name, keys=row.keys, scores=[], horse_numbers=row.horse_numbers,
        finish=row.finish, win_odds=row.win_odds, no_history_share=row.no_history_share,
        payouts=payouts.get(row.race_id, {}),
    )


def _calibrate(oof_last_block: list[tuple[RaceRow, dict]], oof_all: list[tuple[RaceRow, dict]]) -> dict:
    tau = fit_temperature([(p, _winner(r)) for r, p in oof_last_block])
    tempered = [(r, apply_temperature(p, tau)) for r, p in oof_all]
    lam2, lam3 = fit_place_lambdas([(p, _top3(r)) for r, p in tempered])
    return {"tau": tau, "lam2": lam2, "lam3": lam3}


def _rules_from_oof(oof: list[tuple[RaceRow, dict]], payouts: dict, weights: str, train_period,
                    lam2: float = 1.0, lam3: float = 1.0) -> BettingRules:
    """補正後のOOF予測から見送り分位点とルール無効化を決める(訓練期間のみ、R1/R7)。"""
    from scipy.stats import binom

    fps = [(row, compute_finish_probabilities(probs, lam2, lam3)) for row, probs in oof]
    scores = [s for s in (confidence_score(fp) for _r, fp in fps) if s is not None]
    disabled: list[str] = []
    notes = []
    for rule in RULE_ORDER + ("default",):  # 判定順は固定。既定ワイドは報告のみ(無効化しない)
        n = hits = 0
        pred = 0.0
        for row, fp in fps:
            plan = build_plan_a(fp, disabled)
            if plan is None or plan.rule_key != rule:
                continue
            case = _to_case(row, payouts)
            n += 1
            hits += int(any(bet_payout_units(b, case) > 0 for b in plan.bets))
            pred += plan.hit_probability
        if n == 0:
            notes.append(f"ルール{rule}: OOF 0件")
            continue
        p_value = float(binom.cdf(hits, n, min(1.0, pred / n)))
        notes.append(f"ルール{rule}: OOF {n}件 的中{hits} 予測{pred:.1f} 実績÷予測={hits / pred:.2f} 片側p={p_value:.4f}")
        if rule != "default" and n >= RULE_MIN_COUNT and p_value < RULE_P_VALUE:
            disabled.append(rule)
    return BettingRules(
        skip_cutoff=_quantile(scores, SKIP_QUANTILE),
        grade_cutoffs=[_quantile(scores, q) for q in (0.8, 0.6, 0.4, 0.2)],
        train_period=train_period, fitted_at=now_jst_iso(), beta=None, weights=weights,
        disabled_rules=disabled,
        notes=["見送り・信頼度の分位点とルール無効化は、補正後の訓練期間OOF予測で決定(τ・λの推定と同じOOFを使用)。"] + notes,
    )


def _band_ratios(rows: list[RaceRow], probs_list: list[dict]) -> dict:
    bands = {"1-5": [0.0, 0], "5-20": [0.0, 0], "20+": [0.0, 0]}
    for row, probs in zip(rows, probs_list):
        if not all(row.win_odds[k] for k in row.keys):
            continue
        for k in row.keys:
            o = row.win_odds[k]
            b = "1-5" if o < 5 else ("5-20" if o < 20 else "20+")
            bands[b][0] += probs[k]
            bands[b][1] += int(row.finish[k] == 1)
    return {b: {"predicted": v[0], "wins": v[1], "ratio": (v[0] / v[1]) if v[1] else None} for b, v in bands.items()}


def _brier(rows: list[RaceRow], probs_list: list[dict], lam2: float, lam3: float) -> dict:
    tot = {"p1": 0.0, "p2": 0.0, "p3": 0.0}
    n = 0
    for row, probs in zip(rows, probs_list):
        fp = compute_finish_probabilities(probs, lam2, lam3)
        for k in row.keys:
            pos = row.finish[k]
            tot["p1"] += (fp.win[k] - (pos == 1)) ** 2
            tot["p2"] += (fp.top2[k] - (pos <= 2)) ** 2
            tot["p3"] += (fp.top3[k] - (pos <= 3)) ** 2
            n += 1
    return {k: v / n for k, v in tot.items()}


def _market_logloss(rows: list[RaceRow]) -> float | None:
    total, n = 0.0, 0
    for r in rows:
        if not all(r.win_odds[k] for k in r.keys):
            continue
        inv = {k: 1.0 / r.win_odds[k] for k in r.keys}
        s = sum(inv.values())
        total -= math.log(inv[_winner(r)] / s)
        n += 1
    return total / n if n else None


def _monotonic(grades: dict) -> bool:
    rates = [grades[g]["hit_rate"] for g in ("S", "A", "B", "C", "D") if grades[g]["hit_rate"] is not None]
    return all(a >= b for a, b in zip(rates, rates[1:]))


def calibration_ratio(stats: dict) -> dict:
    """実績÷予測 と 95%信頼区間(的中率の正規近似)。"""
    n, hit, pred = stats["races"], stats["hit_rate"], stats["mean_predicted_hit"]
    if not n or hit is None or not pred:
        return {"n": n, "ratio": None, "ci95": None}
    se = math.sqrt(max(hit * (1 - hit), 1e-12) / n)
    return {"n": n, "ratio": hit / pred, "ci95": ((hit - 1.96 * se) / pred, (hit + 1.96 * se) / pred)}


def train_and_evaluate(conn: sqlite3.Connection, score_a1, train_fraction: float = 0.7,
                       stage_weights: tuple[float, float, float] = (1.0, 0.0, 0.0), rows=None):
    rows = rows if rows is not None else build_dataset(conn, score_a1)
    train, test = _split_dates(rows, train_fraction)
    blocks = _blocks(train, N_BLOCKS)
    logger.info("model_v2: 全%dR / 訓練%dR / 検証%dR / ブロック%s", len(rows), len(train), len(test), [len(b) for b in blocks])
    payouts: dict = {}
    for race_id, bet_type, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
        payouts.setdefault(race_id, {})[(bet_type, comb)] = yen

    inner_train = [r for b in blocks[:-1] for r in b]
    l2_scores = {}
    for l2 in L2_CANDIDATES:
        m = fit_conditional_logit(inner_train, l2, FEATURE_NAMES, stage_weights)
        l2_scores[l2] = race_logloss([m.win_probabilities(r.X) for r in blocks[-1]], blocks[-1])
    best_l2 = min(l2_scores, key=l2_scores.get)
    logger.info("L2選択: %s → %s", l2_scores, best_l2)

    oof = {"v2": [], "a1": []}
    oof_by_block = {"v2": {}, "a1": {}}
    for k in range(1, N_BLOCKS):
        past = [r for b in blocks[:k] for r in b]
        models = {"v2": _V2(fit_conditional_logit(past, best_l2, FEATURE_NAMES, stage_weights)), "a1": _fit_a1(past)}
        for name, model in models.items():
            preds = [(r, model.raw(r)) for r in blocks[k]]
            oof[name].extend(preds)
            oof_by_block[name][k] = preds
    calib = {name: _calibrate(oof_by_block[name][N_BLOCKS - 1], oof[name]) for name in oof}
    tau_by_block = {name: {k: fit_temperature([(p, _winner(r)) for r, p in preds]) for k, preds in oof_by_block[name].items()}
                    for name in oof}
    logger.info("補正: %s / ブロック別τ(参考) %s", calib, tau_by_block)

    def calibrated(name, probs):
        return apply_temperature(probs, calib[name]["tau"])

    train_period = (train[0].date, train[-1].date)
    rules = {
        name: _rules_from_oof([(r, calibrated(name, p)) for r, p in oof[name]], payouts,
                              "v2" if name == "v2" else "general", train_period,
                              calib[name]["lam2"], calib[name]["lam3"])
        for name in oof
    }

    final = {"v2": _V2(fit_conditional_logit(train, best_l2, FEATURE_NAMES, stage_weights)), "a1": _fit_a1(train)}
    rules["a1"].beta = final["a1"].beta
    metrics: dict = {"l2_selection": {str(k): v for k, v in l2_scores.items()}, "best_l2": best_l2,
                     "stage_weights": stage_weights, "feature_count": len(FEATURE_NAMES),
                     "calibration": calib, "tau_by_block(参考)": tau_by_block,
                     "market_logloss_test": _market_logloss(test),
                     "uniform_logloss_test": sum(math.log(len(r.keys)) for r in test) / len(test)}
    for name, model in final.items():
        lam2, lam3 = calib[name]["lam2"], calib[name]["lam3"]
        probs_list = [calibrated(name, model.raw(r)) for r in test]
        by_id = {r.race_id: p for r, p in zip(test, probs_list)}
        bets = _evaluate([_to_case(r, payouts) for r in test], 0.0, rules[name],
                         prob_fn=lambda c, by_id=by_id: by_id[c.race_id], lam2=lam2, lam3=lam3)
        metrics[name] = {
            "logloss_test": race_logloss([np.array([p[k] for k in r.keys]) for r, p in zip(test, probs_list)], test),
            "bands_test": _band_ratios(test, probs_list),
            "brier_test": _brier(test, probs_list, lam2, lam3),
            "bets_test": bets,
            "calibration_ratio_A_all(実績÷予測)": calibration_ratio(bets["A_all"]),
            "calibration_ratio_best1(実績÷予測)": calibration_ratio(bets["A_最有力1点(全レース)"]),
        }
    v2m, a1m = metrics["v2"], metrics["a1"]

    def r20(m):
        ratio = m["bands_test"]["20+"]["ratio"]
        return ratio if ratio is not None else float("inf")

    ratio5 = v2m["calibration_ratio_A_all(実績÷予測)"]["ratio"]
    checks = {
        "①logloss_gain_ge_0.03": a1m["logloss_test"] - v2m["logloss_test"] >= ADOPT_MIN_LOGLOSS_GAIN,
        "②band20_closer_to_1": abs(r20(v2m) - 1) < abs(r20(a1m) - 1),
        "③best1_hit_ge_a1": v2m["bets_test"]["A_最有力1点(全レース)"]["hit_rate"] >= a1m["bets_test"]["A_最有力1点(全レース)"]["hit_rate"],
        "④grades_monotonic": _monotonic(v2m["bets_test"]["A_by_grade"]),
        "⑤calibration_ratio_0.85_1.15(暫定)": ratio5 is not None and CALIBRATION_RATIO_RANGE[0] <= ratio5 <= CALIBRATION_RATIO_RANGE[1],
    }
    adopted = all(checks.values())
    metrics["v2_coefficients(標準化後)"] = dict(sorted(zip(FEATURE_NAMES, final["v2"].model.coef), key=lambda kv: -abs(kv[1])))
    artifact = ModelV2Artifact(
        model=dict(final["v2"].model.__dict__), adopted=adopted, train_period=train_period,
        test_period=(test[0].date, test[-1].date), fitted_at=now_jst_iso(), metrics=metrics,
        adoption_checks=checks, calibration=calib["v2"], confirm_from=CONFIRM_FROM, provisional=True,
        notes=[
            f"DB開始後{WARMUP_DAYS}日はウォームアップとして学習・評価から除外。障害レース除外。取消は頭数から除外、競走中止は最下位扱い。",
            "履歴は日付単位で更新(同日リークなし)。今回レースのオッズは入力していない。期待値は使わない。",
            "検証期間は、補正なし版(初回)と補正あり版(本版)の2回評価に使用した。⑤は初回の結果を見た後に追加した条件のため、"
            f"採用は暫定。{CONFIRM_FROM}以降の新しいレースを確認期間として固定し、⑤の本判定はそこで行う。",
        ],
    )
    return artifact, rules, metrics
