"""馬場・ペースのシナリオ予想 (reports/phase8_scenario_design.md v2)。

- 馬場: 通常予想(A1 / v2)の入力の馬場状態を差し替えて再計算する(馬場は事前に発表される情報)。
  未発表・想定外の表記は「確認できない」(良とはみなさない)。
- ペース: 通常予想に、シナリオモデルのペース相互作用による増減を掛ける差分方式
  p_scn ∝ p_通常 × exp(Δ(s) − Δ(基準))。基準 = 学習期間の実際のペース指数の平均。
  シナリオモデルはレース後の情報(実際のペース)で学習するため、通常予想には使わない(kind="scenario")。
  採否判定(4.3)に合格した基準モデル(v2 / A1)が通常予想のときだけ使う。
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

GOINGS = ("良", "稍重", "重", "不良")
_GOING_ALIASES = {"稍": "稍重", "不": "不良"}
PACES = ("slow", "middle", "high")
PACE_LABELS = {"none": "指定なし", "slow": "スロー", "middle": "平均", "high": "ハイ"}
SMALL_CHANGE = 0.01  # 3着内率の差がこれ未満なら「差はほぼない」

PACE_SCN_FEATURES = ("pace_x_pos_scn", "style_fit_scn", "pace_x_l3f_scn")
# v2 の予想ペース由来の相互作用はシナリオモデルから外す(4.2)
_V2_PACE_INTERACTIONS = ("pace_x_pos", "style_fit")
DEFAULT_SCENARIO_PATH = Path(__file__).resolve().parents[2] / "config" / "model_scenario.json"
STAGE_WEIGHTS = (1.0, 0.5, 0.25)
BOOTSTRAP_N = 1000
CALIB_RANGE = (0.9, 1.1)
CALIB_MIN_HORSES = 50


def normalize_going(text: str | None) -> str | None:
    """馬場表記を 良/稍重/重/不良 に正規化する。未発表・想定外は None(=確認できない)。"""
    if not text:
        return None
    t = _GOING_ALIASES.get(text.strip(), text.strip())
    return t if t in GOINGS else None


def max_top3_change(base: dict[str, float], others: list[dict[str, float]]) -> float:
    """基準の3着内率に対する、他のシナリオの3着内率の差の最大値(全馬・全シナリオ)。"""
    return max((abs(o[k] - base[k]) for o in others for k in base), default=0.0)


def scenario_feature_names(base_names) -> list[str]:
    return [n for n in base_names if n not in _V2_PACE_INTERACTIONS] + list(PACE_SCN_FEATURES)


def pace_interactions(parts: np.ndarray, pz: float) -> np.ndarray:
    """(頭数,3) の元の値 [予想3角位置, ペース適性, 近3走の上がり順位] → 相互作用 (頭数,3)。"""
    return parts * pz


def scenario_matrix(X: np.ndarray, base_names, parts: np.ndarray, pz: float) -> np.ndarray:
    keep = [i for i, n in enumerate(base_names) if n not in _V2_PACE_INTERACTIONS]
    return np.hstack([X[:, keep], pace_interactions(parts, pz)])


# --- 成果物 ------------------------------------------------------------------------------


@dataclass
class ScenarioArtifact:
    model: dict  # ConditionalLogit の中身(特徴量の並びは scenario_feature_names)
    pace_values: dict  # {"slow": 値, "middle": 値, "high": 値}(学習期間の実際の pz の3分位の平均)
    base_pz: float  # 差分の基準(学習期間の実際の pz の平均)
    enabled_for: list[str]  # 判定に合格した基準モデル("v2" / "a1")
    checks: dict
    train_period: tuple[str, str]
    fitted_at: str
    db_name: str = ""
    kind: str = "scenario"
    provisional: bool = True
    notes: list[str] = field(default_factory=list)


def save_scenario(artifact: ScenarioArtifact, path: Path = DEFAULT_SCENARIO_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(artifact), ensure_ascii=False, indent=1), encoding="utf-8")


def load_scenario(path: Path = DEFAULT_SCENARIO_PATH) -> ScenarioArtifact | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("kind") != "scenario":
            return None
        data["train_period"] = tuple(data["train_period"])
        return ScenarioArtifact(**data)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def pace_deltas(model, parts: np.ndarray, pz: float, base_pz: float) -> np.ndarray:
    """シナリオ pz と基準 pz の、各馬のスコア差(ペース相互作用の項だけが変わる)。"""
    names = list(model.feature_names)
    idx = [names.index(n) for n in PACE_SCN_FEATURES]
    coef = np.array(model.coef)[idx] / np.array(model.std)[idx]
    return (pace_interactions(parts, pz) - pace_interactions(parts, base_pz)) @ coef


def apply_pace(win_probs: dict[str, float], deltas: np.ndarray) -> dict[str, float]:
    keys = list(win_probs)
    p = np.array([win_probs[k] for k in keys]) * np.exp(deltas - deltas.max())
    p = p / p.sum()
    return dict(zip(keys, p.tolist()))


def course_pace_available(history, race: dict) -> bool:
    """そのコースで実際のペース指数を計算できるか(1200m以上・コースの件数30以上)。"""
    from keiba_ai.pace import MIN_PACE_DISTANCE, MIN_STATS, course_key

    if not race.get("distance_m") or race["distance_m"] < MIN_PACE_DISTANCE:
        return False
    return history.pace.pace_base.get(course_key(race), [0])[0] >= MIN_STATS


# --- 学習・採否判定(4.3) ----------------------------------------------------------------


def tercile_values(pzs: list[float]) -> tuple[tuple[float, float], dict[str, float]]:
    """3分位の境界と、各分位の平均(スロー/平均/ハイの値)。"""
    a = np.sort(np.array(pzs))
    lo, hi = float(np.quantile(a, 1 / 3)), float(np.quantile(a, 2 / 3))
    groups = {"slow": a[a <= lo], "middle": a[(a > lo) & (a <= hi)], "high": a[a > hi]}
    return (lo, hi), {k: float(v.mean()) for k, v in groups.items()}


def _tercile_of(pz: float, cuts: tuple[float, float]) -> str:
    return "slow" if pz <= cuts[0] else ("middle" if pz <= cuts[1] else "high")


def _with_scenario_x(rows, base_names):
    return [replace(r, X=scenario_matrix(r.X, base_names, r.pace_parts, r.actual_pz)) for r in rows]


def _bootstrap_lower(values: np.ndarray, rng) -> tuple[float, float, float]:
    n = len(values)
    means = np.array([values[rng.integers(0, n, n)].mean() for _ in range(BOOTSTRAP_N)])
    return float(values.mean()), float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def evaluate_block(model, base_pz: float, cuts, pace_values, rows, main_probs: list[dict[str, float]]):
    """1ブロック分の OOF 評価用の値(レース単位・馬単位)を返す。"""
    from keiba_ai.probabilities import compute_finish_probabilities

    races, horses = [], []
    for row, p_main in zip(rows, main_probs):
        band = _tercile_of(row.actual_pz, cuts)
        p_scn = apply_pace(p_main, pace_deltas(model, row.pace_parts, pace_values[band], base_pz))
        p_hi = apply_pace(p_main, pace_deltas(model, row.pace_parts, pace_values["high"], base_pz))
        p_lo = apply_pace(p_main, pace_deltas(model, row.pace_parts, pace_values["slow"], base_pz))
        winner = next(k for k in row.keys if row.finish[k] == 1)
        fm, fs = compute_finish_probabilities(p_main), compute_finish_probabilities(p_scn)
        brier = lambda fp: sum((fp.top3[k] - (row.finish[k] <= 3)) ** 2 for k in row.keys)  # noqa: E731
        pos = row.pace_parts[:, 0]
        front = [k for k, x in zip(row.keys, pos) if x <= 1 / 3]
        back = [k for k, x in zip(row.keys, pos) if x >= 2 / 3]
        direction = None
        if front and back:
            d = lambda ks: sum(p_hi[k] - p_lo[k] for k in ks) / len(ks)  # noqa: E731
            direction = d(back) - d(front)
        races.append({"ll_main": -math.log(max(p_main[winner], 1e-12)), "ll_scn": -math.log(max(p_scn[winner], 1e-12)),
                      "br_main": brier(fm), "br_scn": brier(fs), "direction": direction})
        for k, x in zip(row.keys, pos):
            group = "front" if x <= 1 / 3 else ("back" if x >= 2 / 3 else "mid")
            horses.append((band, group, fs.top3[k], int(row.finish[k] <= 3)))
    return races, horses


def judge(races: list[dict], horses: list[tuple], seed: int = 0) -> dict:
    """採否判定 4.3(すべて満たせば合格)。"""
    rng = np.random.default_rng(seed)
    ll = _bootstrap_lower(np.array([r["ll_main"] - r["ll_scn"] for r in races]), rng)
    br = _bootstrap_lower(np.array([r["br_main"] - r["br_scn"] for r in races]), rng)
    dirs = np.array([r["direction"] for r in races if r["direction"] is not None])
    dr = _bootstrap_lower(dirs, rng) if len(dirs) else (0.0, 0.0, 0.0)
    calib, skipped = {}, []
    for band in PACES:
        for group in ("front", "mid", "back"):
            sel = [(p, y) for b, g, p, y in horses if b == band and g == group]
            if len(sel) < CALIB_MIN_HORSES:
                skipped.append(f"{band}/{group}({len(sel)}頭)")
                continue
            actual = sum(y for _p, y in sel)
            calib[f"{band}/{group}"] = {"n": len(sel), "ratio": (sum(p for p, _y in sel) / actual) if actual else None}
    calib_ok = bool(calib) and all(v["ratio"] is not None and CALIB_RANGE[0] <= v["ratio"] <= CALIB_RANGE[1]
                                   for v in calib.values())
    checks = {
        "1_logloss_gain(平均,95%下限,上限)": ll, "1_top3_brier_gain(平均,95%下限,上限)": br,
        "2_direction_back_minus_front(平均,95%下限,上限)": dr,
        "3_calibration_by_pace_and_position": calib, "3_skipped_small_groups": skipped,
    }
    passed = {"1_accuracy": ll[1] > 0 and br[1] > 0, "2_direction": dr[1] > 0, "3_calibration": calib_ok}
    return {"races": len(races), "values": checks, "passed": passed, "all_passed": all(passed.values())}


def run_scenario_training(conn, score_a1, l2: float, db_name: str, rows=None):
    """シナリオモデルの学習と採否判定(4.3)。判定はバックフィル後の DB で1回だけ行う運用。"""
    from keiba_ai.model_v2 import FEATURE_NAMES, build_dataset, fit_conditional_logit
    from keiba_ai.odds import now_jst_iso
    from keiba_ai.train_v2 import _fit_a1

    rows = rows if rows is not None else build_dataset(conn, score_a1, with_pace_parts=True)

    def v2_fit(past):
        model = fit_conditional_logit(past, l2, FEATURE_NAMES, STAGE_WEIGHTS)
        return lambda r: dict(zip(r.keys, model.win_probabilities(r.X).tolist()))

    def a1_fit(past):
        a1 = _fit_a1(past)
        return a1.raw

    res = train_and_judge(rows, FEATURE_NAMES, l2, a1_fit, v2_fit)
    artifact = ScenarioArtifact(
        model=dict(res["model"].__dict__), pace_values=res["pace_values"], base_pz=res["base_pz"],
        enabled_for=res["enabled_for"], checks=res["checks"], train_period=res["train_period"], fitted_at=now_jst_iso(),
        db_name=db_name,
        notes=[
            "シナリオモデルはレース後の情報(実際のペース)で学習している。通常予想・記録・買い目には使わない。",
            "判定は訓練期間の拡張ウィンドウOOF(ブロック2〜4)のみ。検証期間は判定に使っていない。",
            f"実際のペースが計算できたレースのみで学習・判定: {res['rows_with_pz']}",
        ],
    )
    return artifact, res


def train_and_judge(rows, base_names, l2: float, a1_beta_fit, v2_fit, train_fraction: float = 0.7):
    """訓練期間の拡張ウィンドウ OOF(ブロック2〜4)で判定し、訓練期間全体で最終モデルを学習する。

    rows: build_dataset(with_pace_parts=True) の結果。v2_fit(past_rows) → 勝率関数(row→dict)、
    a1_beta_fit(past_rows) → 勝率関数。判定・学習とも実際のペースが計算できたレースのみ(M1)。
    """
    from keiba_ai.model_v2 import fit_conditional_logit
    from keiba_ai.train_v2 import N_BLOCKS, _blocks, _split_dates

    names = scenario_feature_names(base_names)
    train, test = _split_dates(rows, train_fraction)
    blocks = _blocks(train, N_BLOCKS)
    collected = {"v2": ([], []), "a1": ([], [])}
    for k in range(1, N_BLOCKS):
        past = [r for b in blocks[:k] for r in b]
        past_pz = [r for r in past if r.actual_pz is not None]
        target = [r for r in blocks[k] if r.actual_pz is not None]
        if len(past_pz) < 100 or not target:
            continue
        model = fit_conditional_logit(_with_scenario_x(past_pz, base_names), l2, names, STAGE_WEIGHTS)
        cuts, values = tercile_values([r.actual_pz for r in past_pz])
        base_pz = float(np.mean([r.actual_pz for r in past_pz]))
        for name, fit in (("v2", v2_fit), ("a1", a1_beta_fit)):
            prob_fn = fit(past)
            races, horses = evaluate_block(model, base_pz, cuts, values, target, [prob_fn(r) for r in target])
            collected[name][0].extend(races)
            collected[name][1].extend(horses)
    checks = {name: judge(r, h) if r else {"races": 0, "all_passed": False} for name, (r, h) in collected.items()}
    train_pz = [r for r in train if r.actual_pz is not None]
    final = fit_conditional_logit(_with_scenario_x(train_pz, base_names), l2, names, STAGE_WEIGHTS)
    _cuts, values = tercile_values([r.actual_pz for r in train_pz])
    return {
        "model": final, "pace_values": values, "base_pz": float(np.mean([r.actual_pz for r in train_pz])),
        "checks": checks, "enabled_for": [n for n, c in checks.items() if c.get("all_passed")],
        "train_period": (train[0].date, train[-1].date), "test_period": (test[0].date, test[-1].date) if test else None,
        "rows_with_pz": {"train": len(train_pz), "train_all": len(train)},
    }
