"""地方の「市場 + モデル」の学習と確認(reports/phase66_nar_market_model_design.md v2、12章 手順 2・3)。

使い方:
  python scripts/train_nar_market.py train     学習 2024-01〜2025-12・検証 2026-01〜06(確定オッズ)。M0(市場だけ)・M1(市場 + モデル)
  python scripts/train_nar_market.py confirm   確認 2026-07〜09(1回だけ。train.json があり、未コミットの変更が無いときだけ)

- 市場の項は M003(scripts/m003_group_compare.py)と同じ制限つき3次スプライン(節: 学習の側の log q の 5・27.5・50・72.5・95% 点)
  + log q × 頭数。地方は全部ダートなので芝ダの項は入れない。
- モデルの特徴量は nar_model.FEATURES をそのまま(足さない・減らさない)。nar_model.py・train_nar.py は変えない(呼ぶだけ)。
- 確定オッズで学習・評価する。発走前の予想としての成績ではない(設計 3章)。
- 出力: reports/phase66_logs/train.json・confirm.json、モデル config/nar_market_model.json(承認まで表示には使わない)。
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import train_nar as tn  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import fit_conditional_logit  # noqa: E402
from keiba_ai.probabilities import fit_temperature  # noqa: E402
from m003_group_compare import rcs_basis  # noqa: E402

JST = timezone(timedelta(hours=9))
TRAIN = ("2024-01-01", "2025-12-31")
VALID = ("2026-01-01", "2026-06-30")
CONFIRM = ("2026-07-01", "2026-09-30")
KNOT_Q = (0.05, 0.275, 0.5, 0.725, 0.95)
L2_GRID = (0.001, 0.003, 0.01, 0.03, 0.1)
LOG_DIR = ROOT / "reports" / "phase66_logs"
MODEL_PATH = ROOT / "config" / "nar_market_model.json"
VERSIONS = {"M0": False, "M1": True}  # 市場の項に、モデルの特徴量を足すか


# ---- 市場の項 -----------------------------------------------------------------------------
def logq_of(r) -> np.ndarray | None:
    odds = np.array([r.win_odds.get(k) or 0.0 for k in r.keys], dtype=float)
    if not (odds > 0).all():
        return None  # オッズの欠け: 市場の確率を作れない(推定で埋めない)
    inv = 1.0 / odds
    return np.log(inv / inv.sum())


def market_cols(logq: np.ndarray, knots: np.ndarray) -> np.ndarray:
    n = len(logq)
    return np.hstack([rcs_basis(logq, knots), (logq * n)[:, None]])


def design(r, logq: np.ndarray, knots: np.ndarray, with_model: bool) -> np.ndarray:
    parts = [market_cols(logq, knots)]
    if with_model:
        parts.append(r.X)
    return np.hstack(parts)


def prepare(rows) -> tuple[list, int]:
    """(行, log q) の組。オッズが欠けたレースは外して数える。"""
    out, dropped = [], 0
    for r in rows:
        lq = logq_of(r)
        if lq is None:
            dropped += 1
            continue
        out.append((r, lq))
    return out, dropped


def knots_of(pairs) -> np.ndarray:
    return np.quantile(np.concatenate([lq for _r, lq in pairs]), KNOT_Q)


def as_rows(pairs, knots, with_model: bool) -> list:
    return [dataclasses.replace(r, X=design(r, lq, knots, with_model)) for r, lq in pairs]


# ---- 学習・評価 -----------------------------------------------------------------------------
def fit_select(train_rows, valid_rows):
    best, scores = None, {}
    names = [f"c{i}" for i in range(train_rows[0].X.shape[1])]
    for l2 in L2_GRID:
        m = fit_conditional_logit(train_rows, l2, feature_names=names, stage_weights=tn.STAGE_WEIGHTS)
        ll = float(tn.race_ll(tn.probs_of(m, valid_rows), valid_rows).mean())
        scores[l2] = ll
        if best is None or ll < best[1]:
            best = (l2, ll, m)
    p = tn.probs_of(best[2], valid_rows)
    tau = fit_temperature([({i: float(x) for i, x in enumerate(pp)}, tn.winner_idx(r)) for pp, r in zip(p, valid_rows)])
    return best[0], best[2], tau, scores


def evaluate(models: dict, rows_by_v: dict, raw_rows) -> dict:
    """models[v] = (model, tau, calib)。rows_by_v[v] はその版の設計の行(同じレースの並び)。raw_rows は元の行(確定オッズ・着順)。"""
    dates = [r.date for r in raw_rows]
    ll, out = {}, {"races": len(raw_rows), "days": len(set(dates))}
    win_act = np.concatenate([[1.0 if r.finish[k] == 1 else 0.0 for k in r.keys] for r in raw_rows])
    t3_act = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in raw_rows])
    for v, (model, tau, calib) in models.items():
        rows = rows_by_v[v]
        p = tn.probs_of(model, rows, tau)
        ll[v] = tn.race_ll(p, rows)
        t3 = [nm.top3_from_win(pp, calib) for pp in p]
        hon = [1.0 if r.finish[r.keys[nm.honmei_index(t, pp)]] <= 3 else 0.0 for r, t, pp in zip(raw_rows, t3, p)]
        out[v] = {"logloss": float(ll[v].mean()), "calibration_win": tn.calibration_groups(np.concatenate(p), win_act),
                  "calibration_top3": tn.calibration_groups(np.concatenate(t3), t3_act), "honmei_top3": float(np.mean(hon))}
    pk = tn.market_probs(raw_rows)
    out["logloss_market_raw"] = float(tn.race_ll(pk, raw_rows).mean())
    fav = [1.0 if r.finish[min(r.keys, key=lambda k: (r.win_odds[k], r.horse_numbers[k]))] <= 3 else 0.0 for r in raw_rows]
    out["favorite_top3"] = float(np.mean(fav))
    d = ll["M0"] - ll["M1"]  # 正 = M1(市場 + モデル)の方が良い
    out["improve_M1_vs_M0"] = float(d.mean())
    out["improve_M1_vs_M0_ci95"] = tn.block_ci(d, dates)
    m1 = out["M1"]
    out["pass"] = {"calibration": bool(m1["calibration_win"]["pass"] and m1["calibration_top3"]["pass"]),
                   "market_uplift": bool(out["improve_M1_vs_M0_ci95"][0] > 0)}
    out["pass"]["both"] = out["pass"]["calibration"] and out["pass"]["market_uplift"]
    return out


def git_state() -> tuple[str | None, bool]:
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "scripts", "src", "config"], cwd=ROOT,
                               capture_output=True, text=True).stdout.strip()
        return head or None, bool(dirty)
    except OSError:
        return None, True


def sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def run_train() -> dict:
    tn.check_central_freeze()
    rows = nm.build_dataset(end=VALID[1], rows_from=TRAIN[0])
    tr_pairs, drop_tr = prepare(tn.in_period(rows, TRAIN))
    va_pairs, drop_va = prepare(tn.in_period(rows, VALID))
    knots = knots_of(tr_pairs)
    models, chosen, rows_va = {}, {}, {}
    for v, with_model in VERSIONS.items():
        tr, va = as_rows(tr_pairs, knots, with_model), as_rows(va_pairs, knots, with_model)
        l2, m, tau, scores = fit_select(tr, va)
        calib = nm.fit_top3_calibration(tn.probs_of(m, va, tau), va, nm.METHOD_LAMBDA)
        models[v], rows_va[v] = (m, tau, calib), va
        chosen[v] = {"l2": l2, "l2_scores": scores, "tau": tau, "lam": {k: calib[k] for k in ("lam2", "lam3")}}
    metrics = evaluate(models, rows_va, [r for r, _ in va_pairs])
    # 学習 + 検証で当てはめ直す(phase28 9章 中8 と同じ。L2・τ・λ は検証期間で選んだ値)
    final = {}
    for v, with_model in VERSIONS.items():
        both = as_rows(tr_pairs + va_pairs, knots, with_model)
        f = fit_conditional_logit(both, chosen[v]["l2"], feature_names=[f"c{i}" for i in range(both[0].X.shape[1])],
                                  stage_weights=tn.STAGE_WEIGHTS)
        final[v] = {"model": f.__dict__, "tau": models[v][1], "calib": models[v][2]}
    head, dirty = git_state()
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "commit": head, "dirty": dirty,
           "periods": {"train": TRAIN, "valid": VALID}, "rows": {"train": len(tr_pairs), "valid": len(va_pairs)},
           "dropped_no_odds": {"train": drop_tr, "valid": drop_va}, "knots": knots.tolist(), "chosen": chosen,
           "valid_metrics": metrics, "features": list(nm.FEATURES), "data": tn.db_info()}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / "train.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    MODEL_PATH.write_text(json.dumps({"knots": knots.tolist(), "features": list(nm.FEATURES), "versions": final,
                                      "made_at": out["made_at"], "status": "provisional(phase66、承認の前)"},
                                     ensure_ascii=False, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)),
                          encoding="utf-8")
    tn.check_central_freeze()
    return out


def run_confirm() -> dict:
    """確認(2026-07〜09)を 1 回だけ。train.json の後、未コミットの変更が無いとき。始めた印を先に書く(途中で落ちても 2 回目は止まる)。"""
    started = LOG_DIR / "confirm_started.json"
    if started.exists() or (LOG_DIR / "confirm.json").exists():
        raise RuntimeError("確認はすでに始めている(1回だけ)")
    if not (LOG_DIR / "train.json").exists():
        raise RuntimeError("train.json が無い(先に train)")
    head, dirty = git_state()
    if dirty:
        raise RuntimeError("scripts・src・config に未コミットの変更がある")
    tr = json.loads((LOG_DIR / "train.json").read_text(encoding="utf-8"))
    started.write_text(json.dumps({"at": datetime.now(JST).isoformat(timespec="seconds"), "commit": head,
                                   "model_sha256": sha(MODEL_PATH)}), encoding="utf-8")
    tn.check_central_freeze()
    art = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    knots = np.array(art["knots"])
    rows = nm.build_dataset(end=CONFIRM[1], rows_from=CONFIRM[0])
    pairs, dropped = prepare(tn.in_period(rows, CONFIRM))
    from keiba_ai.model_v2 import ConditionalLogit
    models, rows_by_v = {}, {}
    for v, with_model in VERSIONS.items():
        a = art["versions"][v]
        models[v] = (ConditionalLogit(**a["model"]), a["tau"], a["calib"])
        rows_by_v[v] = as_rows(pairs, knots, with_model)
    metrics = evaluate(models, rows_by_v, [r for r, _ in pairs])
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "commit": head, "period": CONFIRM, "rows": len(pairs),
           "dropped_no_odds": dropped, "train_made_at": tr["made_at"], "model_sha256": sha(MODEL_PATH), "metrics": metrics,
           "note": "確定オッズでの確認。発走前の予想としての成績ではない(設計 3章)"}
    (LOG_DIR / "confirm.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("train", "confirm"):
        print(__doc__)
        return 1
    out = run_train() if argv[0] == "train" else run_confirm()
    m = out.get("valid_metrics") or out.get("metrics")
    print(json.dumps({k: m[k] for k in ("races", "logloss_market_raw", "improve_M1_vs_M0", "improve_M1_vs_M0_ci95", "pass",
                                        "favorite_top3")} | {v: {"logloss": m[v]["logloss"], "honmei_top3": m[v]["honmei_top3"],
                                                                 "cal_top3": [round(g["ratio"], 3) for g in m[v]["calibration_top3"]["groups"]]}
                                                             for v in VERSIONS}, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
