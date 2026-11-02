"""phase108 H077: 長距離ほど騎手の重みが増すか(Stage 1 探索、設計 reports/phase108_long_distance_jockey_design.md)。

--counts: 距離帯 × 芝ダ × 年のレース数・頭数・騎手数だけ(着順・オッズは見ない)。
--run: Q1・Q2・感度を 1 回だけ(run_started.json か run.json があれば止まる)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import NormalDist

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import db_window as dw  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
LOAD = ("2020-01-01", "2024-12-31")  # 2020 は jc_all の k の推定と過去走だけ
LAST_ALLOWED = "2024-12-31"  # 2025 は使い切り、2026-01〜09 は取り置き(読まない)
SHORT_MAX, LONG_MIN = 1400, 2200
LONG_MIN_S1 = 2400           # 感度 s1
MIN_RUNNERS = 5
MIN_RACES_MAIN = 300         # 未満のセルは記述だけ(設計 2 章)
EVAL_YEARS = ("2022", "2023", "2024")  # 拡大窓(2021 は学習だけ)
M_X1000 = 0.083              # H036 の M_A を流用(ユーザーの決定 2026-10-25)
N_BOOT = 10_000
N_BOOT_Q2 = 1_000
P_CLIP = (1e-6, 1 - 1e-6)
OUT_DIR = ROOT / "reports" / "phase108_logs"


class StopError(RuntimeError):
    pass


def band(dist: int | None) -> str | None:
    if not dist:
        return None
    return "短" if dist <= SHORT_MAX else "長" if dist >= LONG_MIN else "中"


def target(surface: str | None, conditions: str | None, race_name: str | None, n_runners: int) -> bool:
    """H036 の build と同じ除外(障害・新馬・芝ダ以外・5 頭未満)。"""
    if m2.is_jump_race(conditions) or m2.is_debut_race(conditions) or "新馬" in (race_name or ""):
        return False
    return surface in ("芝", "ダート") and n_runners >= MIN_RUNNERS


def run_counts(conn) -> dict:
    meta = {rid: (d, sf, dist, conds, name) for rid, d, sf, dist, conds, name in conn.execute(
        "SELECT race_id, date, surface, distance_m, conditions, race_name FROM races")}
    ent = defaultdict(list)
    for rid, j, fin, odds in conn.execute("SELECT race_id, jockey_id, finish_position, win_odds FROM entries"):
        if fin is not None or odds is not None:  # split_runners と同じ: 取消・除外を落とす
            ent[rid].append(j)
    cell = defaultdict(lambda: {"races": 0, "runners": 0, "jockeys": set()})
    s1, s3 = defaultdict(int), defaultdict(int)
    for rid, (d, sf, dist, conds, name) in meta.items():
        if not (DEV[0] <= d <= DEV[1]):
            continue
        js = ent.get(rid, [])
        b = band(dist)
        if b is None or not target(sf, conds, name, len(js)):
            continue
        for key in ((sf, b, d[:4]), (sf, b, "計")):
            c = cell[key]
            c["races"] += 1
            c["runners"] += len(js)
            c["jockeys"].update(j for j in js if j)
        if dist >= LONG_MIN_S1:
            s1[sf] += 1
        if 10 <= len(js) <= 16:
            s3[f"{sf}|{b}"] += 1
    out = {"period": DEV, "bands": {"短": f"<= {SHORT_MAX}", "中": f"{SHORT_MAX + 1}-{LONG_MIN - 1}", "長": f">= {LONG_MIN}"},
           "cells": {f"{sf}|{b}|{y}": {"races": c["races"], "runners": c["runners"], "jockeys": len(c["jockeys"])}
                     for (sf, b, y), c in sorted(cell.items())},
           "s1_long_ge_2400_races": dict(s1), "s3_10to16_races": dict(sorted(s3.items()))}
    out["main_cells"] = {k: v["races"] >= MIN_RACES_MAIN for k, v in out["cells"].items() if k.endswith("|計")}
    return out


# ---- 条件付きロジット(レースを行、馬を列に詰めた配列) ---------------------------------------
def pad(races: list[dict], feats: tuple[str, ...]) -> dict:
    """races の各要素: n・y(勝ち 1)・logq と feats の配列。返り値は (R, H) と (R, H, K) の配列。"""
    R, H, K = len(races), max(r["n"] for r in races), len(feats)
    X, off, y = np.zeros((R, H, K)), np.zeros((R, H)), np.zeros((R, H))
    mask = np.zeros((R, H), bool)
    for i, r in enumerate(races):
        n = r["n"]
        mask[i, :n] = True
        y[i, :n] = r["y"]
        off[i, :n] = r["logq"]
        for k, f in enumerate(feats):
            X[i, :n, k] = r[f]
    return {"X": X, "off": off, "y": y, "mask": mask}


def softmax(eta: np.ndarray, mask: np.ndarray) -> np.ndarray:
    e = np.where(mask, eta, -np.inf)
    e = np.exp(e - e.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


def fit_clogit(P: dict, use_offset: bool, w: np.ndarray | None = None, iters: int = 50) -> dict:
    """勝ち馬の条件付きロジットの係数(ニュートン法)。w はレースの重み(ブートストラップ)。"""
    X, mask, y = P["X"], P["mask"], P["y"]
    off = P["off"] if use_offset else np.zeros_like(P["off"])
    w = np.ones(len(X)) if w is None else w
    K = X.shape[2]
    b = np.zeros(K)
    for _ in range(iters):
        p = softmax(off + X @ b, mask)
        xbar = np.einsum("rh,rhk->rk", p, X)
        g = np.einsum("r,rhk->k", w, (y - p)[:, :, None] * X)
        Hm = np.einsum("r,rh,rhk,rhl->kl", w, p, X, X) - np.einsum("r,rk,rl->kl", w, xbar, xbar)
        step = np.linalg.solve(Hm + 1e-9 * np.eye(K), g)
        b = b + step
        if np.max(np.abs(step)) < 1e-10:
            break
    cov = np.linalg.inv(Hm + 1e-9 * np.eye(K))
    ok = bool(np.all(np.isfinite(b)) and np.max(np.abs(step)) < 1e-6)
    return {"b": b, "se": np.sqrt(np.diag(cov)), "cov": cov, "converged": ok}


def predict(P: dict, b: np.ndarray, use_offset: bool) -> np.ndarray:
    off = P["off"] if use_offset else np.zeros_like(P["off"])
    return softmax(off + P["X"] @ b, P["mask"])


def binary_ll(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    p = np.clip(p, *P_CLIP)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


# ---- 区間 ------------------------------------------------------------------------------------
def boot_D(rows_l: list[tuple], rows_s: list[tuple], n_boot: int = N_BOOT, seed: int = 0) -> dict:
    """rows: (日, 値)。同じ日のブロックから長と短を同時に取り直して D = 平均_長 − 平均_短。"""
    days = sorted({d for d, _ in rows_l} | {d for d, _ in rows_s})
    pos = {d: i for i, d in enumerate(days)}
    nb = len(days)

    def sums(rows):
        idx = np.array([pos[d] for d, _ in rows])
        v = np.array([x for _, x in rows], float)
        return np.bincount(idx, weights=v, minlength=nb), np.bincount(idx, minlength=nb).astype(float)

    sl, cl = sums(rows_l)
    ss, cs = sums(rows_s)
    rng = np.random.default_rng(seed)
    stats = np.empty(n_boot)
    done = 0
    while done < n_boot:
        k = min(1000, n_boot - done)
        c = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=k).astype(float)
        stats[done:done + k] = (c @ sl) / (c @ cl) - (c @ ss) / (c @ cs)
        done += k
    est = sl.sum() / cl.sum() - ss.sum() / cs.sum()
    return {"est": float(est), "ci95": [float(np.quantile(stats, 0.025)), float(np.quantile(stats, 0.975))],
            "se_boot": float(stats.std(ddof=1)), "n_long": int(cl.sum()), "n_short": int(cs.sum()), "days": nb}


def power_fwd(se_dev: float, years_dev: int = len(EVAL_YEARS), years_fwd: float = 1.0, M: float = M_X1000) -> dict:
    """効果量 = M(設計 2 章)、SE_fwd = SE_dev × √(年数の比)、片側 0.025。"""
    se = se_dev * math.sqrt(years_dev / years_fwd)
    return {"effect": M, "se_fwd": se, "years_fwd": years_fwd, "power": NormalDist().cdf(M / se - 1.96)}


def priority(D: dict, years: dict, s1: float, s3: float, power: float, M: float = M_X1000) -> str:
    """設計 3 章の順番(上から最初に当たった物)。"""
    est, (lo, hi) = D["est"], D["ci95"]
    if est <= 0 or hi < M:
        return "P-低"
    neg = sum(1 for v in years.values() if v < 0)
    if neg >= 2 or s1 < 0 or s3 < 0:
        return "P-不安定"
    pos_ = sum(1 for v in years.values() if v > 0)
    if lo > 0 and pos_ >= 2 and s1 > 0 and s3 > 0 and power >= 0.5:
        return "P-有望"
    return "P-待機"


# ---- データ ----------------------------------------------------------------------------------
def collect(conn) -> tuple[list[dict], dict]:
    """開発 2021〜2024 の対象のレース(中央の平地、障害・新馬なし、5 頭以上、勝ち馬 1 頭)。値はすべて前の日まで。"""
    import h010_jockey_condition as hj
    import h036_jockey_market_excess as h36
    import horse_aptitude as ha

    info = Counter()
    hr = ha.load_races(conn, end=LAST_ALLOWED)
    ha.market(hr, fit_period=hj.DEV, fixed=h36._p37())
    conds = {rid: c for rid, c in conn.execute("SELECT race_id, conditions FROM races")}
    target = {r.race_id: r for r in hr if DEV[0] <= r.date <= DEV[1] and not m2.is_jump_race(conds.get(r.race_id))}
    jc = h36.build(conn, "h036", collect_a=True)["jc_a"]["main"]
    hist, figm = m2.HorseHistoryV2(), {}
    for d, race_ids in m2._races_by_date(conn):
        loaded = []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((race, entries, keys))
            if rid in target:
                runners, _ = m2.split_runners(entries)
                rkeys = [e.get("horse_id") or str(e.get("horse_number")) for e in runners]
                feats = hist.features_for_race(race, runners, rkeys)
                figm[rid] = {k: (f["fig_mean3"], f["fig_missing"]) for k, f in zip(rkeys, feats)}
        hist.update_day(loaded)
    races = []
    for rid, r in target.items():
        wins = [x for x in r.runners if x.finish == 1]
        b = band(r.distance)
        if len(wins) != 1 or b is None:
            info["skip_win_not_1" if len(wins) != 1 else "skip_no_dist"] += 1
            continue
        fm = figm.get(rid, {})
        jv, fv, mv = [], [], []
        for x in r.runners:
            j = jc.get((rid, x.horse_id))
            info["jc_missing"] += j is None
            jv.append(0.0 if j is None else j)
            f = fm.get(x.horse_id)
            info["fig_key_missing"] += f is None
            fv.append(f[0] if f else 0.0)
            mv.append(f[1] if f else 1.0)
        races.append({"race_id": rid, "date": r.date, "year": r.date[:4], "surface": r.surface, "dist": r.distance,
                      "band": b, "n": len(r.runners), "y": np.array([1.0 if x.finish == 1 else 0.0 for x in r.runners]),
                      "logq": np.log(np.array([x.q for x in r.runners])), "jc": np.array(jv),
                      "fig": np.array(fv), "fig_missing": np.array(mv)})
    info["races"] = len(races)
    return races, dict(info)


def standardize(races: list[dict]) -> dict:
    """z は開発 2021〜2024 の対象の全馬で 1 回だけ(距離帯の中では標準化しない)。fig は fig_missing = 0 の馬だけで。"""
    jc = np.concatenate([r["jc"] for r in races])
    fg = np.concatenate([r["fig"][r["fig_missing"] == 0] for r in races])
    s = {"jc": (float(jc.mean()), float(jc.std())), "fig": (float(fg.mean()), float(fg.std()))}
    for r in races:
        r["z_j"] = (r["jc"] - s["jc"][0]) / s["jc"][1]
        r["z_fig"] = np.where(r["fig_missing"] == 0, (r["fig"] - s["fig"][0]) / s["fig"][1], 0.0)
    return s


# ---- Q1 ---------------------------------------------------------------------------------------
def q1_cell(races: list[dict], sel) -> dict:
    """拡大窓: 評価の年 Y は Y より前の年(2021〜)で β を推定。返り値は馬ごとの (日, 年, レース, 頭数, Δ×1000)。"""
    out, betas = [], {}
    for Y in EVAL_YEARS:
        tr = [r for r in races if sel(r) and r["year"] < Y]
        ev = [r for r in races if sel(r) and r["year"] == Y]
        if not tr or not ev:
            continue
        fit = fit_clogit(pad(tr, ("z_j",)), use_offset=True)
        betas[Y] = {"beta": float(fit["b"][0]), "se": float(fit["se"][0]), "train_races": len(tr), "eval_races": len(ev)}
        P = pad(ev, ("z_j",))
        p0 = softmax(P["off"], P["mask"])
        p1 = predict(P, fit["b"], use_offset=True)
        d = (binary_ll(p0, P["y"]) - binary_ll(p1, P["y"])) * 1000
        for i, r in enumerate(ev):
            for h in range(r["n"]):
                out.append((r["date"], Y, r["race_id"], r["n"], float(d[i, h])))
    return {"rows": out, "betas": betas}


def mean_of(rows: list[tuple]) -> float | None:
    return float(np.mean([x[4] for x in rows])) if rows else None


def per_race(rows: list[tuple]) -> list[tuple]:
    """s4: レースの平均を 1 行に(1 レースあたりで正規化)。"""
    g = defaultdict(list)
    for dt, _y, rid, _n, v in rows:
        g[(dt, rid)].append(v)
    return [(dt, float(np.mean(v))) for (dt, _rid), v in g.items()]


def run_q1(races: list[dict]) -> dict:
    cells = {}
    for sf in ("芝", "ダート", "計"):
        for b in ("短", "中", "長"):
            cells[f"{sf}|{b}"] = q1_cell(races, lambda r, sf=sf, b=b: (sf == "計" or r["surface"] == sf) and r["band"] == b)
    cells["芝|長2400"] = q1_cell(races, lambda r: r["surface"] == "芝" and r["dist"] >= LONG_MIN_S1)
    L, S = cells["芝|長"]["rows"], cells["芝|短"]["rows"]
    two = lambda rows: [(x[0], x[4]) for x in rows]  # noqa: E731
    D = boot_D(two(L), two(S))
    years = {Y: mean_of([x for x in L if x[1] == Y]) - mean_of([x for x in S if x[1] == Y]) for Y in EVAL_YEARS}
    s1 = boot_D(two(cells["芝|長2400"]["rows"]), two(S))
    hs = lambda rows: [x for x in rows if 10 <= x[3] <= 16]  # noqa: E731
    s3 = boot_D(two(hs(L)), two(hs(S)))
    s4 = boot_D(per_race(L), per_race(S))
    pw = power_fwd(D["se_boot"])
    desc = {}
    for sf in ("ダート", "計"):
        a, c = cells[f"{sf}|長"]["rows"], cells[f"{sf}|短"]["rows"]
        desc[sf] = boot_D(two(a), two(c)) if a and c else None
    return {"D_main": D, "years": years, "s1_ge2400": s1, "s3_10to16": s3, "s4_per_race": s4, "power_fwd_1y": pw,
            "priority": priority(D, years, s1["est"], s3["est"], pw["power"]),
            "delta_by_cell": {k: {"mean_x1000": mean_of(v["rows"]), "n": len(v["rows"]), "betas": v["betas"]}
                              for k, v in cells.items()},
            "desc_D": desc}


# ---- Q2(記述) -----------------------------------------------------------------------------
def run_q2(races: list[dict], seed: int = 0) -> dict:
    feats = ("z_j", "z_fig", "fig_missing")
    out = {}
    sel = {f"{sf}|{b}": [r for r in races if r["surface"] == sf and r["band"] == b] for sf in ("芝", "ダート")
           for b in ("短", "中", "長")}
    for k, rs in sel.items():
        if len(rs) < 30:
            out[k] = None
            continue
        f = fit_clogit(pad(rs, feats), use_offset=False)
        out[k] = {"races": len(rs), "beta": dict(zip(feats, f["b"].tolist())), "se": dict(zip(feats, f["se"].tolist())),
                  "R": float(f["b"][0] / f["b"][1])}
    Pl, Ps = pad(sel["芝|長"], feats), pad(sel["芝|短"], feats)
    days = sorted({r["date"] for r in sel["芝|長"] + sel["芝|短"]})
    pos = {d: i for i, d in enumerate(days)}
    il = np.array([pos[r["date"]] for r in sel["芝|長"]])
    is_ = np.array([pos[r["date"]] for r in sel["芝|短"]])
    rng = np.random.default_rng(seed)
    stats = []
    for _ in range(N_BOOT_Q2):
        c = rng.multinomial(len(days), np.full(len(days), 1.0 / len(days))).astype(float)
        bl = fit_clogit(Pl, False, c[il], iters=25)["b"]
        bs = fit_clogit(Ps, False, c[is_], iters=25)["b"]
        stats.append(bl[0] / bl[1] - bs[0] / bs[1])
    stats = np.array(stats)
    out["R_diff_turf_long_minus_short"] = {"est": out["芝|長"]["R"] - out["芝|短"]["R"],
                                           "ci95": [float(np.quantile(stats, 0.025)), float(np.quantile(stats, 0.975))],
                                           "n_boot": N_BOOT_Q2}
    return out


# ---- Q2b(設計 8 章: 市場を使わない騎手の予測の寄与) -----------------------------------------
K_JS = 200.0
FIG_FEATS = tuple(m2.FIG_FEATURES)  # fig_last・fig_best3・fig_mean3・fig_missing


class JSState:
    """js = (W − E) / (N + K)。E = 各騎乗の 1/出走頭数 の和。日の終わりにだけ足す。"""

    def __init__(self, k: float = K_JS):
        self.k, self.s = k, {}

    def value(self, j: str) -> float:
        n, w, e = self.s.get(j, (0, 0.0, 0.0))
        return (w - e) / (n + self.k) if n else 0.0

    def update_day(self, rides: list[tuple[str, float, float]]) -> None:
        for j, win, exp in rides:
            n, w, e = self.s.get(j, (0, 0.0, 0.0))
            self.s[j] = (n + 1, w + win, e + exp)


def collect_q2b(conn) -> tuple[list[dict], dict]:
    """Q1 と同じ対象のレースに、js(前の日まで)と FIG_FEATURES(前の日まで)を付ける。オッズは対象の選び方にだけ使う。"""
    import horse_aptitude as ha

    info = Counter()
    hr = ha.load_races(conn, end=LAST_ALLOWED)
    conds = {rid: c for rid, c in conn.execute("SELECT race_id, conditions FROM races")}
    target = {r.race_id: r for r in hr if DEV[0] <= r.date <= DEV[1] and not m2.is_jump_race(conds.get(r.race_id))}
    jid_of = {(rid, hid): j for rid, hid, j in conn.execute("SELECT race_id, horse_id, jockey_id FROM entries")}
    hist, js, feat = m2.HorseHistoryV2(), JSState(), {}
    for d, race_ids in m2._races_by_date(conn):
        loaded, rides = [], []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((race, entries, keys))
            runners, _ = m2.split_runners(entries)
            if rid in target:
                rkeys = [e.get("horse_id") or str(e.get("horse_number")) for e in runners]
                fs = hist.features_for_race(race, runners, rkeys)
                feat[rid] = {k: ([f[x] for x in FIG_FEATS], js.value(str(jid_of.get((rid, e.get("horse_id"))) or "")))
                             for k, f, e in zip(rkeys, fs, runners)}
            if m2.is_jump_race(race.get("conditions")) or race.get("surface") not in ("芝", "ダート") or not runners:
                continue
            for e in runners:
                j = str(jid_of.get((rid, e.get("horse_id"))) or "")
                if j:
                    rides.append((j, 1.0 if e.get("finish_position") == 1 else 0.0, 1.0 / len(runners)))
        hist.update_day(loaded)
        js.update_day(rides)
    races = []
    for rid, r in target.items():
        wins = [x for x in r.runners if x.finish == 1]
        b = band(r.distance)
        if len(wins) != 1 or b is None:
            info["skip_win_not_1" if len(wins) != 1 else "skip_no_dist"] += 1
            continue
        fm = feat.get(rid, {})
        rows = []
        for x in r.runners:
            v = fm.get(x.horse_id)
            info["key_missing"] += v is None
            rows.append(v if v else ([0.0, 0.0, 0.0, 1.0], 0.0))
        F = np.array([v[0] for v in rows])
        rec = {"race_id": rid, "date": r.date, "year": r.date[:4], "surface": r.surface, "dist": r.distance, "band": b,
               "n": len(r.runners), "y": np.array([1.0 if x.finish == 1 else 0.0 for x in r.runners]),
               "logq": np.zeros(len(r.runners)), "js": np.array([v[1] for v in rows])}
        for i, name in enumerate(FIG_FEATS):
            rec[name] = F[:, i]
        races.append(rec)
    info["races"] = len(races)
    return races, dict(info)


def standardize_q2b(races: list[dict]) -> dict:
    """z は開発 2021〜2024 の対象の全馬で 1 回だけ。fig は fig_missing = 0 の馬だけで、無い馬は 0。"""
    js = np.concatenate([r["js"] for r in races])
    s = {"js": (float(js.mean()), float(js.std()))}
    for name in FIG_FEATS[:3]:
        v = np.concatenate([r[name][r["fig_missing"] == 0] for r in races])
        s[name] = (float(v.mean()), float(v.std()))
    for r in races:
        r["z_js"] = (r["js"] - s["js"][0]) / s["js"][1]
        for name in FIG_FEATS[:3]:
            r["z_" + name] = np.where(r["fig_missing"] == 0, (r[name] - s[name][0]) / s[name][1], 0.0)
    return s


Q2B_H = ("z_fig_last", "z_fig_best3", "z_fig_mean3", "fig_missing")
Q2B_HJ = Q2B_H + ("z_js",)


def q2b_cell(races: list[dict], sel) -> dict:
    """拡大窓。返り値は馬ごとの (日, 年, レース, 頭数, Δ×1000)、Δ = LL_H − LL_HJ。"""
    out, fits = [], {}
    for Y in EVAL_YEARS:
        tr = [r for r in races if sel(r) and r["year"] < Y]
        ev = [r for r in races if sel(r) and r["year"] == Y]
        if not tr or not ev:
            continue
        fh = fit_clogit(pad(tr, Q2B_H), use_offset=False)
        fj = fit_clogit(pad(tr, Q2B_HJ), use_offset=False)
        fits[Y] = {"beta_js": float(fj["b"][-1]), "se_js": float(fj["se"][-1]), "train_races": len(tr), "eval_races": len(ev),
                   "converged": fh["converged"] and fj["converged"]}
        p0 = predict(pad(ev, Q2B_H), fh["b"], use_offset=False)
        PJ = pad(ev, Q2B_HJ)
        p1 = predict(PJ, fj["b"], use_offset=False)
        d = (binary_ll(p0, PJ["y"]) - binary_ll(p1, PJ["y"])) * 1000
        for i, r in enumerate(ev):
            for h in range(r["n"]):
                out.append((r["date"], Y, r["race_id"], r["n"], float(d[i, h])))
    return {"rows": out, "fits": fits}


MIN_COMPONENT_RACES = 150  # 年・感度の片側の評価のレースがこれ未満なら判定に使わない(設計 8.6)
Q1_RACES, Q1_RACE_SHA = 12091, "327cc1ab"  # Q1 の run.json と同じ対象(設計 8.6)


def verdict_q2b(D: dict, years: dict, s1: float | None, s3: float | None, converged: bool = True) -> str:
    """設計 8.4 の順番(上から最初に当たった物)。years・s1・s3 の None は件数不足で判定に使わない物。"""
    if not converged:
        return "判定できない(収束せず)"
    lo, hi = D["ci95"]
    if hi < 0:
        return "逆の向き"
    if lo <= 0:
        return "差を確認できない"
    if sum(1 for v in years.values() if v is not None and v < 0) >= 2 or (s1 is not None and s1 < 0) \
            or (s3 is not None and s3 < 0):
        return "長距離で大きい(不安定)"
    return "長距離で大きい"


def _races_in(rows: list[tuple]) -> int:
    return len({x[2] for x in rows})


def run_q2b_analysis(races: list[dict]) -> dict:
    cells = {}
    for sf in ("芝", "ダート", "計"):
        for b in ("短", "中", "長"):
            cells[f"{sf}|{b}"] = q2b_cell(races, lambda r, sf=sf, b=b: (sf == "計" or r["surface"] == sf) and r["band"] == b)
    cells["芝|長2400"] = q2b_cell(races, lambda r: r["surface"] == "芝" and r["dist"] >= LONG_MIN_S1)
    L, S = cells["芝|長"]["rows"], cells["芝|短"]["rows"]
    two = lambda rows: [(x[0], x[4]) for x in rows]  # noqa: E731
    assert min(x[0] for x in L + S) >= "2022-01-01" and max(x[0] for x in L + S) <= LAST_ALLOWED
    D = boot_D(two(L), two(S))
    years, use = {}, {}
    for Y in EVAL_YEARS:
        ly, sy = [x for x in L if x[1] == Y], [x for x in S if x[1] == Y]
        use[f"year_{Y}"] = min(_races_in(ly), _races_in(sy))
        years[Y] = mean_of(ly) - mean_of(sy) if use[f"year_{Y}"] >= MIN_COMPONENT_RACES else None
    L24 = cells["芝|長2400"]["rows"]
    s1 = boot_D(two(L24), two(S))
    hs = lambda rows: [x for x in rows if 10 <= x[3] <= 16]  # noqa: E731
    s3 = boot_D(two(hs(L)), two(hs(S)))
    s4 = boot_D(per_race(L), per_race(S))
    use["s1"] = min(_races_in(L24), _races_in(S))
    use["s3"] = min(_races_in(hs(L)), _races_in(hs(S)))
    conv = all(f["converged"] for k in ("芝|長", "芝|短", "芝|長2400") for f in cells[k]["fits"].values())
    by_cell = {}
    for k, v in cells.items():
        rows = v["rows"]
        if rows:
            dd = defaultdict(list)
            for x in rows:
                dd[x[0]].append(x[4])
            idx = {d: i for i, d in enumerate(sorted(dd))}
            arr = np.array([x[4] for x in rows])
            from h036_jockey_market_excess import boot_mean
            by_cell[k] = {**boot_mean(arr, np.array([idx[x[0]] for x in rows]), len(idx)), "fits": v["fits"]}
    desc = {}
    for sf in ("ダート", "計"):
        a, c = cells[f"{sf}|長"]["rows"], cells[f"{sf}|短"]["rows"]
        desc[sf] = boot_D(two(a), two(c)) if a and c else None
    return {"D2_main": D, "years": years, "s1_ge2400": s1, "s3_10to16": s3, "s4_per_race": s4,
            "component_races": use, "converged": conv,
            "verdict": verdict_q2b(D, years, s1["est"] if use["s1"] >= MIN_COMPONENT_RACES else None,
                                   s3["est"] if use["s3"] >= MIN_COMPONENT_RACES else None, conv),
            "delta_by_cell": by_cell, "desc_D2": desc}


def run_q2b_once() -> dict:
    import m003_group_compare as mg
    if not (OUT_DIR / "run.json").exists():
        raise StopError("Q1 の run.json が無い")
    if (OUT_DIR / "run_q2b.json").exists() or (OUT_DIR / "run_q2b_started.json").exists():
        raise StopError("Q2b は 1 回だけ(run_q2b.json か run_q2b_started.json がある)")
    bad = mg.freeze_mismatches()
    if bad:
        raise StopError(f"凍結のハッシュが合わない: {bad}")
    if any(w in f for f in FIG_FEATS for w in ("odds", "pop", "market")):
        raise StopError("馬の力の特徴に市場の列がある")
    head = mg.git_head()
    (OUT_DIR / "run_q2b_started.json").write_text(json.dumps({"started_at": mg.now_iso(), "commit": head}), encoding="utf-8")
    out = {"started_at": mg.now_iso(), "commit": head, "K_js": K_JS, "code_sha256": {Path(__file__).name: _sha(Path(__file__).resolve())}}
    conn = dw.load_window(*LOAD)
    races, info = collect_q2b(conn)
    conn.close()
    out["max_date_read"] = max(r["date"] for r in races)
    if out["max_date_read"] > LAST_ALLOWED:
        raise StopError("2025 以降を読んだ")
    out["input_race_ids_sha256"] = hashlib.sha256("\n".join(sorted(r["race_id"] for r in races)).encode()).hexdigest()
    if len(races) != Q1_RACES or not out["input_race_ids_sha256"].startswith(Q1_RACE_SHA):
        raise StopError(f"Q1 と対象が違う: {len(races)} R、{out['input_race_ids_sha256'][:8]}")
    out["load_info"] = info
    out["standardize"] = standardize_q2b(races)
    out["q2b"] = run_q2b_analysis(races)
    out["freeze_mismatch_after"] = mg.freeze_mismatches()
    out["finished_at"] = mg.now_iso()
    out["note"] = "市場を使わない記述(設計 8 章)。市場の過小評価とは結論しない。採用は決めない。"
    (OUT_DIR / "run_q2b.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


# ---- 実行 -------------------------------------------------------------------------------------
def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run_once() -> dict:
    import m003_group_compare as mg
    if not (OUT_DIR / "counts.json").exists():
        raise StopError("counts.json が無い(--counts の後に行う)")
    if (OUT_DIR / "run.json").exists() or (OUT_DIR / "run_started.json").exists():
        raise StopError("run は 1 回だけ(run.json か run_started.json がある)")
    bad = mg.freeze_mismatches()
    if bad:
        raise StopError(f"凍結のハッシュが合わない: {bad}")
    head = mg.git_head()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "run_started.json").write_text(json.dumps({"started_at": mg.now_iso(), "commit": head}), encoding="utf-8")
    out = {"started_at": mg.now_iso(), "commit": head, "M_x1000": M_X1000,
           "code_sha256": {p.name: _sha(p) for p in (Path(__file__).resolve(), ROOT / "scripts" / "h036_jockey_market_excess.py")}}
    conn = dw.load_window(*LOAD)
    races, info = collect(conn)
    conn.close()
    out["max_date_read"] = max(r["date"] for r in races)
    if out["max_date_read"] > LAST_ALLOWED:
        raise StopError("2025 以降を読んだ")
    out["input_race_ids_sha256"] = hashlib.sha256("\n".join(sorted(r["race_id"] for r in races)).encode()).hexdigest()
    out["load_info"] = info
    out["standardize"] = standardize(races)
    out["q1"] = run_q1(races)
    out["q2"] = run_q2(races)
    out["freeze_mismatch_after"] = mg.freeze_mismatches()
    out["finished_at"] = mg.now_iso()
    out["note"] = "優先度は市場の残差としての騎手の効果の距離差についての案(ユーザーの確認で確定)。Q2 は記述だけ。"
    (OUT_DIR / "run.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--counts", action="store_true")
    g.add_argument("--run", action="store_true")
    g.add_argument("--run-q2b", action="store_true")
    a = ap.parse_args(argv)
    assert DEV[1] <= LAST_ALLOWED and LOAD[1] <= LAST_ALLOWED
    if a.run_q2b:
        q = run_q2b_once()["q2b"]
        print("D2(芝 長−短)", q["D2_main"], "years", q["years"])
        print("s1", q["s1_ge2400"]["est"], "s3", q["s3_10to16"]["est"], "s4", q["s4_per_race"]["est"], "verdict", q["verdict"])
        return 0
    if a.run:
        out = run_once()
        q = out["q1"]
        print("D(芝 長−短)", q["D_main"], "years", q["years"])
        print("s1", q["s1_ge2400"]["est"], "s3", q["s3_10to16"]["est"], "s4", q["s4_per_race"]["est"])
        print("power", q["power_fwd_1y"], "priority", q["priority"])
        print("Q2", out["q2"]["R_diff_turf_long_minus_short"])
        return 0
    conn = dw.load_window(DEV[0], DEV[1])
    out = run_counts(conn)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "counts.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in out["cells"].items():
        if k.endswith("|計"):
            print(k, v)
    print("s1 (>=2400m):", out["s1_long_ge_2400_races"])
    print("s3 (10-16頭):", out["s3_10to16_races"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
