"""phase209: ばんえいのモデルの上積みの探索と 1 回だけの確かめ(記述。reports/phase209_banei_model_design.md)。

  python scripts/phase209_banei_model.py dev    FIT で当てはめ、VAL で選ぶ(2025-12-31 より後は読まない)→ reports/phase209_logs/dev.json
  python scripts/phase209_banei_model.py test   台帳の開始の行の後に 1 回だけ。dev と同じ手順で当てはめ直し、件数と VAL のスコアの
                                                ハッシュが dev と同じことを確かめてから TEST 2026-01〜06 を評価 → test.json
- 土台 M0 = 確定単勝の 1/オッズ(レースで和 1)、M1 = T·log q(T は FIT)。M2 = M1 + 線形の条件付きロジット、M3 = M1 + 木の上積み
  (phase191 の B と同じ Newton の 1 歩の木)。VAL の良い方を「選んだモデル」にする。主 D = LL(M1) − LL(選んだモデル)。
- 特徴はその日より前のばんえいのレースだけから作る(同じ日の先のレースも使わない)。障害の失敗・血統は手元に無い。
- 読み取りだけ。keiba_nar.db は load_window_nar(期間の守り)と、水分量のための結果ページ(phase207.read_moisture)だけ。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import defaultdict, deque
from datetime import date as _date, datetime
from pathlib import Path

import numpy as np
from scipy.optimize import minimize, minimize_scalar
from sklearn.ensemble import HistGradientBoostingRegressor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import load_window_nar  # noqa: E402
from phase207_banei_market import read_moisture  # noqa: E402

from keiba_ai.nar import BANEI_TRACK_CODE  # noqa: E402

LOG_DIR = ROOT / "reports" / "phase209_logs"
DEV_OUT = LOG_DIR / "dev.json"
TEST_OUT = LOG_DIR / "test.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_KEY = "phase209 TEST の開始"
HIST_FROM = "2023-10-01"
FIT = ("2024-04-01", "2025-06-30")
VAL = ("2025-07-01", "2025-12-31")
TEST = ("2026-01-01", "2026-06-30")
MIN_STARTERS, MIN_OVERROUND = 5, 1.05  # market_band_roi と同じ
MOIST_SPLIT = 1.7  # 軽い馬場(> 1.7%)と重い馬場(≤ 1.7%)。phase207 の水分の中央値
H_PRIOR, H_M = 0.30, 3  # 馬の馬場ごとの 3着内率を寄せる先と強さ
J_WIN, J_TOP3, J_M, J_DAYS = 0.10, 0.30, 20, 365  # 騎手の率を寄せる先・強さ・期間
L2S = (1e-4, 1e-3, 1e-2, 1e-1)
B_GRID = ({"max_leaf_nodes": 7, "min_samples_leaf": 200}, {"max_leaf_nodes": 15, "min_samples_leaf": 400})
B_NU, B_ROUNDS, B_PATIENCE, B_L2 = 0.1, 400, 50, 1.0  # phase191 と同じ
T_BOUNDS = (0.3, 3.0)
V_EDGE = 1.25
SEED = 0
EPS = 1e-12
FEATURES = ["log_q", "wc", "bw", "bw_diff", "load", "moist", "moist_x_load", "post", "field_n", "log_prize1", "age", "is_female",
            "is_gelding", "has_prev", "d_wc", "r_wc", "prev_fin_pct", "prev_log_odds", "prev_time_behind", "days_since",
            "jockey_change", "n_starts", "avg3_fin_pct", "top3_light", "top3_heavy", "n_light", "n_heavy", "j_win", "j_top3", "j_n"]
_PRIZE = re.compile(r"本賞金[:：]\s*([0-9.]+)")


class GuardError(RuntimeError):
    """1 回だけの確かめの守りに合わない。"""


# ---- 読み込みと特徴 ----------------------------------------------------------------------------------
def load(end: str) -> tuple[list[dict], dict[str, float | None]]:
    """2023-10-01〜end のばんえいのレース(日付・発走の順)。[{race_id, date, conditions, rows: [...], pay: {...}}]。"""
    conn = load_window_nar(HIST_FROM, end)
    try:
        races = {rid: {"race_id": rid, "date": d, "conditions": c or "", "rows": [], "pay": {"単勝": {}, "複勝": {}}}
                 for rid, d, c in conn.execute("SELECT race_id, date, conditions FROM races WHERE substr(race_id,5,2) = ?", (BANEI_TRACK_CODE,))}
        cols = ("horse_id", "horse_number", "post_position", "sex_age", "weight_carried", "jockey_id", "body_weight", "body_weight_diff",
                "time", "finish_position", "win_odds", "popularity")
        for row in conn.execute(f"SELECT race_id, {', '.join(cols)} FROM entries WHERE substr(race_id,5,2) = ?", (BANEI_TRACK_CODE,)):
            races[row[0]]["rows"].append(dict(zip(cols, row[1:])))
        for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE substr(race_id,5,2) = ? "
                                               "AND bet_type IN ('単勝', '複勝')", (BANEI_TRACK_CODE,)):
            p = races[rid]["pay"][bt]
            p[comb] = (p.get(comb, 0) or 0) + (yen or 0)
    finally:
        conn.close()
    out = sorted(races.values(), key=lambda r: (r["date"], r["race_id"]))
    if out and out[-1]["date"] > end:
        raise GuardError(f"窓の外の日付 {out[-1]['date']}")
    return out, read_moisture([r["race_id"] for r in out])


def prize1(cond: str) -> float | None:
    m = _PRIZE.search(cond or "")
    return float(m.group(1)) if m else None


def starters(rows: list[dict]) -> list[dict] | None:
    """モデルに使う馬(phase207 と同じ除外)。1 着が 1 頭でないレースは None。"""
    st = [r for r in rows if r["finish_position"] and r["finish_position"] > 0 and r["win_odds"] and r["win_odds"] > 0
          and r["popularity"] and 0 < r["popularity"] < 99]
    if len(st) < MIN_STARTERS or sum(1.0 / r["win_odds"] for r in st) < MIN_OVERROUND:
        return None
    if sum(r["finish_position"] == 1 for r in st) != 1:
        return None
    return sorted(st, key=lambda r: r["horse_number"])


def _shrink(k: float, n: int, prior: float, m: float) -> float:
    return (k + m * prior) / (n + m)


def horse_feats(r: dict, race: dict, moist: float | None, field_n: int, past: list[dict], jq: deque, d: _date) -> dict:
    """1 頭の特徴。past = その馬の前日までのばんえいの走り(古い順)、jq = 騎手の前日までの (日付, 勝ち, 3着内)。"""
    wc, bw = r["weight_carried"], r["body_weight"]
    load_ = wc / bw if wc and bw else None
    sa = r["sex_age"] or ""
    f = {"wc": wc, "bw": bw, "bw_diff": r["body_weight_diff"], "load": load_, "moist": moist,
         "moist_x_load": moist * load_ if moist is not None and load_ is not None else None, "post": r["post_position"], "field_n": field_n,
         "log_prize1": math.log(race["prize1"]) if race.get("prize1") else None,
         "age": float(sa[1:]) if sa[1:].isdigit() else None, "is_female": float(sa[:1] == "牝"), "is_gelding": float(sa[:1] == "セ"),
         "has_prev": float(bool(past))}
    if past:
        p = past[-1]
        f.update({"d_wc": wc - p["wc"] if wc and p["wc"] else None, "r_wc": (wc - p["wc"]) / p["wc"] if wc and p["wc"] else None,
                  "prev_fin_pct": p["fin_pct"], "prev_log_odds": math.log(p["odds"]) if p["odds"] else None,
                  "prev_time_behind": p["behind"], "days_since": float((d - p["date"]).days),
                  "jockey_change": float(p["jockey"] != r["jockey_id"])})
    last3 = [p["fin_pct"] for p in past[-3:] if p["fin_pct"] is not None]
    light = [p for p in past if p["moist"] is not None and p["moist"] > MOIST_SPLIT]
    heavy = [p for p in past if p["moist"] is not None and p["moist"] <= MOIST_SPLIT]
    f.update({"n_starts": float(len(past)), "avg3_fin_pct": float(np.mean(last3)) if last3 else None,
              "top3_light": _shrink(sum(p["top3"] for p in light), len(light), H_PRIOR, H_M),
              "top3_heavy": _shrink(sum(p["top3"] for p in heavy), len(heavy), H_PRIOR, H_M),
              "n_light": float(len(light)), "n_heavy": float(len(heavy))})
    n = len(jq)
    f.update({"j_win": _shrink(sum(x[1] for x in jq), n, J_WIN, J_M), "j_top3": _shrink(sum(x[2] for x in jq), n, J_TOP3, J_M), "j_n": float(n)})
    return f


def day_first_moisture(races: list[dict], moisture: dict[str, float | None]) -> dict[str, float | None]:
    """日付 → その日の最初のレース(race_id の小さい順で値のある物)の水分量。結果ページの値が発走前の発表と同じかは
    確認できないので、その日のレースの特徴には最初のレースの値を使う(レビュー 4)。"""
    out: dict[str, float | None] = {}
    for r in sorted(races, key=lambda x: x["race_id"]):
        if out.get(r["date"]) is None:
            out[r["date"]] = moisture.get(r["race_id"])
    return out


def build(races: list[dict], moisture: dict[str, float | None]) -> list[dict]:
    """日付の順に、その日より前の走りだけで特徴を作る。返り値はモデルに使うレース
    [{race_id, date, moist(その日の最初のレースの水分量), n, w(勝ち馬の位置), q, X(行列), win_pay, place_pay}]。"""
    day_moist = day_first_moisture(races, moisture)
    hist: dict[str, list[dict]] = defaultdict(list)
    jock: dict[str, deque] = defaultdict(deque)
    out = []
    i = 0
    while i < len(races):
        day = races[i]["date"]
        j = i
        while j < len(races) and races[j]["date"] == day:
            j += 1
        d = _date.fromisoformat(day)
        for jq in jock.values():  # 365 日より前を落とす
            while jq and (d - jq[0][0]).days > J_DAYS:
                jq.popleft()
        for race in races[i:j]:  # まず特徴(この日の走りはまだ履歴に入っていない)
            race["prize1"] = prize1(race["conditions"])
            st = starters(race["rows"])
            if st is None:
                continue
            m = day_moist.get(day)
            q = np.array([1.0 / r["win_odds"] for r in st])
            q = q / q.sum()
            X = []
            for r, qi in zip(st, q):
                f = horse_feats(r, race, m, len(st), hist[r["horse_id"]], jock[r["jockey_id"]], d)
                f["log_q"] = math.log(qi)
                X.append([np.nan if f.get(c) is None else float(f[c]) for c in FEATURES])
            out.append({"race_id": race["race_id"], "date": day, "moist": m, "n": len(st),
                        "w": next(k for k, r in enumerate(st) if r["finish_position"] == 1), "q": q, "X": np.array(X),
                        "win_pay": np.array([race["pay"]["単勝"].get(str(r["horse_number"]), 0) or 0 for r in st], dtype=float),
                        "place_pay": np.array([race["pay"]["複勝"].get(str(r["horse_number"]), 0) or 0 for r in st], dtype=float)})
        for race in races[i:j]:  # その日の走りを履歴へ
            fin = [r for r in race["rows"] if r["finish_position"] and r["finish_position"] > 0]
            wt = [r["time"] for r in fin if r["finish_position"] == 1 and r["time"]]
            for r in fin:
                hist[r["horse_id"]].append({"date": d, "wc": r["weight_carried"], "fin_pct": r["finish_position"] / len(fin),
                                            "odds": r["win_odds"], "behind": (r["time"] - min(wt)) if r["time"] and wt else None,
                                            "jockey": r["jockey_id"], "moist": moisture.get(race["race_id"]),
                                            "top3": int(r["finish_position"] <= 3)})
                if r["jockey_id"]:
                    jock[r["jockey_id"]].append((d, int(r["finish_position"] == 1), int(r["finish_position"] <= 3)))
        i = j
    return out


# ---- 当てはめ ---------------------------------------------------------------------------------------
def stack(rs: list[dict]) -> dict:
    sizes = np.array([r["n"] for r in rs])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(int)
    y = np.zeros(int(sizes.sum()))
    win = starts + np.array([r["w"] for r in rs])
    y[win] = 1.0
    return {"X": np.vstack([r["X"] for r in rs]), "y": y, "starts": starts, "race_of": np.repeat(np.arange(len(rs)), sizes),
            "win": win, "R": len(rs), "s0": np.concatenate([np.log(r["q"]) for r in rs]), "q": np.concatenate([r["q"] for r in rs]),
            "dates": np.array([r["date"] for r in rs]), "moist": np.array([np.nan if r["moist"] is None else r["moist"] for r in rs]),
            "win_pay": np.concatenate([r["win_pay"] for r in rs]), "place_pay": np.concatenate([r["place_pay"] for r in rs])}


def softmax_by_race(s: np.ndarray, d: dict) -> np.ndarray:
    mx = np.maximum.reduceat(s, d["starts"])
    e = np.exp(s - mx[d["race_of"]])
    return e / np.add.reduceat(e, d["starts"])[d["race_of"]]


def race_ll(s: np.ndarray, d: dict) -> np.ndarray:
    return -np.log(np.clip(softmax_by_race(s, d)[d["win"]], EPS, None))


def fit_temp(s: np.ndarray, d: dict) -> float:
    return float(minimize_scalar(lambda t: float(race_ll(t * s, d).mean()), bounds=T_BOUNDS, method="bounded").x)


def impute_stats(X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean = np.nanmean(X, axis=0)
    mean = np.where(np.isnan(mean), 0.0, mean)
    std = np.nanstd(X, axis=0)
    std = np.where(np.isnan(std) | (std < 1e-9), 1.0, std)
    return mean, std


def z(X: np.ndarray, mean: np.ndarray, std: np.ndarray) -> np.ndarray:
    Z = (X - mean) / std
    return np.where(np.isnan(Z), 0.0, Z)  # 欠けは FIT の平均(has_prev などの印で区別できる)


def fit_lin(dfit: dict, dval: dict, base_fit: np.ndarray, base_val: np.ndarray) -> tuple[dict, list]:
    mean, std = impute_stats(dfit["X"])
    Zf, Zv = z(dfit["X"], mean, std), z(dval["X"], mean, std)

    def loss_grad(w, l2):
        p = softmax_by_race(base_fit + Zf @ w, dfit)
        loss = float(-np.log(np.clip(p[dfit["win"]], EPS, None)).sum()) / dfit["R"] + l2 * w @ w
        return loss, (Zf.T @ (p - dfit["y"])) / dfit["R"] + 2 * l2 * w

    grid = []
    for l2 in L2S:
        res = minimize(loss_grad, np.zeros(Zf.shape[1]), args=(l2,), jac=True, method="L-BFGS-B")
        grid.append({"l2": l2, "w": res.x, "converged": bool(res.success), "ll_val": float(race_ll(base_val + Zv @ res.x, dval).mean())})
    best = min(grid, key=lambda g: (round(g["ll_val"], 9), -g["l2"]))
    return {"mean": mean, "std": std, "w": best["w"], "l2": best["l2"], "ll_val": best["ll_val"]}, \
        [{k: (round(v, 6) if k == "ll_val" else v) for k, v in g.items() if k != "w"} for g in grid]


def score_lin(m: dict, X: np.ndarray, base: np.ndarray) -> np.ndarray:
    return base + z(X, m["mean"], m["std"]) @ m["w"]


def fit_tree(dfit: dict, dval: dict, base_fit: np.ndarray, base_val: np.ndarray, params: dict) -> tuple[list, dict]:
    """phase191 の fit_b と同じ: 各回 g = y − p、h = p(1 − p)、目的 g/h・重み h の木 1 本。VAL で止める。"""
    sf, sv = base_fit.copy(), base_val.copy()
    trees, best_k, best_ll, since, rounds_run = [], 0, float(race_ll(sv, dval).mean()), 0, 0
    for k in range(1, B_ROUNDS + 1):
        p = softmax_by_race(sf, dfit)
        g, h = dfit["y"] - p, np.clip(p * (1.0 - p), 1e-6, None)
        reg = HistGradientBoostingRegressor(loss="squared_error", learning_rate=1.0, max_iter=1, l2_regularization=B_L2,
                                            early_stopping=False, random_state=SEED, **params)
        reg.fit(dfit["X"], g / h, sample_weight=h)
        sf += B_NU * reg.predict(dfit["X"])
        sv += B_NU * reg.predict(dval["X"])
        trees.append(reg)
        rounds_run = k
        ll = float(race_ll(sv, dval).mean())
        if ll < best_ll - 1e-7:
            best_k, best_ll, since = k, ll, 0
        else:
            since += 1
            if since >= B_PATIENCE:
                break
    return trees[:best_k], {"params": params, "rounds_run": rounds_run, "best_rounds": best_k, "ll_val": round(best_ll, 6)}


def bin_edges(X: np.ndarray, max_bins: int = 255) -> list[np.ndarray]:
    """列ごとの区切り(FIT の値の分位、重みなし)。sklearn は sample_weight があると毎回重みつきの分位で区切りを作り直して
    約 50 倍遅くなるので、先に 255 以下の値に区切っておく(区切りは FIT だけから)。"""
    qs = np.linspace(0, 1, max_bins + 1)[1:-1]
    out = []
    for c in range(X.shape[1]):
        col = X[:, c][~np.isnan(X[:, c])]
        out.append(np.unique(np.quantile(col, qs)) if len(col) else np.array([]))
    return out


def quantize(X: np.ndarray, edges: list[np.ndarray]) -> np.ndarray:
    Q = np.empty_like(X, dtype=float)
    for c, e in enumerate(edges):
        Q[:, c] = np.searchsorted(e, X[:, c], side="right")
    Q[np.isnan(X)] = np.nan  # 欠けは木の欠けの枝へ
    return Q


def score_tree(trees: list, X: np.ndarray, base: np.ndarray) -> np.ndarray:
    s = base.copy()
    for t in trees:
        s += B_NU * t.predict(X)
    return s


def fit_all(dfit: dict, dval: dict) -> dict:
    """M1 の温度(FIT)→ M2(線形)・M3(木 2 設定)→ VAL の良い方。返り値の "score" は (X, s0) → 選んだモデルのスコア。"""
    T = fit_temp(dfit["s0"], dfit)
    bf, bv = T * dfit["s0"], T * dval["s0"]
    lin, lin_grid = fit_lin(dfit, dval, bf, bv)
    edges = bin_edges(dfit["X"])
    qfit, qval = {**dfit, "X": quantize(dfit["X"], edges)}, {**dval, "X": quantize(dval["X"], edges)}
    trees = [fit_tree(qfit, qval, bf, bv, p) for p in B_GRID]
    cands = [("M2_linear", lin["ll_val"], lambda X, s0: score_lin(lin, X, T * s0))]
    for (tr, info) in trees:
        cands.append((f"M3_tree_{info['params']['max_leaf_nodes']}_{info['params']['min_samples_leaf']}", info["ll_val"],
                      lambda X, s0, tr=tr: score_tree(tr, quantize(X, edges), T * s0)))
    name, _ll, fn = min(cands, key=lambda c: (round(c[1], 9), c[0]))
    return {"T": T, "lin": lin, "lin_grid": lin_grid, "trees": [t[1] for t in trees], "selected": name, "score": fn,
            "lin_weights": {c: round(float(w), 5) for c, w in zip(FEATURES, lin["w"])}}


# ---- 量 ---------------------------------------------------------------------------------------------
def cluster_mean(x: np.ndarray, dates: np.ndarray) -> dict:
    """レースの値 x の平均と開催日のまとまりの 95%(デルタ法)。"""
    days = sorted(set(dates))
    S = np.array([x[dates == d].sum() for d in days])
    N = np.array([(dates == d).sum() for d in days])
    m = float(x.mean())
    k = len(days)
    se = math.sqrt(float(((S - m * N) ** 2).sum()) * k / (k - 1)) / len(x) if k > 1 else float("nan")
    return {"mean": round(m, 6), "lo": round(m - 1.96 * se, 6), "hi": round(m + 1.96 * se, 6), "races": int(len(x)), "days": k,
            "sd_per_race": round(float(x.std()), 5)}


def evaluate(d: dict, s_m1: np.ndarray, s_sel: np.ndarray) -> dict:
    ll1, lls = race_ll(s_m1, d), race_ll(s_sel, d)
    D = ll1 - lls
    out = {"ll_m0": round(float(race_ll(d["s0"], d).mean()), 6), "ll_m1": round(float(ll1.mean()), 6), "ll_sel": round(float(lls.mean()), 6),
           "D": cluster_mean(D, d["dates"])}
    p_sel = softmax_by_race(s_sel, d)
    v = p_sel / d["q"]
    pick = v >= V_EDGE
    race_dates = d["dates"][d["race_of"]]

    def roi(pay):
        cell = defaultdict(lambda: [0.0, 0.0])
        for dt, yen in zip(race_dates[pick], pay[pick]):
            cell[dt][0] += 100
            cell[dt][1] += yen
        days = sorted(cell)
        S = np.array([cell[x][0] for x in days])
        P = np.array([cell[x][1] for x in days])
        if not len(days) or not S.sum():
            return {"n": 0}
        r = P.sum() / S.sum()
        k = len(days)
        se = math.sqrt(float(((P - r * S) ** 2).sum()) * k / (k - 1)) / S.sum() if k > 1 else float("nan")
        return {"n": int(pick.sum()), "roi": round(float(r), 4), "lo": round(float(r - 1.96 * se), 4), "hi": round(float(r + 1.96 * se), 4)}

    out["v_ge_edge"] = {"horses": int(pick.sum()), "per_race": round(float(pick.sum()) / d["R"], 3),
                        "wins": int(d["y"][pick].sum()), "expected_m0": round(float(d["q"][pick].sum()), 2),
                        "expected_sel": round(float(p_sel[pick].sum()), 2), "win_roi": roi(d["win_pay"]), "place_roi": roi(d["place_pay"])}
    mo = d["moist"]
    qs = [(-np.inf, 1.3), (1.3, 1.7), (1.7, 2.1), (2.1, np.inf)]  # phase207 の四分位の境
    out["D_by_moisture"] = {f"Q{i + 1}": cluster_mean(D[(mo > lo) & (mo <= hi)], d["dates"][(mo > lo) & (mo <= hi)])
                            for i, (lo, hi) in enumerate(qs) if ((mo > lo) & (mo <= hi)).sum() > 1}
    return out


def sha_scores(s: np.ndarray) -> str:
    return hashlib.sha256(np.round(s, 9).tobytes()).hexdigest()


def split(rs: list[dict], period: tuple[str, str]) -> list[dict]:
    return [r for r in rs if period[0] <= r["date"] <= period[1]]


def prepare(end: str) -> tuple[dict, dict, list[dict], dict]:
    races, moisture = load(end)
    rs = build(races, moisture)
    dfit, dval = stack(split(rs, FIT)), stack(split(rs, VAL))
    info = {"races_loaded": len(races), "max_date": races[-1]["date"] if races else None,
            "moisture_missing": sum(1 for r in races if moisture.get(r["race_id"]) is None),
            "races": {"fit": dfit["R"], "val": dval["R"]}}
    return dfit, dval, rs, info


def code_sha() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def run_dev() -> dict:
    if DEV_OUT.exists():
        raise GuardError(f"{DEV_OUT} がある(1 回だけ)")
    dfit, dval, _rs, info = prepare(VAL[1])
    if info["max_date"] > VAL[1]:
        raise GuardError("VAL より後を読んだ")
    m = fit_all(dfit, dval)
    s_val = m["score"](dval["X"], dval["s0"])
    res = {"phase": "phase209", "step": "dev", "created_at": datetime.now().isoformat(timespec="seconds"), "code_sha256": code_sha(),
           **info, "T_m1": round(m["T"], 5), "lin_grid": m["lin_grid"], "lin_l2": m["lin"]["l2"], "trees": m["trees"],
           "selected": m["selected"], "val": evaluate(dval, m["T"] * dval["s0"], s_val), "val_score_sha256": sha_scores(s_val),
           "lin_weights_std": m["lin_weights"], "features": FEATURES}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    DEV_OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def check_ledger(text: str, dev: dict) -> None:
    """台帳に「phase209 TEST の開始」の行があり、選んだモデルと VAL のハッシュの頭 12 字が書かれていること。"""
    lines = [ln for ln in text.splitlines() if LEDGER_KEY in ln]
    if not lines:
        raise GuardError(f"台帳に「{LEDGER_KEY}」の行が無い(先に書いてコミットする)")
    if not any(dev["selected"] in ln and dev["val_score_sha256"][:12] in ln for ln in lines):
        raise GuardError("台帳の開始の行に、選んだモデルと VAL のハッシュの頭 12 字が無い")


def run_test() -> dict:
    if TEST_OUT.exists():
        raise GuardError(f"{TEST_OUT} がある(1 回だけ)")
    if not DEV_OUT.exists():
        raise GuardError("dev.json が無い")
    dev = json.loads(DEV_OUT.read_text(encoding="utf-8"))
    if dev["val"]["D"]["mean"] <= 0:
        raise GuardError("VAL の D の点が 0 以下なので TEST は使わずに閉じる(設計 2 章、2026-01〜06 は取り置きのまま)")
    check_ledger(LEDGER.read_text(encoding="utf-8"), dev)
    dfit, dval, rs, info = prepare(TEST[1])
    if info["races"] != dev["races"]:
        raise GuardError(f"FIT・VAL の件数が dev と違う: {info['races']} 対 {dev['races']}")
    m = fit_all(dfit, dval)
    s_val = m["score"](dval["X"], dval["s0"])
    if m["selected"] != dev["selected"] or sha_scores(s_val) != dev["val_score_sha256"]:
        raise GuardError("当てはめ直したモデルが dev と同じでない(選んだモデルか VAL のスコアのハッシュが違う)")
    dtest = stack(split(rs, TEST))
    test_input = hashlib.sha256(np.round(np.nan_to_num(dtest["X"], nan=-999.0), 9).tobytes() + np.round(dtest["q"], 12).tobytes()).hexdigest()
    res = {"phase": "phase209", "step": "test", "created_at": datetime.now().isoformat(timespec="seconds"), "code_sha256": code_sha(),
           "dev_code_sha256": dev["code_sha256"], "selected": m["selected"], "val_score_sha256": dev["val_score_sha256"],
           "max_date": info["max_date"], "races_test": dtest["R"], "test_input_sha256": test_input,
           "test": evaluate(dtest, m["T"] * dtest["s0"], m["score"](dtest["X"], dtest["s0"]))}
    if res["max_date"] > TEST[1]:
        raise GuardError("TEST より後を読んだ")
    TEST_OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="phase209 ばんえいのモデルの上積み")
    ap.add_argument("step", choices=("dev", "test"))
    a = ap.parse_args(argv)
    res = run_dev() if a.step == "dev" else run_test()
    key = "val" if a.step == "dev" else "test"
    print(json.dumps({k: res[k] for k in ("selected", key) if k in res}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
