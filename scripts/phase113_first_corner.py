"""phase113 最初のコーナーまでの距離・頭数と、隣の組の超過(reports/phase113_first_corner_design.md、H084・H085、探索)。

読み取りのみ・ネットワークなし。距離の推定は config/first_corner_est.json(成績を読む前に固定、commit 94e025d)。
組は phase92 の作り(Harville の 2 頭とも 3着内の確率、間隔 1 と 5 以上)。主 = [短い区分の 隣 − far] − [長い区分の 隣 − far]、
層 = 期待の 5 帯 × 組の位置(内・中・外)。主の区間は「場 × 芝ダ × 距離(× 内外)」のクラスターの復元抽出。
区分: 短 m < 境目1、中 境目1 ≤ m < 境目2、長 m ≥ 境目2(境目は json の tertile_edges_m)。
使い方: python scripts/phase113_first_corner.py --counts | --run(--run は 1 回だけ)
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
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
import phase99_adjacent_proximity as p99  # noqa: E402
import phase113_first_corner_table as fct  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402

EST = ROOT / "config" / "first_corner_est.json"
EST_SHA = "460b421e9b21"
OUT = ROOT / "reports" / "phase113_logs" / "explore.json"
COUNTS = ROOT / "reports" / "phase113_logs" / "counts.json"
N_BOOT = 5_000
LIMITS = {"jra": p87.JRA_PERIOD[1], "nar": p86.PERIOD[1]}
OVERALL = {"jra": 0.0034, "nar": 0.0061}  # phase92 の主(帯でそろえた 隣 − far)。検出力の止めの基準
HEADS = {"jra": (12, 15), "nar": (9, 11)}  # 頭数の区分: ≤a・a+1〜b・b+1 以上
REG_I = {"内": 0, "中": 1, "外": 2}


# ---- 計算(テストあり) ----------------------------------------------------------------------
def dist_class(m: float, edges) -> str:
    return "短" if m < edges[0] else ("中" if m < edges[1] else "長")


def head_class(n: int, region: str) -> str:
    a, b = HEADS[region]
    return f"≤{a}" if n <= a else (f"{a + 1}〜{b}" if n <= b else f"{b + 1}以上")


def stratum(x: dict, edges) -> int:
    return int(np.searchsorted(edges, x["exp"])) * 3 + REG_I[x["region"]]


S = 15


def cluster_arrays(rows, groups: list[str], gkey: str, edges) -> tuple[list[str], np.ndarray]:
    """クラスター(コースの組) × [群ごとに 隣の数・隣の超過の和・far の数・far の超過の和 を層ごと]。"""
    cl = sorted({x["cluster"] for x in rows})
    ci = {c: i for i, c in enumerate(cl)}
    gi = {g: i for i, g in enumerate(groups)}
    arr = np.zeros((len(cl), len(groups) * 4 * S))
    for x in rows:
        g = gi.get(x[gkey])
        if g is None or x["gap"] not in (1, "far"):
            continue
        k = 0 if x["gap"] == 1 else 1
        s = stratum(x, edges)
        arr[ci[x["cluster"]], g * 4 * S + (2 * k) * S + s] += 1
        arr[ci[x["cluster"]], g * 4 * S + (2 * k + 1) * S + s] += x["obs"] - x["exp"]
    return cl, arr


def matched_stat(t: np.ndarray, g: int) -> np.ndarray:
    """層でそろえた 隣 − far(隣の組の層の構成で重みづけ、far の無い層は外す)。t は (標本, 列)。"""
    t = np.atleast_2d(t)[:, g * 4 * S:(g + 1) * 4 * S]
    an, av, fn, fv = (t[:, j * S:(j + 1) * S] for j in range(4))
    ok = (an > 0) & (fn > 0)
    w = np.where(ok, an, 0) / np.maximum(np.where(ok, an, 0).sum(1, keepdims=True), 1)
    return (w * (av / np.maximum(an, 1) - fv / np.maximum(fn, 1))).sum(1)


def cluster_boot(arr: np.ndarray, rng, n_boot: int = N_BOOT) -> np.ndarray:
    """クラスターの復元抽出の和(n_boot × 列)。"""
    n = arr.shape[0]
    idx = rng.integers(0, n, size=(n_boot, n))
    return np.stack([arr[i].sum(0) for i in idx])


def did_cluster(rows, edges, rng, n_boot: int = N_BOOT) -> dict:
    """主: 短 − 長 の差の差(クラスターの区間)と、区分ごとの 隣 − far。"""
    groups = ["長", "中", "短"]
    cl, arr = cluster_arrays(rows, groups, "dist_class", edges)
    tot = arr.sum(0)
    bs = cluster_boot(arr, rng, n_boot)
    out = {"n_clusters": {g: len({x["cluster"] for x in rows if x["dist_class"] == g}) for g in groups}, "by_class": {}}
    for i, g in enumerate(groups):
        v = matched_stat(bs, i)
        out["by_class"][g] = {"diff": float(matched_stat(tot, i)[0]), "ci95_cluster": [float(np.quantile(v, q)) for q in (0.025, 0.975)]}
    d = matched_stat(bs, 2) - matched_stat(bs, 0)
    out["did_short_minus_long"] = {"diff": float(matched_stat(tot, 2)[0] - matched_stat(tot, 0)[0]),
                                   "ci95_cluster": [float(np.quantile(d, q)) for q in (0.025, 0.975)]}
    return out


def point_did(rows, edges) -> float | None:
    _cl, arr = cluster_arrays(rows, ["長", "短"], "dist_class", edges)
    tot = arr.sum(0)
    if not (tot[:S].sum() and tot[4 * S:5 * S].sum()):
        return None
    return float(matched_stat(tot, 1)[0] - matched_stat(tot, 0)[0])


def point_matched(rows, edges) -> float | None:
    _cl, arr = cluster_arrays([dict(x, _g=0) for x in rows], [0], "_g", edges)
    tot = arr.sum(0)
    return float(matched_stat(tot, 0)[0]) if tot[:S].sum() and tot[2 * S:3 * S].sum() else None


# ---- 作る ---------------------------------------------------------------------------------
def rows_for(races, period, pred, keymap: dict, table: dict, edges_m, region: str) -> list[dict]:
    out = []
    for r in races:
        if not (period[0] <= r.date <= period[1]) or len(r.runners) < 5:
            continue
        k = keymap.get(r.race_id)
        e = table.get(k) if k else None
        if e is None or e.get("m") is None:
            continue
        top = {x.number for x in r.runners if x.finish is not None and x.finish <= 3}
        if len(top) != 3:
            continue
        rs = sorted(r.runners, key=lambda x: x.number)
        m = p92.pair_top3_prob(np.array([x.q for x in rs]))
        ids = [x.horse_id for x in rs]
        f = p86.race_formation([pred.get((r.race_id, h)) if pred.get((r.race_id, h)) is not None else 1.0 for h in ids],
                               [pred.get((r.race_id, h)) is not None for h in ids], ids)
        n = len(rs)
        base = {"date": r.date, "cluster": k, "track": k.split("|")[1], "m": e["m"], "main": bool(e.get("main")),
                "method": e.get("method"), "segment": e.get("segment"), "dist_class": dist_class(e["m"], edges_m),
                "heads": head_class(n, region)}
        for i in range(n):
            for j in range(i + 1, n):
                d = j - i
                gap = 1 if d == 1 else ("far" if d >= p92.FAR else None)
                if gap is None:
                    continue
                out.append({**base, "gap": gap, "obs": float(rs[i].number in top and rs[j].number in top), "exp": float(m[i, j]),
                            "region": p92.region(i, j, n), "form": p92.form_class(f[ids[i]]["grp"], f[ids[j]]["grp"])})
    return out


def load(region: str, keymap, table, edges_m):
    if region == "jra":
        conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
        days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
        pred = p87.formation_pred(days, *p87.JRA_PERIOD)
        period = p87.JRA_PERIOD
    else:
        conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
        ha.market(races, fit_period=le.NAR_FIT)
        days = nf.load_nar(conn, until=p86.UNTIL)
        ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
        pred = p87.formation_pred_nar(days, ids)
        period = p86.PERIOD
    return rows_for(races, period, pred, keymap, table, edges_m, region), (max(days) if days else None)


def counts(rows) -> dict:
    c = Counter((str(x["gap"]), x["dist_class"], "main" if x["main"] else "sub") for x in rows if x["gap"] in (1, "far"))
    races = defaultdict(set)
    for x in rows:
        races[(x["dist_class"], x["main"])].add((x["cluster"], x["date"]))
    return {"pairs": {"|".join(k): v for k, v in sorted(c.items())},
            "clusters_main": {g: len({x["cluster"] for x in rows if x["main"] and x["dist_class"] == g}) for g in ("短", "中", "長")},
            "heads": dict(Counter(x["heads"] for x in rows if x["gap"] == 1))}


def summarize(rows, region: str) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    pe = p92.band_edges(rows)
    main = [x for x in rows if x["main"]]
    sel = lambda rs, g, c: [x for x in rs if x["gap"] == g and x["dist_class"] == c]  # noqa: E731
    groups = [(sel(main, 1, "長"), sel(main, "far", "長")), (sel(main, 1, "短"), sel(main, "far", "短"))]
    hw = p99.approx_halfwidth(groups)
    out = {"pair_edges": [float(v) for v in pe], "approx_halfwidth": hw, "overall_ref": OVERALL[region]}
    if hw is None or hw > OVERALL[region]:
        out["主"] = "検出力が足りない(計算しない)"
    else:
        out["主"] = did_cluster(main, pe, rng())
        strata = lambda x: stratum(x, pe)  # noqa: E731
        out["主_開催日ブロック(参考)"] = p99.matched_k(groups, strata, rng(), N_BOOT).get("did")
    out["by_region(内中外)"] = {g: point_did([x for x in main if x["region"] == g], pe) for g in ("内", "中", "外")}
    out["by_year"] = {y: point_did([x for x in main if x["date"][:4] == y], pe) for y in sorted({x["date"][:4] for x in main})}
    out["leave_one_track_out"] = {t: point_did([x for x in main if x["track"] != t], pe) for t in sorted({x["track"] for x in main})}
    out["方法b を全部外した版"] = point_did([x for x in main if x["method"] != "b"], pe)
    out["主から外した組も入れた版"] = point_did(rows, pe)
    out["by_heads"] = {h: point_matched([x for x in rows if x["heads"] == h], pe) for h in sorted({x["heads"] for x in rows})}
    out["dist_x_heads"] = {f"{c}|{h}": point_matched([x for x in main if x["dist_class"] == c and x["heads"] == h], pe)
                           for c in ("短", "中", "長") for h in sorted({x["heads"] for x in rows})}
    out["by_segment"] = {s: point_matched([x for x in rows if x["segment"] == s], pe) for s in sorted({str(x["segment"]) for x in rows})}
    out["dist_x_form"] = {f"{c}|{fm}": point_matched([x for x in main if x["dist_class"] == c and x["form"] == fm], pe)
                          for c in ("短", "中", "長") for fm in ("2頭とも前", "その他", "2頭とも後")}
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    if hashlib.sha256(EST.read_bytes()).hexdigest()[:12] != EST_SHA:
        raise SystemExit("first_corner_est.json が固定の版と違う")
    t0 = time.time()
    est = json.loads(EST.read_text(encoding="utf-8"))
    keymap = {r["race_id"]: fct.key_str(r["key"]) for r in fct.race_keys() if r["key"] is not None}
    res, cnt, loaded = {}, {}, {}
    for region in ("jra", "nar"):
        rows, fmax = load(region, keymap, est["table"], est["tertile_edges_m"][region])
        loaded[region] = {"max": max(x["date"] for x in rows), "formation_max": fmax}
        if max(loaded[region]["max"], fmax or "") > LIMITS[region]:
            raise SystemExit(f"期間の外を読んだ: {loaded}")
        cnt[region] = counts(rows)
        if not counts_only:
            res[region] = summarize(rows, region)
    if counts_only:
        out = {"commit": ml.git_head(), "loaded": loaded, "counts": cnt}
        COUNTS.parent.mkdir(parents=True, exist_ok=True)
        COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        return out
    out = {"commit": ml.git_head(), "est_sha": EST_SHA, "loaded": loaded, "counts": cnt,
           "results": {"jra(H084)": res["jra"], "nar(H085)": res["nar"]},
           "note": "探索(α なし)。超過は割合(0.01 = 1pt)。主の区間はコースの組のクラスターの復元抽出。距離は図からの推定"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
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
