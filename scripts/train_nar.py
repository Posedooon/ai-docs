"""地方競馬モデルの学習・検証・凍結・合否の判定(reports/phase28_nar_model_design.md v2)。

使い方:
  python scripts/train_nar.py dev     … 今あるデータで動作確認(学習 2026-01〜04、検証 05〜06)。結果は reports/phase28_logs/dev.json(正式ではない)
  python scripts/train_nar.py calcheck … 3着内の校正の直し方の確認(11章 v2。01〜03 で選び 04〜06 で確かめる。判定の期間は読まない)
  python scripts/train_nar.py train   … 期間の規則で学習・検証(3着内の変換は calcheck で通った方法) → 学習+検証で当てはめ直して config/nar_model.json に保存(2026-06-30 までしか読まない)
  python scripts/train_nar.py calcheck3 … 方法3(2・3着の強さを別に学ぶ、12章 v2)の確認。順向き・逆向きの両方の合格で選ぶ(判定の期間は読まない)
  python scripts/train_nar.py calcheck5 … 方法5(方法3 + isotonic の g、14章 v3)の確認。g は学習期間の窓で作り、両方の向きで選ぶ
  python scripts/train_nar.py judge --confirmed … 凍結(reports/nar_model_freeze.json)して、合否の判定の期間(2026-07〜09)で1回だけ評価
                                     (calcheck3 の方法と同じ・期間全体の確認に合格・ユーザーの確認の後だけ)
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
        out.append(nm.apply_tau(model.win_probabilities(r.X), tau))  # 予想(nar_predict)と同じ関数(phase51 12章 中6e)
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


def top3_probs(win: np.ndarray, calib, X: np.ndarray | None = None) -> np.ndarray:
    """勝率 → 3着内率(phase28 11章 v2: nar_model.top3_from_win に一本化)。calib が (λ2, λ3) の組なら方法1として扱う。
    方法3(12章 v2)は X(FEATURES の並び)が必要。"""
    if not isinstance(calib, dict):
        calib = {"method": nm.METHOD_LAMBDA, "lam2": calib[0], "lam3": calib[1]}
    return nm.top3_from_win(win, calib, X)


def evaluate(model, base, rows, tau, tau_b, lam) -> dict:
    """rows は FEATURES の並び(方法3の場所のモデルが r.X を使う)。"""
    pm, pb, pk = probs_of(model, rows, tau), probs_of(base, rows, tau_b), market_probs(rows)
    llm, llb, llk = race_ll(pm, rows), race_ll(pb, rows), race_ll(pk, rows)
    dates = [r.date for r in rows]
    win_pred = np.concatenate(pm)
    win_act = np.concatenate([[1.0 if r.finish[k] == 1 else 0.0 for k in r.keys] for r in rows])
    t3s = [top3_probs(p, lam, r.X) for p, r in zip(pm, rows)]
    t3_pred = np.concatenate(t3s)
    t3_act = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    # 本命(3着内率が最大)と1番人気(確定オッズ)の3着内(参考)
    hon, fav = [], []
    for p, r, t3 in zip(pm, rows, t3s):
        h = r.keys[nm.honmei_index(t3, p)]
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
    placey = method in (nm.METHOD_PLACE, nm.METHOD_ISOTONIC)
    place = nm.fit_place_model(nm.subset(train, nm.FEATURES), CAL_L2) if placey else None
    lam = nm.fit_top3_calibration(pv, va, nm.METHOD_PLACE if placey else method, place_model=place)
    lam_pre = lam
    if method == nm.METHOD_ISOTONIC:  # 14章: g は calcheck5.json から読む(作り直さない)
        lam = {**lam, "method": nm.METHOD_ISOTONIC, "iso": json.loads(CALCHECK5.read_text(encoding="utf-8"))["iso"]}
    metrics = evaluate_with(pv, probs_of(base, nm.subset(valid, nm.BASELINE_FEATURES), tau_b), va, lam)
    # 12章 v2 中5・14章: 期間全体(01〜06)で選び同じ期間で評価した校正(と方法5は条件2・情報量)も満たすこと(判定に進む条件)
    ok = metrics["calibration_win"]["pass"] and metrics["calibration_top3"]["pass"]
    if method == nm.METHOD_ISOTONIC:
        c2 = _cond2(model, va, tau, lam_pre, lam)
        metrics["cond2"] = c2
        ok = ok and c2["pass"] and metrics["improve_vs_baseline_ci95"][0] > 0
    metrics["full_period_check_pass"] = bool(ok)
    if placey:
        metrics.update(_cal_detail(model, va, tau, lam))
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
    calib_saved = dict(lam)
    if placey:  # 場所のモデルも学習+検証で当てはめ直す(λ は検証期間で選んだ値、g は変えない)
        calib_saved["place_model"] = nm.fit_place_model(both, CAL_L2)
    lam_log = {k: v for k, v in lam.items() if k not in ("place_model", "iso")}
    out = {"periods": periods, "rows": {"train": len(train), "valid": len(valid)}, "l2": l2, "l2_scores": scores,
           "l2_baseline": l2b, "tau": tau, "tau_baseline": tau_b, "lam": lam_log, "valid_metrics": metrics,
           "coef": dict(zip(nm.FEATURES, final.coef)), "code": _code_info()}
    if placey:
        out["coef_place"] = dict(zip(nm.FEATURES, calib_saved["place_model"]["coef"]))
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if dev:
        (LOG_DIR / "dev.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        art = nm.NarArtifact(model=final.__dict__, calibration={"tau": tau, **calib_saved},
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


CALCHECK3 = LOG_DIR / "calcheck3.json"
CALCHECK5 = LOG_DIR / "calcheck5.json"


def chosen_method() -> str:
    """14章 v3: calcheck5 で順向き・逆向きの両方に通った方法(方法5)。calcheck5.json が無い・通らなければ例外
    (calcheck3・calcheck の方法には戻らない。判定・保存に進ませない)。"""
    if not CALCHECK5.exists():
        raise RuntimeError("先に calcheck5 を実行してください(14章 v3。calcheck3・calcheck の方法には戻らない)")
    d = json.loads(CALCHECK5.read_text(encoding="utf-8"))
    m = d.get("chosen")
    if not m or not (d["methods"][m]["forward"]["pass"] and d["methods"][m]["reverse"]["pass"]):
        raise RuntimeError("calcheck5 で両方の向きに通った方法がありません(判定はしない。相談する)")
    return m


def _cond2(model, rows, tau, cal_pre, cal_post) -> dict:
    """14章 v3 中3: 合格の条件2。3着内の 0/1 の対数損失と Brier の差(g の後 − 前、1頭あたり)の開催日ブロックの 95% 区間の上限が、
    それぞれ +0.001・+0.0005 以下。"""
    p = probs_of(model, rows, tau)
    pre = np.concatenate([top3_probs(x, cal_pre, r.X) for x, r in zip(p, rows)])
    post = np.concatenate([top3_probs(x, cal_post, r.X) for x, r in zip(p, rows)])
    act = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    dates = [r.date for r in rows for _ in r.keys]

    def ll(q):
        q = np.clip(q, 1e-9, 1 - 1e-9)
        return -(act * np.log(q) + (1 - act) * np.log(1 - q))

    d_ll, d_br = ll(post) - ll(pre), (post - act) ** 2 - (pre - act) ** 2
    ci_ll, ci_br = block_ci(d_ll, dates), block_ci(d_br, dates)
    return {"logloss_diff": float(d_ll.mean()), "logloss_diff_ci95": ci_ll, "brier_diff": float(d_br.mean()),
            "brier_diff_ci95": ci_br, "pass": bool(ci_ll[1] <= 0.001 and ci_br[1] <= 0.0005)}


def _code_info() -> dict:
    return {"nar_model.py": sha(ROOT / "src" / "keiba_ai" / "nar_model.py"), "train_nar.py": sha(Path(__file__))}


def run_calcheck3() -> dict:
    """方法3の確認(12章 v2)。11章 v2 と同じ流れ: 学習期間で勝率・場所のモデル → 01〜03 で τ・λ → 2024-01〜2026-03 で両方を
    当てはめ直し → 04〜06 で評価(順向き)。逆向き: 04〜06 で選び 01〜03 で評価(当てはめ直しなし)。両方の合格で選ぶ。判定の期間は読まない。"""
    check_central_freeze()
    rows = nm.subset(nm.build_dataset(end=CAL_V2[1], rows_from=DEFAULT["train"][0]), nm.FEATURES)
    train, v1, v2 = in_period(rows, DEFAULT["train"]), in_period(rows, CAL_V1), in_period(rows, CAL_V2)
    fit = lambda rs: fit_conditional_logit(rs, CAL_L2, feature_names=list(nm.FEATURES), stage_weights=STAGE_WEIGHTS)  # noqa: E731
    tau_of = lambda m, rs: fit_temperature([({i: float(x) for i, x in enumerate(pp)}, winner_idx(r))  # noqa: E731
                                            for pp, r in zip(probs_of(m, rs), rs)])
    m_a, m_b = fit(train), fit(train + v1)
    g_a, g_b = nm.fit_place_model(train, CAL_L2), nm.fit_place_model(train + v1, CAL_L2)
    tau_f, tau_r = tau_of(m_a, v1), tau_of(m_a, v2)
    method = nm.METHOD_PLACE
    cal_f = nm.fit_top3_calibration(probs_of(m_a, v1, tau_f), v1, method, place_model=g_a)
    cal_f_b = {**cal_f, "place_model": g_b}  # (a) の λ を、当てはめ直した場所のモデルに当てる
    cal_r = nm.fit_top3_calibration(probs_of(m_a, v2, tau_r), v2, method, place_model=g_a)
    fwd = {**_cal_eval(m_b, v2, tau_f, cal_f_b), **_cal_detail(m_b, v2, tau_f, cal_f_b), "sim_pass_rate": sim_pass_rate(m_b, v2, tau_f, cal_f_b)}
    rev = {**_cal_eval(m_a, v1, tau_r, cal_r), **_cal_detail(m_a, v1, tau_r, cal_r), "sim_pass_rate": sim_pass_rate(m_a, v1, tau_r, cal_r)}
    # 場所のモデルの 01〜03 での2・3着の尤度(過学習の確認、軽微2)と λ が範囲の端か(軽微3)
    from keiba_ai.model_v2 import ConditionalLogit as _CL
    place_ll = float(np.mean([v for v in _stage23_ll(_CL(**g_a), v1)]))
    edge = lambda c: [k for k in ("lam2", "lam3") if min(abs(c[k] - b) for b in nm._LAM_BOUNDS) < 1e-3]  # noqa: E731
    strip = lambda c: {k: v for k, v in c.items() if k != "place_model"}  # noqa: E731
    out = {"periods": {"train": DEFAULT["train"], "select": CAL_V1, "check": CAL_V2}, "l2": CAL_L2,
           "methods": {method: {"forward": {"tau": tau_f, "calib": strip(cal_f), "lam_at_edge": edge(cal_f), **fwd},
                                "reverse": {"tau": tau_r, "calib": strip(cal_r), "lam_at_edge": edge(cal_r), **rev}}},
           "place_stage23_logloss_v1": place_ll,
           "coef": {"win": dict(zip(nm.FEATURES, m_a.coef)), "place": dict(zip(nm.FEATURES, g_a["coef"]))},
           "code": _code_info(), "data": db_info(), "chosen": None}
    if fwd["pass"] and rev["pass"]:
        out["chosen"] = method
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    CALCHECK3.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    check_central_freeze()
    return out


WINDOW_TARGETS = (("2024-10-01", "2024-12-31"), ("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-30"),
                  ("2025-07-01", "2025-09-30"), ("2025-10-01", "2025-12-31"))


def _prev_quarter(start: str) -> tuple[str, str]:
    y, m = int(start[:4]), int(start[5:7])
    y, m = (y - 1, m + 9) if m <= 3 else (y, m - 3)
    s = f"{y:04d}-{m:02d}-01"
    return s, _month_end(f"{y:04d}-{m + 2:02d}")


def window_plan() -> list[dict]:
    """14章 v2: g を作る窓。対象の四半期 T ごとに、学習 = 2024-01-01〜(T の2つ前の四半期の末)、選択 = T の1つ前の四半期。"""
    out = []
    for t0, t1 in WINDOW_TARGETS:
        s0, s1 = _prev_quarter(t0)
        out.append({"train": ("2024-01-01", (datetime.fromisoformat(s0) - timedelta(days=1)).strftime("%Y-%m-%d")),
                    "select": (s0, s1), "target": (t0, t1)})
    return out


def _window_preds(rows) -> tuple[list[dict], list[np.ndarray], list[np.ndarray]]:
    """窓ごとに当てはめ・選択して、対象の四半期の方法3の3着内率(4頭以上のレース)と実際を返す。rows は FEATURES の並び。"""
    fit = lambda rs: fit_conditional_logit(rs, CAL_L2, feature_names=list(nm.FEATURES), stage_weights=STAGE_WEIGHTS)  # noqa: E731
    recs, p3s, acts = [], [], []
    for w in window_plan():
        tr, sel, tgt = in_period(rows, w["train"]), in_period(rows, w["select"]), in_period(rows, w["target"])
        m, g = fit(tr), nm.fit_place_model(tr, CAL_L2)
        tau = fit_temperature([({i: float(x) for i, x in enumerate(pp)}, winner_idx(r)) for pp, r in zip(probs_of(m, sel), sel)])
        cal = nm.fit_top3_calibration(probs_of(m, sel, tau), sel, nm.METHOD_PLACE, place_model=g)
        tg = [r for r in tgt if len(r.keys) > 3]
        p3 = np.concatenate([top3_probs(x, cal, r.X) for x, r in zip(probs_of(m, tg, tau), tg)])
        a = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in tg])
        recs.append({**{k: list(v) for k, v in w.items()}, "train_rows": len(tr), "train_max_date": max(r.date for r in tr),
                     "tau": tau, "lam2": cal["lam2"], "lam3": cal["lam3"],
                     "lam_at_edge": [k for k in ("lam2", "lam3") if min(abs(cal[k] - b) for b in nm._LAM_BOUNDS) < 1e-3],
                     "target_horses": int(len(p3)), "p3_quantiles": np.quantile(p3, [0.01, 0.05, 0.1, 0.25, 0.5]).tolist()})
        p3s.append(p3)
        acts.append(a)
    return recs, p3s, acts


def _iso_extra(model, rows, tau, cal_pre, cal_post, iso_a, iso_b) -> dict:
    """方法5の記録(合否には使わない): g の前後の一番低い群、20群、場ごと、範囲の外の割合、合計のずれ、勝率の下限に当たった割合、
    g を窓の一部で当てはめたときの差(中2 の読み方)、λ を ±0.05 ずらしたときの一番低い群。"""
    p = probs_of(model, rows, tau)
    pre = [top3_probs(x, cal_pre, r.X) for x, r in zip(p, rows)]
    post = [top3_probs(x, cal_post, r.X) for x, r in zip(p, rows)]
    P0, P1 = np.concatenate(pre), np.concatenate(post)
    A = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    W = np.concatenate(p)
    big = np.concatenate([[len(r.keys) > 3] * len(r.keys) for r in rows])
    track = np.concatenate([[r.race_id[4:6]] * len(r.keys) for r in rows])
    iso = cal_post["iso"]

    def low(P):
        g = np.array_split(np.argsort(P), 8)[0]
        return g, float(A[g].sum() / P[g].sum())

    g_low, r_post = low(P1)
    _, r_pre = low(P0)
    by_track = {}
    for t in sorted(set(track[g_low])):
        ix = g_low[track[g_low] == t]
        by_track[t] = {"n": int(len(ix)), "ratio": float(A[ix].sum() / P1[ix].sum())}
    sums = np.array([q.sum() for q, r in zip(post, rows) if len(r.keys) > 3])
    heads = np.array([len(r.keys) for r in rows if len(r.keys) > 3])
    dev = {str(h): {"median": float(np.median(sums[heads == h] - 3)), "p95_abs": float(np.quantile(np.abs(sums[heads == h] - 3), 0.95))}
           for h in sorted(set(heads.tolist()))}
    pm = float(np.median(P0[g_low]))
    ra, rb = float(nm.apply_iso(pm, iso_a) / pm), float(nm.apply_iso(pm, iso_b) / pm)
    sens = {}
    for d in (-0.05, 0.05):
        c = {**cal_post, "lam2": cal_post["lam2"] + d, "lam3": cal_post["lam3"] + d}
        sens[str(d)] = low(np.concatenate([top3_probs(x, c, r.X) for x, r in zip(p, rows)]))[1]
    raw_iso = np.concatenate([nm.apply_iso(q0, iso) for q0, r in zip(pre, rows) if len(r.keys) > 3])
    return {"top3_low_ratio_pre_g": r_pre, "top3_low_ratio_post_g": r_post,
            "calibration_top3_20groups": calibration_groups(P1, A, groups=20),
            "low_group_by_track": by_track,
            "out_of_range_share": {"below": float((P0[big] < iso["x"][0]).mean()), "above": float((P0[big] > iso["x"][-1]).mean())},
            "sum_minus3_by_head": dev, "floor_by_win_share": float((raw_iso < W[big]).mean()),
            "g_ratio_at_low_median": {"p3_median_low_group": pm, "g_2024Q4_only": ra, "g_2025_only": rb, "diff": abs(ra - rb),
                                      "consult_before_judge": abs(ra - rb) >= 0.1},
            "lam_shift_low_ratio": sens,
            "p3_quantiles_pre_g": np.quantile(P0[big], [0.01, 0.05, 0.1, 0.25, 0.5]).tolist()}


def run_calcheck5() -> dict:
    """方法5の確認(14章 v3)。g は学習期間の中の窓(2024Q4〜2025Q4)で1回だけ作る。順向き・逆向きは calcheck3 と同じ流れで、
    両方の向きで「8群の校正」と「条件2(対数損失・Brier が悪くならない)」を満たしたときだけ選ぶ。判定の期間は読まない。"""
    check_central_freeze()
    rows = nm.subset(nm.build_dataset(end=CAL_V2[1], rows_from=DEFAULT["train"][0]), nm.FEATURES)
    trainp = in_period(rows, DEFAULT["train"])
    recs, p3s, acts = _window_preds(trainp)
    iso = nm.fit_iso(np.concatenate(p3s), np.concatenate(acts))
    iso_a = nm.fit_iso(p3s[0], acts[0])
    iso_b = nm.fit_iso(np.concatenate(p3s[1:]), np.concatenate(acts[1:]))
    v1, v2 = in_period(rows, CAL_V1), in_period(rows, CAL_V2)
    fit = lambda rs: fit_conditional_logit(rs, CAL_L2, feature_names=list(nm.FEATURES), stage_weights=STAGE_WEIGHTS)  # noqa: E731
    tau_of = lambda m, rs: fit_temperature([({i: float(x) for i, x in enumerate(pp)}, winner_idx(r))  # noqa: E731
                                            for pp, r in zip(probs_of(m, rs), rs)])
    m_a, m_b = fit(trainp), fit(trainp + v1)
    g_a, g_b = nm.fit_place_model(trainp, CAL_L2), nm.fit_place_model(trainp + v1, CAL_L2)
    tau_f, tau_r = tau_of(m_a, v1), tau_of(m_a, v2)
    pre_f = {**nm.fit_top3_calibration(probs_of(m_a, v1, tau_f), v1, nm.METHOD_PLACE, place_model=g_a), "place_model": g_b}
    pre_r = nm.fit_top3_calibration(probs_of(m_a, v2, tau_r), v2, nm.METHOD_PLACE, place_model=g_a)
    method = nm.METHOD_ISOTONIC
    strip = lambda c: {k: v for k, v in c.items() if k not in ("place_model", "iso")}  # noqa: E731
    res = {}
    for name, model, rs, tau, pre in (("forward", m_b, v2, tau_f, pre_f), ("reverse", m_a, v1, tau_r, pre_r)):
        post = {**pre, "method": method, "iso": iso}
        ev = _cal_eval(model, rs, tau, post)
        c2 = _cond2(model, rs, tau, pre, post)
        res[name] = {"tau": tau, "calib": strip(post), **ev, **_cal_detail(model, rs, tau, post),
                     "sim_pass_rate_pre_g(参考)": sim_pass_rate(model, rs, tau, pre),
                     **_iso_extra(model, rs, tau, pre, post, iso_a, iso_b),
                     "pass_calibration": ev["pass"], "cond2": c2, "pass": bool(ev["pass"] and c2["pass"])}
    out = {"periods": {"train": DEFAULT["train"], "select": CAL_V1, "check": CAL_V2}, "l2": CAL_L2,
           "iso": iso, "iso_2024Q4_only": iso_a, "iso_2025_only": iso_b, "windows": recs,
           "methods": {method: res}, "code": _code_info(), "data": db_info(),
           "coef": {"win": dict(zip(nm.FEATURES, m_a.coef)), "place": dict(zip(nm.FEATURES, g_a["coef"]))},
           "consult_before_judge": bool(any(res[k]["g_ratio_at_low_median"]["consult_before_judge"] for k in res)),
           "chosen": method if (res["forward"]["pass"] and res["reverse"]["pass"]) else None}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    CALCHECK5.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    check_central_freeze()
    return {k: v for k, v in out.items() if k not in ("iso", "iso_2024Q4_only", "iso_2025_only", "coef")}


def _stage23_ll(model, rows) -> list[float]:
    """2着・3着の段階の負の対数尤度(1レースあたり、2・3着の合計)。"""
    out = []
    for r in rows:
        s = model.scores(r.X)
        order = sorted((i for i, k in enumerate(r.keys) if r.finish[k] < nm.DNF_POSITION),
                       key=lambda i: (r.finish[r.keys[i]], r.horse_numbers.get(r.keys[i], 0)))[:3]
        if len(order) < 3:
            continue
        rest = [i for i in range(len(r.keys)) if i != order[0]]
        ll = 0.0
        for pick in order[1:]:
            z = s[rest]
            ll += float(np.log(np.exp(z - z.max()).sum()) + z.max() - s[pick])
            rest.remove(pick)
        out.append(ll)
    return out


def _cal_eval(model, rows, tau, calib) -> dict:
    p = probs_of(model, rows, tau)
    win_pred = np.concatenate(p)
    win_act = np.concatenate([[1.0 if r.finish[k] == 1 else 0.0 for k in r.keys] for r in rows])
    t3_pred = np.concatenate([top3_probs(x, calib, r.X) for x, r in zip(p, rows)])
    t3_act = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    cw, c3 = calibration_groups(win_pred, win_act), calibration_groups(t3_pred, t3_act)
    return {"races": len(rows), "win": cw, "top3": c3, "pass": bool(cw["pass"] and c3["pass"]),
            "low_group_eligible_top3": c3["groups"][0]["eligible"], "logloss": float(race_ll(p, rows).mean())}


def _cal_detail(model, rows, tau, calib) -> dict:
    """12章 v2 の記録: 一番低い群のポアソン区間・内訳(1着の分と2・3着の分)・DB の外の印・頭数、連対の校正、本命の入れ替わり。"""
    from scipy.stats import chi2

    p = probs_of(model, rows, tau)
    fp = [nm.finish_probs(x, calib, r.X) for x, r in zip(p, rows)]
    t3 = np.concatenate([f[1] for f in fp])
    t2 = np.concatenate([f[0] for f in fp])
    win = np.concatenate(p)
    act3 = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    act2 = np.concatenate([[1.0 if r.finish[k] <= 2 else 0.0 for k in r.keys] for r in rows])
    io = nm.FEATURES.index("outside_db")
    out_flag = np.concatenate([r.X[:, io] for r in rows])
    head = np.concatenate([[len(r.keys)] * len(r.keys) for r in rows])
    low = np.array_split(np.argsort(t3), 8)[0]
    a, e = float(act3[low].sum()), float(t3[low].sum())
    ci = (chi2.ppf(0.025, 2 * a) / 2 if a > 0 else 0.0, chi2.ppf(0.975, 2 * a + 2) / 2)

    def part(mask):
        ix = low[mask[low]]
        return {"n": int(len(ix)), "expected": float(t3[ix].sum()), "actual": float(act3[ix].sum()),
                "ratio": float(act3[ix].sum() / t3[ix].sum()) if len(ix) and t3[ix].sum() > 0 else None}

    swaps, swap_hit = 0, []
    for x, r, f in zip(p, rows, fp):
        h3, h1 = nm.honmei_index(f[1], x), int(np.argmax(x))
        if h3 != h1:
            swaps += 1
            swap_hit.append(1.0 if r.finish[r.keys[h3]] <= 3 else 0.0)
    return {"top3_low_group": {"expected": e, "actual": a, "ratio": a / e, "ratio_poisson95": [ci[0] / e, ci[1] / e],
                               "expected_from_win": float(win[low].sum()), "expected_from_2nd3rd": float(e - win[low].sum()),
                               "outside_db_0": part(out_flag == 0), "outside_db_1": part(out_flag == 1),
                               "head_9_11": part((head >= 9) & (head <= 11)), "head_other": part((head < 9) | (head > 11))},
            "calibration_top2_ref": calibration_groups(t2, act2),
            "honmei_swapped_share": swaps / len(rows), "honmei_swapped_top3": float(np.mean(swap_hit)) if swap_hit else None}


def sim_pass_rate(model, rows, tau, calib, n_sim: int = 1000, seed: int = 0) -> dict:
    """12章 v2 中3: モデル自身の確率から着順を擬似的に引き直したときの、校正(勝率・3着内)の合格率(解釈のための記録)。
    1着は勝率、2・3着は方法の変換と同じ選ばれ方(方法1は勝率^λ、方法3は softmax(λ·s))で引く。"""
    rng = np.random.default_rng(seed)
    p = probs_of(model, rows, tau)
    t3 = [top3_probs(x, calib, r.X) for x, r in zip(p, rows)]
    win_all, t3_all = np.concatenate(p), np.concatenate(t3)
    gw = np.empty(len(win_all), int)
    g3 = np.empty(len(t3_all), int)
    for g, ix in enumerate(np.array_split(np.argsort(win_all), 8)):
        gw[ix] = g
    for g, ix in enumerate(np.array_split(np.argsort(t3_all), 8)):
        g3[ix] = g
    exp_w = np.bincount(gw, weights=win_all, minlength=8)
    exp_3 = np.bincount(g3, weights=t3_all, minlength=8)
    cw, c3 = np.zeros((n_sim, 8)), np.zeros((n_sim, 8))
    sims = np.arange(n_sim)
    start = 0
    for x, r in zip(p, rows):
        n = len(x)
        if calib.get("method") in (nm.METHOD_PLACE, nm.METHOD_ISOTONIC):  # 方法5は g をかける前のモデルで引く(参考)
            s = nm.place_scores(r.X, calib["place_model"])
        else:
            s = np.log(np.clip(x, 1e-300, None))
        a2, a3 = calib.get("lam2", 1.0) * s, calib.get("lam3", 1.0) * s
        first = rng.choice(n, size=n_sim, p=x)
        w2 = np.exp(a2 - a2.max())[None, :].repeat(n_sim, 0)
        w2[sims, first] = 0.0
        second = (np.cumsum(w2, 1) / w2.sum(1, keepdims=True) > rng.random(n_sim)[:, None]).argmax(1)
        w3 = np.exp(a3 - a3.max())[None, :].repeat(n_sim, 0)
        w3[sims, first] = 0.0
        w3[sims, second] = 0.0
        third = (np.cumsum(w3, 1) / w3.sum(1, keepdims=True) > rng.random(n_sim)[:, None]).argmax(1) if n > 2 else second
        np.add.at(cw, (sims, gw[start + first]), 1.0)
        for pos in (first, second) + ((third,) if n > 2 else ()):
            np.add.at(c3, (sims, g3[start + pos]), 1.0)
        start += n

    def passed(c, e):
        elig = e >= MIN_EXPECTED
        if elig.sum() < 4:
            return np.zeros(len(c), bool)
        ratio = c[:, elig] / e[elig]
        return np.all((ratio >= 0.85) & (ratio <= 1.15), axis=1)

    pw, p3 = passed(cw, exp_w), passed(c3, exp_3)
    return {"n_sim": n_sim, "win": float(pw.mean()), "top3": float(p3.mean()), "both": float((pw & p3).mean())}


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


def judge_guard(art, confirmed: bool) -> None:
    """12章 v2 重大3: 判定に進む前の確認。calcheck3 で両方の向きに通った方法と保存したモデルの方法が同じで、
    train の期間全体の確認が合格していて、ユーザーの確認(--confirmed)があること。"""
    if not confirmed:
        raise RuntimeError("合否の判定はユーザーの確認の後に --confirmed を付けて実行する")
    if art is None:
        raise RuntimeError("config/nar_model.json がありません(先に train)")
    method = chosen_method()
    cal = art.calibration
    if cal.get("method") != method or "place_model" not in cal:
        raise RuntimeError(f"保存したモデルの方法({cal.get('method')})が calcheck5 の方法({method})と違います(train し直す)")
    want = json.loads(CALCHECK5.read_text(encoding="utf-8"))["iso"]["sha256"]
    iso = cal.get("iso") or {}
    if not iso or nm.iso_hash(iso["x"], iso["y"]) != want or iso.get("sha256") != want:
        raise RuntimeError("保存したモデルの g が calcheck5 の g と違います(train し直す)")
    if not art.metrics.get("valid", {}).get("full_period_check_pass"):
        raise RuntimeError("期間全体の確認(12章 v2 中5)に通っていないため判定しない")


def run_judge(confirmed: bool = False) -> dict:
    """凍結して、合否の判定の期間で1回だけ評価する。判定済みなら何もしない。"""
    out_path = LOG_DIR / "judge.json"
    if out_path.exists():
        raise RuntimeError("合否の判定は実施済みです(1回だけ)")
    art = nm.load_artifact()
    judge_guard(art, confirmed)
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
        res = run_judge(confirmed="--confirmed" in argv[1:])
    elif mode == "calcheck":
        res = run_calcheck()
    elif mode == "calcheck3":
        res = run_calcheck3()
    elif mode == "calcheck5":
        res = run_calcheck5()
    else:
        res = run_train(dev=(mode == "dev"))
    print(json.dumps(res, ensure_ascii=False, indent=1)[:6000])


if __name__ == "__main__":
    main(sys.argv[1:])
