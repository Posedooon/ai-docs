"""phase92 連番の仕組みとワイドの参考の試算(reports/phase92_adjacent_pairs_design.md)。読み取りのみ・ネットワークなし。

- 組ごとの量: 2 頭とも 3着内(実際)− 市場の確率(単勝の確率から Harville)で 2 頭とも 3着内に入る確率。組 = 出走馬の馬番の順での間隔が 1(隣)・2・5 以上。
- H064(記述、中央・地方): 隣の組の超過を、同じ枠か・内中外・隊列の予想の位置(2 頭とも前 / 2 頭とも後 / その他)・芝ダで分ける。
  比べる相手は同じ区分の間隔 5 以上の組(近似のずれの目安)。
- H065(参考の試算、中央・地方): 確定のワイドの払戻で、隣の組を全部 100 円ずつ買ったときの回収率と、間隔 5 以上の組の回収率の差。
  Stage 3 の前段の参考(開発期間・確定オッズ)で、結論は出さない。
- 期間: 中央 2021〜2024、地方 2024-01〜2026-06(ダート、帯広を除く)。
- 使い方: python scripts/phase92_adjacent_pairs.py --counts / --run(1 回だけ、reports/phase92_logs/explore.json)
"""
from __future__ import annotations

import json
import sqlite3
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
import track_bias_check as tb  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

OUT = ROOT / "reports" / "phase92_logs" / "explore.json"
FAR = 5
N_BOOT = 5_000


# ---- 計算(テストあり) ----------------------------------------------------------------------
def pair_top3_prob(q: np.ndarray) -> np.ndarray:
    """Harville で 2 頭とも 3着内に入る確率の行列(対称、対角は 0)。"""
    n = len(q)
    a = q[:, None, None]
    b = q[None, :, None] / np.maximum(1 - q[:, None, None], 1e-9)
    c = q[None, None, :] / np.maximum(1 - q[:, None, None] - q[None, :, None], 1e-9)
    t = a * b * c
    idx = np.arange(n)
    t[idx, idx, :] = 0
    t[idx, :, idx] = 0
    t[:, idx, idx] = 0
    s12, s13, s23 = t.sum(2), t.sum(1), t.sum(0)
    m = s12 + s12.T + s13 + s13.T + s23 + s23.T
    m[idx, idx] = 0
    return m


def region(i: int, j: int, n: int) -> str:
    """組の位置(馬番の順の平均)で内・中・外。"""
    u = (i + j) / 2 / max(n - 1, 1)
    return "内" if u < 1 / 3 else ("外" if u > 2 / 3 else "中")


def form_class(gi: str | None, gj: str | None) -> str:
    if gi is None or gj is None:
        return "予想なし"
    if gi == gj == "前":
        return "2頭とも前"
    if gi == gj == "後":
        return "2頭とも後"
    return "その他"


def wide_key(a: int, b: int) -> str:
    return f"{min(a, b)}-{max(a, b)}"


# ---- 作る ---------------------------------------------------------------------------------
def pair_rows(races, period, pp: dict, pred: dict, wide: dict) -> list[dict]:
    """組ごとの行 {date, gap(1/2/far), obs, exp, same_waku, region, form, surface, pay(ワイドの払戻 or None)}。"""
    out = []
    for r in races:
        if not (period[0] <= r.date <= period[1]) or len(r.runners) < 5:
            continue
        top = {x.number for x in r.runners if x.finish is not None and x.finish <= 3}
        if len(top) != 3:
            continue
        rs = sorted(r.runners, key=lambda x: x.number)
        q = np.array([x.q for x in rs])
        m = pair_top3_prob(q)
        ids = [x.horse_id for x in rs]
        f = p86.race_formation([pred.get((r.race_id, h)) if pred.get((r.race_id, h)) is not None else 1.0 for h in ids],
                                  [pred.get((r.race_id, h)) is not None for h in ids], ids)
        wpay = wide.get(r.race_id)
        n = len(rs)
        for i in range(n):
            for j in range(i + 1, n):
                g = j - i
                gap = 1 if g == 1 else (2 if g == 2 else ("far" if g >= FAR else None))
                if gap is None:
                    continue
                a, b = rs[i], rs[j]
                both = a.number in top and b.number in top
                pa, pb = pp.get((r.race_id, a.number)), pp.get((r.race_id, b.number))
                out.append({"date": r.date, "gap": gap, "obs": float(both), "exp": float(m[i, j]),
                            "same_waku": bool(pa and pa == pb), "region": region(i, j, n),
                            "form": form_class(f[a.horse_id]["grp"], f[b.horse_id]["grp"]), "surface": r.surface,
                            "pay": (wpay.get(wide_key(a.number, b.number), 0) if both else 0) if wpay is not None else None})
    return out


def excess(rows, rng, n_boot=N_BOOT) -> dict:
    """組の 実際 − 期待 の平均(開催日ブロックの区間)。"""
    if not rows:
        return {"n": 0}
    days = sorted({x["date"] for x in rows})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 3))
    for x in rows:
        arr[pos[x["date"]]] += (1, x["obs"], x["exp"])
    t = arr.sum(0)
    b = bootstrap(arr, rng, n_boot)
    d = (b[:, 1] - b[:, 2]) / b[:, 0]
    return {"n": int(t[0]), "obs": float(t[1] / t[0]), "exp": float(t[2] / t[0]), "diff": float((t[1] - t[2]) / t[0]),
            "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))]}


def roi_diff(adj, far, rng, n_boot=N_BOOT) -> dict:
    """ワイド: 隣の組の回収率 − 間隔 5 以上の組の回収率(払戻の記録のあるレースだけ、開催日ブロック)。"""
    adj = [x for x in adj if x["pay"] is not None]
    far = [x for x in far if x["pay"] is not None]
    if not adj or not far:
        return {}
    days = sorted({x["date"] for x in adj} | {x["date"] for x in far})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 4))
    for k, rs in enumerate((adj, far)):
        for x in rs:
            arr[pos[x["date"]], 2 * k] += 1
            arr[pos[x["date"]], 2 * k + 1] += x["pay"] / 100.0
    t = arr.sum(0)
    b = bootstrap(arr, rng, n_boot)
    d = b[:, 1] / b[:, 0] - b[:, 3] / b[:, 2]
    return {"roi_adjacent": float(t[1] / t[0]), "roi_far": float(t[3] / t[2]), "diff": float(t[1] / t[0] - t[3] / t[2]),
            "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))], "n_adjacent": int(t[0]), "n_far": int(t[2])}


N_BANDS = 5


def band_edges(rows) -> np.ndarray:
    """2 頭とも 3着内の確率(期待)の帯の境目(全部の組の分位、レビュー 1・2)。"""
    return np.quantile([x["exp"] for x in rows], np.linspace(0, 1, N_BANDS + 1)[1:-1])


def matched(adj, far, edges, rng, n_boot=N_BOOT, value: str = "excess") -> dict:
    """隣 − far を確率の帯ごとに比べ、隣の帯の構成で重みづけた差(開催日ブロック)。value = excess(実際 − 期待)か roi(ワイドの払戻 / 100)。"""
    if value == "roi":
        adj = [x for x in adj if x["pay"] is not None]
        far = [x for x in far if x["pay"] is not None]
    if not adj or not far:
        return {}
    nb = N_BANDS
    days = sorted({x["date"] for x in adj} | {x["date"] for x in far})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 4 * nb))
    for k, rs in enumerate((adj, far)):
        for x in rs:
            b = int(np.searchsorted(edges, x["exp"]))
            v = (x["obs"] - x["exp"]) if value == "excess" else x["pay"] / 100.0
            arr[pos[x["date"]], (2 * k) * nb + b] += 1
            arr[pos[x["date"]], (2 * k + 1) * nb + b] += v

    def stat(t):
        t = np.atleast_2d(t)
        an, av, fn, fv = (t[:, j * nb:(j + 1) * nb] for j in range(4))
        w = an / np.maximum(an.sum(1, keepdims=True), 1)
        return (w * (av / np.maximum(an, 1) - fv / np.maximum(fn, 1))).sum(1)
    tot = arr.sum(0)
    bs = stat(bootstrap(arr, rng, n_boot))
    an, fn = tot[:nb], tot[2 * nb:3 * nb]
    return {"diff": float(stat(tot)[0]), "ci95": [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))],
            "band_share_adjacent": [float(v) for v in an / an.sum()], "band_share_far": [float(v) for v in fn / fn.sum()],
            "by_band_adjacent": [float(v) for v in tot[nb:2 * nb] / np.maximum(an, 1)],
            "by_band_far": [float(v) for v in tot[3 * nb:4 * nb] / np.maximum(fn, 1)]}


def summarize(rows) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    by = defaultdict(list)
    for x in rows:
        by[x["gap"]].append(x)
    out = {"by_gap": {str(g): excess(v, rng()) for g, v in by.items()}}
    adj, far = by[1], by["far"]
    edges = band_edges(rows)
    out["band_edges"] = [float(v) for v in edges]
    out["H064_matched(主)"] = matched(adj, far, edges, rng())
    out["H064_matched_by"] = {key: {str(v): matched([x for x in adj if x[key] == v], [x for x in far if x[key] == v], edges, rng(), 1_000)
                                    for v in sorted({x[key] for x in adj}, key=str)}
                              for key in ("same_waku", "region", "form", "surface")}
    out["H065_wide_matched(主)"] = matched(adj, far, edges, rng(), value="roi")
    for key in ("same_waku", "region", "form", "surface"):
        vals = sorted({x[key] for x in adj}, key=str)
        out[key] = {str(v): {"adjacent": excess([x for x in adj if x[key] == v], rng(), 1_000),
                             "far": excess([x for x in far if x[key] == v], rng(), 1_000)} for v in vals}
    out["by_year_adjacent"] = {y: excess([x for x in adj if x["date"][:4] == y], rng(), 200).get("diff")
                               for y in sorted({x["date"][:4] for x in adj})}
    out["H065_wide"] = roi_diff(adj, far, rng())
    out["H065_wide_same_waku(記述)"] = roi_diff([x for x in adj if x["same_waku"]], far, rng(), 1_000)
    out["H065_wide_by_year"] = {y: roi_diff([x for x in adj if x["date"][:4] == y], [x for x in far if x["date"][:4] == y], rng(), 200).get("diff")
                                for y in sorted({x["date"][:4] for x in adj})}
    return out


def wide_pays(dbs: list[Path], end: str) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = defaultdict(dict)
    for db in dbs:
        c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        for rid, comb, yen in c.execute("SELECT p.race_id, p.combination, p.payout_yen FROM payouts p JOIN races r USING(race_id) "
                                        "WHERE p.bet_type='ワイド' AND r.date <= ?", (end,)):
            nums = [int(v) for v in str(comb).split("-") if v.isdigit()]
            if len(nums) == 2:
                out[rid][wide_key(*nums)] = out[rid].get(wide_key(*nums), 0) + int(yen or 0)  # 同着は足す
        c.close()
    return out


def post_positions(conn) -> dict:
    return {(rid, num): pp for rid, num, pp in conn.execute("SELECT race_id, horse_number, post_position FROM entries")}


def load_jra():
    conn, races, mk = ml.prepare(p87.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    days = nf.load_days(conn, p87.JRA_FROM, p87.JRA_UNTIL, jra=True)
    pred = p87.formation_pred(days, *p87.JRA_PERIOD)
    wide = wide_pays([ROOT / "keiba_hist.db", ROOT / "keiba.db"], p87.JRA_PERIOD[1])
    return pair_rows(races, p87.JRA_PERIOD, post_positions(conn), pred, wide), max(days) if days else None


def load_nar():
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    days = nf.load_nar(conn, until=p86.UNTIL)
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    pred = p87.formation_pred_nar(days, ids)
    wide = wide_pays([ROOT / "keiba_nar.db"], p86.PERIOD[1])
    return pair_rows(races, p86.PERIOD, post_positions(conn), pred, wide), max(days) if days else None


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, jmax = load_jra()
    nar, nmax = load_nar()
    loaded = {"jra_max": max(x["date"] for x in jra), "nar_max": max(x["date"] for x in nar), "jra_formation_max": jmax, "nar_formation_max": nmax}
    if max(loaded["jra_max"], jmax or "") > p87.JRA_PERIOD[1] or max(loaded["nar_max"], nmax or "") > p86.PERIOD[1]:
        raise SystemExit(f"期間の外を読んだ: {loaded}")
    cnt = {reg: {"pairs_by_gap": {str(g): sum(1 for x in rows if x["gap"] == g) for g in (1, 2, "far")},
                 "adjacent_same_waku": sum(1 for x in rows if x["gap"] == 1 and x["same_waku"]),
                 "adjacent_with_wide_record": sum(1 for x in rows if x["gap"] == 1 and x["pay"] is not None)}
           for reg, rows in (("jra", jra), ("nar", nar))}
    if counts_only:
        return {"loaded": loaded, "counts": cnt}
    out = {"commit": ml.git_head(), "loaded": loaded, "counts": cnt, "results": {"jra": summarize(jra), "nar": summarize(nar)},
           "note": "記述と参考の試算(α なし)。超過は割合(0.01 = 1pt)。H065 は確定のワイドの払戻の回収率で、結論は出さない"}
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
