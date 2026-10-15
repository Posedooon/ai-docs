"""M004: 条件別の重み(芝ダ・距離帯・競馬場)は共通の重みより良いか(phase69、探索)。

- 土台は M003(scripts/m003_group_compare.py)の市場 + 41 特徴の条件付きロジット・校正・折・指標をそのまま使う。
- 条件別の版 = 共通の重み + 「標準化した 41 特徴 × 条件の 0/1」のずれ。ずれの罰則 λ_dev は学習の最後の年で選ぶ。
- 本番のモデル・凍結の物は変えない。読み込みは Dev 2020〜2024(M003 と同じ)。

使い方:
  python scripts/m004_segment_weights.py --run   1回だけ(reports/m004_logs/run.json)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import m003_group_compare as mg  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

OUT_DIR = ROOT / "reports" / "m004_logs"
LAM_GRID = (0.001, 0.003, 0.01, 0.03, 0.1, 1.0)
VENUES = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
          "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}
DIST_BANDS = ("〜1400", "1401〜2000", "2001〜")
SEGMENTERS = {
    "surface": (("芝", "ダート", "他"), lambda r: {"芝": 0, "ダート": 1}.get(r["surface"], 2)),
    "dist": (DIST_BANDS, lambda r: 0 if (r["distance"] or 0) <= 1400 else (1 if r["distance"] <= 2000 else 2)),
    "venue": (tuple(VENUES.values()) + ("他",), lambda r: list(VENUES).index(r["venue"]) if r["venue"] in VENUES else 10),
}
FULL = (True, tuple(mg.FEATS))


# ---- 条件別のずれつきの条件付きロジット ---------------------------------------------------------
class SegModel:
    def __init__(self, mean, std, wc, wd, n_mkt):
        self.mean, self.std, self.wc, self.wd, self.n_mkt = mean, std, wc, wd, n_mkt

    def win_probabilities(self, X: np.ndarray, seg: int) -> np.ndarray:
        Z = (X - self.mean) / self.std
        s = Z @ self.wc + Z[:, self.n_mkt:] @ self.wd[seg]
        s = s - s.max()
        e = np.exp(s)
        return e / e.sum()


def fit_seg(rows: list, segs: np.ndarray, n_seg: int, n_mkt: int, lam_dev: float,
            l2: float = mg.L2, stage_weights=mg.STAGE) -> SegModel:
    """m2.fit_conditional_logit と同じ損失(上位3着の Plackett-Luce、着の重み)に、ずれの列と別の罰則を足した物。
    n_seg = 1 かつ lam_dev が大きいと共通の版に一致する。"""
    X, starts, _ = m2._stack(rows)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std < 1e-9] = 1.0
    Z = (X - mean) / std
    Zf = Z[:, n_mkt:]
    sizes = np.diff(np.append(starts, len(Z)))
    race_of = np.repeat(np.arange(len(rows)), sizes)
    seg_h = np.repeat(segs, sizes)
    top = m2._top3_positions(rows, starts)
    normalizer = sum(w * int((top[:, j] >= 0).sum()) for j, w in enumerate(stage_weights) if w > 0)
    pc, pf = Z.shape[1], Zf.shape[1]

    def loss_grad(theta):
        wc, wd = theta[:pc], theta[pc:].reshape(n_seg, pf)
        s = Z @ wc + np.einsum("ij,ij->i", Zf, wd[seg_h])
        mx = np.maximum.reduceat(s, starts)
        e = np.exp(s - mx[race_of])
        denom_full = np.add.reduceat(e, starts)
        loss, coef = 0.0, np.zeros(len(s))
        tgt = np.zeros(len(s))
        removed = np.zeros(len(rows))
        for j in range(3):
            if j > 0:
                prev = top[:, j - 1]
                ok = prev >= 0
                removed[ok] += e[prev[ok]]
            wj = stage_weights[j]
            if wj <= 0:
                continue
            idx = top[:, j]
            valid = idx >= 0
            denom = np.clip(denom_full - removed, 1e-300, None)
            loss += wj * (np.log(denom[valid]) + mx[valid] - s[idx[valid]]).sum()
            p = e / denom[race_of] * valid[race_of]
            for jj in range(j):
                gone = top[:, jj]
                okg = (gone >= 0) & valid
                p[gone[okg]] = 0.0
            coef += wj * p
            np.add.at(tgt, idx[valid], wj)
        r = (coef - tgt) / normalizer           # d loss / d s
        gc = Z.T @ r + 2 * l2 * wc
        gd = np.zeros((n_seg, pf))
        for k in range(n_seg):
            m = seg_h == k
            if m.any():
                gd[k] = Zf[m].T @ r[m]
        gd += 2 * lam_dev * wd
        loss = loss / normalizer + l2 * wc @ wc + lam_dev * (wd * wd).sum()
        return loss, np.concatenate([gc, gd.ravel()])

    res = minimize(loss_grad, np.zeros(pc + n_seg * pf), jac=True, method="L-BFGS-B")
    return SegModel(mean, std, res.x[:pc], res.x[pc:].reshape(n_seg, pf), n_mkt)


def _rows(races, knots):
    import dataclasses
    return [dataclasses.replace(r["row"], X=mg.design(r, FULL, knots)) for r in races]


def _raw(model: SegModel, race, knots, seg) -> dict:
    return dict(zip(race["row"].keys, model.win_probabilities(mg.design(race, FULL, knots), seg).tolist()))


def win_ll(model, races, knots, segf) -> float:
    return float(np.mean([-np.log(max(_raw(model, r, knots, segf(r))[mg._winner(r)], 1e-12)) for r in races]))


def fit_version_seg(train, evals, seg_key) -> dict:
    """mg.fit_version と同じ手順(最後の年で校正の値を当て、全部で学び直す)に λ_dev の選択を足した物。"""
    labels, segf = SEGMENTERS[seg_key]
    n_seg = len(labels)
    years = sorted({r["year"] for r in train})
    hold = [r for r in train if r["year"] == years[-1]]
    inner = [r for r in train if r["year"] != years[-1]]
    n_mkt = mg.design(train[0], (True, ()), mg.knots_of(train)).shape[1]
    k_in = mg.knots_of(inner)
    rows_in, seg_in = _rows(inner, k_in), np.array([segf(r) for r in inner])
    grid = {}
    for lam in LAM_GRID:
        m = fit_seg(rows_in, seg_in, n_seg, n_mkt, lam)
        grid[lam] = (win_ll(m, hold, k_in, segf), m)
    lam = min(LAM_GRID, key=lambda x: grid[x][0])
    m_in = grid[lam][1]
    raw_h = [(r, _raw(m_in, r, k_in, segf(r))) for r in hold]
    tau = mg.fit_temperature([(p, mg._winner(r)) for r, p in raw_h])
    lam2, lam3 = mg.fit_place_lambdas([(mg.apply_temperature(p, tau), mg._top3(r)) for r, p in raw_h])
    k_all = mg.knots_of(train)
    model = fit_seg(_rows(train, k_all), np.array([segf(r) for r in train]), n_seg, n_mkt, lam)
    p3, pw = [], []
    for r in evals:
        fp = mg.compute_finish_probabilities(mg.apply_temperature(_raw(model, r, k_all, segf(r)), tau), lam2, lam3)
        p3.append(np.array([fp.top3[k] for k in r["row"].keys]))
        pw.append(np.array([fp.win[k] for k in r["row"].keys]))
    return {"p3": p3, "pw": pw, "calib": {"tau": tau, "lam2": lam2, "lam3": lam3, "lam_dev": lam,
                                          "hold_win_ll_by_lam": {str(k): v[0] for k, v in grid.items()}},
            "weights": group_weights(model, labels, train, segf)}


def group_weights(model: SegModel, labels, train, segf) -> dict:
    """各条件の群ごとの重みの大きさ(標準化した単位の係数の L2 ノルム、共通 + ずれ)。条件の学習の頭数も添える。"""
    cnt = np.bincount([segf(r) for r in train], weights=[r["n"] for r in train], minlength=len(labels))
    out = {}
    wf = model.wc[model.n_mkt:]
    for k, lab in enumerate(labels):
        if cnt[k] == 0:
            continue
        w = wf + model.wd[k]
        out[lab] = {"train_horses": int(cnt[k])} | {
            g: float(np.linalg.norm(w[[mg.FEATS.index(f) for f in fs]])) for g, fs in mg.GROUPS.items()}
    return out


# ---- 実行 ------------------------------------------------------------------------------------
def load() -> tuple[list[dict], dict]:
    races, info = mg.load_races()
    for r in races:
        r["venue"] = r["row"].race_id[4:6]
    return races, info


def by_segment_delta(races_ev, base_p3, other_p3, seg_key) -> dict:
    labels, segf = SEGMENTERS[seg_key]
    y = np.concatenate([r["y"] for r in races_ev])
    d = mg.binary_ll(np.concatenate(base_p3), y) - mg.binary_ll(np.concatenate(other_p3), y)
    s = np.concatenate([np.full(r["n"], segf(r)) for r in races_ev])
    return {labels[k]: {"horses": int((s == k).sum()), "delta_x1000": float(d[s == k].mean() * 1000)}
            for k in range(len(labels)) if (s == k).any()}


def drop_by_segment(races_ev, preds, seg_key) -> dict:
    """common(= mkt_full)から群を 1 つ外したときの損失の増え(×1000/頭)を条件ごとに(記述だけ)。"""
    labels, segf = SEGMENTERS[seg_key]
    y = np.concatenate([r["y"] for r in races_ev])
    full = mg.binary_ll(np.concatenate(preds["mkt_full"]), y)
    s = np.concatenate([np.full(r["n"], segf(r)) for r in races_ev])
    out = {}
    for k, lab in enumerate(labels):
        m = s == k
        if not m.any():
            continue
        row = {g: float((mg.binary_ll(np.concatenate(preds[f"mkt_drop_{g}"]), y) - full)[m].mean() * 1000) for g in mg.GROUPS}
        out[lab] = {"horses": int(m.sum()), "top": max(row, key=row.get)} | row
    return out


def run() -> dict:
    if (OUT_DIR / "run.json").exists():
        raise RuntimeError("run.json が既にあります(1回だけ)")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    M = float(json.loads((mg.OUT_DIR / "counts.json").read_text(encoding="utf-8"))["M"]["M"])
    t0 = time.monotonic()
    races, info = load()
    by_year = {y: [r for r in races if r["year"] == y] for y in mg.YEARS}
    vers = mg.versions()
    names = ["mkt_full"] + [f"mkt_drop_{g}" for g in mg.GROUPS]
    preds = {n: [] for n in names + [f"seg_{k}" for k in SEGMENTERS]}
    meta, sens = {}, {}
    for fname, tr_years, ev_year in mg.folds():
        train = [r for r in races if r["year"] in tr_years]
        ev = by_year[ev_year]
        primary = fname in [f"eval_{y}" for y in mg.PRIMARY]
        meta[fname] = {}
        fold = {}
        for n in (names if primary else ["mkt_full"]):
            fold[n] = mg.fit_version(train, ev, vers[n])["p3"]
        for k in SEGMENTERS:
            res = fit_version_seg(train, ev, k)
            fold[f"seg_{k}"] = res["p3"]
            meta[fname][k] = {"calib": res["calib"], "weights": res["weights"]}
        if primary:
            for n, v in fold.items():
                preds[n].extend(v)
        else:
            y = np.concatenate([r["y"] for r in ev])
            bh, nbh = mg.day_blocks([r["date"] for r in ev for _ in range(r["n"])])
            base = mg.binary_ll(np.concatenate(fold["mkt_full"]), y)
            sens = {k: mg.boot_ratio(base - mg.binary_ll(np.concatenate(fold[f"seg_{k}"]), y), np.ones(len(y)), bh, nbh)
                    for k in SEGMENTERS}
        print(f"{fname} 済み({round(time.monotonic() - t0)} 秒)", flush=True)
    races_ev = [r for y in mg.PRIMARY for r in by_year[y]]
    y = np.concatenate([r["y"] for r in races_ev])
    bh, nbh = mg.day_blocks([r["date"] for r in races_ev for _ in range(r["n"])])
    ll = {n: mg.binary_ll(np.concatenate(p), y) for n, p in preds.items()}
    main = {}
    for k in SEGMENTERS:
        b = mg.boot_ratio(ll["mkt_full"] - ll[f"seg_{k}"], np.ones(len(y)), bh, nbh, bonf_m=3)
        b.update(mg.axes(b["ci_bonf"], M))
        b["by_segment"] = by_segment_delta(races_ev, preds["mkt_full"], preds[f"seg_{k}"], k)
        main[k] = b
    out = {"commit": mg.git_head(), "M": M, "M_x1000": M * 1000, "load": info,
           "ll_x1000": {n: float(v.mean() * 1000) for n, v in ll.items()},
           "m003_mkt_full_ll_x1000": 404.59673635491214,
           "seg_vs_common": main, "sensitivity_2021_22_to_2023": sens,
           "drop_by_segment_x1000": {k: drop_by_segment(races_ev, preds, k) for k in SEGMENTERS},
           "fold_meta": meta, "elapsed_sec": round(time.monotonic() - t0, 1),
           "freeze_mismatch_after": mg.freeze_mismatches()}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "run.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["--run"]:
        o = run()
        print(json.dumps({k: {kk: o["seg_vs_common"][k][kk] for kk in ("est", "ci95", "ci_bonf")} for k in SEGMENTERS},
                         ensure_ascii=False, indent=1))
    else:
        print(__doc__)
