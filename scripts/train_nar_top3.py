"""phase140 地方の3着内を直接学ぶモデル(影)の開発と確認。reports/phase140_nar_top3_direct_design.md。

使い方:
  python scripts/train_nar_top3.py dev                 … 開発(1 回)。2026-06-30 までしか読まない。結果は reports/phase140_logs/dev.json
  python scripts/train_nar_top3.py confirm --confirmed … 確認(1 回だけ、2026-07〜09)。dev が「進む」、台帳に開始の行、ユーザーの確認の後だけ

- 勝率の強さ s は、どの期間でも「その四半期より前だけで当てはめた勝率のモデル」の値(設計 3 章、レビュー重大1)。
- 比べる相手 = 今の表示の3着内率(本番の τ・方法2 の λ・a・b → phase73 の g)。同じ s から作った勝率に当てる。
- 本番の予想・表示・判定・記録済みの予想は変えない(影)。運用とサイトからは import しない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import NAR_LIMIT  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai import nar_top3 as nt  # noqa: E402
from keiba_ai.model_v2 import ConditionalLogit, fit_conditional_logit  # noqa: E402

JST = timezone(timedelta(hours=9))
LOG = ROOT / "reports" / "phase140_logs"
DEV_OUT, CONFIRM_OUT = LOG / "dev.json", LOG / "confirm.json"
MODEL_OUT = ROOT / "config" / "nar_top3_model.json"
DISPLAY_PATH = ROOT / "config" / "nar_top3_display.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase140 確認の開始の行"

DATA_FROM = "2024-01-01"
DEV_END = "2026-06-30"
CONFIRM = ("2026-07-01", "2026-09-30")
TRAIN_QUARTERS = (("2024-07-01", "2024-09-30"), ("2024-10-01", "2024-12-31"), ("2025-01-01", "2025-03-31"),
                  ("2025-04-01", "2025-06-30"), ("2025-07-01", "2025-09-30"), ("2025-10-01", "2025-12-31"))
DEV_Q = {"q1": ("2026-01-01", "2026-03-31"), "q2": ("2026-04-01", "2026-06-30")}
CONFIRM_EXTRA_QUARTERS = (DEV_Q["q1"], DEV_Q["q2"])
L2_GRID = (0.001, 0.01, 0.1, 1.0)
WIN_L2 = 0.001  # nar_v1 と同じ
STAGE_WEIGHTS = (1.0, 0.5, 0.25)
M = 0.001
BRIER_UP = 0.0005
WEAK_MARGIN = 0.05
N_BOOT = 10_000
N_SIM = 200
CODE = ("src/keiba_ai/nar_top3.py", "scripts/train_nar_top3.py", "src/keiba_ai/nar_model.py", "src/keiba_ai/model_v2.py")


# ---- 共通 ------------------------------------------------------------------------------------------
def sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def code_info() -> dict:
    return {"head": head(), "sha256": {c: sha(ROOT / c) for c in CODE}}


def v4_check() -> list[str]:
    """地方 v4 の登録の対象が変わっていないこと(変わっていれば一覧)。"""
    import nar_v4_forward as v4f

    return v4f.verify()


def in_q(rows, q):
    return [r for r in rows if q[0] <= r.date <= q[1]]


def window_model(rows, before: str) -> ConditionalLogit:
    """DATA_FROM 〜 before の前日までで当てはめた勝率のモデル(nar_v1 と同じ形)。"""
    tr = [r for r in rows if DATA_FROM <= r.date < before]
    if not tr or max(r.date for r in tr) >= before:
        raise RuntimeError("窓の学習の行が対象の期間に入っています")
    return fit_conditional_logit(tr, WIN_L2, feature_names=list(nm.FEATURES), stage_weights=STAGE_WEIGHTS)


def load_prod() -> tuple[ConditionalLogit, dict, dict]:
    art = nm.load_artifact()
    if art is None:
        raise RuntimeError("config/nar_model.json が読めません")
    disp = json.loads(DISPLAY_PATH.read_text(encoding="utf-8"))
    iso = max(disp["versions"], key=lambda v: v["from"])["iso"]
    return ConditionalLogit(**art.model), dict(art.calibration), iso


def comp_top3(win: np.ndarray, calib: dict, iso: dict) -> np.ndarray:
    """今の表示の3着内率: 方法2 → g → 下限は勝率・上限 0.999(nar_display.apply_top3_display と同じ式)。"""
    t3 = nm.top3_from_win(win, calib)
    return np.minimum(np.maximum(np.interp(t3, np.array(iso["x"]), np.array(iso["y"])), win), nt.CAP)


def label(r) -> np.ndarray:
    return np.array([1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys])


def scored(rows, model: ConditionalLogit) -> list[tuple]:
    """(row, s) の組。4 頭以上だけ。"""
    return [(r, model.scores(r.X)) for r in rows if len(r.keys) >= nt.MIN_RUNNERS]


def features_of(pairs) -> tuple[np.ndarray, np.ndarray]:
    F = np.vstack([nt.race_features(s, r.X) for r, s in pairs])
    y = np.concatenate([label(r) for r, _ in pairs])
    return F, y


def predict(pairs, model: dict, calib: dict, iso: dict) -> dict:
    tau = calib["tau"]
    p_new, p_cmp, y, dates, wins, races = [], [], [], [], [], []
    for r, s in pairs:
        win = nm.apply_tau(np.exp(s - s.max()) / np.exp(s - s.max()).sum(), tau)
        p_new.append(nt.top3(s, r.X, win, model))
        p_cmp.append(comp_top3(win, calib, iso))
        y.append(label(r))
        dates += [r.date] * len(r.keys)
        wins.append(win)
        races.append(r)
    return {"new": p_new, "cmp": p_cmp, "y": y, "dates": dates, "win": wins, "rows": races}


def bll(p, y):
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def block_ci(values: np.ndarray, dates: list[str], seed: int = 0, level: float = 0.95) -> tuple[float, float]:
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    idx = np.array([pos[d] for d in dates])
    sums = np.bincount(idx, weights=values, minlength=len(ud))
    cnts = np.bincount(idx, minlength=len(ud)).astype(float)
    rng = np.random.default_rng(seed)
    c = rng.multinomial(len(ud), np.full(len(ud), 1 / len(ud)), size=N_BOOT).astype(float)
    b = (c @ sums) / (c @ cnts)
    a = (1 - level) / 2
    return float(np.quantile(b, a)), float(np.quantile(b, 1 - a))


def cluster_se(values: np.ndarray, dates: list[str]) -> float:
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    idx = np.array([pos[d] for d in dates])
    sums = np.bincount(idx, weights=values, minlength=len(ud))
    cnts = np.bincount(idx, minlength=len(ud)).astype(float)
    m = sums.sum() / cnts.sum()
    return float(math.sqrt(((sums - m * cnts) ** 2).sum()) / cnts.sum())


def cal_groups(pred: np.ndarray, act: np.ndarray, groups: int = 8) -> list[dict]:
    order = np.argsort(pred, kind="mergesort")
    out = []
    for part in np.array_split(order, groups):
        e, a = float(pred[part].sum()), float(act[part].sum())
        lo, hi = (norm.ppf(0.025), norm.ppf(0.975))
        out.append({"expected": e, "actual": a, "ratio": a / e if e > 0 else None,
                    "ratio_ci95_approx": [(a + lo * math.sqrt(max(a, 1))) / e, (a + hi * math.sqrt(max(a, 1))) / e] if e > 0 else None})
    return out


def evaluate(pred: dict) -> dict:
    pn, pc, y = (np.concatenate(pred[k]) for k in ("new", "cmp", "y"))
    dates = pred["dates"]
    d = bll(pc, y) - bll(pn, y)  # 正なら新しい方が良い
    br = (pn - y) ** 2 - (pc - y) ** 2  # 負なら新しい方が良い
    gn, gc = cal_groups(pn, y), cal_groups(pc, y)
    hon_n, hon_c, fav, changed = [], [], [], 0
    for t_n, t_c, w, r in zip(pred["new"], pred["cmp"], pred["win"], pred["rows"]):
        a = label(r)
        i_n, i_c = nm.honmei_index(t_n, w), nm.honmei_index(t_c, w)
        f = min(range(len(r.keys)), key=lambda i: (r.win_odds[r.keys[i]], r.horse_numbers[r.keys[i]]))
        hon_n.append(a[i_n]), hon_c.append(a[i_c]), fav.append(a[f])
        changed += int(i_n != i_c)
    by_n = {}
    sizes = np.concatenate([[len(r.keys)] * len(r.keys) for r in pred["rows"]])
    for name, lo, hi in (("4-8", 4, 8), ("9-11", 9, 11), ("12+", 12, 99)):
        m = (sizes >= lo) & (sizes <= hi)
        if m.sum() > 0:
            by_n[name] = {"horses": int(m.sum()), "weakest_new": cal_groups(pn[m], y[m])[0]["ratio"],
                          "weakest_cmp": cal_groups(pc[m], y[m])[0]["ratio"]}
    sums = [float(t.sum()) for t in pred["cmp"]]
    return {
        "races": len(pred["rows"]), "horses": int(len(y)), "days": len(set(dates)),
        "ll_new": float(bll(pn, y).mean()), "ll_cmp": float(bll(pc, y).mean()),
        "delta": float(d.mean()), "delta_ci95": block_ci(d, dates), "delta_se_cluster": cluster_se(d, dates),
        "brier_diff": float(br.mean()), "brier_diff_ci95": block_ci(br, dates, seed=1),
        "cal_new": gn, "cal_cmp": gc, "weakest_new": gn[0]["ratio"], "weakest_cmp": gc[0]["ratio"],
        "weakest_by_field": by_n,
        "honmei_top3_new": float(np.mean(hon_n)), "honmei_top3_cmp": float(np.mean(hon_c)), "favorite_top3": float(np.mean(fav)),
        "honmei_changed_share": changed / max(len(pred["rows"]), 1),
        "cmp_sum_median": float(np.median(sums)),
    }


def passes(ev: dict, main: str) -> dict:
    """main = "dev"(区間の下限 > 0)か "confirm"(片側 0.025 の下限 > 0 かつ 点推定 ≥ M)。副 2 つは共通。"""
    lo = ev["delta_ci95"][0]
    c1 = lo > 0 if main == "dev" else (lo > 0 and ev["delta"] >= M)
    c2 = (abs(ev["weakest_new"] - 1) < abs(ev["weakest_cmp"] - 1)) if main == "dev" \
        else (abs(ev["weakest_new"] - 1) <= abs(ev["weakest_cmp"] - 1) + WEAK_MARGIN)
    c3 = ev["brier_diff_ci95"][1] <= BRIER_UP
    return {"main": bool(c1), "weakest": bool(c2), "brier": bool(c3), "all": bool(c1 and c2 and c3)}


def power(delta: float, se: float) -> float:
    """割り引いた効果量 delta/2 で、確認の基準(下限 > 0 かつ 点推定 ≥ M)を満たす確率(正規近似)。"""
    if se <= 0:
        return float("nan")
    th = max(norm.ppf(0.975) * se, M)
    return float(1 - norm.cdf((th - delta / 2) / se))


def sim_pass_rate(pred: dict, seed: int = 0) -> dict:
    """新しいモデルが正しいとして 0/1 を引き直したときの確認の基準の合格率(独立な Bernoulli の近似、記述だけ)。"""
    rng = np.random.default_rng(seed)
    pn, pc = np.concatenate(pred["new"]), np.concatenate(pred["cmp"])
    dates = pred["dates"]
    ok = {"main": 0, "weakest": 0, "brier": 0, "all": 0}
    for _ in range(N_SIM):
        y = (rng.random(len(pn)) < pn).astype(float)
        d = bll(pc, y) - bll(pn, y)
        br = (pn - y) ** 2 - (pc - y) ** 2
        se_d, se_b = cluster_se(d, dates), cluster_se(br, dates)
        c1 = d.mean() - 1.96 * se_d > 0 and d.mean() >= M
        gn, gc = cal_groups(pn, y)[0]["ratio"], cal_groups(pc, y)[0]["ratio"]
        c2 = abs(gn - 1) <= abs(gc - 1) + WEAK_MARGIN
        c3 = br.mean() + 1.96 * se_b <= BRIER_UP
        for k, v in (("main", c1), ("weakest", c2), ("brier", c3), ("all", c1 and c2 and c3)):
            ok[k] += int(v)
    return {k: v / N_SIM for k, v in ok.items()} | {"n_sim": N_SIM}


def fit_top3_model(train_pairs, select_pairs, calib, iso) -> tuple[dict, dict]:
    F, y = features_of(train_pairs)
    scores, best = {}, None
    for l2 in L2_GRID:
        mdl = nt.fit_logistic(F, y, l2)
        pr = predict(select_pairs, mdl, calib, iso)
        ll = float(bll(np.concatenate(pr["new"]), np.concatenate(pr["y"])).mean())
        scores[str(l2)] = ll
        if best is None or ll < best[1]:
            best = (l2, ll, mdl)
    return best[2], scores


def windows(rows, quarters) -> tuple[list[tuple], list[dict]]:
    pairs, info = [], []
    for q in quarters:
        mdl = window_model(rows, q[0])
        p = scored(in_q(rows, q), mdl)
        s_all = np.concatenate([s for _, s in p]) if p else np.array([])
        info.append({"quarter": list(q), "train_until": q[0], "races": len(p), "s_std": float(s_all.std()) if len(s_all) else None})
        pairs += p
    return pairs, info


# ---- dev -------------------------------------------------------------------------------------------
def run_dev() -> dict:
    if DEV_OUT.exists():
        raise SystemExit(f"{DEV_OUT} があります(dev は 1 回だけ)")
    if DEV_END > NAR_LIMIT:
        raise SystemExit("dev の終わりが取り置きの上限を越えています")
    bad = v4_check()
    if bad:
        raise SystemExit(f"地方 v4 の登録の対象が変わっています: {bad}")
    started = datetime.now(JST).isoformat(timespec="seconds")
    rows = nm.build_dataset(end=DEV_END, rows_from=DATA_FROM)
    max_date = max(r.date for r in rows)
    if max_date > NAR_LIMIT:
        raise SystemExit(f"読んだ行が取り置きに入っています: {max_date}")
    _, calib, iso = load_prod()
    train_pairs, win_info = windows(rows, TRAIN_QUARTERS)
    m26 = window_model(rows, "2026-01-01")
    q = {k: scored(in_q(rows, v), m26) for k, v in DEV_Q.items()}
    for k in q:
        s_all = np.concatenate([s for _, s in q[k]])
        win_info.append({"quarter": list(DEV_Q[k]), "train_until": "2026-01-01", "races": len(q[k]), "s_std": float(s_all.std())})
    out = {"phase": "phase140 dev", "started_at": started, "max_date_read": max_date, "rows": len(rows), "windows": win_info, "directions": {}}
    train_std = np.mean([w["s_std"] for w in win_info[:len(TRAIN_QUARTERS)]])
    out["s_std_flag"] = bool(any(abs(w["s_std"] / train_std - 1) > 0.2 for w in win_info[len(TRAIN_QUARTERS):]))
    for name, sel, ev in (("forward", "q1", "q2"), ("reverse", "q2", "q1")):
        mdl, l2s = fit_top3_model(train_pairs, q[sel], calib, iso)
        pred = predict(q[ev], mdl, calib, iso)
        e = evaluate(pred)
        out["directions"][name] = {"select": sel, "eval": ev, "l2": mdl["l2"], "l2_scores": l2s, "converged": mdl["converged"],
                                   "coef": dict(zip(nt.NAMES, mdl["coef"])), "intercept": mdl["intercept"],
                                   "eval_metrics": e, "pass": passes(e, "dev"), "sim_pass_rate_confirm": sim_pass_rate(pred)}
    fwd = out["directions"]["forward"]["eval_metrics"]
    out["power_confirm"] = {"delta_half": fwd["delta"] / 2, "se": fwd["delta_se_cluster"], "power": power(fwd["delta"], fwd["delta_se_cluster"]),
                            "note": "後半(04〜06)の Δ の半分と、同じ長さの期間のクラスター SE(07〜09 も 3 か月)"}
    go = all(d["pass"]["all"] for d in out["directions"].values()) and out["power_confirm"]["power"] >= 0.5
    out["decision"] = "進む" if go else "止める(P-待機)"
    out["confirm_l2"] = out["directions"]["forward"]["l2"]
    out["code"] = code_info()
    out["v4_check_after"] = v4_check()
    LOG.mkdir(parents=True, exist_ok=True)
    DEV_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- confirm(1 回だけ) ------------------------------------------------------------------------------
def ledger_has(mark: str = LEDGER_MARK) -> bool:
    return LEDGER.exists() and mark in LEDGER.read_text(encoding="utf-8")


def confirm_guard(confirmed: bool) -> dict:
    if CONFIRM_OUT.exists():
        raise SystemExit(f"{CONFIRM_OUT} があります(確認は 1 回だけ)")
    if not confirmed:
        raise SystemExit("--confirmed が無い(ユーザーの確認の後だけ)")
    if not DEV_OUT.exists():
        raise SystemExit("dev.json が無い")
    dev = json.loads(DEV_OUT.read_text(encoding="utf-8"))
    if dev.get("decision") != "進む":
        raise SystemExit("dev の結論が「進む」ではない")
    if not ledger_has():
        raise SystemExit(f"oos_ledger に「{LEDGER_MARK}」が無い")
    bad = v4_check()
    if bad:
        raise SystemExit(f"地方 v4 の登録の対象が変わっています: {bad}")
    return dev


def run_confirm(confirmed: bool) -> dict:
    dev = confirm_guard(confirmed)
    started = datetime.now(JST).isoformat(timespec="seconds")
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / "confirm_started.json").write_text(json.dumps({"started_at": started, "head": head()}, ensure_ascii=False), encoding="utf-8")
    rows = nm.build_dataset(end=CONFIRM[1], rows_from=DATA_FROM)
    prod, calib, iso = load_prod()
    train_pairs, win_info = windows(rows, TRAIN_QUARTERS + CONFIRM_EXTRA_QUARTERS)
    F, y = features_of(train_pairs)
    mdl = nt.fit_logistic(F, y, float(dev["confirm_l2"]))
    pairs = scored(in_q(rows, CONFIRM), prod)
    pred = predict(pairs, mdl, calib, iso)
    e = evaluate(pred)  # delta_ci95 は両側 95%(下限 = 片側 0.025)
    p = passes(e, "confirm")
    out = {"phase": "phase140 confirm", "started_at": started, "period": list(CONFIRM), "l2": dev["confirm_l2"], "windows": win_info,
           "metrics": e, "pass": p, "decision": "影に採用してよい" if p["all"] else "採用しない",
           "note": "モデルの採用の判断(族 b)。合格しても「確認」「有意」とは書かない。nar_v1 の置き換えは別の設計と承認",
           "code": code_info(), "db_sha256": sha(nm.NAR_DB), "v4_check_after": v4_check()}
    if p["all"]:
        MODEL_OUT.write_text(json.dumps({"kind": "nar_top3_shadow", "model": mdl, "fitted_at": started,
                                         "periods": {"train_quarters": [list(q) for q in TRAIN_QUARTERS + CONFIRM_EXTRA_QUARTERS]}},
                                        ensure_ascii=False, indent=1), encoding="utf-8")
    CONFIRM_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("dev", "confirm"))
    ap.add_argument("--confirmed", action="store_true")
    a = ap.parse_args(argv)
    out = run_dev() if a.cmd == "dev" else run_confirm(a.confirmed)
    print(json.dumps({"decision": out["decision"]}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
