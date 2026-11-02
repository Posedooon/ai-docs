"""phase191 地方: 市場の土台 M0* の上に木(勾配ブースティング)を載せて、勝ちの対数損失が良くなるかを見る(探索・記述だけ)。

使い方:
  python scripts/phase191_nar_tree_residual.py run [--cache PATH]

- 読むのは keiba_nar.db の 2023-10-01〜2026-06-30 だけ。scripts/db_window_nar.load_window_nar で一時の DB に写し、
  nar_model.build_dataset(nar_v1 の特徴量)と nar_market_base.load_races(phase190 の対象と q)はその写しを読む。
  2026-07-01 以降は読まない。keiba_jv_odds.db は開かない。ネットワークなし。中央の成績(keiba.db・keiba_hist.db)は
  nar_model.load_jra_runs が読み取りのみで読み、各レースの日付より前の走だけが特徴量に入る(nar_v1 と同じ)。
- 対象・土台: phase190 と同じ(帯広を除く・5 頭以上・1 着 1 頭、確定の単勝オッズ)。土台 = M0*(config/nar_market_base.json、
  nar_market_base.race_win_probs)。どちらも読むだけで変えない。
- 特徴量: nar_v1 の 32 列(nar_model.FEATURES。前日までの履歴だけ)+ M0* の logit・log q・人気・頭数・距離・芝・馬場(良 0〜不良 3)・場。
  B の半分は 32 列のレース内の平均との差(32 列)も足す。
- 期間: 学習 2024-01-01〜2025-12-31 を時間の順に、当てはめ 2024-01〜2025-06・検証 2025-07〜12 に分ける。設定・木の数・温度は
  検証の切れ端だけで選ぶ。最終のモデルは当てはめの部分だけで作った物(温度を検証の切れ端で合わせるため、学習の全部では作り直さない)。
  評価 2026-01-01〜2026-06-30(選択には使わない)。
- モデル:
  A = HistGradientBoostingClassifier(勝ち 0/1、馬ごと。M0* の logit も列)→ レース内で softmax(T · log p) に正規化。
  B = 条件付きのブースティング: スコア = log M0* + f(x)、確率 = レース内の softmax(T · スコア)。f は、レース内の softmax の
      勝ちの対数損失の勾配と対角のヘッセに HistGradientBoostingRegressor の木 1 本(max_iter=1)を当てはめて足していく(Newton)。
      木の数は検証の切れ端の損失で止める。
- 設定は A 4 通り + B 8 通り(特徴量 2 組 × 木 4 通り)= 12 通り。乱数の種は 0。選択の外に、選ばれた B の木の設定のまま
  列を市場・レースの物だけにした版を 1 つ当てはめる(上積みのうち馬の履歴の列の分を分けるため)。比べる相手として、同じ土台・
  同じ分け方の線形(log M0* + 32 列の線形の条件付きロジット、L2 3 通り)と、B のうち中心化の列なしの最良も評価に出す。
- 出力: reports/phase191_logs/run.json だけ。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import platform
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import sklearn
from scipy.optimize import minimize, minimize_scalar
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_market_base as nmb  # noqa: E402
from db_window import WindowError  # noqa: E402
from db_window_nar import NAR_DB, NAR_LIMIT, load_window_nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

HIST_FROM = "2023-10-01"  # keiba_nar.db の最初の日。nar_v1 の履歴の起点(build_dataset と同じ)
TRAIN, EVAL = nmb.TRAIN, nmb.EVAL
FIT = ("2024-01-01", "2025-06-30")
VAL = ("2025-07-01", "2025-12-31")
CFG_PATH = ROOT / "config" / "nar_market_base.json"
LOG_DIR = ROOT / "reports" / "phase191_logs"
LOG_OUT = LOG_DIR / "run.json"
SEED = 0
EPS = 1e-12

V1 = list(nm.FEATURES)
MKT = ["logit_m0", "log_q", "pop", "field_n", "distance_m", "is_turf", "cond_ord", "track"]
CENTER = [f"c_{n}" for n in V1]
ALL = V1 + MKT + CENTER
TRACK_COL = ALL.index("track")
COND_ORD = {"良": 0.0, "稍重": 1.0, "重": 2.0, "不良": 3.0}
FEATSETS = {"base": V1 + MKT, "base+centered": V1 + MKT + CENTER}
MARKET_ONLY = list(MKT)  # 分け方の確かめ(選択には入れない): 選ばれた B の木の設定のまま、市場・レースの列だけ

A_GRID = ({"max_leaf_nodes": 15, "min_samples_leaf": 200}, {"max_leaf_nodes": 15, "min_samples_leaf": 1000},
          {"max_leaf_nodes": 63, "min_samples_leaf": 200}, {"max_leaf_nodes": 63, "min_samples_leaf": 1000})
A_LR, A_ITERS, A_STEP, A_L2 = 0.05, 600, 50, 1.0
B_GRID = ({"max_leaf_nodes": 7, "min_samples_leaf": 400}, {"max_leaf_nodes": 7, "min_samples_leaf": 2000},
          {"max_leaf_nodes": 31, "min_samples_leaf": 400}, {"max_leaf_nodes": 31, "min_samples_leaf": 2000})
B_NU, B_ROUNDS, B_PATIENCE, B_L2 = 0.1, 400, 50, 1.0
LIN_L2 = (1e-4, 1e-3, 1e-2)  # 比べる相手の線形の L2(検証の切れ端で選ぶ。木の 12 通りとは別に数える)
T_BOUNDS = (0.3, 3.0)
VALUE_EDGES = (0.0, 0.8, 0.9, 1.0, 1.1, 1.25, float("inf"))


# ---- 読み込み ------------------------------------------------------------------------------
def window_copy(start: str, end: str, nar_db: Path, dst: Path) -> dict:
    """load_window_nar(start〜end)の写しをファイル dst に置く(build_dataset は DB のパスを取るため)。"""
    if end > NAR_LIMIT:
        raise WindowError(f"地方は {NAR_LIMIT} より後を読まない: end = {end}")
    conn = load_window_nar(start, end, nar_db=nar_db)
    try:
        mx, n = conn.execute("SELECT max(date), count(*) FROM races").fetchone()
        out = sqlite3.connect(dst)
        conn.backup(out)
        out.close()
    finally:
        conn.close()
    if mx and mx > NAR_LIMIT:
        raise WindowError("写しに 2026-06-30 より後の行がある")
    return {"start": start, "end": end, "max_date": mx, "races": int(n)}


def race_meta(db: Path) -> dict:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        return {rid: (tc or rid[4:6], dist, surf, cond) for rid, tc, dist, surf, cond in
                conn.execute("SELECT race_id, track_code, distance_m, surface, track_condition FROM races")}
    finally:
        conn.close()


def load_all(nar_db: Path = NAR_DB, jra_dbs=nm.JRA_DBS, hist_from: str = HIST_FROM, start: str = TRAIN[0],
             end: str = EVAL[1]) -> tuple[list[dict], list, dict, dict]:
    """(phase190 の対象のレース, nar_v1 の RaceRow, race_id → (場, 距離, 芝ダ, 馬場), 情報)。読むのは hist_from〜end の写しだけ。"""
    if end > NAR_LIMIT:
        raise WindowError(f"地方は {NAR_LIMIT} より後を読まない: end = {end}")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        db = Path(td) / "nar_window.db"
        winfo = window_copy(hist_from, end, nar_db, db)
        races, load_info = nmb.load_races(start, end, nar_db=db)
        rows = nm.build_dataset(end=end, nar_db=db, jra_dbs=jra_dbs, rows_from=start)
        meta = race_meta(db)
    if rows and max(r.date for r in rows) > NAR_LIMIT:
        raise WindowError("特徴量の行に 2026-06-30 より後がある")
    return races, rows, meta, {**load_info, "window_copy": winfo, "feature_rows": len(rows)}


# ---- 組み立て ------------------------------------------------------------------------------
def assemble(races: list[dict], rows, meta: dict, cfg: dict) -> tuple[list[dict], dict]:
    """phase190 のレースに nar_v1 の行を馬番で合わせ、列 ALL の行列 X を付ける(場の列は後で encode_track)。"""
    row_by = {r.race_id: r for r in rows}
    out, drop = [], {"no_feature_row": 0, "horse_mismatch": 0, "winner_mismatch": 0}
    for r in races:
        rr = row_by.get(r["rid"])
        if rr is None:
            drop["no_feature_row"] += 1
            continue
        idx = {int(rr.horse_numbers[k]): i for i, k in enumerate(rr.keys)}
        hn = [int(h) for h in r["hn"]]
        if sorted(idx) != sorted(hn):
            drop["horse_mismatch"] += 1
            continue
        sel = [idx[h] for h in hn]
        keys = [rr.keys[i] for i in sel]
        if rr.finish[keys[r["w"]]] != 1:
            drop["winner_mismatch"] += 1
            continue
        X1 = np.asarray(rr.X, dtype=float)[sel]
        p0 = nmb.race_win_probs(cfg, r["q"])
        tc, dist, surf, cond = meta[r["rid"]]
        n = r["n"]
        mk = np.column_stack([np.log(p0) - np.log1p(-p0), np.log(r["q"]), r["pop"].astype(float), np.full(n, float(n)),
                              np.full(n, float(dist) if dist else np.nan),
                              np.full(n, (1.0 if surf == "芝" else 0.0) if surf else np.nan),
                              np.full(n, COND_ORD.get(cond, np.nan)), np.full(n, np.nan)])
        out.append({**r, "p0": p0, "odds": np.array([float(rr.win_odds[k]) for k in keys]), "track": str(tc),
                    "X": np.hstack([X1, mk, X1 - X1.mean(axis=0)])})
    return out, drop


def encode_track(races: list[dict], codes: list[str]) -> None:
    """場を 0..K−1 の番号に(番号は学習の期間の場の並び。無い場は欠け)。HistGradientBoosting のカテゴリの列。"""
    pos = {c: float(i) for i, c in enumerate(codes)}
    for r in races:
        r["X"][:, TRACK_COL] = pos.get(r["track"], np.nan)


def stack(races: list[dict], cols: list[str]) -> dict:
    f = nmb.flat(races)
    ci = [ALL.index(c) for c in cols]
    X = np.vstack([r["X"] for r in races])[:, ci]
    y = np.zeros(len(X))
    y[f["win"]] = 1.0
    s0 = np.concatenate([np.log(np.clip(r["p0"], EPS, None)) for r in races])
    return {**f, "X": X, "y": y, "s0": s0, "cat": np.array([c == "track" for c in cols])}


def race_ll(s: np.ndarray, f: dict) -> np.ndarray:
    """レースごとの勝ちの対数損失(スコア s をレース内で softmax)。"""
    p = nmb.softmax_by_race(s, f)
    return -np.log(np.clip(p[f["win"]], EPS, None))


def fit_temp(s: np.ndarray, f: dict) -> tuple[float, float]:
    res = minimize_scalar(lambda t: float(race_ll(t * s, f).mean()), bounds=T_BOUNDS, method="bounded")
    return float(res.x), float(res.fun)


# ---- A: 馬ごとの分類器 → レース内で正規化 ---------------------------------------------------------
def fit_a(dfit: dict, dval: dict, params: dict):
    clf = HistGradientBoostingClassifier(loss="log_loss", learning_rate=A_LR, max_iter=A_ITERS, l2_regularization=A_L2,
                                         early_stopping=False, random_state=SEED, categorical_features=dfit["cat"], **params)
    clf.fit(dfit["X"], dfit["y"])
    curve = []
    for k, pp in enumerate(clf.staged_predict_proba(dval["X"]), start=1):
        if k % A_STEP:
            continue
        s = np.log(np.clip(pp[:, 1], EPS, None))
        T, llT = fit_temp(s, dval)
        curve.append({"iters": k, "ll_T1": round(float(race_ll(s, dval).mean()), 6), "T": round(T, 4), "ll": round(llT, 6)})
    best = min(curve, key=lambda c: (c["ll"], c["iters"]))
    return clf, curve, best


def score_a(clf, iters: int, X: np.ndarray) -> np.ndarray:
    for k, pp in enumerate(clf.staged_predict_proba(X), start=1):
        if k == iters:
            return np.log(np.clip(pp[:, 1], EPS, None))
    raise ValueError("iters が木の数より多い")


# ---- B: 条件付きのブースティング(log M0* + f) ---------------------------------------------------
def fit_b(dfit: dict, dval: dict, params: dict, nu: float = B_NU, rounds: int = B_ROUNDS, patience: int = B_PATIENCE,
          l2: float = B_L2):
    """f を木の和で。各回: p = softmax_race(s)、g = y − p、h = p(1 − p)。目的 g/h・重み h の二乗誤差の木 1 本(= Newton の 1 歩)。"""
    sf, sv = dfit["s0"].copy(), dval["s0"].copy()
    trees, curve = [], [round(float(race_ll(sv, dval).mean()), 6)]
    best_k, best_ll, best_sv, since = 0, curve[0], sv.copy(), 0
    for m in range(1, rounds + 1):
        p = nmb.softmax_by_race(sf, dfit)
        g = dfit["y"] - p
        h = np.clip(p * (1.0 - p), 1e-6, None)
        reg = HistGradientBoostingRegressor(loss="squared_error", learning_rate=1.0, max_iter=1, l2_regularization=l2,
                                            early_stopping=False, random_state=SEED, categorical_features=dfit["cat"], **params)
        reg.fit(dfit["X"], g / h, sample_weight=h)
        sf += nu * reg.predict(dfit["X"])
        sv += nu * reg.predict(dval["X"])
        trees.append(reg)
        ll = float(race_ll(sv, dval).mean())
        curve.append(round(ll, 6))
        if ll < best_ll - 1e-7:
            best_k, best_ll, best_sv, since = m, ll, sv.copy(), 0
        else:
            since += 1
            if since >= patience:
                break
    T, llT = fit_temp(best_sv, dval)
    return trees[:best_k], {"rounds_run": len(trees), "best_rounds": best_k, "ll_T1": round(best_ll, 6), "T": round(T, 4),
                            "ll": round(llT, 6), "curve_every10": curve[::10]}


def score_b(trees: list, d: dict, nu: float = B_NU) -> np.ndarray:
    s = d["s0"].copy()
    for t in trees:
        s += nu * t.predict(d["X"])
    return s


# ---- 比べる相手: 線形(log M0* + w·x の条件付きロジット) -------------------------------------------
def fit_lin(dfit: dict, dval: dict, l2s=None):
    """nar_v1 の 32 列を線形で(標準化)。過去の phase66 などと同じ型の上積みを、同じ土台・同じ分け方で測るための比べる相手。"""
    l2s = LIN_L2 if l2s is None else l2s
    mean = dfit["X"].mean(axis=0)
    std = dfit["X"].std(axis=0)
    std[std < 1e-9] = 1.0
    Zf, Zv = (dfit["X"] - mean) / std, (dval["X"] - mean) / std
    R = dfit["R"]

    def loss_grad(w, l2):
        s = dfit["s0"] + Zf @ w
        p = nmb.softmax_by_race(s, dfit)
        loss = float(-np.log(np.clip(p[dfit["win"]], EPS, None)).sum()) / R + l2 * w @ w
        return loss, (Zf.T @ (p - dfit["y"])) / R + 2 * l2 * w

    fits = []
    for l2 in l2s:
        res = minimize(loss_grad, np.zeros(Zf.shape[1]), args=(l2,), jac=True, method="L-BFGS-B")
        fits.append({"l2": l2, "w": res.x, "converged": bool(res.success),
                     "ll_T1": round(float(race_ll(dval["s0"] + Zv @ res.x, dval).mean()), 6)})
    best = min(fits, key=lambda x: (x["ll_T1"], -x["l2"]))
    T, llT = fit_temp(dval["s0"] + Zv @ best["w"], dval)
    model = {"mean": mean, "std": std, "w": best["w"], "l2": best["l2"], "T": T}
    return model, {"grid": [{k: v for k, v in x.items() if k != "w"} for x in fits], "l2": best["l2"], "T": round(T, 4), "ll": round(llT, 6)}


def score_lin(model: dict, d: dict) -> np.ndarray:
    return d["s0"] + ((d["X"] - model["mean"]) / model["std"]) @ model["w"]


def by_month(ev: list[dict], v: np.ndarray) -> dict:
    mon = np.array([r["date"][:7] for r in ev])
    return {m: round(float(v[mon == m].mean()), 5) for m in sorted(set(mon))}


def gain_share(predictor_lists, names: list[str], top: int = 12) -> list:
    """木の分かれ目の gain の合計を列ごとに(sklearn の内部の _predictors を読む。記述だけ)。"""
    try:
        g = np.zeros(len(names))
        for preds in predictor_lists:
            for tp in preds:
                nd = tp.nodes
                m = ~nd["is_leaf"].astype(bool)
                np.add.at(g, nd["feature_idx"][m].astype(int), nd["gain"][m])
        if g.sum() <= 0:
            return []
        order = np.argsort(-g)[:top]
        return [[names[i], round(float(g[i] / g.sum()), 4)] for i in order]
    except Exception as e:  # noqa: BLE001  内部の形が変わったら記述を諦める
        return [f"読めない: {type(e).__name__}"]


# ---- 評価 ----------------------------------------------------------------------------------
def split_flat(v: np.ndarray, races: list[dict]) -> list[np.ndarray]:
    return nmb.race_split(v, races)


def value_bands(ev: list[dict], pm: list[np.ndarray]) -> list[dict]:
    """「割安」の度合い v = モデルの勝率 ÷ M0* の勝率 の帯ごとに、勝ちの実際 ÷ 見込み と 単勝・複勝の回収率(各馬 100 円、参考)。"""
    boot = nmb.DayBoot([r["date"] for r in ev])
    pl_idx = [i for i, r in enumerate(ev) if r["place"]]
    boot_pl = nmb.DayBoot([ev[i]["date"] for i in pl_idx])
    vals = [a / b for a, b in zip(pm, (r["p0"] for r in ev))]
    out = []
    for lo, hi in zip(VALUE_EDGES[:-1], VALUE_EDGES[1:]):
        ms = [(v >= lo) & (v < hi) for v in vals]
        cnt = np.array([m.sum() for m in ms], dtype=float)
        act = np.array([float(m[r["w"]]) for r, m in zip(ev, ms)])
        e_m = np.array([p[m].sum() for p, m in zip(pm, ms)])
        e_0 = np.array([r["p0"][m].sum() for r, m in zip(ev, ms)])
        wret = np.array([100.0 * r["odds"][r["w"]] if m[r["w"]] else 0.0 for r, m in zip(ev, ms)])
        pst = np.array([100.0 * cnt[i] for i in pl_idx])
        pret = np.array([sum(ev[i]["place"].get(int(h), 0.0) for h in ev[i]["hn"][ms[i]]) for i in pl_idx])
        row = {"band": f"{lo}–{hi}", "horses": int(cnt.sum())}
        if cnt.sum() > 0:
            row.update({"wins": int(act.sum()), "exp_model": round(float(e_m.sum()), 1), "exp_M0_star": round(float(e_0.sum()), 1),
                        "act_over_model": round(float(act.sum() / e_m.sum()), 3), "act_over_model_ci95": boot.ratio_ci(act, e_m),
                        "act_over_M0_star": round(float(act.sum() / e_0.sum()), 3), "act_over_M0_star_ci95": boot.ratio_ci(act, e_0),
                        "win_roi": round(float(wret.sum() / (100.0 * cnt.sum())), 4), "win_roi_ci95": boot.ratio_ci(wret, 100.0 * cnt),
                        "place_bets": int(pst.sum() / 100), "place_roi": round(float(pret.sum() / pst.sum()), 4) if pst.sum() else None,
                        "place_roi_ci95": boot_pl.ratio_ci(pret, pst) if pst.sum() else None})
        out.append(row)
    return out


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def leak_check(races: list[dict]) -> dict:
    """履歴のある馬で前走からの日数が 0(同じ日の走が履歴に入った印)の数。0 のはず。"""
    nh, ds = ALL.index("no_history"), ALL.index("days_since_log")
    X = np.vstack([r["X"] for r in races])
    has = X[:, nh] == 0.0
    return {"horses_with_history": int(has.sum()), "same_day_or_future_prev_run": int((X[has, ds] <= 0.0).sum()),
            "min_days_since_prev_run": int(round(float(np.expm1(X[has, ds].min())))) if has.any() else None}


# ---- 本体 -----------------------------------------------------------------------------------
def run(cache: Path | None = None) -> dict:
    t0 = time.time()
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    if cache and cache.exists():
        races, rows, meta, load_info = pickle.loads(cache.read_bytes())
        cache_used = True
    else:
        races, rows, meta, load_info = load_all()
        cache_used = False
        if cache:
            cache.write_bytes(pickle.dumps((races, rows, meta, load_info)))
    print(f"[{time.time() - t0:.0f}s] 読み込み: レース {len(races)}・特徴量の行 {len(rows)}", flush=True)
    allr, drop = assemble(races, rows, meta, cfg)
    if max(r["date"] for r in allr) > NAR_LIMIT:
        raise WindowError("2026-06-30 より後の行がある")
    fit_r = [r for r in allr if FIT[0] <= r["date"] <= FIT[1]]
    val_r = [r for r in allr if VAL[0] <= r["date"] <= VAL[1]]
    ev = [r for r in allr if EVAL[0] <= r["date"] <= EVAL[1]]
    codes = sorted({r["track"] for r in fit_r + val_r})
    encode_track(allr, codes)
    print(f"[{time.time() - t0:.0f}s] 組み立て: 当てはめ {len(fit_r)}・検証 {len(val_r)}・評価 {len(ev)}・除いた {drop}", flush=True)

    # 1) 検証の切れ端で選ぶ(12 通り)
    D = {fs: (stack(fit_r, cols), stack(val_r, cols)) for fs, cols in FEATSETS.items()}
    dv0 = D["base"][1]
    m0_val = float(race_ll(dv0["s0"], dv0).mean())
    T_m0, m0_val_T = fit_temp(dv0["s0"], dv0)
    settings = []
    a_models = []
    for i, prm in enumerate(A_GRID):
        clf, curve, best = fit_a(*D["base"], prm)
        a_models.append(clf)
        settings.append({"id": f"A{i + 1}", "family": "A", "features": "base", "params": prm, "val": best, "curve": curve})
        print(f"[{time.time() - t0:.0f}s] A{i + 1} {prm}: 検証 {best['ll']:.5f}(M0* {m0_val:.5f})", flush=True)
    b_models = {}
    for fs in FEATSETS:
        for j, prm in enumerate(B_GRID):
            sid = f"B{len(b_models) + 1}"
            trees, info = fit_b(*D[fs], prm)
            b_models[sid] = trees
            settings.append({"id": sid, "family": "B", "features": fs, "params": prm, "val": info})
            print(f"[{time.time() - t0:.0f}s] {sid} {fs} {prm}: 検証 {info['ll']:.5f}・木 {info['best_rounds']}", flush=True)
    a_best = min((s for s in settings if s["family"] == "A"), key=lambda s: s["val"]["ll"])
    b_best = min((s for s in settings if s["family"] == "B"), key=lambda s: s["val"]["ll"])
    primary = min((a_best, b_best), key=lambda s: s["val"]["ll"])
    # 分け方の確かめ(選択の外): 選ばれた B の木の設定で、列を市場・レースの物だけにする → 馬の履歴の分とそれ以外を分ける
    mo_fit, mo_val = stack(fit_r, MARKET_ONLY), stack(val_r, MARKET_ONLY)
    mo_trees, mo_info = fit_b(mo_fit, mo_val, b_best["params"])
    ablation = {"id": "B_market_only", "features": MARKET_ONLY, "params": b_best["params"], "val": mo_info}
    print(f"[{time.time() - t0:.0f}s] 市場の列だけ({b_best['id']} の木): 検証 {mo_info['ll']:.5f}・木 {mo_info['best_rounds']}", flush=True)
    # 比べる相手(選択の外): 同じ土台・同じ分け方で、32 列を線形に(phase66 などの型)。と、B のうち中心化の列なしの最良
    li_fit, li_val = stack(fit_r, V1), stack(val_r, V1)
    lin_model, lin_info = fit_lin(li_fit, li_val)
    b_base_best = min((s for s in settings if s["family"] == "B" and s["features"] == "base"), key=lambda s: s["val"]["ll"])
    print(f"[{time.time() - t0:.0f}s] 線形: 検証 {lin_info['ll']:.5f}(L2 {lin_info['l2']})", flush=True)

    # 2) 評価 2026-01〜06(選択には使っていない)
    de = {fs: stack(ev, cols) for fs, cols in FEATSETS.items()}
    ia = int(a_best["id"][1:]) - 1
    s_a = score_a(a_models[ia], a_best["val"]["iters"], de["base"]["X"])
    s_b = score_b(b_models[b_best["id"]], de[b_best["features"]])
    s_mo = score_b(mo_trees, stack(ev, MARKET_ONLY))
    s_bb = score_b(b_models[b_base_best["id"]], de["base"])
    s_li = score_lin(lin_model, stack(ev, V1))
    fe = de["base"]
    pf = {"M0_star": nmb.softmax_by_race(fe["s0"], fe), "M0_star_T(検証の温度)": nmb.softmax_by_race(T_m0 * fe["s0"], fe),
          f"A({a_best['id']})": nmb.softmax_by_race(a_best["val"]["T"] * s_a, fe),
          f"B({b_best['id']})": nmb.softmax_by_race(b_best["val"]["T"] * s_b, fe),
          f"B_market_only({b_best['id']} の木)": nmb.softmax_by_race(mo_info["T"] * s_mo, fe),
          f"B_base_only({b_base_best['id']}、中心化の列なしの最良)": nmb.softmax_by_race(b_base_best["val"]["T"] * s_bb, fe),
          "linear(log M0* + 32 列の線形)": nmb.softmax_by_race(lin_model["T"] * s_li, fe)}
    P = {k: split_flat(v, ev) for k, v in pf.items()}
    boot = nmb.DayBoot([r["date"] for r in ev])
    LL = {k: nmb.winner_ll(ev, v) for k, v in P.items()}
    win_ll = {k: {"mean": round(float(v.mean()), 5), "ci95": boot.mean_ci(v)} for k, v in LL.items()}
    diffs = {f"M0_star − {k}": {"mean": round(float((LL["M0_star"] - v).mean()), 5), "ci95": boot.mean_ci(LL["M0_star"] - v)}
             for k, v in LL.items() if k != "M0_star"}
    kb, kmo = f"B({b_best['id']})", f"B_market_only({b_best['id']} の木)"
    diffs[f"{kmo} − {kb}(馬の履歴の列の分)"] = {"mean": round(float((LL[kmo] - LL[kb]).mean()), 5), "ci95": boot.mean_ci(LL[kmo] - LL[kb])}
    klin = "linear(log M0* + 32 列の線形)"
    diffs[f"{klin} − {kb}(木の非線形の分)"] = {"mean": round(float((LL[klin] - LL[kb]).mean()), 5), "ci95": boot.mean_ci(LL[klin] - LL[kb])}
    monthly = {k: by_month(ev, LL["M0_star"] - v) for k, v in LL.items() if k not in ("M0_star", "M0_star_T(検証の温度)")}
    cal = {k: nmb.calib_table(ev, v, boot, nmb.win_act) for k, v in P.items()}
    names = {fs: cols for fs, cols in FEATSETS.items()}
    imp = {f"A({a_best['id']})": gain_share(a_models[ia]._predictors[:a_best["val"]["iters"]], names["base"]),
           kb: gain_share([t._predictors[0] for t in b_models[b_best["id"]]], names[b_best["features"]]),
           kmo: gain_share([t._predictors[0] for t in mo_trees], MARKET_ONLY)}
    vb = {k: value_bands(ev, P[k]) for k in (f"A({a_best['id']})", f"B({b_best['id']})")}
    vstats = {}
    for k in vb:
        v = np.concatenate([a / r["p0"] for a, r in zip(P[k], ev)])
        vstats[k] = {"q01": round(float(np.quantile(v, 0.01)), 3), "q50": round(float(np.quantile(v, 0.5)), 3),
                     "q99": round(float(np.quantile(v, 0.99)), 3)}

    # 3) 確かめ
    checks = {"max_date_read(写し)": load_info["window_copy"]["max_date"], "max_date_rows": max(r["date"] for r in allr),
              "eval_max_date": max(r["date"] for r in ev),
              "prob_sum_max_abs_dev": {k: float(max(abs(p.sum() - 1.0) for p in v)) for k, v in P.items()},
              "prev_run_strictly_before_race(全期間)": leak_check(allr),
              "m0_star_matches_config": bool(np.allclose(np.concatenate(P["M0_star"]),
                                                         np.concatenate([nmb.race_win_probs(cfg, r["q"]) for r in ev])))}
    script_sha = sha_file(Path(__file__))
    data = {"fit_races": len(fit_r), "val_races": len(val_r), "eval_races": len(ev), "eval_days": len(boot.days),
            "fit_ids_sha256": nmb.fingerprint(fit_r), "val_ids_sha256": nmb.fingerprint(val_r), "eval_ids_sha256": nmb.fingerprint(ev),
            "fit_horses": int(D["base"][0]["X"].shape[0]), "val_horses": int(dv0["X"].shape[0]), "eval_horses": int(fe["X"].shape[0])}
    out = {"phase": "phase191",
           "windows_read": {"keiba_nar.db": [HIST_FROM, EVAL[1]], "tables": ["races", "entries", "payouts"],
                            "loader": "db_window_nar.load_window_nar → 一時の DB(build_dataset・load_races はその写しを読む)",
                            "jra": "keiba.db・keiba_hist.db を nar_model.load_jra_runs が読み取りのみ(各レースの日付より前だけが特徴量に入る)"},
           "periods": {"history_from": HIST_FROM, "fit": list(FIT), "val": list(VAL), "eval": list(EVAL)},
           "inputs_read_only": {"config/nar_market_base.json": sha_file(CFG_PATH)},
           "load": load_info, "cache_used": cache_used, "assemble_dropped": drop, "data": data, "track_codes": codes,
           "features": {"base": FEATSETS["base"], "centered_extra": CENTER},
           "env": {"python": platform.python_version(), "numpy": np.__version__, "sklearn": sklearn.__version__},
           "grid": {"A": {"settings": list(A_GRID), "learning_rate": A_LR, "max_iter": A_ITERS, "iters_step": A_STEP, "l2": A_L2},
                    "B": {"settings": list(B_GRID), "featsets": list(FEATSETS), "nu": B_NU, "max_rounds": B_ROUNDS,
                          "patience": B_PATIENCE, "l2": B_L2},
                    "temperature_bounds": list(T_BOUNDS), "n_settings": len(settings)},
           "val": {"M0_star": round(m0_val, 6), "M0_star_T": {"T": round(T_m0, 4), "ll": round(m0_val_T, 6)},
                   "settings": settings, "ablation_market_only(選択の外)": ablation,
                   "linear_reference(選択の外)": {"features": V1, **lin_info}, "b_base_only_best": b_base_best["id"],
                   "selection": {"A": a_best["id"], "B": b_best["id"], "primary": primary["id"],
                                 "rule": "検証の切れ端(2025-07〜12)の勝ちの対数損失(温度つき)が最小"}},
           "eval": {"note": "2026-01〜06。選択には使っていない。多くの phase が見た期間なので記述",
                    "win_logloss": win_ll, "diff_logloss(M0* − モデル、正はモデルが良い)": diffs,
                    "diff_by_month(M0* − モデル)": monthly, "win_calib_by_pop": cal,
                    "value_ratio_quantiles": vstats, "value_bands(参考)": vb, "gain_share_top": imp},
           "checks": checks, "runtime_sec": round(time.time() - t0, 1), "script_sha256": script_sha}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run"])
    ap.add_argument("--cache", type=Path, default=None, help="読み込んだ物の pickle(開発用。無ければ作る)")
    a = ap.parse_args(argv)
    out = run(a.cache)
    print(json.dumps({"data": out["data"], "val": {k: v for k, v in out["val"].items() if k != "settings"},
                      "win_logloss": out["eval"]["win_logloss"], "diff": out["eval"]["diff_logloss(M0* − モデル、正はモデルが良い)"],
                      "checks": out["checks"], "runtime_sec": out["runtime_sec"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
