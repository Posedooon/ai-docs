"""展開シミュレーション(1万回)と展開の型ごとの勝率 (reports/phase11_simulation_design.md v2.1 の 9章)。

1回ごとに「ペース(コースの実際のペース指数の経験分布から)」と「3角の位置」を引き、
3角の位置は2段階(reports/phase13_redesign.md 5.3): 先頭の馬を先頭ロジット(予想3角位置 p の w1·p + w2·p²)から
1頭引き、残りを従来法(予想位置+ぶれを順位化)で並べる。そのうえで
展開条件付きモデルの中心化した差分方式で、その展開での勝率 p_sim を出す。勝率は p_sim の平均で集計する
(着順は引かない)。展開条件付きモデルはレース後の情報(実際のペース・実際の3角の位置)で学習しているため、
通常予想・記録・買い目には使わない(kind="simulation")。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from keiba_ai.scenario import PACE_SCN_FEATURES, scenario_feature_names, scenario_matrix

SIM_EXTRA = ("act_pos3_scn", "pace_x_actpos3_scn")
DEFAULT_SIM_PATH = Path(__file__).resolve().parents[2] / "config" / "model_simulation.json"
N_SIMS = 10_000
STAGE_WEIGHTS = (1.0, 0.5, 0.25)
MIN_COURSE_PACE = 30
PACE_NAMES = ("slow", "middle", "high")
PACE_LABELS = {"slow": "スロー", "middle": "平均", "high": "ハイ"}
HANA_LABELS = {True: "逃げ予想の馬がハナ", False: "逃げ予想の馬がハナを取れず"}
MIN_TYPE_SIMS = 500
GROUPS = ("lead", "front", "mid", "back")
CALIB_RANGE = (0.85, 1.15)
CALIB_MIN_EXPECTED = 200.0
CALIB_MIN_GROUPS = 4
HANA_RANGE = (0.8, 1.2)
HANA_MIN_RACES = 100
BOOTSTRAP_N = 1000
SAMPLER = "two_stage_v1"  # 隊列サンプリングの版(phase13)。これと異なる成果物は読み込まない
HEAD_COUNT_BANDS = ((0, 10, "〜10頭"), (11, 14, "11〜14頭"), (15, 99, "15頭〜"))


def sim_feature_names(base_names) -> list[str]:
    return scenario_feature_names(base_names) + list(SIM_EXTRA)


def sim_matrix(X: np.ndarray, base_names, parts: np.ndarray, pz: float, pos3: np.ndarray) -> np.ndarray:
    return np.hstack([scenario_matrix(X, base_names, parts, pz), pos3[:, None], (pz * pos3)[:, None]])


def course_key_str(track_code, surface, distance) -> str:
    return f"{track_code}|{surface}|{distance}"


def course_group(surface: str | None, distance: int | None) -> str:
    band = "〜1400" if (distance or 0) <= 1400 else ("1401〜1800" if (distance or 0) <= 1800 else "1801〜")
    return f"{surface or '?'}{band}"


def race_seed(race_id: str) -> int:
    """race_id から安定した乱数の種(プロセスによらず同じ)。"""
    return int.from_bytes(hashlib.sha256(race_id.encode("utf-8")).digest()[:8], "little")


# --- 成果物 ------------------------------------------------------------------------------


@dataclass
class SimulationArtifact:
    model: dict  # ConditionalLogit の中身(特徴量の並びは sim_feature_names)
    sigma: dict  # {"hist": σ, "nohist": σ}(3角の位置のぶれ)
    course_pz: dict  # {course_key_str: [学習期間の実際のペース指数]}(件数30以上のコースのみ)
    pace_cuts: list  # 全体の3分位の境界 [lo, hi]
    base_pz: float
    enabled_for: list[str]
    checks: dict
    train_period: tuple[str, str]
    fitted_at: str
    db_name: str = ""
    kind: str = "simulation"
    provisional: bool = True
    notes: list[str] = field(default_factory=list)
    lead_logit: list = field(default_factory=list)  # 先頭ロジットの係数 [w1, w2](phase13)
    sampler: str = ""


def save_simulation(artifact: SimulationArtifact, path: Path = DEFAULT_SIM_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(artifact), ensure_ascii=False, indent=1), encoding="utf-8")


def load_simulation(path: Path = DEFAULT_SIM_PATH) -> SimulationArtifact | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("kind") != "simulation" or data.get("sampler") != SAMPLER or len(data.get("lead_logit") or []) != 2:
            return None  # 旧版(1段階のサンプリング)の成果物は無効(phase13 5.3-5)
        data["train_period"] = tuple(data["train_period"])
        return SimulationArtifact(**data)
    except (OSError, ValueError, TypeError, KeyError):
        return None


# --- シミュレーション本体 --------------------------------------------------------------------


def _coefs(model) -> np.ndarray:
    names = list(model.feature_names)
    idx = [names.index(n) for n in list(PACE_SCN_FEATURES) + list(SIM_EXTRA)]
    return np.array(model.coef)[idx] / np.array(model.std)[idx]


A_GRID = tuple(round(0.1 * k, 1) for k in range(1, 11))  # 位置によるぶれの係数 a(下限0.1、9.9)
SIGMA_GRID = tuple(np.linspace(0.02, 1.2, 40))


def sigma_vector(pred3: np.ndarray, no_history: np.ndarray, sigma: dict) -> np.ndarray:
    """各馬のぶれ σ_i = σ_基準(履歴の有無) × (a + (1−a) × 予想3角位置)(9.8/9.9)。"a" が無ければ a=1(後方互換)。"""
    a = float(sigma.get("a", 1.0))
    base = np.where(no_history > 0.5, sigma["nohist"], sigma["hist"])
    return base * (a + (1.0 - a) * pred3)


def lead_probs(pred3: np.ndarray, lead_w) -> np.ndarray:
    """先頭ロジット: 各馬が3角で先頭になる確率(w1·p + w2·p² のソフトマックス)。"""
    s = lead_w[0] * pred3 + lead_w[1] * pred3 ** 2
    e = np.exp(s - s.max())
    return e / e.sum()


def sample_pos3(pred3: np.ndarray, sigma: np.ndarray, n: int, rng, lead_w=None) -> np.ndarray:
    """(n, 頭数) の3角の位置(レース内の順位を 0〜1 に正規化)。

    lead_w があれば2段階: 先頭を先頭ロジットから引いて 0 に置き、残りを従来法で 1/(n−1) から順に並べる。
    """
    h = len(pred3)
    if lead_w is not None:
        lead = rng.choice(h, size=n, p=lead_probs(pred3, lead_w))
    z = pred3[None, :] + sigma[None, :] * rng.standard_normal((n, h))
    if lead_w is not None:
        z[np.arange(n), lead] = -np.inf
    ranks = np.argsort(np.argsort(z, axis=1), axis=1)
    return ranks / max(1, h - 1)


def lead_monotonic(lead_w) -> bool:
    """p∈[0,1] で先頭の確率が単調に減る(w1 < 0 かつ w1 + 2·w2 < 0)。"""
    return bool(lead_w[0] < 0 and lead_w[0] + 2 * lead_w[1] < 0)


def fit_lead_logit(rows) -> dict:
    """先頭ロジットの係数を、先頭が1頭のレースの条件付きロジット(L2 なし)で推定する(phase13 5.3-1)。"""
    from scipy.optimize import minimize

    data = []
    for r in rows:
        if not _has_pos(r) or len(r.keys) < 2:
            continue
        a = r.actual_pos3
        leaders = np.flatnonzero(a == a.min())
        if len(leaders) != 1:
            continue
        p = r.pace_parts[:, 0]
        data.append((np.column_stack([p, p ** 2]), int(leaders[0])))
    if not data:
        return {"w": [0.0, 0.0], "races": 0, "monotonic": False}

    def nll(w):
        tot, g = 0.0, np.zeros(2)
        for X, y in data:
            s = X @ w
            s = s - s.max()
            q = np.exp(s) / np.exp(s).sum()
            tot -= math.log(max(float(q[y]), 1e-300))
            g -= X[y] - q @ X
        return tot / len(data), g / len(data)

    w = minimize(nll, np.zeros(2), jac=True, method="L-BFGS-B").x
    return {"w": [float(w[0]), float(w[1])], "races": len(data), "monotonic": lead_monotonic(w)}


def center(p_main: np.ndarray, w: np.ndarray, tol: float = 1e-5, max_iter: int = 200) -> np.ndarray:
    """中心化: 各馬の倍率 m を反復で調整し、1万回平均の勝率が通常予想に一致するようにする(比例調整)。

    p_sim(s) ∝ p_通常 × m × w(s)。各回で合計1に正規化した後の平均が p_通常 になるまで m を更新する。
    (各馬の重みの平均を1にするだけでは、各回の正規化で平均がずれるため。phase11 実装時の確認による)
    """
    m = np.ones_like(p_main)
    for _ in range(max_iter):
        p = p_main[None, :] * m[None, :] * w
        p = p / p.sum(axis=1, keepdims=True)
        avg = p.mean(axis=0)
        if np.abs(avg - p_main).max() < tol:
            break
        m = m * p_main / np.maximum(avg, 1e-300)
    return p


def lead_index(pred3: np.ndarray, horse_numbers: list[int]) -> int:
    """逃げ予想の馬: 予想3角位置が最小(同値なら馬番の小さい方)。"""
    return min(range(len(pred3)), key=lambda i: (pred3[i], horse_numbers[i]))


def simulate(p_main: np.ndarray, parts: np.ndarray, no_history: np.ndarray, horse_numbers: list[int], model,
             sigma: dict, pz_values: list[float] | None, base_pz: float, pace_cuts, n: int = N_SIMS, seed: int = 0,
             lead_w=None) -> dict:
    """1レース分のシミュレーション。戻り値: p_sim (n, 頭数)、型の番号 (n,)、引いた pz・位置など。

    lead_w(先頭ロジットの係数)があれば2段階のサンプリング(phase13)。None は旧来の1段階(試験用)。
    """
    rng = np.random.default_rng(seed)
    h = len(p_main)
    pred3 = parts[:, 0]
    pos3 = sample_pos3(pred3, sigma_vector(pred3, no_history, sigma), n, rng, lead_w=lead_w)
    pace_sampled = bool(pz_values) and len(pz_values) >= MIN_COURSE_PACE
    pz = rng.choice(np.asarray(pz_values, dtype=float), size=n) if pace_sampled else np.full(n, base_pz)
    a = _coefs(model)
    c = (a[0] * pz[:, None] * parts[None, :, 0] + a[1] * pz[:, None] * parts[None, :, 1]
         + a[2] * pz[:, None] * parts[None, :, 2] + a[3] * pos3 + a[4] * pz[:, None] * pos3)
    c = c - c.max(axis=0, keepdims=True)
    w = np.exp(c)
    p = center(p_main, w)
    lead = lead_index(pred3, horse_numbers)
    hana = pos3[:, lead] == 0.0
    if pace_sampled:
        pace_cls = np.digitize(pz, pace_cuts)  # 0=スロー,1=平均,2=ハイ
        types = pace_cls * 2 + (~hana).astype(int)
    else:
        types = (~hana).astype(int)
    return {"p_sim": p, "types": types, "pos3": pos3, "pz": pz, "pace_sampled": pace_sampled, "lead": lead, "hana": hana}


def type_name(t: int, pace_sampled: bool) -> str:
    if pace_sampled:
        return f"{PACE_LABELS[PACE_NAMES[t // 2]]} × {HANA_LABELS[t % 2 == 0]}"
    return HANA_LABELS[t == 0]


def summarize(sim: dict, keys: list[str]) -> dict:
    """型ごとの出現率・各馬の勝率(p_sim の平均)・モンテカルロ誤差・代表の1回。"""
    p, types = sim["p_sim"], sim["types"]
    n = len(types)
    n_types = 6 if sim["pace_sampled"] else 2
    out = []
    for t in range(n_types):
        m = types == t
        cnt = int(m.sum())
        row = {"type": t, "name": type_name(t, sim["pace_sampled"]), "count": cnt, "share": cnt / n,
               "pace": PACE_LABELS[PACE_NAMES[t // 2]] if sim["pace_sampled"] else None,
               "hana": (t % 2 == 0) if sim["pace_sampled"] else (t == 0)}
        if cnt >= MIN_TYPE_SIMS:
            pt = p[m]
            row["win"] = dict(zip(keys, pt.mean(axis=0).tolist()))
            row["mc_se"] = dict(zip(keys, (pt.std(axis=0) / math.sqrt(cnt)).tolist()))
            mean_pos = sim["pos3"][m].mean(axis=0)
            rep = int(np.flatnonzero(m)[np.argmin(((sim["pos3"][m] - mean_pos) ** 2).sum(axis=1))])
            row["example"] = {"pos3": dict(zip(keys, sim["pos3"][rep].tolist())), "p_sim": dict(zip(keys, p[rep].tolist())),
                              "pz": float(sim["pz"][rep])}
        out.append(row)
    overall = dict(zip(keys, p.mean(axis=0).tolist()))
    return {"types": out, "overall": overall, "pace_sampled": sim["pace_sampled"], "n": n,
            "hana_share": float(sim["hana"].mean()), "lead": keys[sim["lead"]]}


def best_worst(summary: dict, keys: list[str]) -> dict:
    """各馬の最も勝ちやすい型/勝ちにくい型(回数が十分で、差がモンテカルロ誤差の2倍以上の場合のみ)。"""
    rows = [r for r in summary["types"] if "win" in r]
    out = {}
    for k in keys:
        if len(rows) < 2:
            out[k] = None
            continue
        hi = max(rows, key=lambda r: r["win"][k])
        lo = min(rows, key=lambda r: r["win"][k])
        se = math.hypot(hi["mc_se"][k], lo["mc_se"][k])
        out[k] = None if hi["win"][k] - lo["win"][k] < 2 * se else {"best": hi["name"], "best_win": hi["win"][k],
                                                                    "worst": lo["name"], "worst_win": lo["win"][k]}
    return out


# --- 推定(学習ブロックのみ) ----------------------------------------------------------------


def _spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = np.argsort(np.argsort(a)), np.argsort(np.argsort(b))
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def _spearman_rows(pred: np.ndarray, sims: np.ndarray) -> np.ndarray:
    """予想(頭数,)と各回の位置(回数, 頭数)の順位相関をまとめて計算する(ベクトル化)。"""
    rp = np.argsort(np.argsort(pred)).astype(float)
    rs = np.argsort(np.argsort(sims, axis=1), axis=1).astype(float)
    rp -= rp.mean()
    rs -= rs.mean(axis=1, keepdims=True)
    den = np.sqrt((rp ** 2).sum() * (rs ** 2).sum(axis=1))
    return np.where(den > 0, (rs @ rp) / np.where(den > 0, den, 1), np.nan)


def _has_pos(row) -> bool:
    return row.actual_pos3 is not None and not np.isnan(row.actual_pos3).any()


def _front_back_ratio(pred: np.ndarray, pos: np.ndarray) -> float | None:
    """前1/3の馬の平均ずれ ÷ 後1/3の馬の平均ずれ(レース内の予想順で3等分。9.9 目標②)。pos は (頭数,) または (回数, 頭数)。"""
    order = np.argsort(pred, kind="stable")
    k = max(1, len(pred) // 3)
    front, back = order[:k], order[-k:]
    dev = np.abs(pos - pred)
    f = dev[..., front].mean(axis=-1)
    b = dev[..., back].mean(axis=-1)
    if np.ndim(b) == 0:
        return float(f / b) if b > 0 else None
    return float(np.mean(f) / np.mean(b)) if np.mean(b) > 0 else None


def fit_sigma(rows, no_history_col: int, max_races: int = 600, draws: int = 100, seed: int = 0) -> dict:
    """σ_基準・a を格子探索(9.9): ①予想と実際の3角の順位相関の平均、②前1/3と後1/3のずれの比、を同時に再現する組。

    乱数は一度だけ引いて全格子点で共通に使う(共通乱数)。履歴なしの馬の倍率は、位置の係数で割った残差の比。
    """
    use = [r for r in rows if _has_pos(r) and len(r.keys) >= 6][-max_races:]
    if not use:
        return {"hist": 0.3, "nohist": 0.3, "a": 1.0}
    preds = [r.pace_parts[:, 0] for r in use]
    nhs = [r.X[:, no_history_col] > 0.5 for r in use]
    t1 = float(np.nanmean([_spearman(p, r.actual_pos3) if _spearman(p, r.actual_pos3) is not None else np.nan for p, r in zip(preds, use)]))
    devs_f = [np.abs(r.actual_pos3 - p)[np.argsort(p, kind="stable")[:max(1, len(p) // 3)]].mean() for p, r in zip(preds, use)]
    devs_b = [np.abs(r.actual_pos3 - p)[np.argsort(p, kind="stable")[-max(1, len(p) // 3):]].mean() for p, r in zip(preds, use)]
    t2 = float(np.mean(devs_f) / np.mean(devs_b)) if np.mean(devs_b) > 0 else 1.0
    rng = np.random.default_rng(seed)
    eps = [rng.standard_normal((draws, len(p))) for p in preds]  # 共通乱数
    best = None
    for a in A_GRID:
        fac = [a + (1 - a) * p for p in preds]
        res_h = np.concatenate([(np.abs(r.actual_pos3 - p) / f)[~nh] for p, r, f, nh in zip(preds, use, fac, nhs)])
        res_n = np.concatenate([(np.abs(r.actual_pos3 - p) / f)[nh] for p, r, f, nh in zip(preds, use, fac, nhs)])
        ratio = float(res_n.mean() / res_h.mean()) if len(res_n) and len(res_h) and res_h.mean() > 0 else 1.0
        for s in SIGMA_GRID:
            rhos, fs, bs = [], [], []
            for p, e, f, nh in zip(preds, eps, fac, nhs):
                sig = np.where(nh, s * ratio, s) * f
                z = p[None, :] + sig[None, :] * e
                pos = np.argsort(np.argsort(z, axis=1), axis=1) / max(1, len(p) - 1)
                rhos.append(np.nanmean(_spearman_rows(p, pos)))
                order = np.argsort(p, kind="stable")
                k = max(1, len(p) // 3)
                dev = np.abs(pos - p)
                fs.append(dev[:, order[:k]].mean())
                bs.append(dev[:, order[-k:]].mean())
            r1 = float(np.nanmean(rhos))
            r2 = float(np.mean(fs) / np.mean(bs)) if np.mean(bs) > 0 else 1.0
            err = abs(r1 - t1) / abs(t1) + abs(r2 - t2) / abs(t2)
            if best is None or err < best[0]:
                best = (err, float(s), float(a), ratio, r1, r2)
    err, s, a, ratio, r1, r2 = best
    return {"hist": s, "nohist": s * ratio, "a": a, "target_rho": t1, "target_front_back": t2,
            "fit_rho": r1, "fit_front_back": r2, "a_at_grid_edge": a in (A_GRID[0], A_GRID[-1]),
            "sigma_at_grid_edge": s in (SIGMA_GRID[0], SIGMA_GRID[-1])}


def course_pz_table(rows) -> dict:
    table: dict[str, list[float]] = {}
    for r in rows:
        if r.actual_pz is not None and getattr(r, "course", None):
            table.setdefault(r.course, []).append(float(r.actual_pz))
    return {k: v for k, v in table.items() if len(v) >= MIN_COURSE_PACE}


# --- 採否判定(9.4 / 9.7) ------------------------------------------------------------------


def _groups(pred3: np.ndarray, lead: int) -> list[str]:
    """①逃げ予想の馬、②〜④それ以外を予想3角位置の順で前・中・後に3等分(N2)。"""
    others = sorted((i for i in range(len(pred3)) if i != lead), key=lambda i: pred3[i])
    g = ["lead"] * len(pred3)
    for j, i in enumerate(others):
        g[i] = ("front", "mid", "back")[min(2, j * 3 // max(1, len(others)))]
    return g


def evaluate_race(row, p_main: np.ndarray, model, sigma, pz_values, base_pz, pace_cuts, no_history_col: int,
                  surface_dist: tuple, n: int = N_SIMS, lead_w=None) -> dict | None:
    """1レースの OOF 評価に必要な値。実際の型の条件付き勝率など。"""
    nums = [row.horse_numbers[k] for k in row.keys]
    sim = simulate(p_main, row.pace_parts, row.X[:, no_history_col], nums, model, sigma, pz_values, base_pz,
                   pace_cuts, n=n, seed=race_seed(row.race_id), lead_w=lead_w)
    lead = sim["lead"]
    actual_hana = bool(row.actual_pos3[lead] == np.nanmin(row.actual_pos3))  # 同着の先頭も「ハナ」
    if sim["pace_sampled"]:
        actual_type = int(np.digitize([row.actual_pz], pace_cuts)[0]) * 2 + (0 if actual_hana else 1)
    else:
        actual_type = 0 if actual_hana else 1
    m = sim["types"] == actual_type
    if not m.any():
        return None
    p_cond = sim["p_sim"][m].mean(axis=0)
    winner = next(i for i, k in enumerate(row.keys) if row.finish[k] == 1)
    groups = _groups(row.pace_parts[:, 0], lead)
    pred3 = row.pace_parts[:, 0]
    head = sim["pos3"][: min(200, n)]
    rho_sim = np.nanmean(_spearman_rows(pred3, head))
    h = len(pred3)
    second_cut = 1.0 / max(1, h - 1) + 1e-9
    actual_rank = np.argsort(np.argsort(row.actual_pos3, kind="stable"), kind="stable")
    n_types = 6 if sim["pace_sampled"] else 2
    return {
        "race_id": row.race_id, "hana": actual_hana, "p_cond": p_cond, "winner": winner, "groups": groups,
        "ll_main": -math.log(max(p_main[winner], 1e-12)), "ll_cond": -math.log(max(p_cond[winner], 1e-12)),
        "pred_hana": float(sim["hana"].mean()), "course_group": course_group(*surface_dist),
        "mean_gap": float(np.abs(sim["p_sim"].mean(axis=0) - p_main).max()),
        "rho_sim": float(rho_sim), "rho_actual": _spearman(pred3, row.actual_pos3),
        "pace_sampled": sim["pace_sampled"],
        # 記録のみ(phase13 5.4/5.6): 逃げ予想の馬の2番手以内の出現率、前後のずれの比、回数不足の型、頭数
        "pred_top2": float((sim["pos3"][:, lead] <= second_cut).mean()), "actual_top2": bool(actual_rank[lead] <= 1),
        "fb_sim": _front_back_ratio(pred3, head), "fb_actual": _front_back_ratio(pred3, row.actual_pos3),
        "small_types": int(sum((sim["types"] == t).sum() < MIN_TYPE_SIMS for t in range(n_types))),
        "head_count": h,
    }


def judge(results: list[dict], seed: int = 0) -> dict:
    """合格条件 1〜3(9.4 を 9.7 で確定したもの)。"""
    rng = np.random.default_rng(seed)
    # 1. ハナ/取れず × 4グループ のキャリブレーション(期待勝ち数200以上のみ判定、4グループ未満は判定不能)
    cells: dict[str, list[float]] = {}
    for r in results:
        for i, g in enumerate(r["groups"]):
            key = f"{'hana' if r['hana'] else 'no_hana'}/{g}"
            c = cells.setdefault(key, [0.0, 0.0, 0])
            c[0] += r["p_cond"][i]
            c[1] += int(i == r["winner"])
            c[2] += 1
    calib = {k: {"expected": v[0], "wins": v[1], "horses": v[2], "ratio": (v[0] / v[1]) if v[1] else None} for k, v in cells.items()}
    judged = {k: v for k, v in calib.items() if v["expected"] >= CALIB_MIN_EXPECTED}
    c1 = len(judged) >= CALIB_MIN_GROUPS and all(v["ratio"] is not None and CALIB_RANGE[0] <= v["ratio"] <= CALIB_RANGE[1]
                                                 for v in judged.values())
    # 2. 展開の情報: logloss の差(p_通常 − p_cond)のブートストラップ95%下限 > 0
    diff = np.array([r["ll_main"] - r["ll_cond"] for r in results])
    boots = np.array([diff[rng.integers(0, len(diff), len(diff))].mean() for _ in range(BOOTSTRAP_N)]) if len(diff) else np.array([0.0])
    ll = (float(diff.mean()) if len(diff) else 0.0, float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975)))
    c2 = ll[1] > 0
    # 3. 逃げ予想の馬がハナの出現率(全体+件数100以上のコース群)
    def hana_ratio(rs):
        actual = sum(r["hana"] for r in rs)
        return (sum(r["pred_hana"] for r in rs) / actual) if actual else None
    hana = {"all": {"races": len(results), "ratio": hana_ratio(results)}}
    for g in sorted({r["course_group"] for r in results}):
        rs = [r for r in results if r["course_group"] == g]
        hana[g] = {"races": len(rs), "ratio": hana_ratio(rs)}
    hana_judged = {k: v for k, v in hana.items() if v["races"] >= HANA_MIN_RACES}
    c3 = bool(hana_judged) and all(v["ratio"] is not None and HANA_RANGE[0] <= v["ratio"] <= HANA_RANGE[1] for v in hana_judged.values())
    record = {
        "rho_sim_mean": float(np.mean([r["rho_sim"] for r in results])) if results else None,
        "rho_actual_mean": float(np.nanmean([r["rho_actual"] if r["rho_actual"] is not None else np.nan for r in results])) if results else None,
        "max_mean_gap(1万回平均−通常予想の最大差)": float(max((r["mean_gap"] for r in results), default=0.0)),
        "pace_sampled_share": float(np.mean([r["pace_sampled"] for r in results])) if results else None,
    }
    if results and "pred_top2" in results[0]:  # phase13 の記録(判定条件ではない)
        actual_top2 = sum(r["actual_top2"] for r in results)
        fb_s = [r["fb_sim"] for r in results if r["fb_sim"] is not None]
        fb_a = [r["fb_actual"] for r in results if r["fb_actual"] is not None]
        bands = {}
        for lo, hi, label in HEAD_COUNT_BANDS:
            rs = [r for r in results if lo <= r["head_count"] <= hi]
            bands[label] = {"races": len(rs), "ratio": hana_ratio(rs)}
        record.update({
            "top2_share_ratio(予測÷実績、逃げ予想の馬が2番手以内)": (sum(r["pred_top2"] for r in results) / actual_top2) if actual_top2 else None,
            "front_back(シミュ平均, 実際平均)": (float(np.mean(fb_s)) if fb_s else None, float(np.mean(fb_a)) if fb_a else None),
            "races_with_small_types(回数500未満の型があるレース)": int(sum(r["small_types"] > 0 for r in results)),
            "hana_ratio_by_head_count": bands,
        })
    record["calibration_judgeable(期待200以上の群が4以上)"] = len(judged) >= CALIB_MIN_GROUPS
    return {"races": len(results), "passed": {"1_calibration": c1, "2_information": c2, "3_hana_share": c3},
            "all_passed": c1 and c2 and c3,
            "values": {"1_groups": calib, "1_judged_groups": sorted(judged), "2_logloss_gain(平均,95%下限,上限)": ll, "3_hana": hana},
            "record_only": record}


def train_and_judge(rows, base_names, l2: float, a1_fit, v2_fit, course_info: dict, n: int = N_SIMS,
                    train_fraction: float = 0.7, exclude_ids: frozenset = frozenset()) -> dict:
    """訓練期間の拡張ウィンドウ OOF(ブロック2〜4)で判定し、訓練期間全体で最終モデル・σ・分布を推定する。

    course_info: {race_id: (surface, distance)}。σ・ペースの経験分布・3分位・モデルは各ブロックの学習ブロックのみで推定。
    """
    from keiba_ai.model_v2 import fit_conditional_logit
    from keiba_ai.train_v2 import N_BLOCKS, _blocks, _split_dates

    names = sim_feature_names(base_names)
    nh_col = list(base_names).index("no_history")
    train, test = _split_dates(rows, train_fraction)
    blocks = _blocks(train, N_BLOCKS)

    def usable(rs):
        return [r for r in rs if r.actual_pz is not None and _has_pos(r)]

    def fit_all(past):
        u = usable(past)
        model = fit_conditional_logit([replace(r, X=sim_matrix(r.X, base_names, r.pace_parts, r.actual_pz, r.actual_pos3)) for r in u],
                                      l2, names, STAGE_WEIGHTS)
        pzs = [r.actual_pz for r in past if r.actual_pz is not None]
        cuts = [float(np.quantile(pzs, 1 / 3)), float(np.quantile(pzs, 2 / 3))]
        return model, fit_sigma(past, nh_col), course_pz_table(past), cuts, float(np.mean(pzs)), fit_lead_logit(u)

    def evaluate_all(fitted, past, target, collected):
        model, sigma, cpz, cuts, base_pz, lead = fitted
        for name, fit in (("v2", v2_fit), ("a1", a1_fit)):
            prob_fn = fit(past)
            for r in target:
                pm = prob_fn(r)
                res = evaluate_race(r, np.array([pm[key] for key in r.keys]), model, sigma, cpz.get(r.course),
                                    base_pz, cuts, nh_col, course_info.get(r.race_id, (None, None)), n=n, lead_w=lead["w"])
                if res is not None:
                    collected[name].append(res)

    collected = {"v2": [], "a1": []}
    lead_by_block = {}
    for k in range(1, N_BLOCKS):
        past = [r for b in blocks[:k] for r in b]
        target = usable(blocks[k])
        if len(usable(past)) < 100 or not target:
            continue
        fitted = fit_all(past)
        lead_by_block[k + 1] = fitted[5]
        evaluate_all(fitted, past, target, collected)
    checks = {name: judge(rs) if rs else {"races": 0, "all_passed": False} for name, rs in collected.items()}
    if exclude_ids:  # 記録のみ: 試作DBに含まれないレースだけで計算した条件(汚染の大きさの確認、9.9 M1)
        for name, rs in collected.items():
            fresh = [r for r in rs if r["race_id"] not in exclude_ids]
            if name in checks and fresh:
                checks[name]["record_only_fresh_races"] = {k: v for k, v in judge(fresh).items() if k != "values"}
    final = fit_all(train)
    # 後半期間(訓練期間の後。phase13 5.4 の必須条件): モデル類は訓練期間全体だけで推定したものを使う
    later = {"v2": [], "a1": []}
    later_rows = usable(test)
    if later_rows:
        evaluate_all(final, train, later_rows, later)
    later_checks = {name: judge(rs) if rs else {"races": 0, "all_passed": False} for name, rs in later.items()}
    for name in checks:
        checks[name]["oof_passed"] = bool(checks[name].get("all_passed"))
        checks[name]["later_period"] = later_checks.get(name, {"races": 0, "all_passed": False})
        checks[name]["later_period"]["period"] = (later_rows[0].date, later_rows[-1].date) if later_rows else None
        checks[name]["all_passed"] = checks[name]["oof_passed"] and bool(checks[name]["later_period"].get("all_passed"))
    model, sigma, cpz, cuts, base_pz, lead = final
    return {"model": model, "sigma": sigma, "course_pz": cpz, "pace_cuts": cuts, "base_pz": base_pz, "checks": checks,
            "lead_logit": lead, "lead_logit_by_block": lead_by_block,
            "enabled_for": [n_ for n_, c in checks.items() if c.get("all_passed")],
            "train_period": (train[0].date, train[-1].date),
            "rows_usable": {"train": len(usable(train)), "train_all": len(train), "later": len(later_rows), "later_all": len(test)}}


def run_simulation_training(conn, score_a1, l2: float, db_name: str, rows=None, n: int = N_SIMS,
                            exclude_ids: frozenset = frozenset()):
    from keiba_ai import storage
    from keiba_ai.model_v2 import FEATURE_NAMES, build_dataset, fit_conditional_logit
    from keiba_ai.odds import now_jst_iso
    from keiba_ai.train_v2 import _fit_a1

    rows = rows if rows is not None else build_dataset(conn, score_a1, with_pace_parts=True)
    course_info = {}
    for r in rows:
        race = storage.get_race(conn, r.race_id) or {}
        course_info[r.race_id] = (race.get("surface"), race.get("distance_m"))

    def v2_fit(past):
        m = fit_conditional_logit(past, l2, FEATURE_NAMES, STAGE_WEIGHTS)
        return lambda r: dict(zip(r.keys, m.win_probabilities(r.X).tolist()))

    def a1_fit(past):
        return _fit_a1(past).raw

    res = train_and_judge(rows, FEATURE_NAMES, l2, a1_fit, v2_fit, course_info, n=n, exclude_ids=exclude_ids)
    artifact = SimulationArtifact(
        model=dict(res["model"].__dict__), sigma=res["sigma"], course_pz=res["course_pz"], pace_cuts=res["pace_cuts"],
        base_pz=res["base_pz"], enabled_for=res["enabled_for"], checks=res["checks"], train_period=res["train_period"],
        fitted_at=now_jst_iso(), db_name=db_name, lead_logit=list(res["lead_logit"]["w"]), sampler=SAMPLER,
        notes=["展開条件付きモデルはレース後の情報(実際のペース・実際の3角の位置)で学習。通常予想・記録・買い目には使わない。",
               "隊列は2段階(先頭を先頭ロジットから引き、残りを従来法で並べる。phase13 5.3)。ペースと先頭は独立に引く(仮定)。",
               "判定は訓練期間の拡張ウィンドウOOF(ブロック2〜4)と、後半期間(訓練期間全体で推定したモデル類を適用)の両方の合格が必要。"
               "OOF は設計時の診断で見た後のため参考の意味合いが強い。後半期間は一度しか使えない(phase13 5.4/5.6)。",
               "型の効果には、展開だけでなく当日の出来(実際に前に行けたか)も混ざる。特にハナの型の勝率差。",
               f"先頭ロジット: {res['lead_logit']} / ブロック別: {res['lead_logit_by_block']}",
               f"使用レース: {res['rows_usable']}"],
    )
    return artifact, res
