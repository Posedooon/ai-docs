"""H009c 逃げ圧力の作り直し(reports/phase45_h009c_escape_pressure_rework_design.md v2、6章を優先)。読み取りのみ・ネットワークなし。
Issue: Posedooon/ai-docs #9。

- 逃げ依存度の候補(固定): qa = 連続の超過(人気の比率 − 着順の比率)の、最初の通過位置に対する傾きの母集団との差
  / qb = 好走のうち逃げた割合 − 依存なしの期待 / qc = 好走のうち 3 番手以内の割合 − 依存なしの期待。
- 選び方: Dev の行で、奇数・偶数番目の過去走で作った値を、その半分の p・走数・好走の数に回帰した残差どうしの相関(生の Pearson)が
  一番高いもの(corr(q, p) > 0.5 の候補は除く)。0.2 未満なら探索で終了。
- 主: P2' = B_cur + H009(p だけ)vs B_cur + H009c(q を入れた版)。P3(T3 の係数)は P2' が通ったときだけ 5%。
- Dev では本物の3着内で増分を計算しない(counts は信頼性と、作り直した3着内での検出力だけ)。判定は 2025 で1回だけ(ユーザーの確認の後)。

使い方:
  python scripts/h009c_escape_rework.py --counts   候補の信頼性・選択・定数・検出力(全基準を同時に満たす確率)
  python scripts/h009c_escape_rework.py --judge    2025 で1回だけ(学習 2021〜2024 → 評価 2025)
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

import h009_escape_pressure as hp  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
from fade_check import materialize  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
SIM_TRAIN = ("2021-01-01", "2023-12-31")
SIM_EVAL = ("2024-01-01", "2024-12-31")
JUDGE_TRAIN = ("2021-01-01", "2024-12-31")
JUDGE_EVAL = ("2025-01-01", "2025-12-31")
EB_END = "2021-12-31"
SD_YEAR = ("2021-01-01", "2021-12-31")
OUT_DIR = ROOT / "reports" / "phase45_logs"
CACHE_DIR = ROOT / "data" / "cache"
CANDS = ("qa", "qb", "qc")
GOOD = 0.3
DEFAULT_C = {"qa": 0.5, "qb": 2.0, "qc": 2.0}
REL_MIN = 0.2
CORR_P_MAX = 0.5
POWER_MIN = 0.5
ALL_MIN = 0.3
N_NULL = 200
N_INJECT = 100
N_PILOT = 20


# ---- 部品(テストあり) -------------------------------------------------------------
def avg_ranks(values) -> np.ndarray:
    """小さい値ほど上位の順位(1 始まり)。同じ値は平均の順位。"""
    v = np.asarray(values, float)
    order = np.argsort(v, kind="stable")
    r = np.empty(len(v))
    r[order] = np.arange(1, len(v) + 1)
    for x in np.unique(v):
        idx = np.where(v == x)[0]
        r[idx] = r[idx].mean()
    return r


def ratio(rank: float, n: int) -> float:
    return (rank - 1) / (n - 1) if n > 1 else 0.0


def pos_class(pos: int) -> int:
    return 0 if pos == 1 else (1 if pos <= 3 else 2)


def qb_parts(runs, rates, front: bool) -> tuple[float, float, int] | None:
    """(観測の割合, 依存なしの期待, 好走の数)。runs: [(…, good, cls)]、rates: 通過位置の区分ごとの好走率(前の日まで)。"""
    good = [r for r in runs if r[5]]
    g = len(good)
    if g == 0:
        return None
    sel = (lambda c: c <= 1) if front else (lambda c: c == 0)
    obs = sum(1 for r in good if sel(r[6])) / g
    n_c = [sum(1 for r in runs if r[6] == c) for c in range(3)]
    tot = sum(n * rt for n, rt in zip(n_c, rates))
    num = sum(n * rt for c, (n, rt) in enumerate(zip(n_c, rates)) if sel(c))
    exp = num / tot if tot > 0 else 0.0
    return obs, exp, g


def qa_parts(runs, min_runs: int = 3) -> tuple[float, float] | None:
    """(傾き, Σ(x−x̄)²)。e2 = 人気の比率 − 着順の比率 の、最初の通過位置 x に対する傾き。"""
    if len(runs) < min_runs:
        return None
    x = np.array([r[1] for r in runs])
    e = np.array([r[4] for r in runs])
    sxx = float(((x - x.mean()) ** 2).sum())
    if sxx < 1e-9:
        return None
    return float(((x - x.mean()) * (e - e.mean())).sum() / sxx), sxx


def q_value(cand: str, parts, C: dict, b_pop: float) -> float:
    if parts is None:
        return 0.0
    if cand == "qa":
        b, sxx = parts
        return (b_pop - b) * sxx / (sxx + C["qa"])
    obs, exp, g = parts
    return (obs - exp) * g / (g + C[cand])


class EscapeState2:
    """過去走(前の日まで)。runs の要素: (日付, x, 逃げた, e(0/1 − 期待)または None, e2(人気の比率 − 着順の比率), 好走, 区分)。"""

    def __init__(self):
        self.runs: dict[str, list[tuple]] = defaultdict(list)
        self.n_runs = 0
        self.n_led = 0
        self.full: dict[str, list[float]] = {}
        self.g_sxx = 0.0
        self.g_sxe = 0.0
        self.cls = [[0, 0], [0, 0], [0, 0]]  # 区分 → [走数, 好走]

    def p0(self) -> float:
        return self.n_led / self.n_runs if self.n_runs else 0.07

    def b_pop(self) -> float:
        return self.g_sxe / self.g_sxx if self.g_sxx > 1e-9 else 0.0

    def rates(self) -> list[float]:
        return [g / n if n else 0.3 for n, g in self.cls]

    def window(self, hid: str, date: str) -> list[tuple]:
        d0 = _date.fromisoformat(date).toordinal()
        rs = [r for r in self.runs.get(hid, ()) if r[0] < date and d0 - _date.fromisoformat(r[0]).toordinal() <= hp.WINDOW_DAYS]
        return rs[-hp.MAX_RUNS:]

    def _part(self, rs) -> dict:
        n, led = len(rs), sum(1 for r in rs if r[2])
        rates = self.rates()
        return {"n": n, "p_raw": led / n if n else 0.0, "g": sum(1 for r in rs if r[5]),
                "qa": qa_parts(rs, 2), "qb": qb_parts(rs, rates, False), "qc": qb_parts(rs, rates, True)}

    def horse(self, hid: str, date: str) -> dict:
        rs = self.window(hid, date)
        n, led = len(rs), sum(1 for r in rs if r[2])
        rates = self.rates()
        f_all = 1.0 if (n >= 3 and led == n) else 0.0
        return {"p": (led + hp.A_PRIOR * self.p0()) / (n + hp.A_PRIOR), "n_runs": n, "hist2": n >= 2, "F_all": f_all,
                "b_pop": self.b_pop(), "qa": None if f_all else qa_parts(rs), "qb": qb_parts(rs, rates, False),
                "qc": qb_parts(rs, rates, True), "odd": self._part(rs[0::2]), "even": self._part(rs[1::2])}

    def update_day(self, recs: list[tuple]) -> None:
        """recs: [(馬, 日付, x, 逃げた, e, e2, 好走, 区分)]。"""
        for hid, d, x, led, e, e2, good, c in recs:
            self.runs[hid].append((d, x, led, e, e2, good, c))
            self.n_runs += 1
            self.n_led += int(led)
            self.cls[c][0] += 1
            self.cls[c][1] += int(good)
            s = self.full.get(hid, [0, 0.0, 0.0, 0.0, 0.0])
            oxx, oxe = hp.EscapeState._contrib(s)
            s = [s[0] + 1, s[1] + x, s[2] + e2, s[3] + x * x, s[4] + x * e2]
            self.full[hid] = s
            nxx, nxe = hp.EscapeState._contrib(s)
            self.g_sxx += nxx - oxx
            self.g_sxe += nxe - oxe


def escape_recs(loaded, meta, mk) -> list[tuple]:
    recs = []
    for rid, race, entries, keys in loaded:
        d, tr, sf, dist, dr, cond, name = meta[rid]
        if m2.is_jump_race(cond) or sf not in ("芝", "ダート") or hp.straight_race(tr, sf, dist, dr):
            continue
        run = [(k, e) for k, e in zip(keys, entries) if e.get("win_odds")]
        n = len(run)
        if n < 2:
            continue
        pr = avg_ranks([e["win_odds"] for _, e in run])
        fr = avg_ranks([e.get("finish_position") or 999 for _, e in run])  # 中止・失格は最下位
        m = mk.get(rid, {})
        for i, (k, e) in enumerate(run):
            if e.get("finish_position") is None or not e.get("horse_id"):
                continue
            fp = ml.first_pos(e.get("passing_order"))
            if fp is None:
                continue
            x = min(1.0, max(0.0, (fp[0] - 1) / (n - 1)))
            ex = m.get(k)
            ev = (float(e["finish_position"] <= 3) - ex[0]) if ex else None
            fin_r = ratio(fr[i], n)
            recs.append((k, d, x, fp[0] == 1, ev, ratio(pr[i], n) - fin_r, fin_r <= GOOD, pos_class(fp[0])))
    return recs


def eb_constants(runs_by_horse: dict, b_pop: float, rates: list[float]) -> dict:
    """2020〜2021 の過去走で縮小の定数を経験ベイズで(τ² ≤ 0 なら設計の値)。"""
    out = {}
    bs, vs, res = [], [], []
    for rs in runs_by_horse.values():
        rs = [r for r in rs if r[0] <= EB_END]
        pa = qa_parts(rs, 5)
        if pa is None or pa[1] < 0.05:
            continue
        x = np.array([r[1] for r in rs])
        e = np.array([r[4] for r in rs])
        b, sxx = pa
        resid = e - e.mean() - b * (x - x.mean())
        res.append(float((resid ** 2).sum() / max(1, len(rs) - 2)))
        bs.append(b)
        vs.append(sxx)
    if len(bs) >= 30:
        s2 = float(np.mean(res))
        tau2 = float(np.var(np.array(bs) - b_pop) - np.mean(s2 / np.array(vs)))
        out["qa"] = {"c": s2 / tau2 if tau2 > 0 else DEFAULT_C["qa"], "tau2": tau2, "horses": len(bs), "sigma2": s2}
    else:
        out["qa"] = {"c": DEFAULT_C["qa"], "tau2": None, "horses": len(bs)}
    for cand, front in (("qb", False), ("qc", True)):
        devs, bv, ex = [], [], []
        for rs in runs_by_horse.values():
            rs = [r for r in rs if r[0] <= EB_END]
            pt = qb_parts(rs, rates, front)
            if pt is None or pt[2] < 3:
                continue
            obs, e, g = pt
            devs.append(obs - e)
            bv.append(e * (1 - e) / g)
            ex.append(e * (1 - e))
        if len(devs) >= 30:
            tau2 = float(np.var(devs) - np.mean(bv))
            out[cand] = {"c": float(np.mean(ex)) / tau2 if tau2 > 0 else DEFAULT_C[cand], "tau2": tau2, "horses": len(devs)}
        else:
            out[cand] = {"c": DEFAULT_C[cand], "tau2": None, "horses": len(devs)}
    for k in out:
        if out[k].get("tau2") is not None and out[k]["tau2"] <= 0:
            out[k]["note"] = "本当のばらつきを確認できない(τ² ≤ 0)→ 設計の値"
    return out


def resid_corr(a, b, Za, Zb) -> float | None:
    """a を Za(定数つき)に、b を Zb に回帰した残差どうしの Pearson。"""
    if len(a) < 30:
        return None
    Xa = np.column_stack([np.ones(len(a)), Za])
    Xb = np.column_stack([np.ones(len(b)), Zb])
    ra = a - Xa @ np.linalg.lstsq(Xa, a, rcond=None)[0]
    rb = b - Xb @ np.linalg.lstsq(Xb, b, rcond=None)[0]
    if ra.std() < 1e-12 or rb.std() < 1e-12:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


# ---- データを作る -------------------------------------------------------------------
def build(end: str, refresh: bool = False):
    """(2021 以降のレース, 2020〜2021 の過去走で決めた定数)。"""
    if end > hp.LAST_ALLOWED:
        raise RuntimeError("2026 は読まない(v3 の最終の検証の期間)")
    cache = CACHE_DIR / f"phase45_rows_{end}.pkl"
    if cache.exists() and not refresh:
        return pickle.loads(cache.read_bytes())
    conn = materialize(end=end)
    hr = ha.load_races(conn, end=end)
    ha.market(hr, fit_period=hp.DEV, fixed=json.loads(hp.P37.read_text(encoding="utf-8"))["market"])
    mk = {r.race_id: {x.horse_id: (x.exp3, x.q) for x in r.runners} for r in hr}
    meta = {rid: (d, tr, sf, dist, dr, cond, name) for rid, d, tr, sf, dist, dr, cond, name in conn.execute(
        "SELECT race_id, date, track_code, surface, distance_m, direction, conditions, race_name FROM races")}
    score_a1 = HorseRaceAdvisor().score
    hist = m2.HorseHistoryV2()
    esc = EscapeState2()
    dated = m2._races_by_date(conn)
    start = _date.fromisoformat(dated[0][0])
    out, consts = [], None
    for d, race_ids in dated:
        if consts is None and d > EB_END:
            consts = eb_constants(esc.runs, esc.b_pop(), esc.rates())
        loaded = []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
        in_window = (_date.fromisoformat(d) - start).days >= m2.WARMUP_DAYS
        for rid, race, all_entries, all_keys in loaded:
            if d < hp.DEV[0] or not in_window:
                continue
            rr = hp._make_row(rid, d, race, all_entries, all_keys, meta, mk, hist, esc, score_a1)
            if rr is not None:
                out.append(rr)
        hist.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
        esc.update_day(escape_recs(loaded, meta, mk))
    res = (out, consts)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(res))
    return res


# ---- 特徴 ---------------------------------------------------------------------------
def q_raw(h: dict, cand: str, C: dict) -> float:
    return q_value(cand, h[cand], C, h["b_pop"])


def q_scale(races, cand, C) -> float:
    v = [q_raw(h, cand, C) for r in races if SD_YEAR[0] <= r.date <= SD_YEAR[1] for h in r.esc if h[cand] is not None]
    return float(np.std(v)) if len(v) > 1 else 1.0


def derive(r, cand: str | None, C: dict | None, s_d: float = 1.0) -> dict:
    """cand = None は H009(p だけ、m = p)。"""
    p = np.array([h["p"] for h in r.esc])
    if cand is None:
        q = np.zeros(len(p))
        fa = np.zeros(len(p))
    else:
        q = np.clip(np.array([q_raw(h, cand, C) for h in r.esc]) / s_d, -hp.Q_CLIP, hp.Q_CLIP)
        fa = np.array([h["F_all"] for h in r.esc]) if cand == "qa" else np.zeros(len(p))
    m, ep, ep_race = hp.race_pressure(p, q, cand is not None)
    c = np.array([(p >= hp.C_THRESH).sum() - (pi >= hp.C_THRESH) for pi in p], dtype=float)
    pos = r.pos3 - 0.5
    return {"p": p, "q": q, "F_all": fa, "EP": ep, "EP_race": ep_race, "m": m, "T1": ep * p, "T2": ep * pos,
            "T3": ep * p * q, "pq": p * q, "EPq": ep * q, "C": c, "C_p": c * p, "C_pos": c * pos}


def model_X(r, dp: dict, dq: dict, kind: str, cand: str | None) -> np.ndarray:
    cols = [hp.mkt_cols(r), r.X]
    if kind == "Hp":
        cols.append(np.column_stack([dp["p"], dp["T1"], dp["T2"]]))
    elif kind == "Hq":
        names = ["p", "q", "T1", "T2", "T3"] + (["F_all"] if cand == "qa" else [])
        cols.append(np.column_stack([dq[n] for n in names]))
    elif kind == "C":
        cols.append(np.column_stack([dp[n] for n in hp.C_NAMES]))
    return np.hstack(cols)


def period(races, p):
    return [r for r in races if p[0] <= r.date <= p[1]]


def _write(name, obj):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


# ---- 信頼性(--counts) --------------------------------------------------------------
def reliability(races, C) -> dict:
    rows = [h for r in period(races, DEV) for h in r.esc]
    out = {}
    for cand in CANDS:
        a, b, Za, Zb, qf, pf = [], [], [], [], [], []
        for h in rows:
            o, e = h["odd"], h["even"]
            if o[cand] is None or e[cand] is None:
                continue
            a.append(q_value(cand, o[cand], C, h["b_pop"]))
            b.append(q_value(cand, e[cand], C, h["b_pop"]))
            Za.append([o["p_raw"], o["n"], o["g"]])
            Zb.append([e["p_raw"], e["n"], e["g"]])
        for h in rows:
            if h[cand] is not None:
                qf.append(q_raw(h, cand, C))
                pf.append(h["p"])
        a, b = np.array(a), np.array(b)
        r_raw = float(np.corrcoef(a, b)[0, 1]) if len(a) > 30 and a.std() > 0 and b.std() > 0 else None
        r_res = resid_corr(a, b, np.array(Za), np.array(Zb)) if len(a) > 30 else None
        cp = float(np.corrcoef(qf, pf)[0, 1]) if len(qf) > 30 else None
        out[cand] = {"pairs": int(len(a)), "r_raw": r_raw,
                     "r_raw_spearman_brown": (2 * r_raw / (1 + r_raw)) if r_raw is not None and r_raw > -1 else None,
                     "r_resid(判定)": r_res, "corr_q_p": cp, "rows_with_value": int(len(qf))}
    elig = {c: v for c, v in out.items() if v["r_resid(判定)"] is not None and (v["corr_q_p"] is None or abs(v["corr_q_p"]) <= CORR_P_MAX)}
    pick = max(elig, key=lambda c: elig[c]["r_resid(判定)"]) if elig else None
    return {"candidates": out, "selected": pick, "selected_rel": elig[pick]["r_resid(判定)"] if pick else None}


# ---- 検出力 -------------------------------------------------------------------------
def power_sims(races, cand, C, rel) -> dict:
    tr, ev = period(races, SIM_TRAIN), period(races, SIM_EVAL)
    allr = tr + ev
    s_d = q_scale(races, cand, C)
    dp = {r.race_id: derive(r, None, None) for r in allr}
    dq = {r.race_id: derive(r, cand, C, s_d) for r in allr}
    X = {k: [model_X(r, dp[r.race_id], dq[r.race_id], k, cand) for r in allr] for k in ("Hp", "Hq", "C")}
    ntr = len(tr)
    base = hp.fit_cl(hp.stack(tr, X["Hp"][:ntr]))
    S = np.concatenate([hp.scores(base, x) for x in X["Hp"]])
    sizes = np.array([len(r.keys) for r in allr])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    race_of = np.repeat(np.arange(len(allr)), sizes)
    # 潜在の真の q: 観測した q との相関が √rel(rel は p を除いた折半の信頼性)
    rng0 = np.random.default_rng(12345)
    zq = np.concatenate([dq[r.race_id]["q"] for r in allr])
    zq = (zq - zq.mean()) / (zq.std() or 1.0)
    rr = max(min(rel, 1.0), 0.0)
    qstar = math.sqrt(rr) * zq + math.sqrt(1 - rr) * rng0.normal(size=len(zq))
    ep = np.concatenate([dp[r.race_id]["EP"] for r in allr])
    pp = np.concatenate([dp[r.race_id]["p"] for r in allr])
    t3s = ep * pp * qstar
    z3 = (t3s - t3s.mean()) / (t3s.std() or 1.0)
    # P3 の行列(評価年だけ、観測した q。固定なので逆行列を使い回す)
    deciles = np.quantile(np.concatenate([r.exp3 for r in allr]), np.linspace(0.1, 0.9, 9))
    X3, n3 = hp.p3_design(ev, [dq[r.race_id] for r in ev], deciles, True)
    X3, n3 = hp.standardize_cols(X3, 1 + len(deciles) + 6, n3)
    j3 = n3.index("T3")
    inv3 = np.linalg.inv(X3.T @ X3 + np.eye(X3.shape[1]) * 1e-8)
    b3, nb3 = hp.day_blocks([r.date for r in ev for _ in r.keys])
    exp_ev = np.concatenate([r.exp3 for r in ev])
    # 合わせ込み用: 真の T3 の列での係数(全行)
    Xs, ns = hp.p3_design(allr, [dq[r.race_id] for r in allr], deciles, True)
    Xs, ns = hp.standardize_cols(Xs, 1 + len(deciles) + 6, ns)
    Xs[:, ns.index("T3")] = z3
    invs = np.linalg.inv(Xs.T @ Xs + np.eye(Xs.shape[1]) * 1e-8)
    bs_, nbs_ = hp.day_blocks([r.date for r in allr for _ in r.keys])
    exp_all = np.concatenate([r.exp3 for r in allr])
    bev, nbev = hp.day_blocks([r.date for r in ev])
    w = {"Hp": base["coef"]}
    for k in ("Hq", "C"):
        w[k] = np.concatenate([base["coef"][:len(base["coef"]) - 3], np.zeros(X[k][0].shape[1] - len(base["coef"]) + 3)])
    mstd = {k: (np.vstack(X[k][:ntr]).mean(0), np.vstack(X[k][:ntr]).std(0)) for k in X}

    def one(rng, dl, calib_only=False):
        fin = hp.sample_top3(S + dl * z3, race_of, starts, rng)
        if calib_only:
            y = np.concatenate(hp.top3_from_finishes(allr, fin)) - exp_all
            c, _ = hp.cluster_se(Xs, y, bs_, nbs_, ns.index("T3"), invs)
            return c * 100
        ftr, fev = fin[:ntr], fin[ntr:]
        ms = {k: hp.fit_cl(hp.stack(tr, X[k][:ntr], ftr), w0=w[k], mean=mstd[k][0], std=mstd[k][1]) for k in X}
        ys = hp.top3_from_finishes(ev, fev)
        ps = {k: hp.top3_probs(ms[k], X[k][ntr:]) for k in X}
        ll = {k: np.array([hp.binary_ll(p, y).sum() for p, y in zip(ps[k], ys)]) for k in X}
        den = np.array([len(y) for y in ys], float)
        g, se = hp._quick_se(ll["Hp"] - ll["Hq"], den, bev, nbev)
        gc, _ = hp._quick_se(ll["C"] - ll["Hq"], den, bev, nbev)
        p2 = g - 1.96 * se > 0
        yv = np.concatenate(ys)
        c, cse = hp.cluster_se(X3, yv - exp_ev, b3, nb3, j3, inv3)
        p3 = bool(c < 0 and abs(c / cse) > 1.96) if cse > 0 else False
        pHp, pHq = np.concatenate(ps["Hp"]), np.concatenate(ps["Hq"])
        dpv = pHq - pHp
        hi, lo = dpv >= np.quantile(dpv, 0.9), dpv <= np.quantile(dpv, 0.1)
        ok2 = True
        tails = []
        for sel in (hi, lo):
            md, real = dpv[sel].mean(), (yv[sel] - pHp[sel]).mean()
            tails.append(md)
            ok2 &= bool(abs(md) >= 0.01 and real * np.sign(md) >= 0.5 * abs(md))
        ok3 = abs(1 - hp.calib_slope(pHq, yv)) - abs(1 - hp.calib_slope(pHp, yv)) <= 0.05
        ok5 = g > 0 and gc > 0
        return g * 1000, se * 1000, float(p2), float(p3), float(ok2), float(ok3), float(ok5), \
            float(p2 and p3 and ok2 and ok3 and ok5), tails[0] * 100, tails[1] * 100

    def many(rng, dl, n, label, **kw):
        res = []
        for i in range(n):
            res.append(one(rng, dl, **kw))
            if (i + 1) % 10 == 0:
                print(f"[sim] {label} {i + 1}/{n}", file=sys.stderr, flush=True)
        return np.array(res)

    rng = np.random.default_rng(0)
    null = many(rng, 0.0, N_NULL, "null")
    c0 = many(rng, -0.1, N_PILOT, "pilot", calib_only=True).mean() - many(rng, 0.0, N_PILOT, "pilot0", calib_only=True).mean()
    d1 = -0.1 * (-1.0) / c0 if abs(c0) > 1e-6 else -0.1
    out = {"selected": cand, "s_d_2021": s_d, "rel_used": rel, "pilot_c0_pt": float(c0), "delta_1pt": float(d1),
           "null_P2_gain_mean_x1000": float(null[:, 0].mean()), "null_P2_gain_sd_x1000": float(null[:, 0].std()),
           "P2_mde_x1000": float(2.8 * null[:, 0].std()), "null_P2_false_pass": float(null[:, 2].mean()),
           "null_all_pass": float(null[:, 7].mean())}
    for nm, scale in (("0.5pt", 0.5), ("1pt", 1.0)):
        inj = many(rng, d1 * scale, N_INJECT, f"inject{nm}")
        out[f"inject_{nm}"] = {"P2_power": float(inj[:, 2].mean()), "P3_power": float(inj[:, 3].mean()),
                               "crit2_rate": float(inj[:, 4].mean()), "crit3_rate": float(inj[:, 5].mean()),
                               "crit5_rate": float(inj[:, 6].mean()), "all_pass": float(inj[:, 7].mean()),
                               "P2_gain_mean_x1000": float(inj[:, 0].mean()),
                               "dp_tail_up_pt": [float(x) for x in np.quantile(inj[:, 8], [0.1, 0.5, 0.9])],
                               "dp_tail_down_pt": [float(x) for x in np.quantile(inj[:, 9], [0.1, 0.5, 0.9])]}
    return out


def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(1回だけ)")
    races, C_info = build(DEV[1])
    C = {k: v["c"] for k, v in C_info.items()}
    rel = reliability(races, C)
    out = {"commit": ml.git_head(), "races_dev": len(period(races, DEV)), "constants": C_info, "reliability": rel}
    if rel["selected"] is None or rel["selected_rel"] < REL_MIN:
        out["status"] = "探索で終了(3つの候補とも、p を除いた折半の信頼性が 0.2 未満、または p との相関が 0.5 超)"
        _write("counts.json", out)
        return out
    out["power"] = power_sims(races, rel["selected"], C, rel["selected_rel"])
    pw = out["power"]["inject_1pt"]
    if pw["P2_power"] < POWER_MIN:
        out["status"] = "探索で終了(1pt/SD の効果で P2' の検出力が 50% 未満)"
    elif pw["all_pass"] < ALL_MIN:
        out["status"] = "探索で終了(1pt/SD の効果で採用の基準を全部同時に満たす確率が 30% 未満)"
    else:
        out["status"] = "2025 で判定できる(ユーザーの確認の後に --judge)"
    out["power_note"] = "80% 未満は判定不能になり得る" if pw["P2_power"] < 0.8 else None
    _write("counts.json", out)
    return out


def main(argv):
    if "--counts" in argv:
        res = run_counts()
    elif "--build" in argv:
        rs, C = build(DEV[1], refresh=True)
        res = {"races": len(rs), "constants": C}
    elif "--judge" in argv:
        raise RuntimeError("--judge は counts の判定とユーザーの確認の後に実装する")
    else:
        print(__doc__)
        return
    print(json.dumps(res, ensure_ascii=False, indent=1, default=float)[:15000])


if __name__ == "__main__":
    import h009c_escape_rework as _mod  # キャッシュのクラスをモジュール名で保存するため

    _mod.main(sys.argv[1:])
