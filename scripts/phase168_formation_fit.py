"""phase168 位置の流れの見込み: τ・b の当てはめ、試しの評価(基準は設計 3 章に固定)、本番の当てはめ。

  uv run python scripts/phase168_formation_fit.py counts [--phase 169]   # 件数だけ(結果は読まない)
  uv run python scripts/phase168_formation_fit.py run [--phase 169]      # 1 回。reports/phase<N>_logs/fit.json と config/formation_prob.json

通過順位だけを読む(着順は「走った馬」の判定にだけ使い、値は読まない)。
phase169(設計 reports/phase169_formation_ties_design.md): 正解を同着の塊の中で等分する(soft_groups)。phase168 の fit.json は
同着を考えない正解(actual_groups)で作った記録で、そのまま残す。
"""
from __future__ import annotations

import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import formation_prob as fp  # noqa: E402
from keiba_ai import hana  # noqa: E402
import phase137_hana_fit as h137  # noqa: E402

LOG = ROOT / "reports" / "phase168_logs"  # main の --phase で切り替える
OUT = ROOT / "config" / "formation_prob.json"
PLAN = h137.PLAN  # 期間は phase137 と同じ
TAU_GRID = tuple(float(x) for x in np.geomspace(0.02, 1.0, 20))
B_GRID = (-1.0, -0.5, 0.0, 0.5, 1.0)
DELTA_GRID = (-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0)  # phase170: ぶれの幅 κ_i = exp(δ·(0.5 − exp))
PHASE = "168"  # main の --phase。170 なら座標の探索(fit_coord)で δ も当てはめる
FIT_DRAWS, EVAL_DRAWS = 200, fp.N_DRAWS
MIN_HEADS = 6  # 頭数 5 以下は区分が粗いので当てはめ・評価から除く(件数は記録)
BANDS = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0000001)
BAND_MIN, RATIO_LO, RATIO_HI = 200, 0.85, 1.15
HEAD_BANDS = ((0, 10, "〜10頭"), (11, 14, "11〜14頭"), (15, 99, "15頭〜"))
P_FLOOR = 1e-3


def collect(conn, nar: bool, start: str, end: str) -> dict:
    """期間のレースごとに、ハナの特徴・exp3・exp_last・nohist・実際の 3 角/4 角の順位。過去走は前日まで。"""
    days = h137.read_rows(conn, nar)
    runs: dict[str, list[hana.Run]] = defaultdict(list)
    jk = h137.Jockeys()
    races, skipped = [], {"no_target": 0, "small": 0, "no_p3": 0}
    p_rides = p_leads = 0
    for d in sorted(days):
        if start <= d <= end:
            for rid, r in days[d].items():
                t = h137.target(r)
                if t is None:
                    skipped["no_target"] += 1
                    continue
                fin, w = t
                n = len(fin)
                if n < MIN_HEADS:
                    skipped["small"] += 1
                    continue
                X, e3, el, nh, r3, r4, rides, leads = [], [], [], [], [], [], [], []
                for hid, jid, num, po, _f in fin:
                    past = hana.recent(runs.get(hid, []), d)
                    jr, jl = jk.get(jid, d)
                    X.append(hana.horse_features(past, int(num), int(r["heads"]), r["dist"], 0.0))
                    a, b, c = fp.base_values(past)
                    e3.append(a)
                    el.append(b)
                    nh.append(c)
                    vals = hana.passing_values(po)
                    r3.append(min(n, vals[-2]) if len(vals) >= 2 else 0)
                    r4.append(min(n, vals[-1]))
                    rides.append(jr)
                    leads.append(jl)
                has_p3 = all(x > 0 for x in r3)
                if not has_p3:
                    skipped["no_p3"] += 1
                races.append({"rid": rid, "date": d, "n": n, "X": np.array(X), "exp3": np.array(e3), "expl": np.array(el),
                              "nohist": np.array(nh), "r3": np.array(r3) if has_p3 else None, "r4": np.array(r4),
                              "rides": np.array(rides, dtype=float), "leads": np.array(leads, dtype=float), "led_idx": w})
        for r in days[d].values():
            for hid, jid, _num, po, fin in r["ents"]:
                run = None if fin is None else hana.parse_run(d, po, r["heads"], r["dist"])
                if run is None:
                    continue
                if hid:
                    runs[hid].append(run)
                jk.add(jid, d, run.led)
                if start <= d <= end:
                    p_rides += 1
                    p_leads += int(run.led)
    return {"races": races, "skipped": skipped, "p0": p_leads / max(p_rides, 1)}


def hana_probs(race: dict, coef: dict, p0: float) -> np.ndarray:
    X = race["X"].copy()
    X[:, hana.NAMES.index("jlead")] = (race["leads"] + hana.PRIOR_A * p0) / (race["rides"] + hana.PRIOR_A)
    return np.array(hana.softmax_probs(X.tolist(), coef))


def actual_groups(ranks: np.ndarray, n: int) -> np.ndarray:
    """phase168 の正解(同着を考えない)。記録のため残す。"""
    return np.array([fp.group_index(int(r), n) for r in ranks])


def soft_groups(ranks: np.ndarray, n: int) -> np.ndarray:
    """phase169 の正解 (頭数, 3): 同着の塊(順位 r が m 頭)は真の順位 r〜r+m−1 のどれかとして一様に扱い、
    各区分に入る順位の数 ÷ m。同着が無ければ 0/1。各レースの合計は定員(前 k・後 k)に一致する。"""
    k_front, k_back = fp.group_bounds(n)
    counts = {}
    for r in ranks:
        counts[int(r)] = counts.get(int(r), 0) + 1
    out = np.zeros((len(ranks), 3))
    for i, r in enumerate(ranks):
        r, m = int(r), counts[int(r)]
        true = range(r, r + m)
        out[i, 0] = sum(1 for t in true if t <= k_front) / m
        out[i, 2] = sum(1 for t in true if t >= k_back) / m
        out[i, 1] = 1.0 - out[i, 0] - out[i, 2]
    return out


def race_group_probs(race: dict, point: str, tau: float, b: float, draws: int, hp: np.ndarray | None,
                     leader: bool, delta: float = 0.0) -> np.ndarray:
    exp = race["exp3"] if point == "p3" else race["expl"]
    rng = np.random.default_rng(fp.race_seed(race["rid"]))
    s = fp.scores(exp, race["nohist"], tau, b)
    return fp.group_probs(fp.sample_ranks(s, draws, rng, hp if (leader and point == "p3") else None,
                                          fp.noise_scale(exp, delta)))


def logloss(races: list[dict], point: str, tau: float, b: float, draws: int, hps: list, leader: bool,
            delta: float = 0.0) -> float:
    tot = cnt = 0
    for race, hp in zip(races, hps):
        rk = race["r3"] if point == "p3" else race["r4"]
        if rk is None:
            continue
        g = race_group_probs(race, point, tau, b, draws, hp, leader, delta)
        tot -= (soft_groups(rk, race["n"]) * np.log(np.maximum(g, P_FLOOR))).sum()  # 分数の正解との交差エントロピー
        cnt += len(rk)
    return tot / max(cnt, 1)


def fit_grid(races: list[dict], point: str, hps: list, leader: bool, b_grid=B_GRID) -> dict:
    best = None
    for tau in TAU_GRID:
        for b in b_grid:
            ll = logloss(races, point, tau, b, FIT_DRAWS, hps, leader)
            if best is None or ll < best["logloss"]:
                best = {"tau": tau, "b": b, "delta": 0.0, "logloss": ll}
    return best


def fit_coord(races: list[dict], point: str, hps: list, leader: bool) -> dict:
    """phase170 の座標の探索(設計 2 章): (1) δ=0 で τ×b → (2) δ → (3) τ → (4) b。各段は交差エントロピーが最小の点。"""
    cur = fit_grid(races, point, hps, leader)
    steps = [("start", dict(cur))]

    def sweep(name: str, grid, key: str) -> None:
        nonlocal cur
        best = dict(cur)
        for v in grid:
            trial = {**cur, key: v}
            trial["logloss"] = logloss(races, point, trial["tau"], trial["b"], FIT_DRAWS, hps, leader, trial["delta"])
            if trial["logloss"] < best["logloss"]:
                best = trial
        cur = best
        steps.append((name, dict(cur)))

    sweep("delta", DELTA_GRID, "delta")
    sweep("tau", TAU_GRID, "tau")
    sweep("b", B_GRID, "b")
    return {**cur, "steps": steps}


def _spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    """同着は平均順位(scipy の spearmanr)。"""
    from scipy.stats import spearmanr
    if len(a) < 3 or np.std(a) == 0 or np.std(b) == 0:
        return None
    r = float(spearmanr(a, b).statistic)
    return r if np.isfinite(r) else None


def evaluate(races: list[dict], point: str, tau: float, b: float, hps: list, leader: bool, delta: float = 0.0) -> dict:
    """試しの期間の評価(2,000 回)。対数損失・帯・順位相関・頭数の帯。"""
    gs, ys, rhos, by_heads = [], [], [], defaultdict(lambda: [0.0, 0])
    for race, hp in zip(races, hps):
        rk = race["r3"] if point == "p3" else race["r4"]
        if rk is None:
            continue
        exp = race["exp3"] if point == "p3" else race["expl"]
        rng = np.random.default_rng(fp.race_seed(race["rid"]))
        ranks = fp.sample_ranks(fp.scores(exp, race["nohist"], tau, b), EVAL_DRAWS, rng,
                                hp if (leader and point == "p3") else None, fp.noise_scale(exp, delta))
        g = fp.group_probs(ranks)
        y = soft_groups(rk, race["n"])  # (頭数, 3) の分数の正解(phase169)
        gs.append(g)
        ys.append(y)
        rho = _spearman(ranks.mean(axis=0), rk.astype(float))
        if rho is not None:
            rhos.append(rho)
        ll = -(y * np.log(np.maximum(g, P_FLOOR))).sum()
        for lo, hi, name in HEAD_BANDS:
            if lo <= race["n"] <= hi:
                by_heads[name][0] += ll
                by_heads[name][1] += len(y)
    G, Y = np.vstack(gs), np.vstack(ys)
    out = {"races": len(gs), "horses": int(len(Y)), "logloss": float(-(Y * np.log(np.maximum(G, P_FLOOR))).sum() / len(Y)),
           "uniform_logloss": float(np.log(3)), "rho_mean": float(np.mean(rhos)) if rhos else None,
           "by_heads": {k: {"logloss": v[0] / v[1], "horses": v[1]} for k, v in by_heads.items()}, "bands": {}}
    for gi, gname in enumerate(fp.GROUPS):
        rows = []
        for lo, hi in zip(BANDS[:-1], BANDS[1:]):
            k = (G[:, gi] >= lo) & (G[:, gi] < hi)
            n = int(k.sum())
            rows.append({"band": f"{lo:.1f}-{min(hi, 1.0):.1f}", "n": n, "pred": float(G[k, gi].mean()) if n else None,
                         "actual": float(Y[k, gi].mean()) if n else None,
                         "ratio": float(Y[k, gi].sum() / G[k, gi].sum()) if n else None})
        out["bands"][gname] = rows
    return out


def criteria(m: dict, a0: dict) -> dict:
    c1 = m["logloss"] < a0["logloss"]
    big = [b for g in ("前", "後") for b in m["bands"][g] if b["n"] >= BAND_MIN]
    c2 = bool(big) and all(RATIO_LO <= b["ratio"] <= RATIO_HI for b in big)
    return {"c1_logloss_lt_A0": c1, "c2_front_back_bands_in_085_115": c2, "show": bool(c1 and c2)}


def contest_stats(races: list[dict], hps: list) -> dict:
    """記録だけ: ハナ争いの分類ごとの件数・予想 1 位の確率の平均・予想 1 位が最初のコーナーで先頭だった割合。"""
    agg = defaultdict(lambda: [0, 0.0, 0])
    for race, hp in zip(races, hps):
        label, _nums = fp.contest_label({i: float(p) for i, p in enumerate(hp)})
        top = int(np.argmax(hp))
        a = agg[label]
        a[0] += 1
        a[1] += float(hp[top])
        a[2] += int(race["led_idx"] == top)
    return {k: {"races": v[0], "mean_top_prob": v[1] / v[0], "top1_led": v[2] / v[0]} for k, v in agg.items()}


def load_conn(key: str):
    pl = PLAN[key]
    if key == "nar":
        from db_window_nar import load_window_nar
        return load_window_nar(pl["hist"], pl["final"][1])
    from db_window import load_window
    return load_window(pl["hist"], pl["final"][1])


def counts() -> dict:
    out = {}
    for key in ("jra", "nar"):
        conn = load_conn(key)
        pl = PLAN[key]
        res = {}
        for name in ("trial_fit", "trial_test", "final"):
            c = collect(conn, key == "nar", *pl[name])
            res[name] = {"races": len(c["races"]), "horses": int(sum(r["n"] for r in c["races"])),
                         "races_p3": sum(1 for r in c["races"] if r["r3"] is not None), "skipped": c["skipped"]}
        out[key] = {"plan": pl, **res}
    return out


def run_circuit(key: str, h137_fit: dict) -> dict:
    nar = key == "nar"
    pl = PLAN[key]
    conn = load_conn(key)
    tr = collect(conn, nar, *pl["trial_fit"])
    te = collect(conn, nar, *pl["trial_test"])
    hc = h137_fit[key]
    tr_hp = [hana_probs(r, hc["trial"]["coef"], hc["trial"]["p0"]) for r in tr["races"]]
    te_hp = [hana_probs(r, hc["trial"]["coef"], hc["trial"]["p0"]) for r in te["races"]]
    out = {"plan": pl, "skipped": {"trial_fit": tr["skipped"], "trial_test": te["skipped"]},
           "trial": {"fit_races": len(tr["races"]), "test_races": len(te["races"])}, "points": {}}
    fitter = fit_coord if PHASE == "170" else fit_grid
    for point in fp.POINTS:
        best = fitter(tr["races"], point, tr_hp, leader=True)
        a0 = fit_grid(tr["races"], point, tr_hp, leader=False, b_grid=(0.0,))
        m = evaluate(te["races"], point, best["tau"], best["b"], te_hp, leader=True, delta=best["delta"])
        m0 = evaluate(te["races"], point, a0["tau"], 0.0, te_hp, leader=False)
        out["points"][point] = {"fit": best, "A0_fit": a0, "test": m, "A0_test": m0, "criteria": criteria(m, m0)}
    out["contest_test"] = contest_stats(te["races"], te_hp)  # 記録だけ
    fi = collect(conn, nar, *pl["final"])
    fi_hp = [hana_probs(r, hc["final"]["coef"], hc["final"]["p0"]) for r in fi["races"]]
    out["final"] = {"races": len(fi["races"]), "skipped": fi["skipped"], "points": {}}
    for point in fp.POINTS:
        out["final"]["points"][point] = fitter(fi["races"], point, fi_hp, leader=True)
    return out


def main() -> None:
    global LOG, PHASE
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    phase = sys.argv[sys.argv.index("--phase") + 1] if "--phase" in sys.argv else "168"
    PHASE = phase
    LOG = ROOT / "reports" / f"phase{phase}_logs"
    LOG.mkdir(exist_ok=True)
    if cmd == "counts":
        c = counts()
        (LOG / "counts.json").write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(c, ensure_ascii=False, indent=1))
        return
    if cmd != "run":
        print(__doc__)
        return
    if (LOG / "fit.json").exists():
        raise SystemExit("fit.json が既にある(run は 1 回だけ)。")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    h137_fit = json.loads((ROOT / "reports" / "phase137_logs" / "fit.json").read_text(encoding="utf-8"))
    res = {"head": head, "phase": phase, "tau_grid": list(TAU_GRID), "b_grid": list(B_GRID),
           "delta_grid": list(DELTA_GRID) if phase == "170" else [0.0], "fit_draws": FIT_DRAWS,
           "eval_draws": EVAL_DRAWS, "min_heads": MIN_HEADS, "contest_floor": fp.CONTEST_FLOOR,
           "notes": ["3 角の先頭はハナのモデル(最初のコーナーで先頭)の確率で引く(近似)。試しはハナの trial の係数、本番は final の係数。",
                     "3 角と 4 角は独立に引く。対数損失の床は 1e-3。",
                     "正解は同着の塊の中で等分した分数(phase169、soft_groups)。"]}
    for key in ("jra", "nar"):
        res[key] = run_circuit(key, h137_fit)
        print(key, json.dumps({p: v["criteria"] for p, v in res[key]["points"].items()}, ensure_ascii=False))
    (LOG / "fit.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    cfg = {"source": f"reports/phase{phase}_logs/fit.json", "head": head, "contest_floor": fp.CONTEST_FLOOR}
    for key in ("jra", "nar"):
        part = {"fit": list(PLAN[key]["final"])}
        for point in fp.POINTS:
            f = res[key]["final"]["points"][point]
            t = res[key]["points"][point]
            part[point] = {"show": t["criteria"]["show"], "tau": f["tau"], "b": f["b"], "delta": f.get("delta", 0.0),
                           "test": {"period": list(PLAN[key]["trial_test"]), "logloss": t["test"]["logloss"],
                                    "A0_logloss": t["A0_test"]["logloss"], "rho_mean": t["test"]["rho_mean"]}}
        cfg[key] = part
    OUT.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    print("→", OUT)


if __name__ == "__main__":
    main()
