"""phase98 隣の馬番がそろって来やすいのは当日の内外の偏りのせいか(reports/phase98_adjacent_bias_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし、H060・H061・H064 の結果を見た後の分解)。組・期待・帯・区間は phase92 と同じ。
- その日の偏り b_loo = 同じ日・場・芝ダの他のレース(自分を除く)の r − 普段の差 の和 /(数 + 2)(phase38 の部品)。
- H071(中央)・H072(地方): |b_loo| の下 1/3 のレース(偏りの小さい日)だけの「帯でそろえた 隣 − 間隔 5 以上」。
- 使い方: python scripts/phase98_adjacent_bias.py --counts / --run(1 回だけ、reports/phase98_logs/explore.json)
"""
from __future__ import annotations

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
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

OUT = ROOT / "reports" / "phase98_logs" / "explore.json"
K = tb.K
N_BOOT = p92.N_BOOT
MAIN = ("H071", "H072")  # 多重性 2


# ---- 計算(テストあり) ----------------------------------------------------------------------
def b_loo(lane: list[dict], key: str = "resid", parity: int | None = None) -> dict[str, tuple[float | None, int]]:
    """race_id → (同じ日・場・芝ダの他のレースの key の和 /(数 + K), 他のレースの数)。他のレースが無ければ (None, 0)。
    parity = 0/1 は R の偶奇で他のレースを半分にした版(信頼度の確かめ、レビュー 1)。"""
    grp = defaultdict(list)
    for x in lane:
        grp[(x["date"], x["track"], x["surface"])].append(x)
    out = {}
    for v in grp.values():
        for x in v:
            others = [y[key] for y in v if y is not x and y[key] is not None and (parity is None or y["R"] % 2 == parity)]
            out[x["race_id"]] = (sum(others) / (len(others) + K), len(others)) if others else (None, 0)
    return out


def n_band(n: int) -> str:
    return "1-3" if n <= 3 else ("4-7" if n <= 7 else "8+")


def stratum(x: dict) -> tuple:
    """3 分位を切る層(レビュー 2: 縮小で他のレースの少ない日が 0 に寄るので、場 × 芝ダ × 他のレースの数の帯の中で切る)。"""
    return (x["track"], x["surface"], n_band(x["n_others"]))


def strat_edges(races: list[dict], key: str = "b_loo") -> dict[tuple, tuple[float, float]]:
    """層ごとの |key| の 3 分位(レースの数で)。"""
    by = defaultdict(list)
    for x in races:
        if x[key] is not None:
            by[stratum(x)].append(abs(x[key]))
    return {s: (float(np.quantile(v, 1 / 3)), float(np.quantile(v, 2 / 3))) for s, v in by.items()}


def size_class(b: float | None, edges: tuple[float, float] | None) -> str | None:
    """偏りの大きさ: 小さい / 中 / 大きい(|b| の 3 分位)。"""
    if b is None or edges is None:
        return None
    a = abs(b)
    return "小さい" if a <= edges[0] else ("大きい" if a > edges[1] else "中")


def dir_class(b: float | None, edges: tuple[float, float] | None) -> str | None:
    """内有利 / 小さい / 外有利(大きい日を向きで分ける。中は None)。r < 0 = 内が来た。"""
    s = size_class(b, edges)
    if s == "大きい":
        return "内有利" if b < 0 else "外有利"
    return "小さい" if s == "小さい" else None


def quad_slope(e: np.ndarray, c: np.ndarray) -> float | None:
    """レビュー 3(記述): 非線形(真ん中 対 両端)の偏り。c² の中心化に対する e の傾き。> 0 = 両端が来た。"""
    z = c * c - float((c * c).mean())
    d = float((z * z).sum())
    return float((e * z).sum() / d) if d > 0 else None


def reliability(a: list[float], b: list[float]) -> dict:
    """半分ずつで作った 2 つの偏りの相関と、Spearman-Brown で全体に直した信頼度。"""
    if len(a) < 3:
        return {}
    r = float(np.corrcoef(a, b)[0, 1])
    return {"n": len(a), "split_half_r": r, "spearman_brown": 2 * r / (1 + r) if r > -1 else None}


def matched2(a_adj, a_far, b_adj, b_far, edges, rng, n_boot=N_BOOT) -> dict:
    """群 b の「帯でそろえた 隣 − far」 − 群 a の同じ量。同じ開催日を一緒に復元抽出する(p92.matched と同じ式)。"""
    groups = (a_adj, a_far, b_adj, b_far)
    if not all(groups):
        return {}
    nb = p92.N_BANDS
    days = sorted({x["date"] for g in groups for x in g})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 8 * nb))
    for k, rs in enumerate(groups):
        for x in rs:
            bnd = int(np.searchsorted(edges, x["exp"]))
            arr[pos[x["date"]], (2 * k) * nb + bnd] += 1
            arr[pos[x["date"]], (2 * k + 1) * nb + bnd] += x["obs"] - x["exp"]

    def stat(t, off):
        t = np.atleast_2d(t)[:, off * 4 * nb:(off + 1) * 4 * nb]
        an, av, fn, fv = (t[:, j * nb:(j + 1) * nb] for j in range(4))
        w = an / np.maximum(an.sum(1, keepdims=True), 1)
        return (w * (av / np.maximum(an, 1) - fv / np.maximum(fn, 1))).sum(1)
    tot = arr.sum(0)
    bs = bootstrap(arr, rng, n_boot)
    d = stat(bs, 1) - stat(bs, 0)
    return {"diff": float(stat(tot, 1)[0] - stat(tot, 0)[0]), "a": float(stat(tot, 0)[0]), "b": float(stat(tot, 1)[0]),
            "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))]}


# ---- 作る ---------------------------------------------------------------------------------
def race_info(lane: list[dict]) -> dict[str, dict]:
    """race_id → {b_loo, n_others, track, surface, b_day, q_loo, half0, half1}(phase38 の lane の行から)。"""
    qs = defaultdict(list)
    for x in lane:
        x["q"] = quad_slope(x["e"], x["c"]) if x["r"] is not None else None
        if x["q"] is not None:
            qs[(x["track"], x["surface"], x["distance"])].append(x["q"])
    qm = {k: float(np.mean(v)) for k, v in qs.items()}
    for x in lane:
        x["qres"] = x["q"] - qm[(x["track"], x["surface"], x["distance"])] if x["q"] is not None else None  # 記述なので普段の差は日を除かない
    bl, ql = b_loo(lane), b_loo(lane, "qres")
    h0, h1 = b_loo(lane, parity=0), b_loo(lane, parity=1)
    return {x["race_id"]: {"b_loo": bl[x["race_id"]][0], "n_others": bl[x["race_id"]][1], "track": x["track"], "surface": x["surface"],
                           "b_day": x["b_day"], "q_loo": ql[x["race_id"]][0], "half0": h0[x["race_id"]][0], "half1": h1[x["race_id"]][0]}
            for x in lane}


def tag_rows(races, period, pp, pred, wide, lane) -> tuple[list[dict], dict]:
    """phase92 の組の行に race_id とレースの偏りの情報を足す。"""
    info = race_info(lane)
    out = []
    for r in races:
        ri = info.get(r.race_id)
        for x in p92.pair_rows([r], period, pp, pred, wide):
            x["race_id"] = r.race_id
            x.update({k: (ri[k] if ri else None) for k in ("b_loo", "b_day", "q_loo")})
            out.append(x)
    used = {x["race_id"] for x in out}
    return out, {k: v for k, v in info.items() if k in used}


def load_jra():
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    dirs, conds = tb.load_meta(conn)
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pred = p87.formation_pred(days, *p87.JRA_PERIOD)
    wide = p92.wide_pays([ROOT / "keiba_hist.db", ROOT / "keiba.db"], p87.JRA_PERIOD[1])
    lane = tb.build(races, p87.JRA_PERIOD, dirs, conds)["races"]
    races_p = [r for r in races if p87.JRA_PERIOD[0] <= r.date <= p87.JRA_PERIOD[1]]
    return classify(*tag_rows(races_p, p87.JRA_PERIOD, p92.post_positions(conn), pred, wide, lane)), max(days) if days else None


def load_nar():
    conn, races, dirs, conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    pred = p87.formation_pred_nar(days, ids)
    wide = p92.wide_pays([ROOT / "keiba_nar.db"], p86.PERIOD[1])
    lane = tb.build(races, p86.PERIOD, dirs, conds)["races"]
    races_p = [r for r in races if p86.PERIOD[0] <= r.date <= p86.PERIOD[1]]
    return classify(*tag_rows(races_p, p86.PERIOD, p92.post_positions(conn), pred, wide, lane)), max(days) if days else None


def classify(rows: list[dict], info: dict) -> dict:
    """レースごとの区分(層の中の 3 分位)を組の行に付ける。"""
    races = list(info.values())
    eb, eq = strat_edges(races, "b_loo"), strat_edges(races, "q_loo")
    ed = strat_edges(races, "b_day")  # b_day の層も同じ(他のレースの数の帯は b_loo の数で切る)
    for rid, x in info.items():
        s = stratum(x)
        x["size"], x["dir"] = size_class(x["b_loo"], eb.get(s)), dir_class(x["b_loo"], eb.get(s))
        x["qsize"] = size_class(x["q_loo"], eq.get(s))
        x["bdsize"] = size_class(x["b_day"], ed.get(s)) or "無し"
    for x in rows:
        ri = info.get(x["race_id"])  # 直線のコースは phase38 の lane に無い → 区分なし(対象外)
        x["size"], x["dir"], x["qsize"], x["bdsize"] = (ri["size"], ri["dir"], ri["qsize"], ri["bdsize"]) if ri else (None, None, None, "直線")
    return {"rows": rows, "info": info}


def counts(reg) -> dict:
    rows, info = reg["rows"], reg["info"]
    comp = defaultdict(Counter)  # レビュー 2: 群ごとのレースの構成
    for x in info.values():
        comp[x["size"] or "無し"][f'{x["surface"]}・他{n_band(x["n_others"])}'] += 1
    hv = [(x["half0"], x["half1"]) for x in info.values() if x["half0"] is not None and x["half1"] is not None]
    return {"races_by_size": dict(Counter(x["size"] or "無し" for x in info.values())),
            "races_by_dir": dict(Counter(x["dir"] or "中・無し" for x in info.values())),
            "races_by_b_day_size": dict(Counter(x["bdsize"] for x in info.values())),
            "composition_by_size": {k: dict(v) for k, v in comp.items()},
            "reliability_b_loo(R の偶奇で半分ずつ)": reliability([a for a, _ in hv], [b for _, b in hv]),
            "pairs_small_day": {str(g): sum(1 for x in rows if x["gap"] == g and x["size"] == "小さい") for g in (1, "far")}}


def summarize(reg) -> dict:
    rows = reg["rows"]
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    edges = p92.band_edges(rows)  # 期待の帯は phase92 と同じく全部の組の分位
    adj = lambda f: [x for x in rows if x["gap"] == 1 and f(x)]  # noqa: E731
    far = lambda f: [x for x in rows if x["gap"] == "far" and f(x)]  # noqa: E731
    sz = lambda v: (lambda x: x["size"] == v)  # noqa: E731
    out = {"band_edges": [float(v) for v in edges],
           "all(phase92 と同じ量の確かめ)": p92.matched(adj(lambda x: True), far(lambda x: True), edges, rng()),
           "main_small_day(主)": p92.matched(adj(sz("小さい")), far(sz("小さい")), edges, rng()),
           "by_size": {v: p92.matched(adj(sz(v)), far(sz(v)), edges, rng(), 1_000) for v in ("小さい", "中", "大きい")},
           "large_minus_small": matched2(adj(sz("小さい")), far(sz("小さい")), adj(sz("大きい")), far(sz("大きい")), edges, rng())}
    dr = lambda v: (lambda x: x["dir"] == v)  # noqa: E731
    out["dir_x_region"] = {d: {g: p92.matched([x for x in adj(dr(d)) if x["region"] == g], [x for x in far(dr(d)) if x["region"] == g],
                                              edges, rng(), 1_000) for g in ("内", "中", "外")} for d in ("内有利", "小さい", "外有利")}
    out["small_day_by_form"] = {f: p92.matched([x for x in adj(sz("小さい")) if x["form"] == f], [x for x in far(sz("小さい")) if x["form"] == f],
                                               edges, rng(), 1_000) for f in ("2頭とも前", "その他", "2頭とも後")}
    bds = lambda v: (lambda x: x["bdsize"] == v)  # noqa: E731
    out["by_b_day_size(予想に使える版)"] = {v: p92.matched(adj(bds(v)), far(bds(v)), edges, rng(), 1_000) for v in ("小さい", "中", "大きい", "無し")}
    # レビュー 3(記述): 線形の偏りが小さい日を、非線形(真ん中 対 両端)の偏りの大きさでさらに分ける
    out["small_day_by_quad_size"] = {v: p92.matched([x for x in adj(sz("小さい")) if x["qsize"] == v], [x for x in far(sz("小さい")) if x["qsize"] == v],
                                                    edges, rng(), 1_000) for v in ("小さい", "中", "大きい")}
    out["main_by_year"] = {y: p92.matched([x for x in adj(sz("小さい")) if x["date"][:4] == y], [x for x in far(sz("小さい")) if x["date"][:4] == y],
                                          edges, rng(), 200).get("diff") for y in sorted({x["date"][:4] for x in rows})}
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, jmax = load_jra()
    nar, nmax = load_nar()
    loaded = {"jra_max": max(x["date"] for x in jra["rows"]), "nar_max": max(x["date"] for x in nar["rows"]),
              "jra_formation_max": jmax, "nar_formation_max": nmax}
    if max(loaded["jra_max"], jmax or "") > p87.JRA_PERIOD[1] or max(loaded["nar_max"], nmax or "") > p86.PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    cnt = {"jra": counts(jra), "nar": counts(nar)}
    if counts_only:
        return {"loaded": loaded, "counts": cnt}
    out = {"commit": ml.git_head(), "loaded": loaded, "counts": cnt, "results": {"jra": summarize(jra), "nar": summarize(nar)},
           "map": {"H071": "jra.main_small_day(主)", "H072": "nar.main_small_day(主)"},
           "note": "探索(α なし、結果を見た後の分解)。超過は割合(0.01 = 1pt)/組"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
