"""phase73: 地方の3着内率の表示の補正(reports/phase73_nar_display_top3_design.md v2)。

- g(本番の方法2の3着内率 → 実際の率の isotonic)を、学習期間の中の窓(2024Q4〜2025Q4)の予測だけで 1 回作る(phase28 14章と同じ窓)。
- 本番のモデル(config/nar_model.json)で 2026-01〜03・04〜06 を予測し、g の前と後を比べる(2.2 の採用の基準)。
- 2026-07〜09 は読まない(build_dataset の end = 2026-06-30)。nar_model.py・train_nar.py は変えない(読んで使うだけ)。
    uv run python scripts/nar_top3_display_fit.py          確かめ(reports/phase73_logs/fit.json)。採用なら config/nar_top3_display.json を書く
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import train_nar as tn  # noqa: E402
from keiba_ai import nar_display as nd  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import ConditionalLogit, fit_conditional_logit  # noqa: E402
from keiba_ai.probabilities import fit_temperature  # noqa: E402

LOG = ROOT / "reports" / "phase73_logs" / "fit.json"
QUARTERS = (("2026-01-01", "2026-03-31"), ("2026-04-01", "2026-06-30"))


def window_preds(rows, l2: float):
    """窓ごとに勝率のモデルを当てはめ、1 つ前の四半期で τ・λ・a・b(方法2)を選び、対象の四半期の3着内率(4 頭以上)と実際を返す。"""
    recs, p3s, acts = [], [], []
    for w in tn.window_plan():
        tr, sel, tgt = tn.in_period(rows, w["train"]), tn.in_period(rows, w["select"]), tn.in_period(rows, w["target"])
        m = fit_conditional_logit(tr, l2, feature_names=list(nm.FEATURES), stage_weights=tn.STAGE_WEIGHTS)
        tau = fit_temperature([({i: float(x) for i, x in enumerate(pp)}, tn.winner_idx(r)) for pp, r in zip(tn.probs_of(m, sel), sel)])
        cal = nm.fit_top3_calibration(tn.probs_of(m, sel, tau), sel, nm.METHOD_LOGISTIC)
        tg = [r for r in tgt if len(r.keys) > 3]
        p3 = np.concatenate([nm.top3_from_win(x, cal) for x in tn.probs_of(m, tg, tau)])
        a = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in tg])
        recs.append({**{k: list(v) for k, v in w.items()}, "train_rows": len(tr), "train_max_date": max(r.date for r in tr), "tau": tau,
                     **{k: cal[k] for k in ("lam2", "lam3", "a", "b")}, "target_horses": int(len(p3))})
        p3s.append(p3)
        acts.append(a)
    return recs, p3s, acts


def evaluate_quarter(model, calib, rows, iso) -> dict:
    tau = calib.get("tau", 1.0)
    cal = {k: v for k, v in calib.items() if k != "tau"}
    pre, post, act, dates, sums, heads = [], [], [], [], [], []
    for r in rows:
        win = nm.apply_tau(model.win_probabilities(r.X), tau)
        t2, t3 = nm.finish_probs(win, cal)
        n2, n3 = nd.apply_top3_display(win, t2, t3, iso)
        pre.append(t3)
        post.append(n3)
        act.append([1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys])
        dates += [r.date] * len(r.keys)
        if len(r.keys) > 3:
            sums.append(float(np.sum(n3)))
            heads.append(len(r.keys))
    P0, P1, A = np.concatenate(pre), np.concatenate(post), np.concatenate(act)

    def ll(q):
        q = np.clip(q, 1e-9, 1 - 1e-9)
        return -(A * np.log(q) + (1 - A) * np.log(1 - q))

    d_ll, d_br = ll(P1) - ll(P0), (P1 - A) ** 2 - (P0 - A) ** 2
    ci_ll, ci_br = tn.block_ci(d_ll, dates), tn.block_ci(d_br, dates)
    g0, g1 = tn.calibration_groups(P0, A), tn.calibration_groups(P1, A)
    low0, low1 = g0["groups"][0]["ratio"], g1["groups"][0]["ratio"]
    inside = lambda g: g["eligible"] and 0.85 <= g["ratio"] <= 1.15  # noqa: E731
    kept = all(inside(b) for a, b in zip(g0["groups"], g1["groups"]) if inside(a))
    lo = g1["groups"][0]
    c1 = bool(ci_ll[1] <= 0.001 and ci_br[1] <= 0.0005)
    c2 = bool(abs(low1 - 1) < abs(low0 - 1))
    sums, heads = np.array(sums), np.array(heads)
    return {"races": len(rows), "horses": int(len(A)), "calibration_pre": g0, "calibration_post": g1,
            "low_ratio_pre": low0, "low_ratio_post": low1,
            "low_post_poisson95": [_poisson_lo(lo["actual"]) / lo["expected"], _poisson_hi(lo["actual"]) / lo["expected"]],
            "logloss_diff": float(d_ll.mean()), "logloss_diff_ci95": ci_ll, "brier_diff": float(d_br.mean()), "brier_diff_ci95": ci_br,
            "sum_minus3": {"median": float(np.median(sums - 3)), "p95_abs": float(np.quantile(np.abs(sums - 3), 0.95))},
            "out_of_range_share": {"below": float((P0 < iso["x"][0]).mean()), "above": float((P0 > iso["x"][-1]).mean())},
            "cond1_accuracy": c1, "cond2_low_closer": c2, "cond3_kept_in_range": bool(kept), "pass": bool(c1 and c2 and kept)}


def _poisson_lo(k: float) -> float:
    from scipy.stats import chi2
    return 0.0 if k == 0 else float(chi2.ppf(0.025, 2 * k) / 2)


def _poisson_hi(k: float) -> float:
    from scipy.stats import chi2
    return float(chi2.ppf(0.975, 2 * (k + 1)) / 2)


def main() -> int:
    tn.check_central_freeze()
    art = nm.load_artifact()
    model = ConditionalLogit(**art.model)
    l2 = float(art.model.get("l2", tn.CAL_L2))
    rows = nm.subset(nm.build_dataset(end=QUARTERS[-1][1], rows_from=tn.DEFAULT["train"][0]), nm.FEATURES)
    assert max(r.date for r in rows) <= "2026-06-30"
    recs, p3s, acts = window_preds(tn.in_period(rows, tn.DEFAULT["train"]), l2)
    iso = nm.fit_iso(np.concatenate(p3s), np.concatenate(acts))
    res = {f"{q[0]}〜{q[1]}": evaluate_quarter(model, art.calibration, tn.in_period(rows, q), iso) for q in QUARTERS}
    adopted = all(v["pass"] for v in res.values())
    out = {"design": "reports/phase73_nar_display_top3_design.md v2", "run_at": datetime.now().isoformat(timespec="seconds"),
           "model_sha256": tn.sha(nm.MODEL_PATH), "l2": l2, "windows": recs, "iso": iso, "quarters": res, "adopted": adopted,
           "note": "τ・λ・a・b は 2026-01〜06 で選ばれた本番の値(少し有利な条件)",
           "code": {"nar_top3_display_fit.py": tn.sha(Path(__file__)), "nar_display.py": tn.sha(ROOT / "src" / "keiba_ai" / "nar_display.py")}}
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if adopted:
        cfg = {"versions": [{"from": None, "iso": iso, "model_sha256": out["model_sha256"],
                             "fit_log": "reports/phase73_logs/fit.json",
                             "fit_log_sha256": hashlib.sha256(LOG.read_bytes()).hexdigest()}]}
        nd.TOP3_DISPLAY_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    tn.check_central_freeze()
    print(json.dumps({"adopted": adopted, **{k: {x: v[x] for x in ("low_ratio_pre", "low_ratio_post", "logloss_diff_ci95", "brier_diff_ci95",
                                                                   "cond1_accuracy", "cond2_low_closer", "cond3_kept_in_range")}
                                             for k, v in res.items()}}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
