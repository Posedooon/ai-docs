"""phase176 段 4「誰に向く流れか」の表の当てはめと試し(設計 reports/phase176_flow_favor_design.md 2〜4 章)。

  uv run python scripts/phase176_flow_favor_fit.py counts   # 件数だけ(着順・オッズ・前半 3F の値は読まない)
  uv run python scripts/phase176_flow_favor_fit.py run      # 1 回。reports/phase176_logs/fit.json と config/flow_favor.json

期間は phase173 と同じ(当てはめ 2021〜2023・試し 2024・本番 2021〜2024、履歴 2020〜)。中央だけ。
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

from keiba_ai import flow_favor as ff  # noqa: E402
from keiba_ai import formation_prob as fp  # noqa: E402
from keiba_ai import hana  # noqa: E402
from keiba_ai import pace_prob as pp  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402
import phase168_formation_fit as f168  # noqa: E402
import phase172_sim_link_fit as f172  # noqa: E402
import phase173_pace_fit as f173  # noqa: E402

LOG = ROOT / "reports" / "phase176_logs"
PLAN = f173.PLAN
CLIP, MIN_V, SEED, N_BOOT = (0.01, 0.99), 0.005, 176, 2_000


# ---- 部品(テストあり) ------------------------------------------------------------------------
def harville_top3(p: np.ndarray) -> np.ndarray:
    fr = compute_finish_probabilities({str(i): float(x) for i, x in enumerate(p)})
    return np.array([fr.top3[str(i)] for i in range(len(p))])


def logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def calib_fit(q: np.ndarray, y: np.ndarray, iters: int = 30) -> tuple[float, float]:
    """logit q' = a + b·logit q の最尤(ニュートン法)。"""
    X = np.column_stack([np.ones(len(q)), logit(q)])
    w = np.array([0.0, 1.0])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w))
        H = X.T @ (X * (p * (1 - p))[:, None])
        w = w + np.linalg.solve(H, X.T @ (y - p))
    return float(w[0]), float(w[1])


def calib_apply(q: np.ndarray, ab: tuple[float, float]) -> np.ndarray:
    return 1 / (1 + np.exp(-(ab[0] + ab[1] * logit(q))))


def table_of(items: list[tuple[str, str, np.ndarray, np.ndarray]]) -> tuple[dict, dict]:
    """items = [(面, ペース, 4 角の (頭数, 3), y − q')]。({面: {ペース: {位置: 差}}}, 実効の頭数)。"""
    num, den = defaultdict(float), defaultdict(float)
    for s, k, g, r in items:
        for gi, pos in enumerate(ff.POSITIONS):
            num[(s, k, pos)] += float((g[:, gi] * r).sum())
            den[(s, k, pos)] += float(g[:, gi].sum())
    tab, n = {}, {}
    for (s, k, pos), d in den.items():
        if d <= 0:
            continue
        tab.setdefault(s, {}).setdefault(k, {})[pos] = num[(s, k, pos)] / d
        n.setdefault(s, {}).setdefault(k, {})[pos] = round(d, 1)
    return tab, n


def table_ci(items_by_day: dict[str, list], rng) -> dict:
    """開催日のまとまりの 95%(表の各セル)。"""
    days = sorted(items_by_day)
    cells = [(s, k, pos) for s in ("芝", "ダ") for k in ff.PACES for pos in ff.POSITIONS]
    N, D = np.zeros((len(days), len(cells))), np.zeros((len(days), len(cells)))
    ci = {c: j for j, c in enumerate(cells)}
    for i, d in enumerate(days):
        for s, k, g, r in items_by_day[d]:
            for gi, pos in enumerate(ff.POSITIONS):
                N[i, ci[(s, k, pos)]] += float((g[:, gi] * r).sum())
                D[i, ci[(s, k, pos)]] += float(g[:, gi].sum())
    idx = rng.integers(0, len(days), size=(N_BOOT, len(days)))
    R = N[idx].sum(axis=1) / np.maximum(D[idx].sum(axis=1), 1e-9)
    out = {}
    for c, j in ci.items():
        out.setdefault(c[0], {}).setdefault(c[1], {})[c[2]] = [float(np.quantile(R[:, j], 0.025)), float(np.quantile(R[:, j], 0.975))]
    return out


def logloss(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(p, *CLIP)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


# ---- 読む ---------------------------------------------------------------------------------
def load_horses() -> tuple[dict, dict]:
    """{race_id: {date, g(4 角の (頭数, 3)), q(Harville の 3着内), y}}。phase170 の設定(本番)で 2,000 回。"""
    from db_window import load_window
    conn = load_window(PLAN["hist"], PLAN["final"][1])
    c = f168.collect(conn, False, PLAN["final"][0], PLAN["final"][1])
    a = f172.attach(conn, c["races"])
    part = fp.load_config()["jra"]
    out = {}
    for r in a["races"]:
        g = fp.race_point_probs(r["expl"], r["nohist"], part, "p4", np.random.default_rng(fp.race_seed(r["rid"])), None)
        out[r["rid"]] = {"date": r["date"], "g": g, "q": harville_top3(np.exp(r["s_fin"])), "y": (r["fin"] <= 3).astype(float)}
    return out, {**c["skipped"], "no_odds": a["no_odds"]}


def load_pace() -> dict:
    """phase173 と同じ作り方の、試し(2021〜2023 で当てはめ)と本番(2021〜2024)のペースの区分と見込み。"""
    conn, _desc = f173.load_conn()
    days = f173.read_days(conn)
    f3 = f173.read_first3f()
    short = pp.first_corner_short()
    hpart = hana.load_config()["jra"]
    surf = {rid: pp.surface_key(r["surface"]) for d in days for rid, r in days[d].items()}
    rows_t, _ = f173.collect(days, PLAN["fit"][0], PLAN["test"][1], hpart, f173.pace_stats_for(days, *PLAN["fit"]), short)
    rows_t = [r for r in rows_t if r["rid"] in f3]
    trial = f173.fit_all([r for r in rows_t if r["date"] <= PLAN["fit"][1]], f3)
    rows_f, _ = f173.collect(days, *PLAN["final"], hpart, f173.pace_stats_for(days, *PLAN["final"]), short)
    final = f173.fit_all([r for r in rows_f if r["rid"] in f3], f3)
    cfg = pp.load_config()["jra"]
    if abs(final["t1"] - cfg["t1"]) > 1e-9 or abs(final["t2"] - cfg["t2"]) > 1e-9:
        raise SystemExit("本番のペースの閾値が config/pace_prob.json と違う(止める)")

    def classes(rows, fit):
        out = {}
        for r in rows:
            sv = pp.standard_value(r["std"], fit["std"])
            if sv is not None:
                out[r["rid"]] = ff.PACES[int(f173.groups_of(np.array([f3[r["rid"]] - sv]), fit["t1"], fit["t2"])[0])]
        return out
    m = trial["model"]
    phat = {r["rid"]: pp.group_probs(pp.predict(r["feats"], m), m["sigma"], trial["t1"], trial["t2"])
            for r in rows_t if PLAN["test"][0] <= r["date"] <= PLAN["test"][1]}
    return {"surf": surf, "k_trial": classes(rows_t, trial), "k_final": classes([r for r in rows_f if r["rid"] in f3], final),
            "phat_test": phat, "t_trial": [trial["t1"], trial["t2"]], "t_final": [final["t1"], final["t2"]]}


# ---- 本体 ---------------------------------------------------------------------------------
def counts() -> dict:
    """レースの数と前半 3F の有無だけ(着順・オッズ・前半 3F の値は読まない)。"""
    from db_window import load_window
    c = f168.collect(load_window(PLAN["hist"], PLAN["final"][1]), False, PLAN["final"][0], PLAN["final"][1])
    has_f3 = set(f173.read_first3f())
    by_year = defaultdict(lambda: {"races": 0, "with_f3": 0})
    for r in c["races"]:
        y = by_year[r["date"][:4]]
        y["races"] += 1
        y["with_f3"] += int(r["rid"] in has_f3)
    return {"plan": PLAN, "by_year": dict(sorted(by_year.items())), "skipped": c["skipped"], "head": f173.head()}


def items_for(hs, pace, rids, kmap, ab):
    out = []
    for rid in rids:
        h = hs[rid]
        out.append((pace["surf"][rid], kmap[rid], h["g"], h["y"] - calib_apply(h["q"], ab)))
    return out


def run() -> dict:
    out_path = LOG / "fit.json"
    if out_path.exists():
        raise SystemExit("fit.json が既にある(run は 1 回だけ)。")
    hs, skipped = load_horses()
    pace = load_pace()
    ok = lambda rid, kmap: rid in kmap and pace["surf"].get(rid) in ("芝", "ダ")  # noqa: E731
    fit_r = [rid for rid, h in hs.items() if h["date"] <= PLAN["fit"][1] and ok(rid, pace["k_trial"])]
    test_r = [rid for rid, h in hs.items() if PLAN["test"][0] <= h["date"] and ok(rid, pace["k_trial"]) and rid in pace["phat_test"]]
    fin_r = [rid for rid in hs if ok(rid, pace["k_final"])]
    cat = lambda rids, key: np.concatenate([hs[r][key] for r in rids])  # noqa: E731
    ab_t = calib_fit(cat(fit_r, "q"), cat(fit_r, "y"))
    tab_t, n_t = table_of(items_for(hs, pace, fit_r, pace["k_trial"], ab_t))
    # 試し(2024): 当てはめの期間だけから作った表・校正・ペースの見込み
    v, y, qc, day = [], [], [], []
    for rid in test_r:
        h = hs[rid]
        tab = tab_t[pace["surf"][rid]]
        vv = ff.favor({i: tuple(g) for i, g in enumerate(h["g"])}, pace["phat_test"][rid], tab)
        v.append(np.array([vv[i] for i in range(len(h["y"]))]))
        y.append(h["y"])
        qc.append(calib_apply(h["q"], ab_t))
        day += [h["date"]] * len(h["y"])
    v, y, qc = np.concatenate(v), np.concatenate(y), np.concatenate(qc)
    ll_base, ll_new = logloss(qc, y), logloss(qc + v, y)
    edges = np.quantile(v, [0.2, 0.4, 0.6, 0.8])
    b = np.digitize(v, edges)
    bins = [{"v_mean": float(v[b == i].mean()), "actual": float((y - qc)[b == i].mean()), "n": int((b == i).sum())} for i in range(5)]
    gate = {"G1_logloss": ll_new <= ll_base, "G2_bins": bins[4]["actual"] > 0 and bins[0]["actual"] < 0}
    corr = float(np.corrcoef(v, y - qc)[0, 1])
    days = sorted(set(day))
    di = {d: i for i, d in enumerate(days)}
    dix = np.array([di[d] for d in day])
    rng = np.random.default_rng(SEED)
    cs = []
    for _ in range(N_BOOT):
        pick = rng.integers(0, len(days), len(days))
        w = np.bincount(pick, minlength=len(days))[dix].astype(float)
        m1, m2 = np.average(v, weights=w), np.average(y - qc, weights=w)
        cs.append(np.sum(w * (v - m1) * (y - qc - m2)) / np.sqrt(np.sum(w * (v - m1) ** 2) * np.sum(w * (y - qc - m2) ** 2)))
    # 本番の表(2021〜2024)
    ab_f = calib_fit(cat(fin_r, "q"), cat(fin_r, "y"))
    items_f = items_for(hs, pace, fin_r, pace["k_final"], ab_f)
    tab_f, n_f = table_of(items_f)
    by_day = defaultdict(list)
    for rid, it in zip(fin_r, items_f):
        by_day[hs[rid]["date"]].append(it)
    ci_f = table_ci(by_day, np.random.default_rng(SEED))
    show = gate["G1_logloss"] and gate["G2_bins"]
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    res = {"head": head, "plan": PLAN, "skipped": skipped, "races": {"fit": len(fit_r), "test": len(test_r), "final": len(fin_r)},
           "calib": {"trial": ab_t, "final": ab_f}, "pace_thresholds": {"trial": pace["t_trial"], "final": pace["t_final"]},
           "table_trial": tab_t, "n_trial": n_t, "table_final": tab_f, "n_final": n_f, "ci_final": ci_f,
           "test": {"horses": int(len(y)), "logloss_base": ll_base, "logloss_new": ll_new, "bins": bins, "corr": corr,
                    "corr_ci": [float(np.quantile(cs, 0.025)), float(np.quantile(cs, 0.975))]},
           "gate": gate, "show_favored": show,
           "notes": ["値は割合(0.01 = 1pt)。q' は確定単勝の Harville の 3着内を当てはめの期間で logit の 2 係数で校正した物。",
                     "4 角の前・中・後は phase170 の本番の設定(2021〜2024 で当てはめ)で、試しの年の位置の当てはめにも同じ設定を使った。"]}
    LOG.mkdir(exist_ok=True)
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    cfg = {"source": "reports/phase176_logs/fit.json", "head": head,
           "jra": {"table": tab_f, "fit": list(PLAN["final"]), "show_favored": show, "min_v": MIN_V,
                   "test": {"logloss_base": ll_base, "logloss_new": ll_new, "corr": corr}}}
    ff.CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    LOG.mkdir(exist_ok=True)
    if cmd == "counts":
        c = counts()
        (LOG / "counts.json").write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(c, ensure_ascii=False, indent=1))
    elif cmd == "run":
        r = run()
        print(json.dumps({k: r[k] for k in ("races", "table_final", "test", "gate", "show_favored")}, ensure_ascii=False, indent=1))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
