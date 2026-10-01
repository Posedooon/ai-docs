"""勝率の校正(softmaxの温度β推定)と、EV表示可否のゲート判定。

設計: reports/phase2_design.md 3.7節・7-3節(v1.1)。

背景(reports/phase1_analysis.md R4): 候補A1のスコアは0〜1程度の幅しかなく、
温度1のsoftmaxでは17頭立てで勝率が4〜7%に圧縮され、EV(確率×オッズ)が
人気薄ほど大きくなる構造的な歪みがあった。

手順:
1. optimize.build_training_rows()(walk-forward、特徴量はそのレースより前の
   蓄積のみ)でレース単位のスコアを作る。
2. 開催日単位で時系列分割し(前 train_fraction を訓練)、訓練期間のみで
   条件付きロジット(レース内softmax)の対数尤度を最大化する β を推定する。
3. 検証期間で、モデルと市場(確定単勝オッズの逆数の正規化)の log loss、
   オッズ帯別の「予測勝率合計 ÷ 実勝利数」を算出し、事前に固定した閾値で
   ゲートを判定する。

**注意**: 市場確率は確定オッズ(レース後に確定)から作るため、比較は検証専用。
発走前の推論には使わない。また確定オッズで評価した結果は、発走前オッズで
運用する場合より楽観的になりうる(train/serve skew)。
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from keiba_ai.odds import now_jst_iso

# --- ゲートの閾値(実装前に固定、reports/phase2_design.md 7-3) -----------------
MAX_LOGLOSS_GAP_VS_MARKET = 0.05  # 1レースあたり平均 −ln p(勝ち馬) の差(モデル−市場)
BAND_RATIO_MIN = 0.8
BAND_RATIO_MAX = 1.25
MIN_WINNERS_PER_BAND = 100
# オッズ帯: [下限, 上限)。境界ちょうどは上の帯に入る。
ODDS_BANDS: tuple[tuple[str, float, float], ...] = (
    ("1-5", 1.0, 5.0),
    ("5-20", 5.0, 20.0),
    ("20+", 20.0, math.inf),
)

DEFAULT_CALIBRATION_PATH = Path(__file__).resolve().parents[2] / "config" / "calibration.json"


@dataclass
class RaceSample:
    race_id: str
    date: str
    scores: list[float]
    labels: list[int]
    win_odds: list[float]
    finish_positions: list[int | None]


@dataclass
class CalibrationResult:
    model_key: str
    beta: float
    gate_passed: bool
    place_gate_passed: bool
    train_period: tuple[str, str] | None
    test_period: tuple[str, str] | None
    n_train_races: int
    n_test_races: int
    fitted_at: str
    metrics: dict = field(default_factory=dict)
    gate_details: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def model_key_for(model: str, weights: str) -> str:
    return f"{model}:{weights}"


def build_race_samples(rows, score_fn: Callable[[dict], float]) -> list[RaceSample]:
    """TrainingRowをレース単位にまとめ、ゲート評価に使えるレースのみ残す。

    除外: 日付不明 / 全馬の確定単勝オッズがそろわない(欠損・0以下) /
    勝ち馬がちょうど1頭でない(同着等)。取消馬のいるレースは
    build_training_rows の段階で除外済み。
    """
    races: dict[str, list] = {}
    for row in rows:
        races.setdefault(row.race_id, []).append(row)

    samples: list[RaceSample] = []
    for race_id, race_rows in races.items():
        if len(race_rows) < 2 or race_rows[0].date is None:
            continue
        if any(r.win_odds is None or r.win_odds <= 0 for r in race_rows):
            continue
        if sum(r.label for r in race_rows) != 1:
            continue
        samples.append(
            RaceSample(
                race_id=race_id,
                date=race_rows[0].date,
                scores=[score_fn(r.features) for r in race_rows],
                labels=[r.label for r in race_rows],
                win_odds=[float(r.win_odds) for r in race_rows],
                finish_positions=[r.finish_position for r in race_rows],
            )
        )
    samples.sort(key=lambda s: (s.date, s.race_id))
    return samples


def split_by_date(samples: list[RaceSample], train_fraction: float = 0.7) -> tuple[list[RaceSample], list[RaceSample]]:
    """開催日単位で時系列分割する(同じ日のレースが訓練・検証にまたがらない)。"""
    if not 0.0 < train_fraction < 1.0:
        raise ValueError(f"train_fraction must be in (0, 1), got {train_fraction!r}")
    dates = sorted({s.date for s in samples})
    if len(dates) < 2:
        return samples, []
    cut = dates[max(1, int(len(dates) * train_fraction))]
    return [s for s in samples if s.date < cut], [s for s in samples if s.date >= cut]


def _softmax(scores: list[float], beta: float) -> list[float]:
    m = max(scores)
    exps = [math.exp(beta * (s - m)) for s in scores]
    total = sum(exps)
    return [e / total for e in exps]


def _neg_loglik(samples: list[RaceSample], beta: float) -> float:
    total = 0.0
    for s in samples:
        m = max(s.scores)
        log_z = math.log(sum(math.exp(beta * (x - m)) for x in s.scores))
        winner = s.labels.index(1)
        total -= beta * (s.scores[winner] - m) - log_z
    return total


def fit_beta(samples: list[RaceSample], upper: float = 500.0) -> float:
    """訓練サンプルで条件付きロジットの対数尤度を最大化するβ(>=0)を求める。"""
    from scipy.optimize import minimize_scalar

    if not samples:
        raise ValueError("訓練サンプルがありません")
    result = minimize_scalar(lambda b: _neg_loglik(samples, b), bounds=(0.0, upper), method="bounded")
    return float(result.x)


def show_probabilities(win_probs: list[float]) -> list[float]:
    """Harvilleモデルによる各馬の3着内確率(O(n^3))。betting.show_probabilityと同じ定義。"""
    n = len(win_probs)
    show = list(win_probs)
    for j in range(n):
        pj = win_probs[j]
        rem_j = 1.0 - pj
        if rem_j <= 0:
            continue
        for k in range(n):
            if k == j:
                continue
            pk_given = win_probs[k] / rem_j
            show[k] += pj * pk_given
            rem_jk = rem_j - win_probs[k]
            if rem_jk <= 0:
                continue
            base = pj * pk_given
            for h in range(n):
                if h == j or h == k:
                    continue
                show[h] += base * win_probs[h] / rem_jk
    return show


def _band_of(odds: float) -> str:
    for name, low, high in ODDS_BANDS:
        if low <= odds < high:
            return name
    return ODDS_BANDS[0][0]


def evaluate(samples: list[RaceSample], beta: float) -> dict:
    """検証指標(log loss、オッズ帯別の予測/実績比、3着内確率の交差エントロピー)。"""
    eps = 1e-12
    model_ll = market_ll = uniform_ll = 0.0
    bands = {name: {"predicted": 0.0, "market_predicted": 0.0, "wins": 0, "horses": 0} for name, _, _ in ODDS_BANDS}
    place_ce = 0.0
    place_n = 0
    for s in samples:
        probs = _softmax(s.scores, beta)
        inv = [1.0 / o for o in s.win_odds]
        inv_total = sum(inv)
        market = [v / inv_total for v in inv]
        w = s.labels.index(1)
        model_ll -= math.log(max(probs[w], eps))
        market_ll -= math.log(max(market[w], eps))
        uniform_ll += math.log(len(probs))
        for p, mp, odds, label in zip(probs, market, s.win_odds, s.labels):
            band = bands[_band_of(odds)]
            band["predicted"] += p
            band["market_predicted"] += mp
            band["wins"] += label
            band["horses"] += 1
        if all(fp is not None for fp in s.finish_positions) and len(probs) >= 3:
            for q, fp in zip(show_probabilities(probs), s.finish_positions):
                q = min(max(q, eps), 1 - eps)
                y = 1 if fp <= 3 else 0
                place_ce -= y * math.log(q) + (1 - y) * math.log(1 - q)
                place_n += 1

    n = len(samples)
    for band in bands.values():
        band["ratio"] = band["predicted"] / band["wins"] if band["wins"] else None
        band["market_ratio"] = band["market_predicted"] / band["wins"] if band["wins"] else None
    return {
        "races": n,
        "model_logloss": model_ll / n if n else None,
        "market_logloss": market_ll / n if n else None,
        "uniform_logloss": uniform_ll / n if n else None,
        "logloss_gap_vs_market": (model_ll - market_ll) / n if n else None,
        "bands": bands,
        "place_cross_entropy_per_horse": place_ce / place_n if place_n else None,
    }


def judge_gate(metrics: dict) -> tuple[bool, dict]:
    details: dict = {}
    gap = metrics.get("logloss_gap_vs_market")
    details["logloss_gap_ok"] = gap is not None and gap <= MAX_LOGLOSS_GAP_VS_MARKET
    for name, band in metrics.get("bands", {}).items():
        enough = band["wins"] >= MIN_WINNERS_PER_BAND
        ratio = band.get("ratio")
        details[f"band_{name}_ok"] = bool(enough and ratio is not None and BAND_RATIO_MIN <= ratio <= BAND_RATIO_MAX)
        if not enough:
            details[f"band_{name}_note"] = f"勝ち馬{band['wins']}頭 < {MIN_WINNERS_PER_BAND}(件数不足で不合格)"
    passed = bool(details) and all(v for k, v in details.items() if k.endswith("_ok"))
    return passed, details


def run_calibration(rows, score_fn: Callable[[dict], float], model_key: str, train_fraction: float = 0.7) -> CalibrationResult:
    samples = build_race_samples(rows, score_fn)
    train, test = split_by_date(samples, train_fraction)
    notes = [
        "市場確率は確定単勝オッズ由来で検証専用(発走前の推論には使わない)。",
        "確定オッズで評価しているため、発走前オッズで運用する場合より楽観的になりうる。",
        "複勝の確定オッズがDBに無く市場比較ができないため、複勝EVのゲートは常に不合格。",
    ]
    if not train or not test:
        return CalibrationResult(
            model_key=model_key, beta=1.0, gate_passed=False, place_gate_passed=False,
            train_period=None, test_period=None, n_train_races=len(train), n_test_races=len(test),
            fitted_at=now_jst_iso(), notes=notes + ["データ不足のため校正できませんでした。"],
        )
    beta = fit_beta(train)
    metrics = {"test": evaluate(test, beta), "test_beta1": evaluate(test, 1.0)}
    passed, details = judge_gate(metrics["test"])
    return CalibrationResult(
        model_key=model_key,
        beta=beta,
        gate_passed=passed,
        place_gate_passed=False,
        train_period=(train[0].date, train[-1].date),
        test_period=(test[0].date, test[-1].date),
        n_train_races=len(train),
        n_test_races=len(test),
        fitted_at=now_jst_iso(),
        metrics=metrics,
        gate_details=details,
        notes=notes,
    )


def save_calibrations(results: dict[str, CalibrationResult], path: Path = DEFAULT_CALIBRATION_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {key: asdict(result) for key, result in results.items()}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_calibration(model_key: str, path: Path = DEFAULT_CALIBRATION_PATH) -> CalibrationResult | None:
    """保存済みの校正結果を読む。無い・壊れている場合は None(=未校正扱い)。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        data = payload[model_key]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    try:
        data["train_period"] = tuple(data["train_period"]) if data.get("train_period") else None
        data["test_period"] = tuple(data["test_period"]) if data.get("test_period") else None
        return CalibrationResult(**data)
    except TypeError:
        return None
