"""phase190 地方の市場の土台 M0*(勝ちだけの条件付きロジット・節は log q の上)。記述だけ・読み取りのみ・ネットワークなし。

使い方:
  python scripts/nar_market_base.py run

- 学習 2024-01-01〜2025-12-31、評価 2026-01-01〜2026-06-30(確定の単勝オッズ)。2026-07-01 以降は読まない
  (scripts/db_window_nar.load_window_nar を通す。元の DB は mode=ro)。keiba_jv_odds.db は開かない。
- 対象: 帯広(65)を除く地方、出走 5 頭以上。出走 = 単勝オッズと馬の ID がある馬(取消を除く)。着順の無い馬(中止など)は
  着外 99 として残す(nar_model.build_dataset と同じ)。1 着がちょうど 1 頭のレースだけ。
- 市場の項 = 制限つき3次スプライン(log q、節は学習の側の log q の分位点)+ log q × 頭数(train_nar_market.market_cols)。
  当てはめは勝ちだけ(段の重み 1・0・0、model_v2.fit_conditional_logit と同じ損失)。節の数・L2・裾の版は
  学習の期間の月のブロック(4 か月 × 6)の交差検証で選ぶ。評価の期間は選択に使わない。
- 3着内への変換 = Harville + λ2・λ3(nar_model.fit_top3_calibration と同じ手順・範囲)を学習の期間で当てはめる。
- 比べる相手: 素の 1/オッズ、登録の M0(config/nar_v4_model.json の m0 を nar_v4_forward.probs と同じ式で。2026-06 まで
  当てはめているので評価はインサンプル)、登録の作り方を学習の期間だけで当てはめ直した物(参考)。
- 書くのは config/nar_market_base.json と reports/phase190_logs/run.json だけ。v4・K1 の固定のファイルは読むだけ。
"""
from __future__ import annotations

import hashlib
import json
import platform
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import minimize, minimize_scalar

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import train_nar_market as tm  # noqa: E402
from db_window import WindowError  # noqa: E402
from db_window_nar import NAR_DB, NAR_LIMIT, load_window_nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import DNF_POSITION, ConditionalLogit, RaceRow, fit_conditional_logit  # noqa: E402
from m003_group_compare import rcs_basis  # noqa: E402

TRAIN = ("2024-01-01", "2025-12-31")
EVAL = ("2026-01-01", "2026-06-30")
MIN_RUNNERS = 5
KNOT_SETS = {  # 節の位置(学習の側の log q の分位点)。k3〜k5 は Harrell の標準の位置、k4_tail は裾(人気薄の側)の節を減らした版
    "k3": (0.10, 0.50, 0.90),
    "k4": (0.05, 0.35, 0.65, 0.95),
    "k5": (0.05, 0.275, 0.50, 0.725, 0.95),
    "k4_tail": (0.275, 0.50, 0.725, 0.95),
}
L2_GRID = (0.0, 1e-6, 1e-5, 1e-4, 3e-4, 1e-3, 3e-3, 1e-2, 3e-2, 1e-1)  # train_nar_market の格子を 0.001 より下に広げた
CV_BLOCK_MONTHS = 4
TIE_TOL = 1e-6  # 交差検証の差がこれ以下なら簡単な方(単調の制約なし・節の少ない方・L2 の大きい方)
MONO_GRID = 81
POP_BANDS = ((1, 1), (2, 2), (3, 3), (4, 5), (6, 8), (9, 99))
FIELD_GROUPS = ((5, 8), (9, 11), (12, 99))
N_BOOT, SEED = 2_000, 0
LAM_BOUNDS = nm._LAM_BOUNDS
EPS = 1e-12
V4_ART = ROOT / "config" / "nar_v4_model.json"
K1_CALIB = ROOT / "config" / "h106_m0_calib.json"
CONFIG_OUT = ROOT / "config" / "nar_market_base.json"
LOG_DIR = ROOT / "reports" / "phase190_logs"
LOG_OUT = LOG_DIR / "run.json"


# ---- 読み込み ------------------------------------------------------------------------------
def load_races(start: str, end: str, nar_db: Path = NAR_DB) -> tuple[list[dict], dict]:
    """start〜end の地方のレース(帯広と 5 頭未満を除く)。2026-06-30 より後は WindowError(load_window_nar でも止まる)。"""
    if end > NAR_LIMIT:
        raise WindowError(f"地方は {NAR_LIMIT} より後を読まない: end = {end}")
    conn = load_window_nar(start, end, nar_db=nar_db)
    try:
        ents: dict[str, list] = {}
        date_of: dict[str, str] = {}
        for rid, d, hid, hn, fp, wo in conn.execute(
                "SELECT r.race_id, r.date, e.horse_id, e.horse_number, e.finish_position, e.win_odds FROM races r "
                "JOIN entries e ON e.race_id = r.race_id WHERE substr(r.race_id, 5, 2) <> ? ORDER BY r.race_id, e.horse_number",
                (nm.BANEI,)):
            ents.setdefault(rid, []).append((hid, hn, fp, wo))
            date_of[rid] = d
        place: dict[str, dict[int, float]] = {}
        for rid, comb, pay in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type = '複勝'"):
            try:
                place.setdefault(rid, {})[int(str(comb).strip())] = float(pay)
            except (TypeError, ValueError):
                continue
        n_banei = conn.execute("SELECT count(*) FROM races WHERE substr(race_id, 5, 2) = ?", (nm.BANEI,)).fetchone()[0]
        n_all = conn.execute("SELECT count(*) FROM races").fetchone()[0]
    finally:
        conn.close()
    races, dropped = [], {"banei": int(n_banei), "lt5": 0, "bad_entries": 0, "winners_ne_1": 0}
    for rid in sorted(ents):
        d = date_of[rid]
        if not (start <= d <= end <= NAR_LIMIT):
            raise WindowError(f"期間の外の行: {rid} {d}")
        run = [(hn, fp, wo) for hid, hn, fp, wo in ents[rid] if wo and hid]  # 単勝オッズが無い = 取消(build_dataset と同じ)
        hns = [x[0] for x in run]
        if len(run) < MIN_RUNNERS:
            dropped["lt5"] += 1
            continue
        if any(h is None for h in hns) or len(set(hns)) != len(hns) or len({hid for hid, _h, _f, wo in ents[rid] if wo and hid}) != len(run):
            dropped["bad_entries"] += 1
            continue
        fin = []
        for _h, fp, _w in run:
            try:
                f = int(fp) if fp is not None else DNF_POSITION
            except (TypeError, ValueError):
                f = DNF_POSITION
            fin.append(f if f > 0 else DNF_POSITION)
        if fin.count(1) != 1:
            dropped["winners_ne_1"] += 1
            continue
        odds = np.array([float(w) for _h, _f, w in run])
        inv = 1.0 / odds
        q = inv / inv.sum()
        hn = np.array([int(h) for h in hns])
        order = sorted(range(len(q)), key=lambda i: (-q[i], hn[i]))  # 人気(同じ q は馬番の小さい方を上、nar_v4.pop_ranks と同じ)
        pop = np.empty(len(q), dtype=int)
        pop[order] = np.arange(1, len(q) + 1)
        races.append({"rid": rid, "date": d, "q": q, "n": len(q), "w": fin.index(1), "fin": np.array(fin), "hn": hn, "pop": pop,
                      "place": place.get(rid)})
    if races and max(r["date"] for r in races) > NAR_LIMIT:
        raise WindowError("2026-06-30 より後の行がある")
    return races, {"races_in_window": int(n_all), "used": len(races), "dropped": dropped}


def fingerprint(races: list[dict]) -> str:
    """並べた race_id の一覧の sha256(改行でつなぐ)。"""
    return hashlib.sha256("\n".join(sorted(r["rid"] for r in races)).encode("utf-8")).hexdigest()


# ---- 設計 -----------------------------------------------------------------------------------
def knots_from(races: list[dict], positions) -> np.ndarray:
    """節 = log q の分位点(q ではない。nar_v4_explore の節が q の上にあった誤りを繰り返さない)。"""
    k = np.quantile(np.concatenate([np.log(r["q"]) for r in races]), positions)
    if not (k < 0).all():
        raise ValueError("節は log q の上(すべて負)のはず")
    return k


def flat(races: list[dict]) -> dict:
    sizes = np.array([r["n"] for r in races])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(int)
    return {"lq": np.concatenate([np.log(r["q"]) for r in races]), "nn": np.repeat(sizes, sizes).astype(float),
            "starts": starts, "race_of": np.repeat(np.arange(len(races)), sizes), "win": starts + np.array([r["w"] for r in races]),
            "R": len(races)}


def design_flat(f: dict, knots: np.ndarray) -> np.ndarray:
    """train_nar_market.market_cols(log q, knots) をレースごとに縦に積んだ物と同じ(列 = スプライン + log q × 頭数)。"""
    return np.hstack([rcs_basis(f["lq"], knots), (f["lq"] * f["nn"])[:, None]])


def softmax_by_race(s: np.ndarray, f: dict) -> np.ndarray:
    mx = np.maximum.reduceat(s, f["starts"])
    e = np.exp(s - mx[f["race_of"]])
    return e / np.add.reduceat(e, f["starts"])[f["race_of"]]


def mono_matrix(knots: np.ndarray, lq_range: tuple[float, float], n_range: tuple[int, int], std: np.ndarray, h: float = 1e-5) -> np.ndarray:
    """標準化した係数 w に対し、(A @ w)_i = d(スコア)/d(log q) を格子の点 × 頭数の両端で並べた行列。全部 ≥ 0 なら単調。"""
    x = np.linspace(lq_range[0], lq_range[1], MONO_GRID)
    dB = (rcs_basis(x + h, knots) - rcs_basis(x - h, knots)) / (2 * h)
    return np.vstack([np.hstack([dB, np.full((len(x), 1), float(n))]) / std for n in n_range])


def fit_win(X: np.ndarray, f: dict, l2: float, mono: tuple | None = None, names=None) -> tuple[dict, dict]:
    """勝ちだけの条件付きロジット(model_v2.fit_conditional_logit の stage_weights=(1,0,0) と同じ損失・標準化)。
    mono = (knots, lq_range, n_range) なら d(スコア)/d(log q) ≥ 0 の線形の制約つき(SLSQP)。"""
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std < 1e-9] = 1.0
    Z = (X - mean) / std
    R, win = f["R"], f["win"]
    zw = Z[win].sum(axis=0)

    def loss_grad(w):
        s = Z @ w
        mx = np.maximum.reduceat(s, f["starts"])
        e = np.exp(s - mx[f["race_of"]])
        den = np.add.reduceat(e, f["starts"])
        p = e / den[f["race_of"]]
        loss = (np.log(den) + mx).sum() - s[win].sum()
        return loss / R + l2 * w @ w, (Z.T @ p - zw) / R + 2 * l2 * w

    w0 = np.zeros(Z.shape[1])
    if mono is None:
        res = minimize(loss_grad, w0, jac=True, method="L-BFGS-B")
    else:
        A = mono_matrix(mono[0], mono[1], mono[2], std)
        res = minimize(loss_grad, w0, jac=True, method="SLSQP",
                       constraints=[{"type": "ineq", "fun": lambda w: A @ w, "jac": lambda w: A}],
                       options={"maxiter": 1000, "ftol": 1e-12})
    model = {"coef": res.x.tolist(), "mean": mean.tolist(), "std": std.tolist(),
             "feature_names": list(names or [f"c{i}" for i in range(Z.shape[1])]), "l2": l2}
    return model, {"converged": bool(res.success), "nit": int(res.nit)}


def model_scores(model: dict, X: np.ndarray) -> np.ndarray:
    return ((X - np.array(model["mean"])) / np.array(model["std"])) @ np.array(model["coef"])


def is_monotone(model: dict, knots, lq_range, n_range) -> bool:
    A = mono_matrix(np.asarray(knots), lq_range, n_range, np.array(model["std"]))
    return bool((A @ np.array(model["coef"]) >= -1e-9).all())


def race_win_probs(cfg: dict, q: np.ndarray) -> np.ndarray:
    """1 レースの勝率(config/nar_market_base.json の形 cfg から)。ConditionalLogit の式をそのまま使う。"""
    q = np.asarray(q, dtype=float)
    return ConditionalLogit(**cfg["model"]).win_probabilities(tm.market_cols(np.log(q), np.array(cfg["knots"])))


# ---- 交差検証(学習の期間だけ) -----------------------------------------------------------------
def month_blocks(races: list[dict]) -> list[list[str]]:
    months = sorted({r["date"][:7] for r in races})
    return [months[i:i + CV_BLOCK_MONTHS] for i in range(0, len(months), CV_BLOCK_MONTHS)]


def calib_by_pop(races: list[dict], p_flat: np.ndarray, act_key: str = "win") -> dict:
    pop = np.concatenate([r["pop"] for r in races])
    act = np.concatenate([(np.arange(r["n"]) == r["w"]) if act_key == "win" else (r["fin"] <= 3) for r in races]).astype(float)
    out = {}
    for lo, hi in POP_BANDS:
        m = (pop >= lo) & (pop <= hi)
        e, a = float(p_flat[m].sum()), float(act[m].sum())
        out[f"{lo}-{hi}" if hi < 99 else f"{lo}+"] = {"horses": int(m.sum()), "expected": round(e, 1), "actual": int(a),
                                                       "ratio": round(a / e, 3) if e > 0 else None}
    return out


def cv_variant(train: list[dict], positions, mono: bool) -> dict:
    """月のブロックで 1 つを抜いて当てはめ、抜いたブロックの勝ちの対数損失(L2 の格子ごと)。節は当てはめる側の log q から。"""
    blocks = month_blocks(train)
    ll_sum = {l2: 0.0 for l2 in L2_GRID}
    fold_ll = {l2: [] for l2 in L2_GRID}
    oof = {l2: [None] * len(train) for l2 in L2_GRID}
    conv = {l2: True for l2 in L2_GRID}
    mono_ok = {l2: True for l2 in L2_GRID}
    for b in blocks:
        bs = set(b)
        fit_idx = [i for i, r in enumerate(train) if r["date"][:7] not in bs]
        hold_idx = [i for i, r in enumerate(train) if r["date"][:7] in bs]
        fr, hr = [train[i] for i in fit_idx], [train[i] for i in hold_idx]
        knots = knots_from(fr, positions)
        ff, fh = flat(fr), flat(hr)
        Xf, Xh = design_flat(ff, knots), design_flat(fh, knots)
        lq_range = (float(ff["lq"].min()), float(ff["lq"].max()))
        n_range = (MIN_RUNNERS, int(ff["nn"].max()))
        for l2 in L2_GRID:
            m, info = fit_win(Xf, ff, l2, (knots, lq_range, n_range) if mono else None)
            conv[l2] &= info["converged"]
            mono_ok[l2] &= is_monotone(m, knots, lq_range, n_range)
            p = softmax_by_race(model_scores(m, Xh), fh)
            ll = -np.log(np.clip(p[fh["win"]], EPS, None))
            ll_sum[l2] += float(ll.sum())
            fold_ll[l2].append(round(float(ll.mean()), 5))
            for i, part in zip(hold_idx, race_split(p, hr)):
                oof[l2][i] = part
    out = {}
    for l2 in L2_GRID:
        pf = np.concatenate(oof[l2])
        out[l2] = {"cv_ll": ll_sum[l2] / len(train), "fold_ll": fold_ll[l2], "converged_all": conv[l2], "monotone_all_folds": mono_ok[l2],
                   "oof_by_pop_ratio": {k: v["ratio"] for k, v in calib_by_pop(train, pf).items()}, "_oof": pf}
    return out


def select(cv: dict) -> tuple[str, float]:
    """交差検証の対数損失が最小の (版, L2)。差が TIE_TOL 以下なら簡単な方(並びの前の方: 制約なし → 節の少ない方 → L2 の大きい方)。"""
    order = [v for v in ("k3", "k4", "k4_tail", "k5") if v in cv] + [v for v in cv if v.endswith("_mono")]
    best = None
    for v in order:
        for l2 in sorted(L2_GRID, reverse=True):
            s = cv[v][l2]["cv_ll"]
            if best is None or s < best[2] - TIE_TOL:
                best = (v, l2, s)
    return best[0], best[1]


# ---- 3着内への変換(Harville + λ) ------------------------------------------------------------
def _npow(P: np.ndarray, lam: float) -> np.ndarray:
    x = np.power(np.clip(P, EPS, None), lam)
    return x / x.sum(axis=1, keepdims=True)


def harville_batch(P: np.ndarray, lam2: float, lam3: float, need3: bool = True) -> tuple[np.ndarray, np.ndarray | None]:
    """probabilities.compute_finish_probabilities と同じ式を、同じ頭数のレースの束 P(R×n)で。"""
    _R, n = P.shape
    idx = np.arange(n)
    qq = _npow(P, lam2)
    pair = P[:, :, None] * qq[:, None, :] / np.clip(1.0 - qq[:, :, None], EPS, None)
    pair[:, idx, idx] = 0.0
    top2 = P + pair.sum(axis=1)
    if not need3:
        return top2, None
    r = _npow(P, lam3)
    denom = np.clip(1.0 - r[:, :, None] - r[:, None, :], EPS, None)
    triple = pair[:, :, :, None] * r[:, None, None, :] / denom[:, :, :, None]
    triple[:, idx, :, idx] = 0.0
    triple[:, :, idx, idx] = 0.0
    triple[:, idx, idx, :] = 0.0
    return top2, top2 + triple.sum(axis=(1, 2))


def top23(plist: list[np.ndarray], lam2: float, lam3: float, need3: bool = True) -> tuple[np.ndarray, np.ndarray | None]:
    """レースの並びのまま縦につないだ (連対率, 3着内率)。頭数ごとに束ねて計算する(全レース 5 頭以上なので 3着内は Harville)。"""
    sizes = np.array([len(p) for p in plist])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    t2 = np.zeros(sizes.sum())
    t3 = np.zeros(sizes.sum()) if need3 else None
    for n in np.unique(sizes):
        ids = np.flatnonzero(sizes == n)
        chunk = max(1, int(3e6 // (n ** 3)))
        for c0 in range(0, len(ids), chunk):
            sel = ids[c0:c0 + chunk]
            a2, a3 = harville_batch(np.vstack([plist[i] for i in sel]), lam2, lam3, need3)
            pos = (starts[sel][:, None] + np.arange(n)[None, :]).ravel()
            t2[pos] = a2.ravel()
            if need3:
                t3[pos] = a3.ravel()
    return t2, t3


def _binary_ll(pred: np.ndarray, act: np.ndarray) -> float:
    pred = np.clip(pred, 1e-9, 1 - 1e-9)
    return float(-(act * np.log(pred) + (1 - act) * np.log(1 - pred)).mean())


def fit_lambdas(plist: list[np.ndarray], races: list[dict]) -> dict:
    """nar_model.fit_top3_calibration(方法 1)と同じ手順: λ2 を 2着内の、続けて λ3 を 3着内の 0/1 の対数損失で(範囲 0.2〜3.0)。"""
    act2 = np.concatenate([(r["fin"] <= 2) for r in races]).astype(float)
    act3 = np.concatenate([(r["fin"] <= 3) for r in races]).astype(float)
    lam2 = float(minimize_scalar(lambda x: _binary_ll(top23(plist, x, 1.0, False)[0], act2), bounds=LAM_BOUNDS, method="bounded").x)
    lam3 = float(minimize_scalar(lambda x: _binary_ll(top23(plist, lam2, x, True)[1], act3), bounds=LAM_BOUNDS, method="bounded").x)
    return {"method": nm.METHOD_LAMBDA, "lam2": lam2, "lam3": lam3}


# ---- 評価 ----------------------------------------------------------------------------------
class DayBoot:
    """開催日のブロックのブートストラップ(同じ引き直しを全部の量に使う)。"""

    def __init__(self, dates: list[str]):
        self.days = sorted(set(dates))
        pos = {d: i for i, d in enumerate(self.days)}
        self.di = np.array([pos[d] for d in dates])
        rng = np.random.default_rng(SEED)
        draws = rng.integers(0, len(self.days), size=(N_BOOT, len(self.days)))
        self.C = np.vstack([np.bincount(row, minlength=len(self.days)) for row in draws]).astype(float)

    def sums(self, v: np.ndarray) -> np.ndarray:
        return np.bincount(self.di, weights=v, minlength=len(self.days))

    def ratio_ci(self, num: np.ndarray, den: np.ndarray) -> list[float]:
        """レースごとの num・den の合計の比の 95% 区間。"""
        b = (self.C @ self.sums(num)) / (self.C @ self.sums(den))
        return [round(float(np.percentile(b, 2.5)), 5), round(float(np.percentile(b, 97.5)), 5)]

    def mean_ci(self, v: np.ndarray) -> list[float]:
        return self.ratio_ci(v, np.ones(len(v)))


def race_split(p_flat: np.ndarray, races: list[dict]) -> list[np.ndarray]:
    out, s = [], 0
    for r in races:
        out.append(p_flat[s:s + r["n"]])
        s += r["n"]
    return out


def pop_band_sums(races: list[dict], p_list: list[np.ndarray], act_of) -> dict:
    """人気の帯ごとに、レースごとの (見込みの合計, 実際の数)。"""
    out = {}
    for lo, hi in POP_BANDS:
        e = np.array([p[(r["pop"] >= lo) & (r["pop"] <= hi)].sum() for r, p in zip(races, p_list)])
        a = np.array([act_of(r)[(r["pop"] >= lo) & (r["pop"] <= hi)].sum() for r in races], dtype=float)
        out[f"{lo}-{hi}" if hi < 99 else f"{lo}+"] = (e, a)
    return out


def calib_table(races, p_list, boot: DayBoot, act_of) -> dict:
    out = {}
    for k, (e, a) in pop_band_sums(races, p_list, act_of).items():
        out[k] = {"expected": round(float(e.sum()), 1), "actual": int(a.sum()), "ratio": round(float(a.sum() / e.sum()), 3),
                  "ci95": [round(x, 3) for x in boot.ratio_ci(a, e)]}
    return out


def decile_table(races, p_list, nb: int = 10) -> list[dict]:
    p = np.concatenate(p_list)
    y = np.concatenate([(np.arange(r["n"]) == r["w"]) for r in races]).astype(float)
    cuts = np.quantile(p, np.linspace(0, 1, nb + 1))
    b = np.clip(np.searchsorted(cuts, p, side="right") - 1, 0, nb - 1)
    return [{"p_mean": round(float(p[b == i].mean()), 4), "expected": round(float(p[b == i].sum()), 1), "actual": int(y[b == i].sum()),
             "ratio": round(float(y[b == i].sum() / p[b == i].sum()), 3)} for i in range(nb)]


def win_act(r: dict) -> np.ndarray:
    return (np.arange(r["n"]) == r["w"]).astype(float)


def top3_act(r: dict) -> np.ndarray:
    return (r["fin"] <= 3).astype(float)


def field_pop_table(races, p_list) -> dict:
    """頭数の群 × 人気の帯の勝ちの比(実際 ÷ 見込み)。9 番人気以下の裾がどこから来るかを見るための記述。"""
    out = {}
    for lo, hi in FIELD_GROUPS:
        sel = [(r, p) for r, p in zip(races, p_list) if lo <= r["n"] <= hi]
        if not sel:
            continue
        rs, ps = [x[0] for x in sel], [x[1] for x in sel]
        out[f"{lo}-{hi}頭" if hi < 99 else f"{lo}頭以上"] = {"races": len(rs), **{k: v["ratio"] for k, v in calib_by_pop(rs, np.concatenate(ps)).items()}}
    return out


def place_roi(races: list[dict], boot: DayBoot) -> dict:
    """人気の帯ごとの複勝の回収率(各馬 100 円、確定オッズでの人気。参考)。複勝の払戻の無いレースは除く。"""
    ok = [i for i, r in enumerate(races) if r["place"]]
    sub = [races[i] for i in ok]
    b = DayBoot([r["date"] for r in sub])
    out = {"races": len(sub), "races_no_place_payout": len(races) - len(sub)}
    for lo, hi in POP_BANDS:
        stake = np.array([100.0 * ((r["pop"] >= lo) & (r["pop"] <= hi)).sum() for r in sub])
        ret = np.array([sum(r["place"].get(int(h), 0.0) for h, pp in zip(r["hn"], r["pop"]) if lo <= pp <= hi) for r in sub])
        out[f"{lo}-{hi}" if hi < 99 else f"{lo}+"] = {"bets": int(stake.sum() / 100), "roi": round(float(ret.sum() / stake.sum()), 4),
                                                       "ci95": [round(x, 4) for x in b.ratio_ci(ret, stake)]}
    return out


def winner_ll(races, p_list) -> np.ndarray:
    return np.array([-np.log(max(float(p[r["w"]]), EPS)) for r, p in zip(races, p_list)])


# ---- 登録の M0(読むだけ) -------------------------------------------------------------------
def registered_m0_probs(races: list[dict], art: dict) -> tuple[list[np.ndarray], float]:
    """nar_v4_forward.probs と同じ式: ConditionalLogit(m0).win_probabilities(market_cols(log q, 登録の節))。
    返す 2 つ目は、登録の節(q の上)でスプラインの非線形の列の絶対値の最大(0 なら実質 log q の線形)。"""
    m0 = ConditionalLogit(**art["m0"]["model"])
    knots = np.array(art["knots"])
    out, mx = [], 0.0
    for r in races:
        X = tm.market_cols(np.log(r["q"]), knots)
        mx = max(mx, float(np.abs(X[:, 1:-1]).max()) if X.shape[1] > 2 else 0.0)
        out.append(m0.win_probabilities(X))
    return out, mx


def registered_recipe_train_only(train: list[dict], l2: float) -> tuple[ConditionalLogit, np.ndarray]:
    """登録の M0 の作り方(nar_v4_explore: 節は q の分位点、段の重み 1・0.5・0.25、τ なし)を学習の期間だけで(参考)。"""
    knots_q = np.quantile(np.concatenate([r["q"] for r in train]), tm.KNOT_Q)
    rows = [RaceRow(race_id=r["rid"], date=r["date"], keys=[int(h) for h in r["hn"]], X=tm.market_cols(np.log(r["q"]), knots_q),
                    finish={int(h): int(f) for h, f in zip(r["hn"], r["fin"])}, horse_numbers={int(h): int(h) for h in r["hn"]},
                    win_odds={}, conditions=None, race_name=None, no_history_share=0.0, a1_scores=[]) for r in train]
    m = fit_conditional_logit(rows, l2, feature_names=[f"c{i}" for i in range(rows[0].X.shape[1])], stage_weights=tm.tn.STAGE_WEIGHTS)
    return m, knots_q


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---- 本体 -----------------------------------------------------------------------------------
def run() -> dict:
    art = json.loads(V4_ART.read_text(encoding="utf-8"))
    k1cal = json.loads(K1_CALIB.read_text(encoding="utf-8"))["calib"]
    races, load_info = load_races(TRAIN[0], EVAL[1])
    train = [r for r in races if TRAIN[0] <= r["date"] <= TRAIN[1]]
    ev = [r for r in races if EVAL[0] <= r["date"] <= EVAL[1]]
    assert max(r["date"] for r in ev) <= NAR_LIMIT

    # 1) 交差検証(学習の期間だけ)
    cv = {v: cv_variant(train, pos, mono=False) for v, pos in KNOT_SETS.items()}
    v_plain, _l2_plain = select(cv)
    cv[f"{v_plain}_mono"] = cv_variant(train, KNOT_SETS[v_plain], mono=True)
    v_best, l2_best = select(cv)
    n_configs = sum(len(x) for x in cv.values())

    # 2) 学習の期間の全部で当てはめ直す
    ftr = flat(train)
    lq_range, n_range = (float(ftr["lq"].min()), float(ftr["lq"].max())), (MIN_RUNNERS, int(ftr["nn"].max()))

    def final_fit(variant: str, l2: float) -> dict:
        base = variant.removesuffix("_mono")
        knots = knots_from(train, KNOT_SETS[base])
        X = design_flat(ftr, knots)
        names = ["logq"] + [f"rcs{j}" for j in range(1, len(knots) - 1)] + ["logq_x_n"]
        m, info = fit_win(X, ftr, l2, (knots, lq_range, n_range) if variant.endswith("_mono") else None, names)
        return {"variant": variant, "knot_positions": list(KNOT_SETS[base]), "knots": knots.tolist(), "model": m, "fit": info,
                "monotone_on_train_range": is_monotone(m, knots, lq_range, n_range)}

    best = final_fit(v_best, l2_best)

    def best_l2_of(v):
        return min(L2_GRID, key=lambda l2: (cv[v][l2]["cv_ll"], -l2))

    refs = {}
    for v in ("k4_tail", f"{v_plain}_mono"):
        if v != v_best:
            refs[v] = final_fit(v, best_l2_of(v))

    def probs_cfg(cfg, rs):
        return [race_win_probs(cfg, r["q"]) for r in rs]

    p_tr = probs_cfg(best, train)
    calib = fit_lambdas(p_tr, train)
    calib_q = fit_lambdas([r["q"] for r in train], train)

    # 3) 評価 2026-01〜06(選択には使っていない)
    boot = DayBoot([r["date"] for r in ev])
    reg_p, reg_nonlin_max = registered_m0_probs(ev, art)
    rec_m, rec_knots = registered_recipe_train_only(train, float(art["m0"]["l2"]))
    P = {"raw_q": [r["q"] for r in ev], "M0_star": probs_cfg(best, ev), "M0_registered": reg_p,
         "M0_registered_recipe_train_only": [rec_m.win_probabilities(tm.market_cols(np.log(r["q"]), rec_knots)) for r in ev]}
    for v, cfg in refs.items():
        P[f"ref_{v}"] = probs_cfg(cfg, ev)
    LL = {k: winner_ll(ev, v) for k, v in P.items()}
    win_ll = {k: {"mean": round(float(v.mean()), 5), "ci95": boot.mean_ci(v)} for k, v in LL.items()}
    diffs = {}
    for a, b in (("M0_registered", "M0_star"), ("raw_q", "M0_star"), ("M0_registered", "raw_q"),
                 ("M0_registered_recipe_train_only", "M0_star")):
        d = LL[a] - LL[b]
        diffs[f"{a} − {b}"] = {"mean": round(float(d.mean()), 5), "ci95": boot.mean_ci(d)}
    cal_win = {k: calib_table(ev, v, boot, win_act) for k, v in P.items()}
    deciles = {k: decile_table(ev, v) for k, v in P.items()}
    fav = {k: round(float(np.mean([p[r["pop"] == 1].sum() for r, p in zip(ev, v)])), 4) for k, v in P.items()}
    fav["actual"] = round(float(np.mean([r["pop"][r["w"]] == 1 for r in ev])), 4)

    t3 = {"M0_star + λ(学習)": top23(P["M0_star"], calib["lam2"], calib["lam3"])[1],
          "raw_q + λ(学習)": top23(P["raw_q"], calib_q["lam2"], calib_q["lam3"])[1],
          "M0_registered + K1 の λ(h106_m0_calib)": top23(P["M0_registered"], k1cal["lam2"], k1cal["lam3"])[1]}
    cal_t3 = {k: calib_table(ev, race_split(v, ev), boot, top3_act) for k, v in t3.items()}

    # 4) 確かめ
    sample = ev[:300]
    t3_check = top23([P["M0_star"][i] for i in range(len(sample))], calib["lam2"], calib["lam3"])[1]
    t3_ref = np.concatenate([nm.top3_from_win(P["M0_star"][i], calib) for i in range(len(sample))])
    sub = train[:3000]
    fs = flat(sub)
    Xs = design_flat(fs, np.array(best["knots"]))
    mine, _ = fit_win(Xs, fs, l2_best)
    rows = [RaceRow(race_id=r["rid"], date=r["date"], keys=list(range(r["n"])), X=Xs[fs["starts"][i]:fs["starts"][i] + r["n"]],
                    finish={j: int(f) for j, f in enumerate(r["fin"])}, horse_numbers={j: int(h) for j, h in enumerate(r["hn"])},
                    win_odds={}, conditions=None, race_name=None, no_history_share=0.0, a1_scores=[]) for i, r in enumerate(sub)]
    ref = fit_conditional_logit(rows, l2_best, feature_names=[f"c{i}" for i in range(Xs.shape[1])], stage_weights=(1.0, 0.0, 0.0))
    fit_diff = float(np.abs(softmax_by_race(model_scores(mine, Xs), fs) - softmax_by_race(model_scores(ref.__dict__, Xs), fs)).max())
    checks = {"knots_all_negative(log q の上)": bool((np.array(best["knots"]) < 0).all()),
              "registered_m0_nonlinear_cols_max_abs(0 なら実質 log q の線形)": reg_nonlin_max,
              "harville_batch_vs_nar_model_max_abs": float(np.abs(t3_check - t3_ref).max()),
              "fit_win_vs_fit_conditional_logit_max_abs_prob(学習の先頭 3,000R)": fit_diff,
              "max_date_read": max(r["date"] for r in races), "eval_max_date": max(r["date"] for r in ev)}

    cv_out = {v: {str(l2): {k: x for k, x in d.items() if k != "_oof"} for l2, d in vv.items()} for v, vv in cv.items()}
    cv_best_by_variant = {v: {"l2": best_l2_of(v), "cv_ll": round(cv[v][best_l2_of(v)]["cv_ll"], 6),
                              "oof_by_pop_ratio": cv[v][best_l2_of(v)]["oof_by_pop_ratio"]} for v in cv}
    oof_best = race_split(cv[v_best][l2_best]["_oof"], train)
    script_sha = sha_file(Path(__file__))
    fp = {"train_races": len(train), "train_race_ids_sha256": fingerprint(train), "eval_races": len(ev),
          "eval_race_ids_sha256": fingerprint(ev), "eval_days": len(boot.days)}
    cfg = {"name": "M0*(phase190 地方の市場の土台)", "status": "記述だけ。表示・お金の判断(R4)には使っていない。使うときは別に承認",
           "features": "制限つき3次スプライン(log q)+ log q × 頭数(train_nar_market.market_cols と同じ列)。q = 確定の単勝の 1/オッズをレースで合計 1",
           "knots_scale": "log q", "variant": best["variant"], "knot_positions": best["knot_positions"], "knots": best["knots"],
           "monotone_constraint": best["variant"].endswith("_mono"), "monotone_on_train_range": best["monotone_on_train_range"],
           "model": best["model"], "tau": 1.0, "calib": calib,
           "windows": {"train": list(TRAIN), "eval": list(EVAL), "cv": f"学習の期間の月のブロック {CV_BLOCK_MONTHS} か月 × {len(month_blocks(train))}"},
           "filters": {"exclude_track": nm.BANEI, "min_runners": MIN_RUNNERS, "runner": "単勝オッズと馬の ID がある馬", "dnf": DNF_POSITION},
           "odds": "確定の単勝オッズ(発走前の値ではない)", "data": fp, "script_sha256": script_sha}
    out = {"phase": "phase190", "windows_read": {"keiba_nar.db": [TRAIN[0], EVAL[1]], "tables": ["races", "entries", "payouts"]},
           "inputs_read_only": {"config/nar_v4_model.json": sha_file(V4_ART), "config/h106_m0_calib.json": sha_file(K1_CALIB)},
           "load": load_info, "data": fp, "env": {"python": platform.python_version(), "numpy": np.__version__},
           "grid": {"knot_sets": {k: list(v) for k, v in KNOT_SETS.items()}, "l2": list(L2_GRID), "cv_folds": month_blocks(train)},
           "n_configs_cv": n_configs, "selection": {"plain_best_variant": v_plain, "chosen": v_best, "l2": l2_best,
                                                    "rule": "交差検証の勝ちの対数損失が最小。差が 1e-6 以下なら簡単な方"},
           "cv_best_by_variant": cv_best_by_variant, "cv": cv_out,
           "oof_field_pop_ratio_chosen(学習の期間の抜き出し)": field_pop_table(train, oof_best),
           "final": {"variant": best["variant"], "knots": best["knots"], "coef": best["model"]["coef"], "fit": best["fit"],
                     "monotone_on_train_range": best["monotone_on_train_range"], "calib": calib, "calib_raw_q": calib_q,
                     "refs": {v: {"l2": c["model"]["l2"], "knots": c["knots"], "monotone_on_train_range": c["monotone_on_train_range"]} for v, c in refs.items()}},
           "eval": {"note": "2026-01〜06。選択には使っていない。M0_registered は 2026-06 まで当てはめた登録の物(この期間はインサンプル)",
                    "win_logloss": win_ll, "diff_logloss(a − b、正は b が良い)": diffs, "win_calib_by_pop": cal_win,
                    "win_calib_by_decile": deciles, "fav_win_prob_mean": fav,
                    "win_field_pop_ratio": {k: field_pop_table(ev, P[k]) for k in ("raw_q", "M0_star", "M0_registered")},
                    "top3_calib_by_pop": cal_t3, "place_roi_by_pop(参考)": place_roi(ev, boot)},
           "checks": checks, "script_sha256": script_sha}
    CONFIG_OUT.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "run":
        print(__doc__)
        return 1
    out = run()
    print(json.dumps({"data": out["data"], "selection": out["selection"], "win_logloss": out["eval"]["win_logloss"],
                      "diff": out["eval"]["diff_logloss(a − b、正は b が良い)"],
                      "by_pop": {k: {b: x["ratio"] for b, x in v.items()} for k, v in out["eval"]["win_calib_by_pop"].items()},
                      "checks": out["checks"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
