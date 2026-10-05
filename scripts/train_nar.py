"""地方競馬モデルの学習・検証・凍結・合否の判定(reports/phase28_nar_model_design.md v2)。

使い方:
  python scripts/train_nar.py dev     … 今あるデータで動作確認(学習 2026-01〜04、検証 05〜06)。結果は reports/phase28_logs/dev.json(正式ではない)
  python scripts/train_nar.py calcheck … 3着内の校正の直し方の確認(11章 v2。01〜03 で選び 04〜06 で確かめる。判定の期間は読まない)
  python scripts/train_nar.py train   … 期間の規則で学習・検証(3着内の変換は calcheck で通った方法) → 学習+検証で当てはめ直して config/nar_model.json に保存(2026-06-30 までしか読まない)
  python scripts/train_nar.py judge   … 凍結(reports/nar_model_freeze.json)して、合否の判定の期間(2026-07〜09)で1回だけ評価
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import ConditionalLogit, fit_conditional_logit  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas, fit_temperature  # noqa: E402

JST = timezone(timedelta(hours=9))
L2_GRID = (0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0)  # 動作確認で 0.01 が端だったため小さい側を足した(設計 10章)
STAGE_WEIGHTS = (1.0, 0.5, 0.25)
VALID = ("2026-01-01", "2026-06-30")
HOLDOUT = ("2026-07-01", "2026-09-30")
DEFAULT = {"warmup": ("2023-10-01", "2023-12-31"), "train": ("2024-01-01", "2025-12-31")}
DEV = {"warmup": ("2025-10-01", "2025-12-31"), "train": ("2026-01-01", "2026-04-30"), "valid": ("2026-05-01", "2026-06-30")}
LOG_DIR = ROOT / "reports" / "phase28_logs"
FREEZE = ROOT / "reports" / "nar_model_freeze.json"
N_BOOT = 10_000


def months(start: str, end: str) -> list[str]:
    y, m = int(start[:4]), int(start[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= end[:7]:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def decide_periods(present: set[str]) -> dict:
    """設計 9章 中4 の規則: 2023-10〜2026-06 の全月がそろえば既定。欠けがあれば、2026-06 まで連続してそろう最初の月 M を探し、
    M ≤ 2024-07 なら 慣らし M〜M+2・学習 M+3〜2025-12。M > 2024-07 なら延期(例外)。"""
    need = months("2023-10-01", "2026-06-30")
    if all(m in present for m in need):
        return {**DEFAULT, "valid": VALID, "rule": "既定"}
    first = None
    for i, m in enumerate(need):
        if all(x in present for x in need[i:]):
            first = m
            break
    if first is None or first > "2024-07":
        raise RuntimeError(f"2024-07 以降の月がそろっていないため延期(連続してそろう最初の月: {first})")
    ms = months(first + "-01", "2026-06-30")
    warm, train_start = ms[:3], ms[3]
    return {"warmup": (warm[0] + "-01", _month_end(warm[-1])), "train": (train_start + "-01", "2025-12-31"), "valid": VALID,
            "rule": f"欠けがあるため {first} から(学習 {train_start}〜2025-12)"}


def _month_end(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    nxt = datetime(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return (nxt - timedelta(days=1)).strftime("%Y-%m-%d")


def coverage(db=nm.NAR_DB) -> set[str]:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    return {r[0] for r in conn.execute("SELECT DISTINCT substr(date,1,7) FROM races WHERE substr(race_id,5,2) <> '65' AND date <= '2026-06-30'")}


def in_period(rows, p):
    return [r for r in rows if p[0] <= r.date <= p[1]]


def probs_of(model: ConditionalLogit, rows, tau: float = 1.0) -> list[np.ndarray]:
    out = []
    for r in rows:
        p = model.win_probabilities(r.X)
        if tau != 1.0:
            p = np.power(np.clip(p, 1e-12, None), tau)
            p = p / p.sum()
        out.append(p)
    return out


def winner_idx(r) -> int:
    return next(i for i, k in enumerate(r.keys) if r.finish[k] == 1)


def race_ll(probs, rows) -> np.ndarray:
    return np.array([-math.log(max(float(p[winner_idx(r)]), 1e-12)) for p, r in zip(probs, rows)])


def market_probs(rows) -> list[np.ndarray]:
    out = []
    for r in rows:
        inv = np.array([1.0 / r.win_odds[k] for k in r.keys])
        out.append(inv / inv.sum())
    return out


def block_ci(values: np.ndarray, dates: list[str], seed: int = 0) -> tuple[float, float]:
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    sums, cnts = np.zeros(len(ud)), np.zeros(len(ud))
    for v, d in zip(values, dates):
        sums[pos[d]] += v
        cnts[pos[d]] += 1
    rng = np.random.default_rng(seed)
    c = rng.multinomial(len(ud), np.full(len(ud), 1 / len(ud)), size=N_BOOT).astype(float)
    b = (c @ sums) / (c @ cnts)
    return float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))


MIN_EXPECTED = 100  # 11.2: ユーザーの決定(2026-10-05)で 200 → 100(3か月の期間で一番低い群が対象外になって見かけ上通るのを防ぐ)


def calibration_groups(pred: np.ndarray, actual: np.ndarray, groups: int = 8, min_exp: float = MIN_EXPECTED) -> dict:
    order = np.argsort(pred)
    parts = np.array_split(order, groups)
    rows = []
    for p in parts:
        e, a = float(pred[p].sum()), float(actual[p].sum())
        rows.append({"expected": e, "actual": a, "ratio": a / e if e > 0 else None, "eligible": e >= min_exp})
    elig = [g for g in rows if g["eligible"]]
    ok = len(elig) >= 4 and all(0.85 <= g["ratio"] <= 1.15 for g in elig)
    return {"groups": rows, "eligible": len(elig), "pass": bool(ok)}


def top3_probs(win: np.ndarray, calib) -> np.ndarray:
    """勝率 → 3着内率(phase28 11章 v2: nar_model.top3_from_win に一本化)。calib が (λ2, λ3) の組なら方法1として扱う。"""
    if not isinstance(calib, dict):
        calib = {"method": nm.METHOD_LAMBDA, "lam2": calib[0], "lam3": calib[1]}
    return nm.top3_from_win(win, calib)


def evaluate(model, base, rows, tau, tau_b, lam) -> dict:
    pm, pb, pk = probs_of(model, rows, tau), probs_of(base, rows, tau_b), market_probs(rows)
    llm, llb, llk = race_ll(pm, rows), race_ll(pb, rows), race_ll(pk, rows)
    dates = [r.date for r in rows]
    win_pred = np.concatenate(pm)
    win_act = np.concatenate([[1.0 if r.finish[k] == 1 else 0.0 for k in r.keys] for r in rows])
    t3_pred = np.concatenate([top3_probs(p, lam) for p in pm])
    t3_act = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    # 本命(3着内率が最大)と1番人気(確定オッズ)の3着内(参考)
    hon, fav = [], []
    for p, r in zip(pm, rows):
        t3 = top3_probs(p, lam)
        h = r.keys[int(np.argmax(t3))]
        f = min(r.keys, key=lambda k: (r.win_odds[k], r.horse_numbers[k]))
        hon.append(1.0 if r.finish[h] <= 3 else 0.0)
        fav.append(1.0 if r.finish[f] <= 3 else 0.0)
    diff = np.array(hon) - np.array(fav)
    return {
        "races": len(rows), "days": len(set(dates)),
        "logloss_model": float(llm.mean()), "logloss_baseline": float(llb.mean()), "logloss_market": float(llk.mean()),
        "improve_vs_baseline": float((llb - llm).mean()), "improve_vs_baseline_ci95": block_ci(llb - llm, dates),
        "gap_vs_market": float((llm - llk).mean()),
        "calibration_win": calibration_groups(win_pred, win_act), "calibration_top3": calibration_groups(t3_pred, t3_act),
        "honmei_top3": float(np.mean(hon)), "favorite_top3": float(np.mean(fav)), "honmei_minus_favorite": float(diff.mean()),
        "honmei_minus_favorite_ci95": block_ci(diff, dates),
    }


def fit_select(train, valid, names):
    tr, va = nm.subset(train, names), nm.subset(valid, names)
    best = None
    scores = {}
    for l2 in L2_GRID:
        m = fit_conditional_logit(tr, l2, feature_names=list(names), stage_weights=STAGE_WEIGHTS)
        ll = float(race_ll(probs_of(m, va), va).mean())
        scores[l2] = ll
        if best is None or ll < best[1]:
            best = (l2, ll, m)
    p = probs_of(best[2], va)
    tau = fit_temperature([({i: float(x) for i, x in enumerate(pp)}, winner_idx(r)) for pp, r in zip(p, va)])
    return best[0], best[2], tau, scores


def sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def check_central_freeze() -> None:
    """中央の凍結(model_freeze.json の main 区分)が変わっていないこと(設計 9章 重大2)。"""
    rec = json.loads((ROOT / "reports" / "model_freeze.json").read_text(encoding="utf-8"))["main"]
    bad = [n for n, h in rec["config_sha256"].items() if sha(ROOT / "config" / n) != h]
    bad += [n for n, h in rec["code_sha256"].items() if sha(ROOT / "src" / "keiba_ai" / n) != h]
    if bad:
        raise RuntimeError(f"中央の凍結の対象が変わっています: {bad}")


def db_info() -> dict:
    out = {}
    for db in (nm.NAR_DB, *nm.JRA_DBS):
        if db.exists():
            c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
            out[db.name] = {"races": c.execute("SELECT count(*) FROM races").fetchone()[0],
                            "max_date": c.execute("SELECT max(date) FROM races").fetchone()[0], "sha256": sha(db)}
    return out


def run_train(dev: bool) -> dict:
    check_central_freeze()
    periods = DEV | {"rule": "動作確認(正式ではない)"} if dev else decide_periods(coverage())
    rows = nm.build_dataset(end=periods["valid"][1], rows_from=periods["train"][0])
    train, valid = in_period(rows, periods["train"]), in_period(rows, periods["valid"])
    l2, model, tau, scores = fit_select(train, valid, nm.FEATURES)
    l2b, base, tau_b, _ = fit_select(train, valid, nm.BASELINE_FEATURES)
    va = nm.subset(valid, nm.FEATURES)
    pv = probs_of(model, va, tau)
    # 3着内率への変換(11章 v2): calcheck で確認に通った方法で、検証期間全体で選ぶ
    method = nm.METHOD_LAMBDA if dev else chosen_method()
    lam = nm.fit_top3_calibration(pv, va, method)
    metrics = evaluate_with(pv, probs_of(base, nm.subset(valid, nm.BASELINE_FEATURES), tau_b), va, lam)
    # 「DB の外に履歴がある可能性」の印のあり・なし(設計 9章 中5)
    io = nm.FEATURES.index("outside_db")
    for flag in (0, 1):
        sub = [r for r in va if (r.X[:, io].mean() >= 0.5) == bool(flag)]
        if sub:
            metrics[f"logloss_outside_db_{flag}"] = float(race_ll(probs_of(model, sub, tau), sub).mean())
    # 学習+検証で当てはめ直す(設計 9章 中8)
    both = nm.subset(train + valid, nm.FEATURES)
    final = fit_conditional_logit(both, l2, feature_names=list(nm.FEATURES), stage_weights=STAGE_WEIGHTS)
    final_b = fit_conditional_logit(nm.subset(train + valid, nm.BASELINE_FEATURES), l2b,
                                    feature_names=list(nm.BASELINE_FEATURES), stage_weights=STAGE_WEIGHTS)
    out = {"periods": periods, "rows": {"train": len(train), "valid": len(valid)}, "l2": l2, "l2_scores": scores,
           "l2_baseline": l2b, "tau": tau, "tau_baseline": tau_b, "lam": lam, "valid_metrics": metrics,
           "coef": dict(zip(nm.FEATURES, final.coef))}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if dev:
        (LOG_DIR / "dev.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        art = nm.NarArtifact(model=final.__dict__, calibration={"tau": tau, **lam},
                             periods={k: list(v) if isinstance(v, tuple) else v for k, v in periods.items()},
                             fitted_at=datetime.now(JST).isoformat(timespec="seconds"), data=db_info(),
                             metrics={"valid": metrics, "baseline_model": final_b.__dict__, "tau_baseline": tau_b,
                                      "l2": l2, "l2_baseline": l2b},
                             notes=["検証期間で L2・温度・λ を選び、学習+検証で当てはめ直したモデル(設計 9章 中8)"])
        nm.save_artifact(art)
        (LOG_DIR / "train.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    check_central_freeze()
    return out


CALCHECK = LOG_DIR / "calcheck.json"
CAL_V1, CAL_V2 = ("2026-01-01", "2026-03-31"), ("2026-04-01", "2026-06-30")
CAL_L2 = 0.001  # 11章 v2: L2 は固定(0.003 との差は 0.0007。候補の端)


def chosen_method() -> str:
    """calcheck で順向きの確認に通った方法。未実施・通らなければ例外(判定・保存に進ませない)。"""
    if not CALCHECK.exists():
        raise RuntimeError("先に calcheck を実行してください(11章 v2)")
    d = json.loads(CALCHECK.read_text(encoding="utf-8"))
    if not d.get("chosen"):
        raise RuntimeError("calcheck で通った方法がありません(判定はしない。相談する)")
    return d["chosen"]


def _cal_eval(model, rows, tau, calib) -> dict:
    p = probs_of(model, rows, tau)
    win_pred = np.concatenate(p)
    win_act = np.concatenate([[1.0 if r.finish[k] == 1 else 0.0 for k in r.keys] for r in rows])
    t3_pred = np.concatenate([top3_probs(x, calib) for x in p])
    t3_act = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    cw, c3 = calibration_groups(win_pred, win_act), calibration_groups(t3_pred, t3_act)
    return {"races": len(rows), "win": cw, "top3": c3, "pass": bool(cw["pass"] and c3["pass"]),
            "low_group_eligible_top3": c3["groups"][0]["eligible"], "logloss": float(race_ll(p, rows).mean())}


def run_calcheck() -> dict:
    """3着内の校正の直し方の確認(11章 v2)。判定と同じ流れ: 01〜03 で τ・変換を選ぶ → 2024-01〜2026-03 で当てはめ直す
    → 04〜06 で評価(順向き = 合否)。参考に逆向き(04〜06 で選び 01〜03 で評価、当てはめ直しなし)。判定の期間は読まない。"""
    check_central_freeze()
    rows = nm.subset(nm.build_dataset(end=CAL_V2[1], rows_from=DEFAULT["train"][0]), nm.FEATURES)
    train, v1, v2 = in_period(rows, DEFAULT["train"]), in_period(rows, CAL_V1), in_period(rows, CAL_V2)
    fit = lambda rs: fit_conditional_logit(rs, CAL_L2, feature_names=list(nm.FEATURES), stage_weights=STAGE_WEIGHTS)  # noqa: E731
    tau_of = lambda m, rs: fit_temperature([({i: float(x) for i, x in enumerate(pp)}, winner_idx(r))  # noqa: E731
                                            for pp, r in zip(probs_of(m, rs), rs)])
    m_a, m_b = fit(train), fit(train + v1)
    out = {"periods": {"train": DEFAULT["train"], "select": CAL_V1, "check": CAL_V2}, "l2": CAL_L2, "methods": {}, "chosen": None}
    tau_f, tau_r = tau_of(m_a, v1), tau_of(m_a, v2)
    for method in (nm.METHOD_LAMBDA, nm.METHOD_LOGISTIC):  # 事前に決めた順番
        cal_f = nm.fit_top3_calibration(probs_of(m_a, v1, tau_f), v1, method)
        cal_r = nm.fit_top3_calibration(probs_of(m_a, v2, tau_r), v2, method)
        fwd = _cal_eval(m_b, v2, tau_f, cal_f)
        rev = _cal_eval(m_a, v1, tau_r, cal_r)
        out["methods"][method] = {"forward": {"tau": tau_f, "calib": cal_f, **fwd}, "reverse(参考)": {"tau": tau_r, "calib": cal_r, **rev}}
        if fwd["pass"]:
            out["chosen"] = method
            break
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    CALCHECK.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    check_central_freeze()
    return out


def run_judge() -> dict:
    """凍結して、合否の判定の期間で1回だけ評価する。判定済みなら何もしない。"""
    out_path = LOG_DIR / "judge.json"
    if out_path.exists():
        raise RuntimeError("合否の判定は実施済みです(1回だけ)")
    art = nm.load_artifact()
    if art is None:
        raise RuntimeError("config/nar_model.json がありません(先に train)")
    FREEZE.write_text(json.dumps({"frozen_at": datetime.now(JST).isoformat(timespec="seconds"),
                                  "nar_model.json": sha(nm.MODEL_PATH), "nar_model.py": sha(ROOT / "src" / "keiba_ai" / "nar_model.py"),
                                  "train_nar.py": sha(Path(__file__)), "holdout": HOLDOUT}, ensure_ascii=False, indent=1), encoding="utf-8")
    model = ConditionalLogit(**art.model)
    base = ConditionalLogit(**art.metrics["baseline_model"])
    rows = in_period(nm.build_dataset(end=HOLDOUT[1], rows_from=HOLDOUT[0]), HOLDOUT)
    lam = {k: v for k, v in art.calibration.items() if k != "tau"}  # 学習と同じ変換(nar_model.top3_from_win)
    lam.setdefault("method", nm.METHOD_LAMBDA)
    rows_m = nm.subset(rows, nm.FEATURES)
    rows_b = nm.subset(rows, nm.BASELINE_FEATURES)
    pm = probs_of(model, rows_m, art.calibration["tau"])
    pb = probs_of(base, rows_b, art.metrics["tau_baseline"])
    m = evaluate_with(pm, pb, rows_m, lam)
    m["pass_calibration"] = m["calibration_win"]["pass"] and m["calibration_top3"]["pass"]
    m["pass_information"] = m["improve_vs_baseline_ci95"][0] > 0
    m["pass"] = m["pass_calibration"] and m["pass_information"]
    out_path.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return m


def evaluate_with(pm, pb, rows, lam) -> dict:
    """evaluate と同じ計算を、確率を外から渡して行う(基準のモデルは特徴量の列が違うため)。"""
    class _Fixed:
        def __init__(self, probs):
            self.probs = probs
            self.i = -1

        def win_probabilities(self, X):
            self.i += 1
            return self.probs[self.i]

    return evaluate(_Fixed(pm), _Fixed(pb), rows, 1.0, 1.0, lam)


def main(argv: list[str]) -> None:
    mode = argv[0] if argv else "dev"
    if mode == "judge":
        res = run_judge()
    elif mode == "calcheck":
        res = run_calcheck()
    else:
        res = run_train(dev=(mode == "dev"))
    print(json.dumps(res, ensure_ascii=False, indent=1)[:6000])


if __name__ == "__main__":
    main(sys.argv[1:])
