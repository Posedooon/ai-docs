"""穴狙いモデルの段階0・1(reports/phase22_ana_model_design.md 7章、v2)。

- 段階0: 勝率 p_i ∝ exp(a·s_i + b·log q_i)(s_i = A1 の生のスコア、q_i = 1/単勝オッズを出走馬で正規化)。
  訓練期間で a・b を条件付きロジット(勝ち馬のみ)の最尤法で推定し、a の 95% 区間と、
  検証期間の単勝の対数尤度を「市場だけ」(q そのまま、および q^b を訓練期間で推定)と比べる。
  止める条件: a の 95% 区間が 0 を含む、または検証期間の対数尤度が市場だけ(両方)より良くならない。
- 段階1(段階0を通った場合のみ): 単勝を EV = p_i × 確定オッズ ≥ 1.2 で買う(1点100円、確定払戻)。
  市場だけ(a=0、b を推定)の同じ方法と比べる。止める条件: 回収率 < 100%、または市場だけより良くない。
- 対象レース: 芝・ダート、新馬戦を除く、単勝オッズのある馬(=出走馬)が5頭以上、1着が1頭だけ(同着を除く)、
  単勝の払戻が保存されている。単勝オッズの無い馬は出走していないものとして外す。
  オッズがあって着順が無い馬(競走中止など)は「勝たなかった」として残す。
- A1 のスコアは walk-forward(各レースより前の結果だけ。backtest_bets.load_race_cases と同じ特徴量)。
- DB は読み取りのみ。ネットワークなし。確定オッズを使うため、実際(発走前のオッズ)より良く出る条件である。

使い方: python scripts/ana_stage.py [--force-stage1]
  --force-stage1: 段階0の結果にかかわらず段階1も計算する(参考。判定には使わない)
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import storage  # noqa: E402
from keiba_ai.features import FeatureHistory  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.optimize import _fetch_races_ordered  # noqa: E402

TRAIN = ("2023-12-31", "2025-11-01")
TEST = ("2025-11-02", "2026-09-27")
EV_THRESHOLD = 1.2
MIN_RUNNERS = 5
N_BOOT = 10_000
OUT = ROOT / "reports" / "phase22_logs" / "stage01.json"


@dataclass
class Race:
    race_id: str
    date: str
    numbers: list[int]
    scores: np.ndarray
    odds: np.ndarray
    winner: int  # 配列の位置
    win_payout: int  # 100円あたり


def load_races(conn: sqlite3.Connection) -> tuple[list[Race], dict[str, int]]:
    score_fn = HorseRaceAdvisor().score
    history = FeatureHistory()
    win_pay: dict[str, dict[str, int]] = {}
    for race_id, comb, yen in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type='単勝'"):
        win_pay.setdefault(race_id, {})[comb] = yen
    races: list[Race] = []
    skipped: dict[str, int] = {}

    def skip(reason: str) -> None:
        skipped[reason] = skipped.get(reason, 0) + 1

    for race_id in _fetch_races_ordered(conn):
        entries = storage.get_entries_for_race(conn, race_id)
        race = storage.get_race(conn, race_id) or {}
        runners = [e for e in entries if e.get("win_odds")]
        keys = [e.get("horse_id") or str(e.get("horse_number")) for e in runners]
        kw = dict(surface=race.get("surface"), date=race.get("date"), head_count=len(runners),
                  distance_m=race.get("distance_m"), direction=race.get("direction"),
                  track_condition=race.get("track_condition"))
        ok = True
        if not race.get("date"):
            skip("日付なし"); ok = False
        elif race.get("surface") not in ("芝", "ダート"):
            skip("芝・ダート以外"); ok = False
        elif "新馬" in (race.get("conditions") or "") or "新馬" in (race.get("race_name") or ""):
            skip("新馬"); ok = False
        elif len(runners) < MIN_RUNNERS:
            skip("出走5頭未満"); ok = False
        elif len(set(keys)) != len(keys) or not all(e.get("horse_number") for e in runners):
            skip("馬の識別が不完全"); ok = False
        winners = [i for i, e in enumerate(runners) if e.get("finish_position") == 1]
        if ok and len(winners) != 1:
            skip("1着が1頭でない(同着など)"); ok = False
        if ok:
            pay = win_pay.get(race_id, {}).get(str(runners[winners[0]]["horse_number"]))
            if not pay:
                skip("単勝の払戻なし"); ok = False
        if ok:
            scores = np.array([
                score_fn(history.get_features(k, e.get("jockey_name"), race.get("track_code"),
                                              post_position=e.get("post_position"),
                                              weight_carried=e.get("weight_carried"), **kw))
                for k, e in zip(keys, runners)
            ])
            races.append(Race(race_id, race["date"], [e["horse_number"] for e in runners], scores,
                              np.array([float(e["win_odds"]) for e in runners]), winners[0], pay))
        # 履歴の更新は着順のある馬だけ(対象外のレースも履歴には入れる)
        n = len(runners) if runners else len(entries)
        for e in entries:
            pos = e.get("finish_position")
            if pos is None:
                continue
            k = e.get("horse_id") or str(e.get("horse_number"))
            history.update(
                k, e.get("jockey_name"), race.get("track_code"), pos, n,
                time_seconds=e.get("time"), surface=race.get("surface"), distance_m=race.get("distance_m"),
                track_condition=race.get("track_condition"), date=race.get("date"),
                post_position=e.get("post_position"), direction=race.get("direction"),
                passing_order=e.get("passing_order"), weight_carried=e.get("weight_carried"),
            )
    return races, skipped


def design(r: Race, use_score: bool) -> np.ndarray:
    logq = np.log(1.0 / r.odds)
    logq -= np.log(np.exp(logq).sum())
    cols = [r.scores - r.scores.mean()] if use_score else []
    cols.append(logq)
    return np.column_stack(cols)


def fit(races: list[Race], use_score: bool) -> tuple[np.ndarray, np.ndarray]:
    """勝ち馬のみの条件付きロジットを Newton 法で。戻り値: 係数、標準誤差(ヘッセ行列の逆)。"""
    Xs = [design(r, use_score) for r in races]
    w = np.zeros(Xs[0].shape[1])
    w[-1] = 1.0
    for _ in range(50):
        g = np.zeros_like(w)
        H = np.zeros((len(w), len(w)))
        for X, r in zip(Xs, races):
            s = X @ w
            p = np.exp(s - s.max()); p /= p.sum()
            mu = p @ X
            g += X[r.winner] - mu
            H -= (X * p[:, None]).T @ X - np.outer(mu, mu)
        step = np.linalg.solve(H, g)
        w = w - step
        if np.abs(step).max() < 1e-9:
            break
    se = np.sqrt(np.diag(np.linalg.inv(-H)))
    return w, se


def probs(r: Race, w: np.ndarray, use_score: bool) -> np.ndarray:
    s = design(r, use_score) @ w
    p = np.exp(s - s.max())
    return p / p.sum()


def mean_loglik(races: list[Race], w: np.ndarray, use_score: bool) -> float:
    return float(np.mean([math.log(probs(r, w, use_score)[r.winner]) for r in races]))


def stage1(races: list[Race], w: np.ndarray, use_score: bool) -> dict:
    by_day: dict[str, list[float]] = {}  # 日付 -> [投資, 払戻, 的中数, 点数]
    for r in races:
        p = probs(r, w, use_score)
        picks = np.where(p * r.odds >= EV_THRESHOLD)[0]
        if not len(picks):
            continue
        d = by_day.setdefault(r.date, [0.0, 0.0, 0, 0])
        d[0] += 100 * len(picks)
        if r.winner in picks:
            d[1] += r.win_payout
            d[2] += 1
        d[3] += len(picks)
    if not by_day:
        return {"bets": 0}
    arr = np.array(list(by_day.values()), dtype=float)
    cost, ret = arr[:, 0].sum(), arr[:, 1].sum()
    rng = np.random.default_rng(0)
    idx = rng.integers(0, len(arr), size=(N_BOOT, len(arr)))
    boot = arr[idx, 1].sum(axis=1) / arr[idx, 0].sum(axis=1)
    # 最高額の的中1件を除いた回収率(参考)
    top = max((r.win_payout for r in races if r.winner in np.where(probs(r, w, use_score) * r.odds >= EV_THRESHOLD)[0]), default=0)
    return {
        "bets": int(arr[:, 3].sum()), "hits": int(arr[:, 2].sum()), "days": len(arr),
        "cost": cost, "return": ret, "roi": ret / cost,
        "roi_ci90": [float(np.quantile(boot, 0.05)), float(np.quantile(boot, 0.95))],
        "p_roi_gt_100": float((boot > 1.0).mean()),
        "roi_without_top_hit": (ret - top) / cost, "top_hit_payout": top,
    }


def main(argv: list[str]) -> None:
    conn = sqlite3.connect(f"file:{ROOT / 'keiba.db'}?mode=ro", uri=True)
    races, skipped = load_races(conn)
    train = [r for r in races if TRAIN[0] <= r.date <= TRAIN[1]]
    test = [r for r in races if TEST[0] <= r.date <= TEST[1]]
    w_c, se_c = fit(train, True)
    w_m, se_m = fit(train, False)
    a, a_se = float(w_c[0]), float(se_c[0])
    ll = {
        "combined": mean_loglik(test, w_c, True),
        "market_fitted_b": mean_loglik(test, w_m, False),
        "market_raw_q": mean_loglik(test, np.array([1.0]), False),
    }
    a_ci = [a - 1.96 * a_se, a + 1.96 * a_se]
    pass0 = (a_ci[0] > 0 or a_ci[1] < 0) and ll["combined"] > ll["market_fitted_b"] and ll["combined"] > ll["market_raw_q"]
    result = {
        "train_period": TRAIN, "test_period": TEST, "races_train": len(train), "races_test": len(test),
        "skipped": skipped,
        "stage0": {"a": a, "a_se": a_se, "a_ci95": a_ci, "b": float(w_c[1]), "b_se": float(se_c[1]),
                   "market_only_b": float(w_m[0]), "market_only_b_se": float(se_m[0]),
                   "test_mean_loglik": ll, "pass": bool(pass0)},
    }
    if pass0 or "--force-stage1" in argv:
        s_c, s_m = stage1(test, w_c, True), stage1(test, w_m, False)
        pass1 = s_c.get("roi", 0) >= 1.0 and s_c.get("roi", 0) > s_m.get("roi", 0)
        result["stage1"] = {"ev_threshold": EV_THRESHOLD, "combined": s_c, "market_only": s_m,
                            "pass": bool(pass1), "used_for_decision": bool(pass0)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
