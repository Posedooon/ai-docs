"""phase99 隣の馬番がそろって来やすいのは、隣どうしが近い位置を走るからか(reports/phase99_adjacent_proximity_design.md)。
読み取りのみ・ネットワークなし。

- 探索(α なし、H060・H061・H064 の結果を見た後の分解。phase98 の作り直し)。組・期待・帯・区間は phase92 と同じ。
- H073(中央)・H074(地方): 差の差 = [予想の位置が近い組の「帯でそろえた 隣 − 間隔 5 以上」] − [離れた組の同じ量]。
  近さ = 2 頭の予想の3角の位置から枠の項を除いた値(free)の差の絶対値。近い・離れた = 隣の組の 9 分位の下 3・上 3。
  主は 期待の帯 × 近さの細かい帯 × 組の位置の帯 の層でそろえる(レビュー 1・2)。
- 使い方: python scripts/phase99_adjacent_proximity.py --counts / --run(1 回だけ、reports/phase99_logs/explore.json)
"""
from __future__ import annotations

import bisect
import json
import sys
import time
from collections import Counter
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
import phase97_front_prev as p97  # noqa: E402
import phase98_adjacent_bias as p98  # noqa: E402
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from keiba_ai import pace  # noqa: E402

OUT = ROOT / "reports" / "phase99_logs" / "explore.json"
N_BOOT = p92.N_BOOT
MAIN = ("H073", "H074")  # 多重性 2
KEYS = ("d_free", "d_prev", "d_act")  # d_free が主。d_prev(前走の4角)・d_act(そのレースの4角、事後)は記述
OVERALL = {"jra": 0.0034, "nar": 0.0061}  # phase92 の H064 の主(帯でそろえた 隣 − far)


# ---- 計算(テストあり) ----------------------------------------------------------------------
def pair_index(n: int) -> list[tuple[int, int]]:
    """p92.pair_rows と同じ順の組(馬番の順の i < j、間隔 1・2・5 以上)。"""
    return [(i, j) for i in range(n) for j in range(i + 1, n) if (j - i) in (1, 2) or (j - i) >= p92.FAR]


def absdiff(a, b) -> float | None:
    return None if a is None or b is None else abs(a - b)


def free_pos(runs: list, jockey_dev: float) -> float | None:
    """レビュー 5(b): 予想の3角の位置から枠(馬番)の傾きの項を除いた値(pace.expectations の式の過去走 + 騎手の部分)。"""
    last5 = runs[-5:]
    p3 = [r.pos3 for r in last5 if r.pos3 is not None]
    p4 = [r.pos4 for r in last5 if r.pos4 is not None]
    if not (p3 or p4):
        return None
    return (sum(p3) + 0.5) / (len(p3) + 1) + pace.JOCKEY_WEIGHT * jockey_dev


def formation_free(days: dict, period: tuple[str, str], use_jra, jra_runs=None) -> tuple[dict, dict, dict]:
    """p97.formation_prev と同じ予想・前走に、枠の項を除いた位置を足す。"""
    eng = nf.Engine(days, jra_runs)
    fin = {(x["horse_id"], d): x["finish_position"] for d, v in days.items() for _r, es, _p in v for x in es if x["horse_id"]}
    any_dates: dict[str, list[str]] = {}
    for d in sorted(days):
        for _r, es, _p in days[d]:
            for x in es:
                if x["horse_id"] and x["finish_position"] is not None:
                    any_dates.setdefault(x["horse_id"], []).append(d)
    pred, prev, free = {}, {}, {}
    for d in sorted(days):
        if period[0] <= d <= period[1]:
            for race, ents, _pos in days[d]:
                st = [x for x in ents if x.get("win_odds") and x["horse_id"] and x["horse_number"]]
                if len(st) < 2:
                    continue
                exp = eng.expect(race, st, d, use_jra=use_jra)
                for x, a, h in zip(st, exp.adj_pos3, exp.has_history):
                    key = (race["race_id"], x["horse_id"])
                    pred[key] = a if h else None
                    hs = eng.history(x["horse_id"], d, use_jra)
                    free[key] = free_pos(hs, eng.state._jockey_dev(x.get("jockey_name"))) if h else None
                    ad = any_dates.get(x["horse_id"], [])
                    pv = p97.prev_of(hs, ad[:bisect.bisect_left(ad, d)], d, fin, x["horse_id"])
                    if pv is not None:
                        prev[key] = pv
        eng.update_day(d)
    return pred, prev, free


def extend_rows(r, period, pp, pred, prev, wide, free) -> list[dict]:
    """phase92 の組の行(同じ作り)に 2 頭の位置の差を足す。d_free = 予想の位置(枠の項なし)、d_prev = 前走の4角、
    d_act = そのレースの4角(事後)、m_free = 2 頭の予想の位置(枠の項なし)の平均。"""
    base = p92.pair_rows([r], period, pp, pred, wide)
    if not base:
        return []
    rs = sorted(r.runners, key=lambda x: x.number)
    idx = pair_index(len(rs))
    if len(idx) != len(base):
        raise ValueError(f"組の数が phase92 と違う: {r.race_id}")
    pv = lambda x: (lambda v: None if not v or v.get("missing") else v["pos4"])(prev.get((r.race_id, x.horse_id)))  # noqa: E731
    for x, (i, j) in zip(base, idx):
        a, b = rs[i], rs[j]
        x["race_id"] = r.race_id
        fa, fb = free.get((r.race_id, a.horse_id)), free.get((r.race_id, b.horse_id))
        x["d_free"] = absdiff(fa, fb)
        x["m_free"] = None if fa is None or fb is None else (fa + fb) / 2
        x["d_prev"] = absdiff(pv(a), pv(b))
        x["d_act"] = absdiff(a.corner, b.corner)
    return base


N_FINE = 9  # 近さの細かい帯(隣の組の |Δ| の 9 分位。近い = 0〜2、中 = 3〜5、離れた = 6〜8)
N_POS = 3   # 組の位置(2 頭の予想の位置の平均)の帯


def fine_edges(rows, key: str, n: int = N_FINE) -> np.ndarray:
    """隣の組の値の n 分位の境目(far の組にも同じ値を使う)。"""
    v = [x[key] for x in rows if x["gap"] == 1 and x[key] is not None]
    return np.quantile(v, np.linspace(0, 1, n + 1)[1:-1])


def fine_bin(d: float | None, e: np.ndarray) -> int | None:
    return None if d is None else int(np.searchsorted(e, d, side="left"))


def prox_class(fb: int | None) -> str | None:
    if fb is None:
        return None
    return "近い" if fb < N_FINE // 3 else ("離れた" if fb >= 2 * N_FINE // 3 else "中")


def matched_k(groups: list[tuple[list, list]], strata, rng, n_boot: int) -> dict:
    """群ごとの「隣 − far」を層(strata(x) → 整数、0〜S−1)でそろえ、隣の組の層の構成で重みづけ(レビュー 1・2)。
    groups が 2 つなら 2 番目 − 1 番目 の差も、同じ開催日を一緒に復元抽出して出す。"""
    from undervalued_factors import bootstrap
    if not all(a and f for a, f in groups):
        return {}
    S = 1 + max(strata(x) for a, f in groups for x in a + f)
    days = sorted({x["date"] for a, f in groups for x in a + f})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), len(groups) * 4 * S))
    for g, (a, f) in enumerate(groups):
        for k, rs in enumerate((a, f)):
            for x in rs:
                s = strata(x)
                arr[pos[x["date"]], g * 4 * S + (2 * k) * S + s] += 1
                arr[pos[x["date"]], g * 4 * S + (2 * k + 1) * S + s] += x["obs"] - x["exp"]

    def stat(t, g):
        t = np.atleast_2d(t)[:, g * 4 * S:(g + 1) * 4 * S]
        an, av, fn, fv = (t[:, j * S:(j + 1) * S] for j in range(4))
        ok = (an > 0) & (fn > 0)  # far の無い層は外す(隣の組の重みを残りで正規化)
        w = np.where(ok, an, 0) / np.maximum(np.where(ok, an, 0).sum(1, keepdims=True), 1)
        return (w * (av / np.maximum(an, 1) - fv / np.maximum(fn, 1))).sum(1)
    tot = arr.sum(0)
    bs = bootstrap(arr, rng, n_boot)
    out = {"groups": []}
    for g in range(len(groups)):
        v = stat(bs, g)
        out["groups"].append({"diff": float(stat(tot, g)[0]), "ci95": [float(np.quantile(v, 0.025)), float(np.quantile(v, 0.975))]})
    if len(groups) == 2:
        d = stat(bs, 1) - stat(bs, 0)
        out["did"] = {"diff": out["groups"][1]["diff"] - out["groups"][0]["diff"],
                      "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))]}
    return out


def approx_halfwidth(groups: list[tuple[list, list]]) -> float | None:
    """レビュー 3: 差の差の 95% の半幅の粗い見込み(期待 p の Bernoulli の分散だけ、開催日の相関は無視)。結果の列は使わない。"""
    var = 0.0
    for a, f in groups:
        for rs in (a, f):
            if not rs:
                return None
            var += sum(x["exp"] * (1 - x["exp"]) for x in rs) / len(rs) ** 2
    return 1.96 * var ** 0.5


# ---- 作る ---------------------------------------------------------------------------------
def build(races, period, conn, pred, prev, wide, free) -> list[dict]:
    pp = p92.post_positions(conn)
    rows = []
    for r in races:
        rows.extend(extend_rows(r, period, pp, pred, prev, wide, free))
    for key in KEYS:
        e = fine_edges(rows, key)
        for x in rows:
            x[f"f_{key}"] = fine_bin(x[key], e)
            x[f"c_{key}"] = prox_class(x[f"f_{key}"])
    pe = fine_edges(rows, "m_free", N_POS)
    for x in rows:
        x["pos_band"] = fine_bin(x["m_free"], pe)
    return rows


def load_jra():
    conn, races, _mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pred, prev, free = formation_free(days, p87.JRA_PERIOD, True)
    wide = p92.wide_pays([ROOT / "keiba_hist.db", ROOT / "keiba.db"], p87.JRA_PERIOD[1])
    races_p = [r for r in races if p87.JRA_PERIOD[0] <= r.date <= p87.JRA_PERIOD[1]]
    return build(races_p, p87.JRA_PERIOD, conn, pred, prev, wide, free), max(days) if days else None


def load_nar():
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    pred, prev, free = formation_free(days, p86.PERIOD, "fallback", nf.load_jra(ids))
    wide = p92.wide_pays([ROOT / "keiba_nar.db"], p86.PERIOD[1])
    races_p = [r for r in races if p86.PERIOD[0] <= r.date <= p86.PERIOD[1]]
    return build(races_p, p86.PERIOD, conn, pred, prev, wide, free), max(days) if days else None


def main_groups(rows, key: str = "d_free", extra=lambda x: True) -> list[tuple[list, list]]:
    """主の 2 群(離れた, 近い)それぞれの (隣, far)。組の位置の帯が無い組は外す。"""
    sel = lambda g, c: [x for x in rows if x["gap"] == g and x[f"c_{key}"] == c and x["pos_band"] is not None and extra(x)]  # noqa: E731
    return [(sel(1, "離れた"), sel("far", "離れた")), (sel(1, "近い"), sel("far", "近い"))]


def strata_fn(edges: np.ndarray, key: str = "d_free"):
    """層 = 期待の帯(5)× 近さの帯の中の細かい帯(3)× 組の位置の帯(3)。"""
    return lambda x: (int(np.searchsorted(edges, x["exp"])) * 3 + x[f"f_{key}"] % 3) * N_POS + x["pos_band"]


def counts(rows) -> dict:
    out = {}
    for key in KEYS:
        c = Counter((str(x["gap"]), x[f"c_{key}"] or "無し") for x in rows if x["gap"] in (1, "far"))
        mean = {}  # レビュー 1: 区分ごとの |Δ| の平均を 隣 と far で並べる
        for g in (1, "far"):
            for v in ("近い", "中", "離れた"):
                d = [x[key] for x in rows if x["gap"] == g and x[f"c_{key}"] == v]
                mean[f"{g}・{v}"] = round(float(np.mean(d)), 4) if d else None
        out[key] = {"edges": [float(v) for v in fine_edges(rows, key)], "pairs": {f"{g}・{k}": n for (g, k), n in sorted(c.items())},
                    "mean_abs_diff": mean}
    out["approx_halfwidth_main"] = approx_halfwidth(main_groups(rows))
    return out


def summarize(rows, region: str) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    edges = p92.band_edges(rows)  # 期待の帯は phase92 と同じく全部の組の分位
    adj = lambda f: [x for x in rows if x["gap"] == 1 and f(x)]  # noqa: E731
    far = lambda f: [x for x in rows if x["gap"] == "far" and f(x)]  # noqa: E731
    out = {"band_edges": [float(v) for v in edges],
           "all(phase92 と同じ量の確かめ)": p92.matched(adj(lambda x: True), far(lambda x: True), edges, rng())}
    hw = approx_halfwidth(main_groups(rows))
    # レビュー 3: 半幅の見込みが全体の効果(phase92)より広ければ、主は計算しない(結果の前に固定)
    if hw is None or hw > OVERALL[region]:
        out["main(主)"] = {"skipped": "検出力が足りない", "approx_halfwidth": hw, "overall": OVERALL[region]}
    else:
        out["main(主)"] = {**matched_k(main_groups(rows), strata_fn(edges), rng(), N_BOOT), "approx_halfwidth": hw}
        # レビュー 2: 組の位置の帯ごとの向き
        out["main_by_pos_band"] = {str(b): (matched_k(main_groups(rows, extra=lambda x, b=b: x["pos_band"] == b), strata_fn(edges), rng(), 1_000)
                                            .get("did", {})).get("diff") for b in range(N_POS)}
        out["main_by_year"] = {y: (matched_k(main_groups(rows, extra=lambda x, y=y: x["date"][:4] == y), strata_fn(edges), rng(), 200)
                                   .get("did", {})).get("diff") for y in sorted({x["date"][:4] for x in rows})}
    for key in KEYS:  # 記述: 期待の帯だけでそろえた 3 区分(d_prev・d_act の差の差も同じ形で)
        cl = lambda v, key=key: (lambda x: x[f"c_{key}"] == v)  # noqa: E731
        out[f"{key}_by_class"] = {v: p92.matched(adj(cl(v)), far(cl(v)), edges, rng(), 1_000) for v in ("近い", "中", "離れた")}
        if key != "d_free":
            out[f"{key}_did(記述)"] = p98.matched2(adj(cl("離れた")), far(cl("離れた")), adj(cl("近い")), far(cl("近い")), edges, rng(), 1_000)
    out["d_free_x_form"] = {f: {v: p92.matched(adj(lambda x: x["form"] == f and x["c_d_free"] == v),
                                               far(lambda x: x["form"] == f and x["c_d_free"] == v), edges, rng(), 1_000)
                                for v in ("近い", "中", "離れた")} for f in ("2頭とも前", "その他", "2頭とも後")}
    out["d_free_x_region"] = {g: {v: p92.matched(adj(lambda x: x["region"] == g and x["c_d_free"] == v),
                                                 far(lambda x: x["region"] == g and x["c_d_free"] == v), edges, rng(), 1_000)
                                  for v in ("近い", "離れた")} for g in ("内", "中", "外")}
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, jmax = load_jra()
    nar, nmax = load_nar()
    loaded = {"jra_max": max(x["date"] for x in jra), "nar_max": max(x["date"] for x in nar), "jra_formation_max": jmax, "nar_formation_max": nmax}
    if max(loaded["jra_max"], jmax or "") > p87.JRA_PERIOD[1] or max(loaded["nar_max"], nmax or "") > p86.PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    cnt = {"jra": counts(jra), "nar": counts(nar)}
    if counts_only:
        return {"loaded": loaded, "counts": cnt}
    out = {"commit": ml.git_head(), "loaded": loaded, "counts": cnt,
           "results": {"jra": summarize(jra, "jra"), "nar": summarize(nar, "nar")},
           "map": {"H073": "jra.main(主).did(近い − 離れた)", "H074": "nar.main(主).did(近い − 離れた)"},
           "note": "探索(α なし、結果を見た後の分解)。超過は割合(0.01 = 1pt)/組。d_act は事後の量で読み方に使わない"}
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
