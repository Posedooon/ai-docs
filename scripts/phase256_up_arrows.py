"""phase256 上がりやすい馬の矢印(›››)の確かめ(reports/phase256_up_arrows_design.md)。読み取りのみ・ネットワークなし。

- 1 走の「4角から詰めた分」: 順位(4角の順位 ÷ 頭数 − 着順 ÷ 頭数)・馬身(表の 4角の馬身 − タイム差 × 5)・上がり(上がり 3F の順位を 1〜0)。
- 近走の値 = 最大 5 走の和 ÷(走の数 + 1)。そのレースの前日までの走だけ(その日の走は、その日の全レースの後で足す)。
- 矢印: 値が正の馬を大きい順に k = max(1, round(頭数/6)) 頭ずつ ››› / ›› / ›。値が無い馬は「記録なし」。
- 使い方: python scripts/phase256_up_arrows.py --counts(件数だけ) / --run(1 回だけ、reports/phase256_logs/explore.json)
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict, deque
from itertools import groupby
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import corner_gaps as cg  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase87_front_bias as p87  # noqa: E402
import phase254_corner_bias as p254  # noqa: E402
import track_bias_check as tb  # noqa: E402

OUT = ROOT / "reports" / "phase256_logs" / "explore.json"
JRA_CHOOSE, JRA_CHECK = p254.JRA_CHOOSE, p254.JRA_CHECK
NAR_CHOOSE, NAR_CHECK = ("2024-04-01", "2025-03-31"), p254.NAR_CHECK
METRICS = ("rank", "len", "f3")
LEN_PER_SEC, CAP, K_RUNS = 5.0, 20.0, 5
DAY_VARIANT = {"jra": ("c3_0.75", 0.0897), "nar": ("c4_0.0", 0.1150)}  # phase254 の表示の版と |b| 上位 25% の境(effect_adj)
LEVELS = ("none", "0", "1", "2", "3")
DAY_TYPES = ("差し強め", "前残り強め", "それ以外")
N_BOOT = 1_000
MIN_CORR_RACES = 1_000


# ---- 部品(テストあり) -----------------------------------------------------------------------
def run_values(r, L4: dict[int, float] | None) -> dict[int, dict]:
    """1 レースの馬ごとの 3 通りの「詰めた分」。中止(着順なし)は全部 None。"""
    n = len(r.runners)
    nf3 = sum(1 for x in r.runners if x.f3_rank is not None)
    out = {}
    for x in r.runners:
        v = {m: None for m in METRICS}
        if x.finish is not None:
            if x.corner is not None:
                v["rank"] = x.corner - x.finish / n
            if L4 is not None and x.number in L4 and x.tdiff is not None:
                v["len"] = min(L4[x.number], CAP) - min(max(x.tdiff, 0.0) * LEN_PER_SEC, CAP)
            if x.f3_rank is not None and nf3 > 1:
                v["f3"] = 1.0 - (x.f3_rank - 1) / (nf3 - 1)
        out[x.number] = v
    return out


def score(vals) -> float | None:
    v = list(vals)[-K_RUNS:]
    return sum(v) / (len(v) + 1) if v else None


def arrows(scores: dict[int, float | None], n: int) -> dict[int, str]:
    """値が正の馬を大きい順に k 頭ずつ 3・2・1。値が無い馬は none、正でない馬は 0。"""
    k = max(1, round(n / 6))
    pos = sorted(((s, num) for num, s in scores.items() if s is not None and s > 0), key=lambda t: (-t[0], t[1]))
    out = {num: ("none" if s is None else "0") for num, s in scores.items()}
    for i, (_s, num) in enumerate(pos[:3 * k]):
        out[num] = str(3 - i // k)
    return out


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 5:
        return None
    ra, rb = p87.centered_rank(a), p87.centered_rank(b)
    if ra is None or rb is None or ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def evaluate(races, pages: dict, period: tuple[str, str], day_type: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """period のレースの馬ごとの矢印と結果、レースごとの順位相関。履歴は日付の順に、その日の全レースの後で足す。"""
    hist = defaultdict(lambda: {m: deque(maxlen=K_RUNS) for m in METRICS})
    rows, corr = [], []
    for d, grp in groupby(races, key=lambda r: r.date):
        grp = list(grp)
        if period[0] <= d <= period[1]:
            for r in grp:
                n = len(r.runners)
                act = {x.number: (x.corner - x.finish / n) if (x.corner is not None and x.finish is not None) else None
                       for x in r.runners}
                ar, rc = {}, {"date": d, "race_id": r.race_id}
                for m in METRICS:
                    sc = {x.number: score(hist[x.horse_id][m]) for x in r.runners}
                    ar[m] = arrows(sc, n)
                    pr = [(sc[k], act[k]) for k in sc if sc[k] is not None and act[k] is not None]
                    rc[m] = spearman([p[0] for p in pr], [p[1] for p in pr])
                corr.append(rc)
                for x in r.runners:
                    rows.append({"date": d, "race_id": r.race_id, "day": day_type.get(r.race_id, "それ以外"),
                                 "top3": float(x.top3), "exp3": float(x.exp3), "act": act[x.number],
                                 "place": (r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else None,
                                 **{f"a_{m}": ar[m][x.number] for m in METRICS}})
        for r in grp:
            s4 = (pages.get(r.race_id) or {}).get(4)
            vals = run_values(r, cg.parse_gaps(s4)[0] if s4 else None)
            for x in r.runners:
                for m in METRICS:
                    if vals[x.number][m] is not None:
                        hist[x.horse_id][m].append(vals[x.number][m])
    return rows, corr


def day_types(rs254: list[dict], variant: str, cut: float) -> dict[str, str]:
    out = {}
    for x in rs254:
        b = x["b"].get(variant)
        out[x["race_id"]] = ("それ以外" if b is None else "差し強め" if b >= cut else "前残り強め" if b <= -cut else "それ以外")
    return out


def diff_ci(sub: list[dict], seed: int = 0) -> dict:
    """3着内 − 見込み(pt)と開催日ブロックのブートストラップの 95%。"""
    if not sub:
        return {"n": 0}
    by = defaultdict(lambda: [0.0, 0])
    for x in sub:
        by[x["date"]][0] += x["top3"] - x["exp3"]
        by[x["date"]][1] += 1
    a = np.array(list(by.values()))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(a), (N_BOOT, len(a)))
    bs = a[idx, 0].sum(1) / a[idx, 1].sum(1)
    return {"n": len(sub), "days": len(a), "diff_pt": round(100 * a[:, 0].sum() / a[:, 1].sum(), 2),
            "ci95": [round(100 * float(np.quantile(bs, q)), 2) for q in (0.025, 0.975)]}


def choose_metric(corr: list[dict], period: tuple[str, str]) -> tuple[str, dict]:
    stat = {}
    for m in METRICS:
        v = [c[m] for c in corr if period[0] <= c["date"] <= period[1] and c[m] is not None]
        stat[m] = {"races": len(v), "mean": (float(np.mean(v)) if v else None)}
    ok = [m for m in METRICS if stat[m]["races"] >= MIN_CORR_RACES]
    return max(ok, key=lambda m: stat[m]["mean"]), stat


# ---- 読み込み -----------------------------------------------------------------------------
def load(region: str):
    if region == "jra":
        conn, races, _mk = ml.prepare(p254.JRA_PERIOD[1], fixed_market=tb._market(tb.P37_MARKET, "market"))
        dirs, _c = tb.load_meta(conn)
        period, db = p254.JRA_PERIOD, ROOT / "keiba.db"
        like = [f"https://race.netkeiba.com/race/result.html?race_id={y}%" for y in ("2023", "2024")]
    else:
        conn, races, dirs, _c = nbc.load(p254.NAR_PERIOD[1])
        ha.market(races, fit_period=le.NAR_FIT)
        period, db = p254.NAR_PERIOD, ROOT / "keiba_nar.db"
        like = [f"https://nar.netkeiba.com/race/result.html?race_id={y}%" for y in ("2024", "2025", "2026")]
    want = {r.race_id for r in races if period[0] <= r.date <= period[1]}
    pages, _st = p254.pages_cached(region, db, like, want)
    rs254, _chk = p254.build(races, period, dirs, p254.passing(conn, period), pages)
    v, cut = DAY_VARIANT[region]
    return races, pages, day_types(rs254, v, cut), max(r.date for r in races)


# ---- 集計 ---------------------------------------------------------------------------------
def level_table(rows: list[dict], m: str) -> dict:
    out = {}
    for lv in LEVELS:
        sub = [x for x in rows if x[f"a_{m}"] == lv]
        acts = [x["act"] for x in sub if x["act"] is not None]
        pl = [x["place"] for x in sub if x["place"] is not None]
        out[lv] = {**diff_ci(sub), "gain_pct": (round(100 * float(np.mean(acts)), 2) if acts else None),
                   "top3": (round(float(np.mean([x["top3"] for x in sub])), 4) if sub else None),
                   "exp3": (round(float(np.mean([x["exp3"] for x in sub])), 4) if sub else None),
                   "place_roi": (round(100 * float(np.mean(pl)), 1) if pl else None)}
    return out


def counts(rows: list[dict], period) -> dict:
    sel = [x for x in rows if period[0] <= x["date"] <= period[1]]
    return {"races": len({x["race_id"] for x in sel}), "horses": len(sel), "days": len({x["date"] for x in sel}),
            **{f"with_value_{m}": sum(1 for x in sel if x[f"a_{m}"] != "none") for m in METRICS},
            **{f"arrow3_{m}": sum(1 for x in sel if x[f"a_{m}"] == "3") for m in METRICS},
            "day_types_races": {t: len({x["race_id"] for x in sel if x["day"] == t}) for t in DAY_TYPES}}


def summarize(rows, corr, choose, check) -> dict:
    m, stat = choose_metric(corr, choose)
    chk = [x for x in rows if check[0] <= x["date"] <= check[1]]
    cstat = {mm: {"races": len(v), "mean": (float(np.mean(v)) if v else None)}
             for mm in METRICS for v in [[c[mm] for c in corr if check[0] <= c["date"] <= check[1] and c[mm] is not None]]}
    out = {"select_corr": stat, "chosen": m, "check_corr": cstat,
           "levels": {mm: level_table(chk, mm) for mm in METRICS}}
    len_rows = [x for x in chk if x["a_len"] != "none"]  # 馬身の値がある馬だけで 3 通りを並べる(同じ馬)
    out["levels_same_horses_as_len"] = {mm: level_table(len_rows, mm) for mm in METRICS}
    out["day_x_level"] = {t: {lv: diff_ci([x for x in chk if x["day"] == t and x[f"a_{m}"] == lv]) for lv in ("3", "2", "1", "0", "none")}
                          for t in DAY_TYPES}
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    res, meta = {}, {}
    for region, choose, check in (("jra", JRA_CHOOSE, JRA_CHECK), ("nar", NAR_CHOOSE, NAR_CHECK)):
        races, pages, dtypes, maxd = load(region)
        lim = p254.JRA_PERIOD[1] if region == "jra" else p254.NAR_PERIOD[1]
        if maxd > lim:
            raise SystemExit(f"期間の外を読んだ: {region} {maxd}")
        rows, corr = evaluate(races, pages, (choose[0], check[1]), dtypes)
        meta[region] = {"max_race_date": maxd, "counts": {"choose": counts(rows, choose), "check": counts(rows, check)}}
        if not counts_only:
            res[region] = summarize(rows, corr, choose, check)
    if counts_only:
        return {"meta": meta, "elapsed_sec": round(time.time() - t0, 1)}
    out = {"commit": ml.git_head(), "periods": {"jra": [JRA_CHOOSE, JRA_CHECK], "nar": [NAR_CHOOSE, NAR_CHECK]},
           "meta": meta, "results": res,
           "note": "探索(α なし)。gain_pct = そのレースで実際に 4角から詰めた順位(頭数の %)。diff_pt = 3着内 − 市場の見込み。"
                   "place_roi = 複勝の回収率(%)。day = phase254 の当日の偏り(前のレースだけ)"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False, default=float))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
