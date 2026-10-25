"""phase112 前の馬の単独の補正と、隣の組の上振れ(reports/phase112_front_adjacent_design.md、H086・H087、探索)。

読み取りのみ・ネットワークなし。組は phase92 の作り(Harville の 2 頭とも 3着内の確率、間隔 1 と 5 以上)。
単独の補正: 馬ごとの Harville の 3着内 h の 5 帯 × 隊列の予想(前・中・後・なし)のセルで r = Σ実際 / Σh。
組の補正後の期待 = 組の確率 × r_i × r_j。主 = log M(前×前) − log M(中後×中後)、M = 帯でそろえた(隣の 実際/期待)÷(far の同じ比)。
使い方: python scripts/phase112_front_adjacent.py --counts | --run(--run は 1 回だけ)
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import phase92_adjacent_pairs as p92  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

OUT = ROOT / "reports" / "phase112_logs" / "explore.json"
COUNTS = ROOT / "reports" / "phase112_logs" / "counts.json"
N_BOOT = 5_000
N_HB = 5
FACTOR = 1.10  # phase93 の地方の倍率(config は読まずに値だけ。比べるための記述)
CLASSES = ("前×前", "前×中後", "中後×中後")
LIMITS = {"jra": p87.JRA_PERIOD[1], "nar": p86.PERIOD[1]}


# ---- 計算(テストあり) ----------------------------------------------------------------------
def horse_top3(m: np.ndarray) -> np.ndarray:
    """Harville の 3着内の確率(組の行列の行の和 ÷ 2。3着内の 3 頭の組では各馬が 2 組に入る)。"""
    return m.sum(1) / 2


def grp_key(g: str | None) -> str:
    return "なし" if g is None else g


def pair_class(gi: str | None, gj: str | None) -> str | None:
    if gi is None or gj is None:
        return None
    a, b = gi == "前", gj == "前"
    return "前×前" if a and b else ("前×中後" if a or b else "中後×中後")


def fit_r(horses: list[dict], edges: np.ndarray) -> dict[tuple[str, int], float]:
    """セル(区分, h の帯)ごとの r = Σ実際の3着内 ÷ Σh。"""
    s = defaultdict(lambda: [0.0, 0.0])
    for x in horses:
        k = (grp_key(x["grp"]), int(np.searchsorted(edges, x["h"])))
        s[k][0] += x["top3"]
        s[k][1] += x["h"]
    return {k: (v[0] / v[1] if v[1] > 0 else 1.0) for k, v in s.items()}


def adjacent_triples(t: np.ndarray, factor: float) -> np.ndarray:
    """phase93 の apply_adjacent と同じ形(t は馬番の順に並んだ 3着までの並びの確率)。"""
    n = t.shape[0]
    pos = np.arange(n)
    a = np.where(np.abs(pos[:, None] - pos[None, :]) == 1, factor, 1.0)
    u = t * a[:, :, None] * a[:, None, :] * a[None, :, :]
    s0, s1 = t.sum(axis=(1, 2)), u.sum(axis=(1, 2))
    return u * (s0 / np.where(s1 > 0, s1, 1.0))[:, None, None]


def harville_triples(q: np.ndarray) -> np.ndarray:
    a = q[:, None, None]
    b = q[None, :, None] / np.maximum(1 - q[:, None, None], 1e-9)
    c = q[None, None, :] / np.maximum(1 - q[:, None, None] - q[None, :, None], 1e-9)
    t = a * b * c
    idx = np.arange(len(q))
    t[idx, idx, :] = 0
    t[idx, :, idx] = 0
    t[:, idx, idx] = 0
    return t


def top3_from_triples(t: np.ndarray) -> np.ndarray:
    return t.sum(axis=(1, 2)) + t.sum(axis=(0, 2)) + t.sum(axis=(0, 1))


def class_factor_arr(pairs: list[dict], edges: np.ndarray, classes=CLASSES, exp_key: str = "exp_c"):
    """開催日 × [クラスごとに 隣の数・実際・期待、far の実際・期待 を帯ごと] の配列。"""
    nb = len(edges) + 1
    days = sorted({x["date"] for x in pairs})
    pos = {d: i for i, d in enumerate(days)}
    ci = {c: i for i, c in enumerate(classes)}
    arr = np.zeros((len(days), len(classes) * 5 * nb))
    for x in pairs:
        c = x["cls"]
        if c not in ci:
            continue
        b = int(np.searchsorted(edges, x["exp"]))
        base = ci[c] * 5 * nb
        if x["gap"] == 1:
            arr[pos[x["date"]], [base + b, base + nb + b, base + 2 * nb + b]] += (1, x["obs"], x[exp_key])
        elif x["gap"] == "far":
            arr[pos[x["date"]], [base + 3 * nb + b, base + 4 * nb + b]] += (x["obs"], x[exp_key])
    return arr, nb


def factors(t: np.ndarray, nb: int, n_cls: int) -> np.ndarray:
    """(標本, クラス) の M = Σ_b w_b (隣 実際/期待)/(far 実際/期待)、w = 隣の帯の構成。"""
    t = np.atleast_2d(t)
    out = np.zeros((t.shape[0], n_cls))
    for c in range(n_cls):
        n, ao, ae, fo, fe = (t[:, (c * 5 + j) * nb:(c * 5 + j + 1) * nb] for j in range(5))
        ratio = (ao / np.maximum(ae, 1e-12)) / np.maximum(fo / np.maximum(fe, 1e-12), 1e-12)
        w = n / np.maximum(n.sum(1, keepdims=True), 1)
        out[:, c] = (w * ratio).sum(1)
    return out


def abs_ratio(t: np.ndarray, nb: int, n_cls: int, far: bool = False) -> np.ndarray:
    """(標本, クラス) の 実際 ÷ 期待(帯でそろえない)。far = True は far の組。"""
    t = np.atleast_2d(t)
    j0 = 3 if far else 1
    out = np.zeros((t.shape[0], n_cls))
    for c in range(n_cls):
        o = t[:, (c * 5 + j0) * nb:(c * 5 + j0 + 1) * nb].sum(1)
        e = t[:, (c * 5 + j0 + 1) * nb:(c * 5 + j0 + 2) * nb].sum(1)
        out[:, c] = o / np.maximum(e, 1e-12)
    return out


# ---- 作る ---------------------------------------------------------------------------------
def rows(races, period, pred: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """(組の行, 馬の行, レースの行)。組は phase92 と同じ選び方(5 頭以上・3着内が 3 頭)。"""
    pairs, horses, rlist = [], [], []
    for r in races:
        if not (period[0] <= r.date <= period[1]) or len(r.runners) < 5:
            continue
        top = {x.number for x in r.runners if x.finish is not None and x.finish <= 3}
        if len(top) != 3:
            continue
        rs = sorted(r.runners, key=lambda x: x.number)
        q = np.array([x.q for x in rs])
        m = p92.pair_top3_prob(q)
        h = horse_top3(m)
        ids = [x.horse_id for x in rs]
        f = p86.race_formation([pred.get((r.race_id, i)) if pred.get((r.race_id, i)) is not None else 1.0 for i in ids],
                               [pred.get((r.race_id, i)) is not None for i in ids], ids)
        g = [f[i]["grp"] for i in ids]
        hi0 = len(horses)
        for k, x in enumerate(rs):
            horses.append({"date": r.date, "grp": g[k], "h": float(h[k]), "top3": float(x.number in top)})
        rlist.append({"date": r.date, "q": q, "grp": g, "top": [float(x.number in top) for x in rs], "h0": hi0})
        n = len(rs)
        for i in range(n):
            for j in range(i + 1, n):
                d = j - i
                gap = 1 if d == 1 else ("far" if d >= p92.FAR else None)
                if gap is None:
                    continue
                pairs.append({"date": r.date, "gap": gap, "obs": float(rs[i].number in top and rs[j].number in top),
                              "exp": float(m[i, j]), "hi": hi0 + i, "hj": hi0 + j, "cls": pair_class(g[i], g[j]),
                              "region": p92.region(i, j, n)})
    return pairs, horses, rlist


def load_jra():
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pred = p87.formation_pred(days, *p87.JRA_PERIOD)
    return rows(races, p87.JRA_PERIOD, pred), (max(days) if days else None)


def load_nar():
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    pred = p87.formation_pred_nar(days, ids)
    return rows(races, p86.PERIOD, pred), (max(days) if days else None)


def counts(pairs, horses) -> dict:
    out = {"horses": len(horses), "horses_by_grp": defaultdict(int), "pairs": defaultdict(int)}
    for x in horses:
        out["horses_by_grp"][grp_key(x["grp"])] += 1
    for x in pairs:
        out["pairs"][f"{x['gap']}|{x['cls']}"] += 1
    return {k: (dict(v) if isinstance(v, defaultdict) else v) for k, v in out.items()}


def summarize(pairs, horses, rlist, nar: bool) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    hedges = np.quantile([x["h"] for x in horses], np.linspace(0, 1, N_HB + 1)[1:-1])
    r = fit_r(horses, hedges)
    rh = np.array([r[(grp_key(x["grp"]), int(np.searchsorted(hedges, x["h"])))] for x in horses])
    for x in pairs:
        x["exp_c"] = x["exp"] * rh[x["hi"]] * rh[x["hj"]]
    edges = p92.band_edges(pairs)
    out = {"h_edges": [float(v) for v in hedges], "pair_edges": [float(v) for v in edges],
           "r_cells": {f"{k[0]}|{k[1]}": float(v) for k, v in sorted(r.items())}}
    nc = len(CLASSES)
    res = {}
    for key in ("exp_c", "exp"):
        arr, nb = class_factor_arr(pairs, edges, exp_key=key)
        tot = arr.sum(0)
        bs = bootstrap(arr, rng(), N_BOOT)
        fp, fb = factors(tot, nb, nc)[0], factors(bs, nb, nc)
        main_p = float(np.log(fp[0]) - np.log(fp[2]))
        main_b = np.log(fb[:, 0]) - np.log(fb[:, 2])
        ap, ab = abs_ratio(tot, nb, nc)[0], abs_ratio(bs, nb, nc)
        fap, fab = abs_ratio(tot, nb, nc, far=True)[0], abs_ratio(bs, nb, nc, far=True)
        res[key] = {"M": {c: {"point": float(fp[i]), "ci95": [float(np.quantile(fb[:, i], q)) for q in (0.025, 0.975)]}
                          for i, c in enumerate(CLASSES)},
                    "main_logM_FF_minus_MM": {"point": main_p, "ci95": [float(np.quantile(main_b, q)) for q in (0.025, 0.975)]},
                    "adjacent_obs_over_exp": {c: {"point": float(ap[i]), "ci95": [float(np.quantile(ab[:, i], q)) for q in (0.025, 0.975)]}
                                              for i, c in enumerate(CLASSES)},
                    "far_obs_over_exp(つじつま)": {c: {"point": float(fap[i]), "ci95": [float(np.quantile(fab[:, i], q)) for q in (0.025, 0.975)]}
                                                 for i, c in enumerate(CLASSES)},
                    "n_adjacent": {c: int(tot[(i * 5) * nb:(i * 5 + 1) * nb].sum()) for i, c in enumerate(CLASSES)}}
    out["主(補正後)"] = res["exp_c"]
    out["補正の前(phase93 と比べる)"] = res["exp"]
    by_year = {}
    for y in sorted({x["date"][:4] for x in pairs}):
        arr, nb = class_factor_arr([x for x in pairs if x["date"][:4] == y], edges)
        f = factors(arr.sum(0), nb, nc)[0]
        by_year[y] = float(np.log(f[0]) - np.log(f[2]))
    out["by_year_main"] = by_year
    by_reg = {}
    for g in ("内", "中", "外"):
        arr, nb = class_factor_arr([x for x in pairs if x["region"] == g], edges)
        f = factors(arr.sum(0), nb, nc)[0]
        by_reg[g] = float(np.log(f[0]) - np.log(f[2]))
    out["by_region_main"] = by_reg
    if nar:
        out["x1.10 の当て方の点検"] = adjacent_check(rlist)
    return out


def adjacent_check(rlist) -> dict:
    """Harville の並びに ×1.10 を当てたときの 3着内の確率の上がり方と、実際 − 補正前(区分ごと)。"""
    s = defaultdict(lambda: np.zeros(4))  # 数・補正前・補正後・実際
    for r in rlist:
        t = harville_triples(r["q"])
        b, a = top3_from_triples(t), top3_from_triples(adjacent_triples(t, FACTOR))
        for k, g in enumerate(r["grp"]):
            s[grp_key(g)] += (1, b[k], a[k], r["top"][k])
    return {g: {"n": int(v[0]), "harville": float(v[1] / v[0]), "after_x1.10": float(v[2] / v[0]),
                "actual": float(v[3] / v[0]), "shift": float((v[2] - v[1]) / v[0]), "actual_minus_harville": float((v[3] - v[1]) / v[0])}
            for g, v in sorted(s.items())}


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    (jp, jh, jr), jmax = load_jra()
    (np_, nh, nr), nmax = load_nar()
    loaded = {"jra_max": max(x["date"] for x in jp), "nar_max": max(x["date"] for x in np_), "jra_formation_max": jmax, "nar_formation_max": nmax}
    if max(loaded["jra_max"], jmax or "") > LIMITS["jra"] or max(loaded["nar_max"], nmax or "") > LIMITS["nar"]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    cnt = {"jra": counts(jp, jh), "nar": counts(np_, nh)}
    if counts_only:
        out = {"commit": ml.git_head(), "loaded": loaded, "counts": cnt}
        COUNTS.parent.mkdir(parents=True, exist_ok=True)
        COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        return out
    out = {"commit": ml.git_head(), "loaded": loaded, "counts": cnt,
           "results": {"nar(H086)": summarize(np_, nh, nr, True), "jra(H087)": summarize(jp, jh, jr, False)},
           "note": "探索(α なし)。M = 帯でそろえた(隣 実際/期待)÷(同じ区分の far の同じ比)。主 = log M(前×前) − log M(中後×中後)"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True)["counts"], ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
