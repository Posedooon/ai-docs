"""H009 逃げ圧力(逃げ馬の頭数 × 逃げ依存度)の検証(reports/phase42_h009_escape_pressure_design.md v2、8章を優先)。
読み取りのみ・ネットワークなし。GitHub issue: Posedooon/ai-docs #9。

- 逃げる確率 p、逃げ依存度 q(通過位置に対する超過の傾きの、母集団との差。縮小・標準化・±2 でクリップ)、逃げ一辺倒の印 F_all。
- 重み m = p·(1 + 0.5·q)、相手の圧力 EP₋ᵢ = Σm − m_i、レースの圧力 EP_race = Σm − max m。
- 比べ方: レースの中の条件付きロジット(v2 と同じ、stage (1, 0.5, 0.25)、l2 0.001)。B_mkt(市場2列)/ B_cur(市場 + v2 の 41 個)に
  H009 のまとまり(p・q・F_all・T1・T2・T3)を足す。
- 主: P2(学習 2021〜23 → 評価 2024 の3着内の対数損失の差)を 5% で先に検定。通れば P1(展開)・P3(T3)を Holm 2本。

使い方:
  python scripts/h009_escape_pressure.py --counts   件数・欠け・q の安定性・共線性・検出力(結果の本物の効果は見ない)→ 検定できるかを判定
  python scripts/h009_escape_pressure.py --dev      開発期間(1回だけ。counts.json の判定に従う)
"""
from __future__ import annotations

import json
import math
import pickle
import sys
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
from fade_check import materialize  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.pace import corner_positions  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
P2_TRAIN = ("2021-01-01", "2023-12-31")
P2_EVAL = ("2024-01-01", "2024-12-31")
P2_TRAIN_ALT = ("2022-01-01", "2023-12-31")  # 軽微1 の感度分析
SD_YEAR = ("2021-01-01", "2021-12-31")
LAST_ALLOWED = "2025-12-31"  # 2026-01〜09 は v3 の最終の検証のために読まない
OUT_DIR = ROOT / "reports" / "phase42_logs"
CACHE_DIR = ROOT / "data" / "cache"
P37 = ROOT / "reports" / "phase37_logs" / "dev.json"

A_PRIOR = 2.0
K_SHRINK = 0.5
K_SENS = (0.25, 1.0)
WINDOW_DAYS = 730
MAX_RUNS = 10
MIN_SLOPE_RUNS = 3
Q_CLIP = 2.0
Q_WEIGHT = 0.5
C_THRESH = 0.3
MIN_HIST_SHARE = 0.6
MIN_RUNNERS = 5
L2 = 0.001
STAGE = (1.0, 0.5, 0.25)
N_BOOT = 10_000
N_NULL = 200
N_INJECT = 100
N_PILOT = 20
INJECT_PT = 0.01
REL_MIN = 0.2
POWER_MIN = 0.5
P3_MDE_MAX = 0.02
VIF_MAX = 10.0
H_NAMES = ("p", "q", "F_all", "T1", "T2", "T3")
C_NAMES = ("C", "C_p", "C_pos")
MKT_NAMES = ("log_exp3", "log_qwin")
V2N = list(m2.FEATURE_NAMES)


# ---- 部品(テストあり) -------------------------------------------------------------
def straight_race(track: str | None, surface: str | None, distance: int | None, direction: str | None) -> bool:
    return direction == "直" or (track == "04" and surface == "芝" and distance == 1000)


def first_ratio(passing: str | None, n: int) -> tuple[float, bool] | None:
    """(最初の通過位置の比率 0 = 先頭, 逃げたか)。値が2つ未満・頭数 2 未満は None。"""
    fp = ml.first_pos(passing)
    if fp is None or n < 2:
        return None
    pos = fp[0]
    return min(1.0, max(0.0, (pos - 1) / (n - 1))), pos == 1


def slope(xs, es) -> tuple[float, float] | None:
    """(傾き, Σ(x−x̄)²)。3走未満・x がばらつかないときは None。"""
    if len(xs) < MIN_SLOPE_RUNS:
        return None
    x, e = np.asarray(xs, float), np.asarray(es, float)
    sxx = float(((x - x.mean()) ** 2).sum())
    if sxx < 1e-9:
        return None
    return float(((x - x.mean()) * (e - e.mean())).sum() / sxx), sxx


def shrunk_q(b_pop: float, sl: tuple[float, float] | None, k: float) -> float:
    """q_raw = (b_pop − b_i)·h/(h+k)。後ろになるほど母集団より大きく崩れる馬がプラス。作れなければ 0。"""
    if sl is None:
        return 0.0
    b, h = sl
    return (b_pop - b) * h / (h + k)


class EscapeState:
    """馬ごとの判定に使える過去走(前の日まで)。日の終わりに update_day でまとめて更新する。"""

    def __init__(self):
        self.runs: dict[str, list[tuple]] = defaultdict(list)  # 馬 → [(日付, x, 逃げた, e または None)]
        self.n_runs = 0
        self.n_led = 0
        self.full: dict[str, list[float]] = {}  # 馬 → [n, Σx, Σe, Σxx, Σxe](e のある走、全期間)
        self.g_sxx = 0.0
        self.g_sxe = 0.0

    def p0(self) -> float:
        return self.n_led / self.n_runs if self.n_runs else 0.07

    def b_pop(self) -> float:
        return self.g_sxe / self.g_sxx if self.g_sxx > 1e-9 else 0.0

    @staticmethod
    def _contrib(s):
        n, sx, se, sxx, sxe = s
        if n < 2:
            return 0.0, 0.0
        return sxx - sx * sx / n, sxe - sx * se / n

    def window(self, hid: str, date: str) -> list[tuple]:
        d0 = _date.fromisoformat(date).toordinal()
        rs = [r for r in self.runs.get(hid, ()) if r[0] < date and d0 - _date.fromisoformat(r[0]).toordinal() <= WINDOW_DAYS]
        return rs[-MAX_RUNS:]

    def horse(self, hid: str, date: str, ks=(K_SHRINK, *K_SENS)) -> dict:
        rs = self.window(hid, date)
        n, led = len(rs), sum(1 for r in rs if r[2])
        p0 = self.p0()
        out = {"p": (led + A_PRIOR * p0) / (n + A_PRIOR), "n_runs": n, "hist2": n >= 2,
               "F_all": 1.0 if (n >= MIN_SLOPE_RUNS and led == n) else 0.0}
        we = [r for r in rs if r[3] is not None]
        bp = self.b_pop()
        sl = None if out["F_all"] else slope([r[1] for r in we], [r[3] for r in we])
        out["slope_ok"] = sl is not None
        for k in ks:
            out[f"q_raw_{k}"] = shrunk_q(bp, sl, k)
        odd, even = we[0::2], we[1::2]
        # 折半は各半分が少ないので、2走以上で作る(slope の最小 3 走を半分では 2 走に緩める)
        so, se = _slope2(odd), _slope2(even)
        out["q_odd"] = shrunk_q(bp, so, K_SHRINK) if (so is not None and not out["F_all"]) else None
        out["q_even"] = shrunk_q(bp, se, K_SHRINK) if (se is not None and not out["F_all"]) else None
        fr = [r for r in we if r[1] <= _third_ratio(r)]
        sf = None if out["F_all"] else slope([r[1] for r in fr], [r[3] for r in fr])
        out["q_raw_front3"] = shrunk_q(bp, sf, K_SHRINK)
        return out

    def update_day(self, recs: list[tuple]) -> None:
        """recs: [(馬, 日付, x, 逃げた, e または None, 3番手の x)](判定に使える過去走だけ)。"""
        for hid, d, x, led, e, thr in recs:
            self.runs[hid].append((d, x, led, e, thr))
            self.n_runs += 1
            self.n_led += int(led)
            if e is None:
                continue
            s = self.full.get(hid, [0, 0.0, 0.0, 0.0, 0.0])
            oxx, oxe = self._contrib(s)
            s = [s[0] + 1, s[1] + x, s[2] + e, s[3] + x * x, s[4] + x * e]
            self.full[hid] = s
            nxx, nxe = self._contrib(s)
            self.g_sxx += nxx - oxx
            self.g_sxe += nxe - oxe


def _slope2(rs):
    if len(rs) < 2:
        return None
    x, e = np.array([r[1] for r in rs]), np.array([r[3] for r in rs])
    sxx = float(((x - x.mean()) ** 2).sum())
    if sxx < 1e-9:
        return None
    return float(((x - x.mean()) * (e - e.mean())).sum() / sxx), sxx


def _third_ratio(r) -> float:
    return r[4] if len(r) > 4 else 1.0


def race_pressure(p: np.ndarray, q: np.ndarray, use_q: bool = True) -> tuple[np.ndarray, np.ndarray, float]:
    """(m, EP₋ᵢ, EP_race)。"""
    m = p * (1.0 + Q_WEIGHT * q) if use_q else p.copy()
    tot = m.sum()
    return m, tot - m, float(tot - m.max())


def harville_top3(w: np.ndarray) -> np.ndarray:
    """勝率 w(合計 1)→ 3着内率(Harville)。"""
    w = np.clip(np.asarray(w, float), 1e-12, None)
    w = w / w.sum()
    n = len(w)
    if n <= 3:
        return np.ones(n)
    a = w[:, None] * w[None, :] / np.clip(1 - w[:, None], 1e-12, None)
    np.fill_diagonal(a, 0.0)
    p2 = w * (a.sum(0) / np.clip(w, 1e-12, None))  # Σ_{j≠i} w_j w_i/(1−w_j)
    denom = np.clip(1 - w[:, None] - w[None, :], 1e-12, None)
    b = a / denom
    np.fill_diagonal(b, 0.0)
    p3 = w * (b.sum() - b.sum(1) - b.sum(0))
    return np.clip(w + p2 + p3, 1e-6, 1 - 1e-6)


def holm(pvals: dict[str, float]) -> dict[str, float]:
    ks = sorted(pvals, key=pvals.get)
    m = len(ks)
    out, run = {}, 0.0
    for i, k in enumerate(ks):
        run = max(run, min(1.0, pvals[k] * (m - i)))
        out[k] = run
    return out


# ---- データを作る -------------------------------------------------------------------
class Race:
    __slots__ = ("race_id", "date", "keys", "X", "finish", "horse_numbers", "top3", "exp3", "qwin", "esc", "pos3",
                 "pressure_z", "pace_z", "surface", "distance", "head", "pop")


def build(end: str, refresh: bool = False) -> list[Race]:
    if end > LAST_ALLOWED:
        raise RuntimeError("2026 は読まない(v3 の最終の検証の期間)")
    cache = CACHE_DIR / f"phase42_rows_{end}.pkl"
    if cache.exists() and not refresh:
        return pickle.loads(cache.read_bytes())
    conn = materialize(end=end)
    hr = ha.load_races(conn, end=end)
    ha.market(hr, fit_period=DEV, fixed=json.loads(P37.read_text(encoding="utf-8"))["market"])
    mk = {r.race_id: {x.horse_id: (x.exp3, x.q) for x in r.runners} for r in hr}
    meta = {rid: (d, tr, sf, dist, dr, cond, name) for rid, d, tr, sf, dist, dr, cond, name in conn.execute(
        "SELECT race_id, date, track_code, surface, distance_m, direction, conditions, race_name FROM races")}
    score_a1 = HorseRaceAdvisor().score
    hist = m2.HorseHistoryV2()
    esc = EscapeState()
    dated = m2._races_by_date(conn)
    start = _date.fromisoformat(dated[0][0])
    out: list[Race] = []
    for d, race_ids in dated:
        loaded = []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
        in_window = (_date.fromisoformat(d) - start).days >= m2.WARMUP_DAYS
        for rid, race, all_entries, all_keys in loaded:
            if d < DEV[0] or not in_window:
                continue
            rr = _make_row(rid, d, race, all_entries, all_keys, meta, mk, hist, esc, score_a1)
            if rr is not None:
                out.append(rr)
        hist.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
        esc.update_day(_escape_recs(loaded, meta, mk))
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(out))
    return out


def _escape_recs(loaded, meta, mk) -> list[tuple]:
    recs = []
    for rid, race, entries, keys in loaded:
        d, tr, sf, dist, dr, cond, name = meta[rid]
        if m2.is_jump_race(cond) or sf not in ("芝", "ダート") or straight_race(tr, sf, dist, dr):
            continue
        runners = [(k, e) for k, e in zip(keys, entries) if e.get("win_odds")]
        n = len(runners)
        m = mk.get(rid, {})
        for k, e in runners:
            if e.get("finish_position") is None or not e.get("horse_id"):
                continue
            fr = first_ratio(e.get("passing_order"), n)
            if fr is None:
                continue
            ex = m.get(k)
            ev = (float(e["finish_position"] <= 3) - ex[0]) if ex else None
            recs.append((k, d, fr[0], fr[1], ev, 2.0 / (n - 1) + 1e-9))  # 最後: 3番手の x(先頭〜3番手の感度分析用)
    return recs


def _make_row(rid, d, race, all_entries, all_keys, meta, mk, hist, esc, score_a1) -> Race | None:
    _d, tr, sf, dist, dr, cond, name = meta[rid]
    if m2.is_jump_race(cond) or m2.is_debut_race(cond) or "新馬" in (name or "") or sf not in ("芝", "ダート"):
        return None
    if straight_race(tr, sf, dist, dr):
        return None
    runners, _ = m2.split_runners(all_entries)
    keys = [k for k, e in zip(all_keys, all_entries) if e in runners]
    if len(runners) < MIN_RUNNERS or len(set(keys)) != len(keys) or not all(e.get("horse_number") for e in runners):
        return None
    finish = [e.get("finish_position") or m2.DNF_POSITION for e in runners]
    if finish.count(1) != 1:
        return None
    m = mk.get(rid)
    if m is None or set(m) != set(keys):
        return None
    hs = [esc.horse(k, d) for k in keys]
    if sum(h["hist2"] for h in hs) / len(hs) < MIN_HIST_SHARE:
        return None
    feats = hist.features_for_race(race, runners, keys)
    runs_list = [[r for r in hist.runs.get(k, []) if r.date < d] for k in keys]
    pz = hist.pace.pressure_z(hist.pace.expectations(race, runners, runs_list).pressure)
    r = Race()
    r.race_id, r.date, r.keys = rid, d, keys
    r.X = np.array([[f[nm] for nm in V2N] for f in feats], dtype=float)
    r.finish = dict(zip(keys, finish))
    r.horse_numbers = {k: e["horse_number"] for k, e in zip(keys, runners)}
    r.top3 = np.array([1.0 if f < m2.DNF_POSITION and f <= 3 else 0.0 for f in finish])
    r.exp3 = np.array([m[k][0] for k in keys])
    r.qwin = np.array([m[k][1] for k in keys])
    r.esc = hs
    r.pos3 = np.array([f["pos3_pred"] for f in feats])
    r.pressure_z = float(pz)
    r.pace_z = hist.pace.race_pace_z(race, runners)[1]
    r.surface, r.distance, r.head = sf, dist, len(keys)
    r.pop = np.argsort(np.argsort(-r.qwin)) + 1
    return r


# ---- 特徴の行列 ---------------------------------------------------------------------
def q_scale(races: list[Race], key: str = f"q_raw_{K_SHRINK}") -> float:
    v = [h[key] for r in races if SD_YEAR[0] <= r.date <= SD_YEAR[1] for h in r.esc if h["slope_ok"]]
    return float(np.std(v)) if len(v) > 1 else 1.0


def derive(r: Race, s_d: float, key: str = f"q_raw_{K_SHRINK}", use_q: bool = True) -> dict:
    p = np.array([h["p"] for h in r.esc])
    q = np.clip(np.array([h[key] for h in r.esc]) / s_d, -Q_CLIP, Q_CLIP) if use_q else np.zeros(len(p))
    fa = np.array([h["F_all"] for h in r.esc])
    m, ep, ep_race = race_pressure(p, q, use_q)
    c = np.array([(p >= C_THRESH).sum() - (pi >= C_THRESH) for pi in p], dtype=float)
    pos = r.pos3 - 0.5
    return {"p": p, "q": q, "F_all": fa, "EP": ep, "EP_race": ep_race, "m": m,
            "T1": ep * p, "T2": ep * pos, "T3": ep * p * q, "pq": p * q, "EPq": ep * q,
            "C": c, "C_p": c * p, "C_pos": c * pos}


def mkt_cols(r: Race) -> np.ndarray:
    return np.column_stack([np.log(np.clip(r.exp3, 1e-6, None)), np.log(np.clip(r.qwin, 1e-9, None))])


def model_X(r: Race, dv: dict, kind: str, use_q: bool = True) -> np.ndarray:
    cols = [mkt_cols(r)]
    if kind in ("cur", "cur_h", "cur_c"):
        cols.append(r.X)
    if kind in ("mkt_h", "cur_h"):
        names = [n for n in H_NAMES if use_q or n not in ("q", "T3")]
        cols.append(np.column_stack([dv[n] for n in names]))
    if kind == "cur_c":
        cols.append(np.column_stack([dv[n] for n in C_NAMES]))
    return np.hstack(cols)


# ---- 条件付きロジット(model_v2.fit_conditional_logit と同じ目的関数。配列で持ち、初期値を渡せる) ----
class Stacked:
    def __init__(self, Xs: list[np.ndarray], top: np.ndarray):
        self.X = np.vstack(Xs)
        sizes = np.array([len(x) for x in Xs])
        self.starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
        self.race_of = np.repeat(np.arange(len(Xs)), sizes)
        self.top = top  # (レース数, 3) 全体のインデックス、無い着は -1


def top_index(races: list[Race], starts: np.ndarray, finishes: list[np.ndarray] | None = None) -> np.ndarray:
    out = np.full((len(races), 3), -1, dtype=int)
    for i, (s, r) in enumerate(zip(starts, races)):
        if finishes is None:
            order = sorted((j for j, k in enumerate(r.keys) if r.finish[k] < m2.DNF_POSITION),
                           key=lambda j: (r.finish[r.keys[j]], r.horse_numbers.get(r.keys[j], 0)))[:3]
        else:
            order = list(finishes[i][:3])
        for j, idx in enumerate(order):
            out[i, j] = s + idx
    return out


def fit_cl(st: Stacked, l2: float = L2, w0: np.ndarray | None = None, mean=None, std=None) -> dict:
    from scipy.optimize import minimize
    X = st.X
    mean = X.mean(0) if mean is None else mean
    std = X.std(0) if std is None else std.copy()
    std[std < 1e-9] = 1.0
    Z = (X - mean) / std
    starts, race_of, top = st.starts, st.race_of, st.top
    stages = [(j, w) for j, w in enumerate(STAGE) if w > 0]
    normalizer = sum(w * int((top[:, j] >= 0).sum()) for j, w in stages)
    nr = len(starts)

    def loss_grad(w):
        s = Z @ w
        mx = np.maximum.reduceat(s, starts)
        e = np.exp(s - mx[race_of])
        denom_full = np.add.reduceat(e, starts)
        loss, coef, target = 0.0, np.zeros(len(s)), np.zeros(Z.shape[1])
        removed = np.zeros(nr)
        gone_mask = np.zeros(len(s), bool)
        for j in range(3):
            if j > 0:
                prev = top[:, j - 1]
                ok = prev >= 0
                removed[ok] += e[prev[ok]]
                gone_mask[prev[ok]] = True
            wj = STAGE[j]
            idx = top[:, j]
            valid = idx >= 0
            denom = np.clip(denom_full - removed, 1e-300, None)
            loss += wj * (np.log(denom[valid]) + mx[valid] - s[idx[valid]]).sum()
            p = e / denom[race_of] * valid[race_of]
            p[gone_mask] = 0.0
            coef += wj * p
            target += wj * Z[idx[valid]].sum(0)
        loss = loss / normalizer + l2 * w @ w
        grad = (Z.T @ coef - target) / normalizer + 2 * l2 * w
        return loss, grad

    res = minimize(loss_grad, np.zeros(Z.shape[1]) if w0 is None else w0, jac=True, method="L-BFGS-B")
    return {"coef": res.x, "mean": mean, "std": std}


def scores(model: dict, X: np.ndarray) -> np.ndarray:
    return ((X - model["mean"]) / model["std"]) @ model["coef"]


def top3_probs(model: dict, Xs: list[np.ndarray]) -> list[np.ndarray]:
    out = []
    for X in Xs:
        s = scores(model, X)
        w = np.exp(s - s.max())
        out.append(harville_top3(w / w.sum()))
    return out


def binary_ll(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def calib_slope(p: np.ndarray, y: np.ndarray) -> float:
    """3着内 ~ a + b·logit(p) のロジスティック回帰の b。"""
    from scipy.optimize import minimize
    z = np.log(p / (1 - p))

    def f(t):
        u = t[0] + t[1] * z
        pr = 1 / (1 + np.exp(-u))
        return -(y * np.log(np.clip(pr, 1e-12, None)) + (1 - y) * np.log(np.clip(1 - pr, 1e-12, None))).sum(), \
            -np.array([(y - pr).sum(), ((y - pr) * z).sum()])
    return float(minimize(f, np.array([0.0, 1.0]), jac=True, method="L-BFGS-B").x[1])


# ---- 統計の部品 ---------------------------------------------------------------------
def day_blocks(dates: list[str]) -> tuple[np.ndarray, int]:
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    return np.array([pos[d] for d in dates]), len(ud)


def boot_counts(nb: int, rng, n_boot: int, chunk: int = 1000):
    done = 0
    while done < n_boot:
        k = min(chunk, n_boot - done)
        yield rng.multinomial(nb, np.full(nb, 1.0 / nb), size=k).astype(float)
        done += k


def ratio_ci(num: np.ndarray, den: np.ndarray, blocks: np.ndarray, nb: int, seed: int = 0, n_boot: int = N_BOOT) -> dict:
    """Σnum/Σden の開催日ブロックのブートストラップ。"""
    sn, sd = np.zeros(nb), np.zeros(nb)
    np.add.at(sn, blocks, num)
    np.add.at(sd, blocks, den)
    rng = np.random.default_rng(seed)
    bs = np.concatenate([(c @ sn) / (c @ sd) for c in boot_counts(nb, rng, n_boot)])
    est = float(sn.sum() / sd.sum())
    return {"est": est, "ci95": [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))],
            "ci90": [float(np.quantile(bs, 0.05)), float(np.quantile(bs, 0.95))],
            "p_two_sided": float(min(1.0, 2 * min((bs <= 0).mean(), (bs >= 0).mean())))}


def ols_boot(X: np.ndarray, y: np.ndarray, blocks: np.ndarray, nb: int, cols: dict[str, int], scale: dict[str, float],
             seed: int = 0, n_boot: int = N_BOOT) -> dict:
    """線形回帰の係数(cols の列)を開催日ブロックで。scale は係数に掛ける値(1 SD あたりにする)。"""
    p = X.shape[1]
    sums = np.zeros((nb, p * p + p))
    for b0 in range(0, len(X), 20000):
        xb, yb, bb = X[b0:b0 + 20000], y[b0:b0 + 20000], blocks[b0:b0 + 20000]
        np.add.at(sums[:, :p * p], bb, np.einsum("ij,ik->ijk", xb, xb).reshape(len(xb), -1))
        np.add.at(sums[:, p * p:], bb, xb * yb[:, None])

    def solve(s):
        s = np.atleast_2d(s)
        A = s[:, :p * p].reshape(-1, p, p) + np.eye(p) * 1e-8
        return np.linalg.solve(A, s[:, p * p:][..., None])[..., 0]

    est = solve(sums.sum(0))[0]
    rng = np.random.default_rng(seed)
    bs = np.vstack([solve(c @ sums) for c in boot_counts(nb, rng, n_boot)])
    out = {}
    for nm, j in cols.items():
        v = bs[:, j] * scale.get(nm, 1.0)
        out[nm] = {"coef": float(est[j] * scale.get(nm, 1.0)), "ci95": [float(np.quantile(v, 0.025)), float(np.quantile(v, 0.975))],
                   "p_two_sided": float(min(1.0, 2 * min((v <= 0).mean(), (v >= 0).mean())))}
    return out


def cluster_se(X: np.ndarray, y: np.ndarray, blocks: np.ndarray, nb: int, j: int, inv: np.ndarray | None = None) -> tuple[float, float]:
    """(係数, 開催日でまとめた頑健な標準誤差)。シミュレーション用(inv = (X'X)⁻¹ を渡すと使い回す)。"""
    if inv is None:
        inv = np.linalg.inv(X.T @ X + np.eye(X.shape[1]) * 1e-8)
    b = inv @ (X.T @ y)
    u = y - X @ b
    g = np.zeros((nb, X.shape[1]))
    np.add.at(g, blocks, X * u[:, None])
    v = inv @ (g.T @ g) @ inv
    return float(b[j]), float(math.sqrt(max(v[j, j], 0.0)))


# ---- P3 の説明変数 ------------------------------------------------------------------
P3_H = ("p", "q", "F_all", "EP", "pq", "T1", "EPq", "T2", "T3")


def p3_design(races: list[Race], dvs: list[dict], deciles: np.ndarray, use_q: bool = True) -> tuple[np.ndarray, list[str]]:
    rows = []
    hnames = [n for n in P3_H if use_q or n not in ("q", "pq", "EPq", "T3")]
    for r, dv in zip(races, dvs):
        n = len(r.keys)
        dec = np.searchsorted(deciles, r.exp3)
        D = np.zeros((n, len(deciles)))
        for i, k in enumerate(dec):
            if k > 0:
                D[i, k - 1] = 1.0
        popb = np.column_stack([(r.pop >= 4) & (r.pop <= 6), r.pop >= 7]).astype(float)
        hb = np.array([[11 <= r.head <= 14, r.head >= 15]], dtype=float).repeat(n, 0)
        lg = np.log(r.exp3 / (1 - np.clip(r.exp3, None, 0.999)))[:, None]
        rows.append(np.hstack([np.ones((n, 1)), D, popb, hb, hb * lg, r.X, np.column_stack([dv[h] for h in hnames])]))
    X = np.vstack(rows)
    names = ["const"] + [f"dec{i}" for i in range(len(deciles))] + ["pop4_6", "pop7", "head11_14", "head15", "h11xlg", "h15xlg"] \
        + V2N + hnames
    return X, names


def standardize_cols(X: np.ndarray, skip: int, names: list[str] | None = None):
    """v2 の特徴(スケールが様々)と H の列を標準化(定数・ダミーの列は skip まで触らない)。
    ばらつきの無い列(この期間で全部同じ値の v2 の特徴など)は落とす。names を渡すと (Z, names) を返す。"""
    Z = X.copy()
    sd = Z[:, skip:].std(0)
    keep = np.r_[np.ones(skip, bool), sd >= 1e-9]
    sd[sd < 1e-9] = 1.0
    Z[:, skip:] = (Z[:, skip:] - Z[:, skip:].mean(0)) / sd
    Z = Z[:, keep]
    if names is None:
        return Z
    return Z, [n for n, k in zip(names, keep) if k]


# ---- P1 -----------------------------------------------------------------------------
def p1_design(races: list[Race], dvs: list[dict]) -> tuple[np.ndarray, np.ndarray, list[str], list[str]]:
    X, y, dates = [], [], []
    for r, dv in zip(races, dvs):
        if r.pace_z is None:
            continue
        db = 0 if r.distance <= 1400 else (1 if r.distance <= 1800 else 2)
        turf = r.surface == "芝"
        course = [float(turf and db == 1), float(turf and db == 2), float(not turf and db == 0), float(not turf and db == 1),
                  float(not turf and db == 2)]
        X.append([1.0, r.pressure_z, dv["EP_race"], float(11 <= r.head <= 14), float(r.head >= 15), *course])
        y.append(r.pace_z)
        dates.append(r.date)
    return np.array(X), np.array(y), dates, ["const", "pressure_z", "EP_race", "head11_14", "head15", "c1", "c2", "c3", "c4", "c5"]


# ---- 実行の共通 ---------------------------------------------------------------------
def period(races, p):
    return [r for r in races if p[0] <= r.date <= p[1]]


def stack(races, Xs, finishes=None) -> Stacked:
    st = Stacked(Xs, np.zeros((0, 3), int))
    st.top = top_index(races, st.starts, finishes)
    return st


def _write(name, obj):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def q_dist(races) -> dict:
    out = {}
    for y in ("2021", "2022", "2023", "2024"):
        rs = [r for r in races if r.date.startswith(y)]
        hs = [h for r in rs for h in r.esc]
        if not hs:
            continue
        p = np.array([h["p"] for h in hs])
        out[y] = {"races": len(rs), "horses": len(hs), "slope_ok_share": float(np.mean([h["slope_ok"] for h in hs])),
                  "F_all_share": float(np.mean([h["F_all"] for h in hs])), "no_runs_share": float(np.mean([h["n_runs"] == 0 for h in hs])),
                  "p_quantiles": [float(x) for x in np.quantile(p, [0.1, 0.5, 0.9, 0.99])],
                  "p_ge_0.3_share": float((p >= C_THRESH).mean())}
    return out


def split_half(races) -> dict:
    a, b = [], []
    for r in races:
        for h in r.esc:
            if h["q_odd"] is not None and h["q_even"] is not None:
                a.append(h["q_odd"])
                b.append(h["q_even"])
    if len(a) < 10:
        return {"n": len(a), "r": None}
    return {"n": len(a), "r": float(np.corrcoef(a, b)[0, 1])}


def sample_top3(s_all: np.ndarray, race_of: np.ndarray, starts: np.ndarray, rng) -> list[np.ndarray]:
    """Plackett–Luce(Gumbel)で各レース上位3頭(レース内のインデックス)。"""
    v = s_all + rng.gumbel(size=len(s_all))
    order = np.lexsort((-v, race_of))
    pos = np.empty(len(order), int)
    pos[order] = np.arange(len(order))
    rank = pos - starts[race_of]
    out = [None] * len(starts)
    idx = np.where(rank < 3)[0]
    tmp = defaultdict(list)
    for i in idx[np.argsort(rank[idx], kind="stable")]:
        tmp[race_of[i]].append(i - starts[race_of[i]])
    for r_i in range(len(starts)):
        out[r_i] = np.array(tmp[r_i])
    return out


def top3_from_finishes(races, finishes) -> list[np.ndarray]:
    out = []
    for r, f in zip(races, finishes):
        y = np.zeros(len(r.keys))
        y[f] = 1.0
        out.append(y)
    return out


def ll_gain(m0, m1, Xs0, Xs1, ys) -> tuple[np.ndarray, np.ndarray, list, list]:
    p0, p1 = top3_probs(m0, Xs0), top3_probs(m1, Xs1)
    num = np.array([(binary_ll(a, y) - binary_ll(b, y)).sum() for a, b, y in zip(p0, p1, ys)])
    den = np.array([len(y) for y in ys], float)
    return num, den, p0, p1


def _quick_se(num, den, blocks, nb) -> tuple[float, float]:
    sn, sd = np.zeros(nb), np.zeros(nb)
    np.add.at(sn, blocks, num)
    np.add.at(sd, blocks, den)
    est = sn.sum() / sd.sum()
    u = sn - est * sd
    se = math.sqrt(nb / (nb - 1) * (u ** 2).sum()) / sd.sum()
    return float(est), se


# ---- --counts -----------------------------------------------------------------------
def run_counts() -> dict:
    races = build(DEV[1])
    s_d = q_scale(races)
    rel = split_half(period(races, DEV))
    use_q = rel["r"] is not None and rel["r"] >= REL_MIN
    dvs = [derive(r, s_d, use_q=use_q) for r in races]
    allp = np.concatenate([dv["p"] for dv in dvs])
    allq = np.concatenate([dv["q"] for dv in dvs])
    ok = np.concatenate([[h["slope_ok"] for h in r.esc] for r in races])
    corr_pq = float(np.corrcoef(allp[ok], allq[ok])[0, 1]) if ok.sum() > 10 else None
    epr = np.array([dv["EP_race"] for dv in dvs])
    prs = np.array([r.pressure_z for r in races])
    t2 = np.concatenate([dv["T2"] for dv in dvs])
    pxp = np.concatenate([r.X[:, V2N.index("pace_x_pos")] for r in races])
    t1 = np.concatenate([dv["T1"] for dv in dvs])
    t3 = np.concatenate([dv["T3"] for dv in dvs])
    deciles = np.quantile(np.concatenate([r.exp3 for r in races]), np.linspace(0.1, 0.9, 9))
    X3, names3 = p3_design(races, dvs, deciles, use_q)
    skip = 1 + len(deciles) + 6
    Z3, names3 = standardize_cols(X3, skip, names3)
    hcols = [i for i, n in enumerate(names3) if n in P3_H]
    C = np.corrcoef(Z3[:, 1:], rowvar=False)
    inv = np.linalg.pinv(C)
    vif = {names3[i]: float(inv[i - 1, i - 1]) for i in hcols}
    out = {"commit": ml.git_head(), "s_d_2021": s_d, "races": len(races), "horses": int(len(allp)),
           "dist_by_year": q_dist(races), "split_half": rel, "use_q": use_q, "corr_p_q": corr_pq,
           "collinearity": {"corr_EP_race_pressure_z": float(np.corrcoef(epr, prs)[0, 1]),
                            "corr_T2_pace_x_pos": float(np.corrcoef(t2, pxp)[0, 1]),
                            "corr_T3_T1": float(np.corrcoef(t3, t1)[0, 1]) if use_q else None, "vif": vif},
           "deciles": deciles.tolist(), "p1_races_with_pace": int(sum(r.pace_z is not None for r in races))}
    out["power"] = power_sims(races, dvs, deciles, use_q)
    pw = out["power"]
    reasons = []
    if pw["P2_power"] < POWER_MIN and (pw.get("P3_power") or 0.0) < POWER_MIN:
        reasons.append("1pt の効果を入れたときの検出力が P2・P3 とも 50% 未満")
    if use_q and pw["P3_mde_pt"] > P3_MDE_MAX * 100:
        reasons.append("P3 の見分けられる最小の差が 1 SD あたり 2pt を超える")
    out["test_allowed"] = not reasons
    out["reasons"] = reasons
    out["P3_status"] = "検定する" if use_q else "探索(q の折半の信頼性が 0.2 未満)"
    _write("counts.json", out)
    return out


def power_sims(races, dvs, deciles, use_q) -> dict:
    """B_cur の確率から3着内を作り直す(帰無)/ T3(q を使わないときは T1)に効果を入れる。本物の3着内の H009 の効果は見ない。"""
    tr, ev = period(races, P2_TRAIN), period(races, P2_EVAL)
    idx = {r.race_id: i for i, r in enumerate(races)}
    dtr, dev_ = [dvs[idx[r.race_id]] for r in tr], [dvs[idx[r.race_id]] for r in ev]
    X0tr = [model_X(r, d, "cur") for r, d in zip(tr, dtr)]
    X1tr = [model_X(r, d, "cur_h", use_q) for r, d in zip(tr, dtr)]
    X0ev = [model_X(r, d, "cur") for r, d in zip(ev, dev_)]
    X1ev = [model_X(r, d, "cur_h", use_q) for r, d in zip(ev, dev_)]
    st0 = stack(tr, X0tr)
    base = fit_cl(st0)
    # 全期間(2021〜2024)の B_cur のスコア(シミュレーションの真の値)
    dv_all = period(races, DEV)
    d_all = [dvs[idx[r.race_id]] for r in dv_all]
    S_all = np.concatenate([scores(base, model_X(r, d, "cur")) for r, d in zip(dv_all, d_all)])
    sizes = np.array([len(r.keys) for r in dv_all])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    race_of = np.repeat(np.arange(len(dv_all)), sizes)
    inj_name = "T3" if use_q else "T1"
    inj = np.concatenate([d[inj_name] for d in d_all])
    zinj = (inj - inj.mean()) / (inj.std() or 1.0)
    pos_tr = [i for i, r in enumerate(dv_all) if r.date <= P2_TRAIN[1]]
    pos_ev = [i for i, r in enumerate(dv_all) if r.date >= P2_EVAL[0]]
    X3, names3 = p3_design(dv_all, d_all, deciles, use_q)
    X3, names3 = standardize_cols(X3, 1 + len(deciles) + 6, names3)
    j3 = names3.index(inj_name)
    inv3 = np.linalg.inv(X3.T @ X3 + np.eye(X3.shape[1]) * 1e-8)
    exp_all = np.concatenate([r.exp3 for r in dv_all])
    b3, nb3 = day_blocks([r.date for r in dv_all for _ in r.keys])
    bev, nbev = day_blocks([r.date for r in ev])
    std1 = np.vstack(X1tr).std(0)
    mean1 = np.vstack(X1tr).mean(0)
    w1_init = np.concatenate([base["coef"], np.zeros(len(mean1) - len(base["coef"]))])

    def one(rng, delta):
        s = S_all + delta * zinj
        fin = sample_top3(s, race_of, starts, rng)
        ftr, fev = [fin[i] for i in pos_tr], [fin[i] for i in pos_ev]
        m0 = fit_cl(stack(tr, X0tr, ftr), w0=base["coef"])
        m1 = fit_cl(stack(tr, X1tr, ftr), w0=w1_init, mean=mean1, std=std1)
        ys = top3_from_finishes(ev, fev)
        num, den, _, _ = ll_gain(m0, m1, X0ev, X1ev, ys)
        g, se = _quick_se(num, den, bev, nbev)
        y3 = np.concatenate(top3_from_finishes(dv_all, fin)) - exp_all
        c, cse = cluster_se(X3, y3, b3, nb3, j3, inv3)
        return g * 1000, se * 1000, c * 100, cse * 100  # X3 は標準化済み → 係数は 1 SD あたり

    def many(rng, delta, n, label):
        res = []
        for i in range(n):
            res.append(one(rng, delta))
            if (i + 1) % 10 == 0:
                print(f"[sim] {label} {i + 1}/{n}", file=sys.stderr, flush=True)
        return np.array(res)

    rng = np.random.default_rng(0)
    null = many(rng, 0.0, N_NULL, "null")
    # 効果の大きさの合わせ込み(P3 の係数が −1pt/SD になる delta)
    pilot = many(rng, -0.1, N_PILOT, "pilot")
    c0 = pilot[:, 2].mean() - null[:, 2].mean()
    delta = -0.1 * (-INJECT_PT * 100) / c0 if abs(c0) > 1e-6 else -0.1
    injs = many(rng, delta, N_INJECT, "inject")
    p2_pass = (injs[:, 0] - 1.96 * injs[:, 1] > 0).mean()
    p3_pass = ((injs[:, 2] < 0) & (np.abs(injs[:, 2] / injs[:, 3]) > 1.96)).mean()
    return {"inject_on": inj_name, "delta": float(delta), "pilot_c0_pt": float(c0),
            "null_P2_gain_mean_x1000": float(null[:, 0].mean()), "null_P2_gain_sd_x1000": float(null[:, 0].std()),
            "P2_mde_x1000": float(2.8 * null[:, 0].std()), "null_P2_false_pass": float((null[:, 0] - 1.96 * null[:, 1] > 0).mean()),
            "null_P3_sd_pt": float(null[:, 2].std()), "P3_mde_pt": float(2.8 * null[:, 2].std()),
            "inject_P3_mean_pt": float(injs[:, 2].mean()), "inject_P2_gain_mean_x1000": float(injs[:, 0].mean()),
            "P2_power": float(p2_pass), "P3_power": float(p3_pass) if use_q else None,
            "P3_power_on_T1(q なし)": float(p3_pass) if not use_q else None,
            "n_null": N_NULL, "n_inject": N_INJECT}


# ---- --dev --------------------------------------------------------------------------
def run_dev() -> dict:
    if (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev.json が既にあります(1回だけ)")
    cnt = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    if not cnt["test_allowed"]:
        raise RuntimeError("counts.json の判定は探索扱い。検定しない(ユーザーの判断を仰ぐ)")
    use_q = cnt["use_q"]
    deciles = np.array(cnt["deciles"])
    races = build(DEV[1])
    s_d = q_scale(races)
    dvs = {r.race_id: derive(r, s_d, use_q=use_q) for r in races}
    tr, ev = period(races, P2_TRAIN), period(races, P2_EVAL)
    ys = [r.top3 for r in ev]
    bev, nbev = day_blocks([r.date for r in ev])

    def fit_eval(kind, train=tr, dmap=dvs):
        Xtr = [model_X(r, dmap[r.race_id], kind, use_q) for r in train]
        m = fit_cl(stack(train, Xtr))
        return m, [model_X(r, dmap[r.race_id], kind, use_q) for r in ev]

    models = {k: fit_eval(k) for k in ("mkt", "mkt_h", "cur", "cur_h", "cur_c")}
    probs = {k: top3_probs(m, Xs) for k, (m, Xs) in models.items()}
    llsum = {k: np.array([binary_ll(p, y).sum() for p, y in zip(probs[k], ys)]) for k in probs}
    den = np.array([len(y) for y in ys], float)

    def gain(a, b, seed=0, rows=None):
        sel = np.arange(len(ev)) if rows is None else rows
        bb, nb = day_blocks([ev[i].date for i in sel])
        r = ratio_ci((llsum[a] - llsum[b])[sel] * 1000, den[sel], bb, nb, seed)
        return {"gain_x1000": r["est"], "ci95": r["ci95"], "ci90": r["ci90"], "p_two_sided": r["p_two_sided"],
                "races": int(len(sel)), "horses": int(den[sel].sum())}

    P2 = gain("cur", "cur_h")
    ref = {"B_cur_vs_B_mkt": gain("mkt", "cur"), "S1_H009_vs_count": gain("cur_c", "cur_h"),
           "S1_count_vs_cur": gain("cur", "cur_c"), "S3_mkt_h_vs_mkt": gain("mkt", "mkt_h"),
           "ll_per_horse": {k: float(llsum[k].sum() / den.sum()) for k in llsum}}
    # 実用の物差し
    p0 = np.concatenate(probs["cur"])
    p1 = np.concatenate(probs["cur_h"])
    yy = np.concatenate(ys)
    dp = p1 - p0
    hi, lo = dp >= np.quantile(dp, 0.9), dp <= np.quantile(dp, 0.1)
    practical = {}
    for nm, sel in (("上げた側", hi), ("下げた側", lo)):
        mdp, real = float(dp[sel].mean()), float((yy[sel] - p0[sel]).mean())
        practical[nm] = {"n": int(sel.sum()), "mean_dp_pt": mdp * 100, "realized_pt": real * 100,
                         "ok": bool(abs(mdp) >= 0.01 and real * np.sign(mdp) >= 0.5 * abs(mdp))}
    cs0, cs1 = calib_slope(p0, yy), calib_slope(p1, yy)
    calib = {"slope_cur": cs0, "slope_cur_h": cs1, "worsening": abs(1 - cs1) - abs(1 - cs0)}
    # S4 層別
    strata = {}
    for nm, f in (("芝", lambda r: r.surface == "芝"), ("ダート", lambda r: r.surface == "ダート"),
                  ("〜1400m", lambda r: r.distance <= 1400), ("1600m〜", lambda r: r.distance >= 1600)):
        strata[nm] = gain("cur", "cur_h", rows=np.array([i for i, r in enumerate(ev) if f(r)]))
    adj = ml.bh({k: v["p_two_sided"] for k, v in strata.items()})
    for k in strata:
        strata[k]["p_bh"] = adj[k]
    # S5 感度(k・前の方だけの傾き・学習 2022〜2023)
    sens = {}
    for key, nm in ((f"q_raw_{K_SENS[0]}", f"k={K_SENS[0]}"), (f"q_raw_{K_SENS[1]}", f"k={K_SENS[1]}"), ("q_raw_front3", "先頭〜3番手の傾き")):
        if not use_q:
            break
        sd2 = q_scale(races, key)
        dm = {r.race_id: derive(r, sd2, key) for r in races}
        mc, Xc = fit_eval("cur", tr, dm)
        mh, Xh = fit_eval("cur_h", tr, dm)
        num, dn, _, _ = ll_gain(mc, mh, Xc, Xh, ys)
        rr = ratio_ci(num * 1000, dn, bev, nbev, 0, 1000)
        sens[nm] = {"gain_x1000": rr["est"], "ci95": rr["ci95"]}
    tr2 = period(races, P2_TRAIN_ALT)
    mc, Xc = fit_eval("cur", tr2)
    mh, Xh = fit_eval("cur_h", tr2)
    num, dn, _, _ = ll_gain(mc, mh, Xc, Xh, ys)
    rr = ratio_ci(num * 1000, dn, bev, nbev, 0, 1000)
    sens["学習 2022〜2023"] = {"gain_x1000": rr["est"], "ci95": rr["ci95"]}
    # P1・P3(全 Dev)
    dv_all = period(races, DEV)
    dl = [dvs[r.race_id] for r in dv_all]
    X1, y1, d1, n1 = p1_design(dv_all, dl)
    ep_sd = float(X1[:, 2].std())
    b1, nb1 = day_blocks(d1)
    P1 = ols_boot(X1, y1, b1, nb1, {"EP_race": 2, "pressure_z": 1}, {"EP_race": ep_sd})
    X3, names3 = p3_design(dv_all, dl, deciles, use_q)
    X3, names3 = standardize_cols(X3, 1 + len(deciles) + 6, names3)
    y3 = np.concatenate([r.top3 - r.exp3 for r in dv_all])
    b3, nb3 = day_blocks([r.date for r in dv_all for _ in r.keys])
    want = [n for n in ("T3", "T1", "T2") if n in names3]
    # standardize_cols で H の列も標準化済み → 係数は 1 SD あたり。pt にするため ×100
    P3all = ols_boot(X3, y3, b3, nb3, {n: names3.index(n) for n in want}, {n: 100.0 for n in want})
    vif = cnt["collinearity"]["vif"]
    # 判定
    p2_pass = P2["p_two_sided"] < 0.05 and P2["gain_x1000"] > 0
    sub = {"P1": {"coef": P1["EP_race"]["coef"], "ci95": P1["EP_race"]["ci95"], "p_two_sided": P1["EP_race"]["p_two_sided"],
                  "expected_sign": "+"}}
    if use_q:
        sub["P3"] = {**P3all["T3"], "expected_sign": "−", "vif": vif.get("T3"), "vif_ok": (vif.get("T3") or 0) <= VIF_MAX}
    if p2_pass:
        # Holm は事前に決めた2本のまま(P3 が探索扱いで検定しないときは p = 1 として数に入れる)
        hp = holm({"P3": 1.0, **{k: v["p_two_sided"] for k, v in sub.items()}})
        for k, v in sub.items():
            v["p_holm"] = hp[k]
            right = (v["coef"] > 0) if v["expected_sign"] == "+" else (v["coef"] < 0)
            v["pass"] = bool(hp[k] < 0.05 and right and v.get("vif_ok", True))
        status = "P2 が通ったので Holm 2本で検定"
    else:
        for v in sub.values():
            v["pass"] = None
        status = "P2 が通らないため P1・P3 は検定しない(数値は参考)"
    crit = {"①P2": p2_pass, "②実用": all(v["ok"] for v in practical.values()), "③校正": calib["worsening"] <= 0.05,
            "④仕組み": bool(p2_pass and any(v.get("pass") for v in sub.values())),
            "⑤頭数版より良い": ref["S1_H009_vs_count"]["gain_x1000"] > 0}
    passed = all(crit.values())
    verdict = ("Dev を通過(v3 の候補。OOS 2025 はユーザーの確認の後)" if passed else
               "今回のデータからは、市場と今のモデルに対する追加の情報を確認できない" if not p2_pass else
               "P2 は通ったが、他の採用の基準を満たさない(不採用。理由は criteria)")
    if p2_pass and not crit["⑤頭数版より良い"]:
        verdict += "。頭数版は新しい仮説として台帳に登録する"
    out = {"commit": ml.git_head(), "use_q": use_q, "s_d_2021": s_d, "P2": P2, "sub_hypotheses": sub, "sub_status": status,
           "S2_T1_T2": {k: v for k, v in P3all.items() if k in ("T1", "T2")}, "reference": ref, "practical": practical,
           "calibration": calib, "S4_strata": strata, "S5_sensitivity": sens, "P1_pressure_z_coef": P1["pressure_z"],
           "criteria": crit, "verdict": verdict,
           "note": "P2: 学習 2021〜2023 → 評価 2024、3着内の対数損失(1頭あたり ×1000、正 = H009 で減る)。P1・P3: Dev 2021〜2024。"
                   "逃げに関わる Dev の検定の4つ目(phase37・40・41)"}
    _write("dev.json", out)
    return out


def main(argv):
    if "--counts" in argv:
        res = run_counts()
    elif "--dev" in argv:
        res = run_dev()
    elif "--build" in argv:
        rs = build(DEV[1], refresh=True)
        res = {"races": len(rs)}
    else:
        print(__doc__)
        return
    print(json.dumps(res, ensure_ascii=False, indent=1, default=float)[:12000])


if __name__ == "__main__":
    import h009_escape_pressure as _mod  # キャッシュ(pickle)のクラスを __main__ でなくモジュール名で保存するため

    _mod.main(sys.argv[1:])
