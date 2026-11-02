"""phase90 アイデアメモ 1・2・4 の探索(reports/phase90_lore_misc_design.md)。読み取りのみ・ネットワークなし。

- H059(中央): 1200m 以下のレースで、減量の騎手(名前の先頭の ▲△☆★◇)の馬は、同じレースの他の馬より市場の見込みに対して 3着内が多いか。
  参考: 1400m 以上での同じ差と、差の差(短距離 − 1400m 以上)。
- H060(中央)・H061(地方): 3着内に馬番の隣どうし(出走馬の馬番の順で隣)が入る割合は、市場の確率(単勝の確率から Harville)の期待より高いか。
  参考: 当日の内外の偏りが強いレース(|b_day| が上位 25%)とそれ以外。
- H062(中央): 騎手の得意条件は続くか。前半 2021〜2022 と後半 2023〜2024 で、騎手 × 条件のセルの「セルの超過 − その騎手の全体の超過」の相関。
  参考 H063(地方): 前半 2024-01〜2025-03・後半 2025-04〜2026-06 で同じ(記述)。
- 期間: 中央 2021〜2024(開発の再使用、市場は phase37 の固定値)、地方 2024-01〜2026-06(市場 2023-10〜2025-06)。
- 使い方: python scripts/phase90_lore_misc.py --counts / --run(1 回だけ、reports/phase90_logs/explore.json)
"""
from __future__ import annotations

import json
import re
import sys
import time
from collections import defaultdict
from itertools import permutations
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
from undervalued_factors import bootstrap  # noqa: E402

OUT = ROOT / "reports" / "phase90_logs" / "explore.json"
JRA_PERIOD = p87.JRA_PERIOD
NAR_PERIOD = p86.PERIOD
SHORT, LONG = 1200, 1400
MARKS = "▲△☆★◇"
MIN_CELL = 30  # 騎手 × 条件のセルは前半・後半それぞれ 30 騎乗以上
MIN_JOCKEY = 200  # 騎手は前半・後半それぞれ 200 騎乗以上
N_BOOT = 10_000


# ---- 判定(テストあり) ----------------------------------------------------------------------
def is_apprentice(jockey: str | None) -> bool:
    return bool(jockey) and jockey[0] in MARKS


def jockey_key(jockey: str | None) -> str:
    """減量の印を外した騎手名(印は期間の途中で変わるため)。"""
    return re.sub(f"^[{MARKS}]", "", jockey or "")


def j_apprentice(dist, jockey: str | None, short: bool) -> bool | None:
    if not dist or not jockey:
        return None
    if short and dist > SHORT or (not short and dist < LONG):
        return None
    return is_apprentice(jockey)


def adjacent_any(nums_top3: list[int], all_nums: list[int]) -> bool:
    """3着内の馬に、出走馬の馬番の順で隣どうしの組があるか。"""
    order = {n: i for i, n in enumerate(sorted(all_nums))}
    pos = sorted(order[n] for n in nums_top3 if n in order)
    return any(b - a == 1 for a, b in zip(pos, pos[1:]))


def expected_adjacent(q: dict[int, float]) -> float:
    """市場の勝ちの確率 q(馬番 → 確率)から Harville で 3着内の並びを全部数え、隣どうしの組が入る確率。"""
    nums = sorted(q)
    order = {n: i for i, n in enumerate(nums)}
    tot = 0.0
    for i, j, k in permutations(nums, 3):
        qi, qj, qk = q[i], q[j], q[k]
        p = qi * qj / max(1 - qi, 1e-9) * qk / max(1 - qi - qj, 1e-9)
        pos = sorted((order[i], order[j], order[k]))
        if pos[1] - pos[0] == 1 or pos[2] - pos[1] == 1:
            tot += p
    return tot


def cond_cells(r, dist) -> list[str]:
    """騎手の得意条件のセル(1 騎乗が複数のセルに入る)。"""
    cells = [f"surface:{r.surface}", f"track:{r.track}"]
    if dist:
        cells.append("dist:" + ("<=1400" if dist <= 1400 else ("1500-2000" if dist <= 2000 else "2100+")))
    if r.condition:
        cells.append("cond:" + ("良" if r.condition == "良" else "道悪"))
    return cells


def persistence(cells_a: dict, cells_b: dict, rng, n_boot: int) -> dict:
    """前半・後半の両方で件数を満たすセルの (前半の偏差, 後半の偏差) の重みつき相関。騎手ごとの復元抽出の区間。
    cells_*: (騎手, セル) → (件数, セルの超過の和, 騎手の全体の平均の超過)。"""
    keys = [k for k in cells_a if k in cells_b and cells_a[k][0] >= MIN_CELL and cells_b[k][0] >= MIN_CELL]
    if len(keys) < 10:
        return {"n_cells": len(keys)}
    x = np.array([cells_a[k][1] / cells_a[k][0] - cells_a[k][2] for k in keys])
    y = np.array([cells_b[k][1] / cells_b[k][0] - cells_b[k][2] for k in keys])
    w = np.array([min(cells_a[k][0], cells_b[k][0]) for k in keys], float)
    jock = sorted({k[0] for k in keys})
    jpos = {j: i for i, j in enumerate(jock)}
    blk = np.array([jpos[k[0]] for k in keys])

    def wcorr(wt):
        mx, my = np.average(x, weights=wt), np.average(y, weights=wt)
        cov = np.average((x - mx) * (y - my), weights=wt)
        return cov / np.sqrt(np.average((x - mx) ** 2, weights=wt) * np.average((y - my) ** 2, weights=wt))
    r = float(wcorr(w))
    cnt = rng.multinomial(len(jock), np.full(len(jock), 1 / len(jock)), size=n_boot)
    bs = np.array([wcorr(w * c[blk]) if (w * c[blk]).sum() > 0 else np.nan for c in cnt])
    bs = bs[~np.isnan(bs)]
    slope = float(np.sum(w * (x - np.average(x, weights=w)) * y) / np.sum(w * (x - np.average(x, weights=w)) ** 2))
    return {"n_cells": len(keys), "n_jockeys": len(jock), "corr": r, "ci95": [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))],
            "slope_b_on_a": slope}


# ---- 実行 ---------------------------------------------------------------------------------
def adjacency_part(races, period, lane_b: dict, rng) -> dict:
    rows = []
    for r in races:
        if not (period[0] <= r.date <= period[1]):
            continue
        top = [x.number for x in r.runners if x.finish is not None and x.finish <= 3]
        if len(top) != 3 or len(r.runners) < 5:
            continue
        q = {x.number: x.q for x in r.runners}
        rows.append({"date": r.date, "obs": float(adjacent_any(top, list(q))), "exp": expected_adjacent(q),
                     "strong": lane_b.get(r.race_id)})
    out = {"all": _mean_diff(rows, rng)}
    bs = [abs(x["strong"]) for x in rows if x["strong"] is not None]
    if bs:
        cut = float(np.quantile(bs, 0.75))
        out["bias_strong(記述)"] = _mean_diff([x for x in rows if x["strong"] is not None and abs(x["strong"]) >= cut], rng)
        out["bias_other(記述)"] = _mean_diff([x for x in rows if x["strong"] is not None and abs(x["strong"]) < cut], rng)
    out["by_year"] = {y: _mean_diff([x for x in rows if x["date"][:4] == y], rng, 200).get("diff") for y in sorted({x["date"][:4] for x in rows})}
    return out


def _mean_diff(rows, rng, n_boot: int = N_BOOT) -> dict:
    if not rows:
        return {"n": 0}
    days = sorted({x["date"] for x in rows})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 3))
    for x in rows:
        arr[pos[x["date"]]] += (1, x["obs"], x["exp"])
    t = arr.sum(0)
    b = bootstrap(arr, rng, n_boot)
    db = (b[:, 1] - b[:, 2]) / b[:, 0]
    return {"n": len(rows), "obs": float(t[1] / t[0]), "exp": float(t[2] / t[0]), "diff": float((t[1] - t[2]) / t[0]),
            "ci95": [float(np.quantile(db, 0.025)), float(np.quantile(db, 0.975))]}


def jockey_part(races, ents, dist, halves) -> dict:
    """前半・後半の (騎手, セル) の件数・超過の和と騎手の全体の平均。"""
    out = []
    for lo, hi in halves:
        tot = defaultdict(lambda: [0, 0.0])
        cell = defaultdict(lambda: [0, 0.0])
        for r in races:
            if not (lo <= r.date <= hi):
                continue
            d = dist.get(r.race_id)
            for x in r.runners:
                j = jockey_key((ents.get((r.race_id, x.horse_id)) or {}).get("jockey"))
                if not j:
                    continue
                e = float(x.top3) - x.exp3
                tot[j][0] += 1
                tot[j][1] += e
                for c in cond_cells(r, d):
                    cell[(j, c)][0] += 1
                    cell[(j, c)][1] += e
        ok = {j for j, (n, _s) in tot.items() if n >= MIN_JOCKEY}
        out.append({k: (n, s, tot[k[0]][1] / tot[k[0]][0]) for k, (n, s) in cell.items() if k[0] in ok})
    return out


def load_jra():
    conn, races, mk = ml.prepare(JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
    dirs, conds = tb.load_meta(conn)
    ents = ml.load_entries(conn)
    dist = {rid: d for rid, d in conn.execute("SELECT race_id, distance_m FROM races")}
    lane = tb.build(races, JRA_PERIOD, dirs, conds)["races"]
    return races, ents, dist, {x["race_id"]: x.get("b_day") for x in lane}


def load_nar():
    conn, races, dirs, conds = nbc.load(NAR_PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    ents = ml.load_entries(conn)
    dist = {rid: d for rid, d in conn.execute("SELECT race_id, distance_m FROM races")}
    lane = tb.build(races, NAR_PERIOD, dirs, conds)["races"]
    return races, ents, dist, {x["race_id"]: x.get("b_day") for x in lane}


def apprentice_rows(races, ents, dist):
    g = lambda r, x: (ents.get((r.race_id, x.horse_id)) or {}).get("jockey")  # noqa: E731
    fns = {"H059": lambda r, x, e, s, p: j_apprentice(dist.get(r.race_id), g(r, x), True),
           "H059_long": lambda r, x, e, s, p: j_apprentice(dist.get(r.race_id), g(r, x), False)}
    return le.make_rows(races, JRA_PERIOD, ents, None, fns), fns


def counts(jra, nar) -> dict:
    races, ents, dist, _lane = jra
    rows, fns = apprentice_rows(races, ents, dist)
    out = {h: {"true": sum(1 for rw in rows if rw.flags.get(h)), "false": sum(1 for rw in rows if rw.flags.get(h) is False)} for h in fns}
    out["jra_races_adj"] = sum(1 for r in races if JRA_PERIOD[0] <= r.date <= JRA_PERIOD[1])
    out["nar_races_adj"] = sum(1 for r in nar[0] if NAR_PERIOD[0] <= r.date <= NAR_PERIOD[1])
    ja, jb = jockey_part(races, ents, dist, (("2021-01-01", "2022-12-31"), ("2023-01-01", "2024-12-31")))
    out["H062_cells"] = sum(1 for k in ja if k in jb and ja[k][0] >= MIN_CELL and jb[k][0] >= MIN_CELL)
    na, nb = jockey_part(nar[0], nar[1], nar[2], (("2024-01-01", "2025-03-31"), ("2025-04-01", "2026-06-30")))
    out["H063_cells"] = sum(1 for k in na if k in nb and na[k][0] >= MIN_CELL and nb[k][0] >= MIN_CELL)
    out["max_dates"] = {"jra": max(r.date for r in races), "nar": max(r.date for r in nar[0])}
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    jra, nar = load_jra(), load_nar()
    if max(r.date for r in jra[0]) > JRA_PERIOD[1] or max(r.date for r in nar[0]) > NAR_PERIOD[1]:
        raise SystemExit("期間の外を読んだ")
    if counts_only:
        return counts(jra, nar)
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    races, ents, dist, lane_j = jra
    rows, fns = apprentice_rows(races, ents, dist)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    app = {h: le.summarize(rows, h, deciles) for h in fns}
    sh, lg = app["H059"], app["H059_long"]
    app["did_short_minus_long(参考)"] = p86.did(sh["matched"].get("excess_top3"), lg["matched"].get("excess_top3"))
    ja, jb = jockey_part(races, ents, dist, (("2021-01-01", "2022-12-31"), ("2023-01-01", "2024-12-31")))
    na, nb = jockey_part(nar[0], nar[1], nar[2], (("2024-01-01", "2025-03-31"), ("2025-04-01", "2026-06-30")))
    out = {"commit": ml.git_head(), "jra_period": JRA_PERIOD, "nar_period": NAR_PERIOD, "counts": counts(jra, nar),
           "results": {"H059": app,
                       "H060": adjacency_part(races, JRA_PERIOD, lane_j, rng()),
                       "H061": adjacency_part(nar[0], NAR_PERIOD, nar[3], rng()),
                       "H062": persistence(ja, jb, rng(), N_BOOT),
                       "H063(記述)": persistence(na, nb, rng(), N_BOOT)},
           "note": "探索(α なし)。H059 は割合(0.01 = 1pt)、H060・H061 は隣どうしが入る割合の 実際 − 期待、H062・H063 は相関"}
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
