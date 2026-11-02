"""phase49 H014 調教タイムの探索(Stage 1。設計 reports/phase49_training_time_design.md v2.1 の 5〜6章)。読み取りのみ。

使い方:
  python scripts/h014_training_explore.py --counts   件数・NULL の割合・帰無の検出力(本物の3着内は使わない)。1回だけ
  python scripts/h014_training_explore.py --dev      Dev 2021〜2024 の探索(1回だけ。ユーザーの確認の後)
- 2024-12-31 より後は、調教の DB もレースの DB も読まない(LAST)。2025 は使い切り、2026-01〜09 は取り置き。
- 出すのは探索の優先度の材料だけ。回収率は出さない。「確認」「有意」とは書かない。
"""
from __future__ import annotations

import json
import math
import sqlite3
import statistics
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date as _date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h009_escape_pressure as hp  # noqa: E402
import h011_class_change as h11  # noqa: E402

TRAIN_DB = ROOT / "keiba_training.db"
OUT_DIR = ROOT / "reports" / "phase49_logs"
DEV = ("2021-01-01", "2024-12-31")
LAST = "2024-12-31"
TRAIN_FROM = "2019-01-01"
N_BOOT = 10_000
N_NULL = 200
EFFECT = 0.02          # 想定の効果 2pt(6.5)
M_PT = 1.0             # 実用の大きさ(6.5)
Z2 = 1.96              # 両側 5%
MIN_GROUP = 10         # z の集団の最小の頭数(5.1)
SLOPE_GAP = (0, "2023-05-29", "2023-09-27")      # 美浦の坂路が無い期間(1章)
WOOD_START = {0: "2021-07-27", 1: "2021-12-07"}
FEATS = ("T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8")
SUB = ("T1_d2", "T2_d2", "T8_d2")                 # 副次: 直前の週の窓の終わりを D−2 に(4章)
YEARS4 = ("2021", "2022", "2023", "2024")
YEARS3 = ("2022", "2023", "2024")
TARGET_YEARS = {"T1": YEARS4, "T2": YEARS4, "T3": YEARS4, "T8": YEARS4, "T1_d2": YEARS4, "T2_d2": YEARS4, "T8_d2": YEARS4,
                "T4": YEARS3, "T5": YEARS3, "T6": YEARS3, "T7": YEARS3}
SMALL_GOOD = {"T1", "T2", "T3", "T4", "T5", "T8", "T1_d2", "T2_d2", "T8_d2"}
N_QUANTITIES = 19      # 探索の規模(5.2)


def day(s: str) -> _date:
    return _date.fromisoformat(s)


def iso(d: _date) -> str:
    return d.isoformat()


# ---- z(中央値と MAD)--------------------------------------------------------------
def robust_z(values: list[float | None]) -> list[float | None]:
    """同じ集団の値 → z。NULL は NULL のまま。NULL でない値が 10 未満、または MAD = 0 なら全部 NULL(5.1)。"""
    xs = [v for v in values if v is not None]
    if len(xs) < MIN_GROUP:
        return [None] * len(values)
    med = statistics.median(xs)
    mad = statistics.median([abs(v - med) for v in xs]) * 1.4826
    if mad == 0:
        return [None] * len(values)
    return [None if v is None else (v - med) / mad for v in values]


def load_training(db: Path = TRAIN_DB, last: str = LAST) -> dict:
    """馬ごとの調教の一覧 [(日付, 時刻, 種類, トレセン, z_f4, z_lap1, f4 があるか)](日付・時刻の順)。z は日ごとの全頭で作る。"""
    c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    by_horse: dict = defaultdict(list)
    groups = defaultdict(list)
    for d, ce, t, h, f4, l1 in c.execute("SELECT date, center, time, horse_id, f4, lap1 FROM training_slope WHERE date BETWEEN ? AND ?",
                                         (TRAIN_FROM, last)):
        groups[("S", d, ce)].append((t, h, f4, l1))
    for d, ce, co, di, t, h, f4, l1 in c.execute(
            "SELECT date, center, course, direction, time, horse_id, f4, lap1 FROM training_wood WHERE date BETWEEN ? AND ?", (TRAIN_FROM, last)):
        groups[("W", d, ce, co, di)].append((t, h, f4, l1))
    c.close()
    for key, rows in groups.items():
        zf = robust_z([r[2] for r in rows])
        zl = robust_z([r[3] for r in rows])
        for (t, h, f4, _l1), a, b in zip(rows, zf, zl):
            by_horse[h].append((key[1], t, key[0], key[2], a, b, f4 is not None))
    for h in by_horse:
        by_horse[h].sort()
    return dict(by_horse)


# ---- データのある期間(5.1)-----------------------------------------------------------
def slope_ok(center: int | None, d0: _date, d1: _date) -> bool:
    centers = (0, 1) if center is None else (center,)
    for ce in centers:
        if ce == SLOPE_GAP[0] and not (d1 < day(SLOPE_GAP[1]) or d0 > day(SLOPE_GAP[2])):
            return False
    return True


def wood_ok(center: int | None, d0: _date) -> bool:
    centers = (0, 1) if center is None else (center,)
    return all(d0 >= day(WOOD_START[ce]) for ce in centers)


def all4_ok(d0: _date, d1: _date) -> bool:
    return slope_ok(None, d0, d1) and wood_ok(None, d0)


# ---- 特徴(5.2)---------------------------------------------------------------------
def window(recs: list, d0: _date, d1: _date) -> list:
    dates = [r[0] for r in recs]
    return recs[bisect_left(dates, iso(d0)):bisect_right(dates, iso(d1))]


def horse_center(recs: list, D: _date) -> int | None:
    w = window(recs, D - timedelta(days=90), D - timedelta(days=1))
    if not w:
        return None
    cnt = Counter(r[3] for r in w)
    return sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def best_slope(w: list) -> tuple | None:
    s = [r for r in w if r[2] == "S" and r[4] is not None]
    return min(s, key=lambda r: (r[4], r[0], r[1])) if s else None


def self_diff(recs: list, best: tuple | None) -> float | None:
    if best is None:
        return None
    bd = day(best[0])
    past = [r[4] for r in window(recs, bd - timedelta(days=365), bd - timedelta(days=1)) if r[2] == "S" and r[4] is not None]
    return best[4] - statistics.median(past) if len(past) >= 3 else None


def features(recs: list, D: _date) -> dict:
    """1 頭・1 レースの特徴。レースの日 D は含めない(D−1 まで)。"""
    ce = horse_center(recs, D)
    f: dict = {k: None for k in FEATS + SUB}
    f["center"] = ce
    d1, d7, d8, d14, d2 = (D - timedelta(days=k) for k in (1, 7, 8, 14, 2))
    if slope_ok(ce, d7, d1):
        b = best_slope(window(recs, d7, d1))
        if b is not None:
            f["T1"], f["T2"] = b[4], b[5]
            f["T8"] = self_diff(recs, b)
    if slope_ok(ce, d7, d2):
        b2 = best_slope(window(recs, d7, d2))
        if b2 is not None:
            f["T1_d2"], f["T2_d2"] = b2[4], b2[5]
            f["T8_d2"] = self_diff(recs, b2)
    if slope_ok(ce, d14, d8):
        b3 = best_slope(window(recs, d14, d8))
        if b3 is not None:
            f["T3"] = b3[4]
    w14 = window(recs, d14, d1)
    if wood_ok(ce, d14):
        wood = [r for r in w14 if r[2] == "W"]
        if wood:
            last = max(wood, key=lambda x: (x[0], x[1]))   # 日付・時刻が最も遅い 1 本
            f["T4"], f["T5"] = last[4], last[5]
    if all4_ok(d14, d1):
        n = sum(1 for r in w14 if r[6])
        f["T6"], f["T7"] = n, int(n == 0)
    return f


# ---- 行 ------------------------------------------------------------------------------
def rows_of(end: str = LAST) -> tuple[list[dict], list]:
    import h010_jockey_condition as hj
    from fade_check import materialize
    if end > LAST:
        raise RuntimeError("2024-12-31 より後は読まない")
    races, _k, _r = hj.build(end)
    races = [r for r in races if DEV[0] <= r.date <= end]
    conn = materialize(end=end)
    meta = {rid: (c, n) for rid, c, n in conn.execute("SELECT race_id, conditions, race_name FROM races")}
    tr = load_training(last=min(end, LAST))
    rows = []
    for ri, r in enumerate(races):
        D = day(r.date)
        cond, name = meta.get(r.race_id, (None, None))
        for i, hid in enumerate(r.keys):
            f = features(tr.get(hid, []), D)
            rows.append({"race_id": r.race_id, "date": r.date, "year": r.date[:4], "horse_id": hid, "i": i, "ri": ri,
                         "exp3": float(r.exp3[i]), "top3": float(r.top3[i]), "track": r.race_id[4:6], "surface": r.surface,
                         "distance": r.distance, "cls": h11.class_rank(cond, name), **f})
    return rows, races


# ---- 群(6.2)-------------------------------------------------------------------------
def flags(rows: list[dict], feat: str) -> list:
    """良い群 True・悪い群 False・中間/対象外 None。年ごとの 20・80 パーセンタイル(境目と同じ値は同じ側)。"""
    out = [None] * len(rows)
    years = TARGET_YEARS[feat]
    if feat == "T7":
        for j, rw in enumerate(rows):
            if rw["year"] in years and rw["T7"] is not None:
                out[j] = rw["T7"] == 0
        return out
    for y in years:
        idx = [j for j, rw in enumerate(rows) if rw["year"] == y and rw[feat] is not None]
        if not idx:
            continue
        v = np.array([rows[j][feat] for j in idx], dtype=float)
        lo, hi = np.quantile(v, 0.2), np.quantile(v, 0.8)
        for j, x in zip(idx, v):
            low, high = x <= lo, x >= hi
            if low and high:
                continue
            if feat in SMALL_GOOD:
                out[j] = True if low else False if high else None
            else:
                out[j] = True if high else False if low else None
    return out


def diff(rows: list[dict], fl: list, val: np.ndarray, n_boot: int = N_BOOT, seed: int = 0) -> dict:
    """良い群 − 悪い群 の超過の差を、期待3着内率の十分位で重みづけ(印は matched_diff と同じ)。開催日ブロックのブートストラップ。"""
    sel = [j for j, f in enumerate(fl) if f is not None]
    if not sel:
        return {"n_good": 0, "n_bad": 0}
    flag = np.array([fl[j] for j in sel])
    v = val[sel]
    st = np.array([int(np.searchsorted(h11.DEC_EDGES, rows[j]["exp3"])) for j in sel])
    ns = len(h11.DEC_EDGES) + 1
    bk, nb = hp.day_blocks([rows[j]["date"] for j in sel])
    arr = h11.strat_sums(flag, v, st, bk, nb, ns)
    est = float(h11.strat_diff(arr.sum(0), ns)[0])
    out = {"n_good": int(flag.sum()), "n_bad": int((~flag).sum()), "diff_pt": est * 100}
    if n_boot:
        rng = np.random.default_rng(seed)
        bs = np.concatenate([h11.strat_diff(c @ arr, ns) for c in hp.boot_counts(nb, rng, n_boot)])
        bs = bs[~np.isnan(bs)]
        out.update({"ci95_pt": [float(np.quantile(bs, 0.025) * 100), float(np.quantile(bs, 0.975) * 100)],
                    "se_pt": float(np.std(bs) * 100),
                    "ci_bonf_pt": [float(np.quantile(bs, 0.025 / N_QUANTITIES) * 100), float(np.quantile(bs, 1 - 0.025 / N_QUANTITIES) * 100)]})
    return out


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def null_power(rows: list[dict], all_flags: dict) -> dict:
    """物差しの確率から3着内を作り直した帰無で、差の標準偏差と 2pt の効果の検出力(本物の3着内は使わない)。"""
    rid = [rw["race_id"] for rw in rows]
    starts = np.array([j for j in range(len(rows)) if j == 0 or rid[j] != rid[j - 1]])
    race_of = np.repeat(np.arange(len(starts)), np.diff(np.append(starts, len(rows))))
    exp3 = np.array([rw["exp3"] for rw in rows])
    score = np.log(np.clip(exp3, 1e-6, None))
    rng = np.random.default_rng(0)
    sims = {k: [] for k in all_flags}
    for s in range(N_NULL):
        fin = hp.sample_top3(score, race_of, starts, rng)
        y = np.zeros(len(rows))
        for st_, f in zip(starts, fin):
            y[st_ + f] = 1.0
        val = y - exp3
        for k, fl in all_flags.items():
            sims[k].append(diff(rows, fl, val, n_boot=0).get("diff_pt", float("nan")))
        if (s + 1) % 20 == 0:
            print(f"[sim] {s + 1}/{N_NULL}", file=sys.stderr, flush=True)
    out = {}
    for k, v in sims.items():
        sd = float(np.nanstd(v))
        out[k] = {"null_sd_pt": sd, "null_mean_pt": float(np.nanmean(v)),
                  "power_2pt": float(1 - _ncdf(Z2 - EFFECT * 100 / sd) + _ncdf(-Z2 - EFFECT * 100 / sd)) if sd > 0 else None}
    return out


def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def git_head() -> str:
    import market_lore_check as ml
    return ml.git_head()


# ---- --counts ------------------------------------------------------------------------
def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(1回だけ)")
    rows, races = rows_of()
    out = {"commit": git_head(), "rows": len(rows), "races": len(races), "by_year": dict(Counter(rw["year"] for rw in rows))}
    nulls = {}
    for k in FEATS + SUB:
        yrs = TARGET_YEARS[k]
        tgt = [rw for rw in rows if rw["year"] in yrs]
        nulls[k] = {"target_years": list(yrs), "rows": len(tgt), "non_null": sum(1 for rw in tgt if rw[k] is not None)}
    out["non_null"] = nulls
    out["center_unknown"] = sum(1 for rw in rows if rw["center"] is None)
    out["T7_by_venue(件数だけ)"] = dict(Counter((venue(rw["track"]), rw["T7"]) for rw in rows if rw["T7"] is not None and rw["year"] in YEARS3))
    out["T7_by_venue(件数だけ)"] = {f"{a}_{b}": n for (a, b), n in out["T7_by_venue(件数だけ)"].items()}
    fl = {k: flags(rows, k) for k in FEATS + SUB}
    out["groups"] = {k: {"good": sum(1 for f in v if f is True), "bad": sum(1 for f in v if f is False)} for k, v in fl.items()}
    out["power"] = null_power(rows, fl)
    out["status"] = {k: ("検出力不足(2pt の効果の検出力が 50% 未満)" if (out["power"][k]["power_2pt"] or 0) < 0.5 else "検出力あり")
                     for k in fl}
    _write("counts.json", out)
    return out


def venue(track: str) -> str:
    return "北海道" if track in ("01", "02") else "小倉" if track == "10" else "その他"


# ---- --dev ---------------------------------------------------------------------------
def run_dev() -> dict:
    if (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev.json が既にあります(1回だけ)")
    cnt = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    rows, races = rows_of()
    y = np.array([rw["top3"] for rw in rows])
    e_mkt = y - np.array([rw["exp3"] for rw in rows])
    p_v2 = h11.crossfit(rows, "v2")
    p_a1 = h11.crossfit(rows, "a1")
    e_v2, e_a1 = y - p_v2, y - p_a1
    out = {"commit": git_head(), "M_pt": M_PT, "n_quantities": N_QUANTITIES, "results": {}}
    for k in FEATS + SUB:
        fl = flags(rows, k)
        res = {"status_counts": cnt["status"][k], "market": diff(rows, fl, e_mkt)}
        res["by_year"] = {yy: diff(rows, [f if rows[j]["year"] == yy else None for j, f in enumerate(fl)], e_mkt, n_boot=0).get("diff_pt")
                          for yy in TARGET_YEARS[k]}
        halves = ((("2021", "2022"), ("2023", "2024")) if len(TARGET_YEARS[k]) == 4 else (("2022",), ("2023", "2024")))
        res["halves"] = {"-".join(h): diff(rows, [f if rows[j]["year"] in h else None for j, f in enumerate(fl)], e_mkt, n_boot=0)
                         for h in halves}
        if k in SUB:
            out["results"][k] = res
            continue
        res["v2_increment"] = diff(rows, fl, e_v2)
        res["a1_increment(参考)"] = diff(rows, fl, e_a1, n_boot=1000)
        strata = {"center": lambda rw: rw["center"], "surface": lambda rw: rw["surface"],
                  "distance": lambda rw: ("〜1400" if (rw["distance"] or 0) <= 1400 else "1401〜1800" if rw["distance"] <= 1800 else "1801〜"),
                  "class": lambda rw: h11.CLASSES[rw["cls"]]}
        if k == "T7":
            strata["venue"] = lambda rw: venue(rw["track"])
        res["strata"] = {nm: {str(v): diff(rows, [f if fn(rows[j]) == v else None for j, f in enumerate(fl)], e_mkt, n_boot=0)
                              for v in sorted({fn(rw) for rw in rows}, key=str)} for nm, fn in strata.items()}
        res["v2_corr_max_abs"] = v2_corr(rows, races, k)
        res["stage2_power"] = stage2_power(rows, res["v2_increment"], k)
        out["results"][k] = res
    _write("dev.json", out)
    return out


def v2_corr(rows, races, feat) -> dict:
    """特徴と v2 の 41 特徴の順位相関の絶対値の最大(対象の年・NULL でない行)。"""
    idx = [j for j, rw in enumerate(rows) if rw["year"] in TARGET_YEARS[feat] and rw[feat] is not None]
    if len(idx) < 100:
        return {"n": len(idx)}
    f = np.array([rows[j][feat] for j in idx], dtype=float)
    X = np.array([races[rows[j]["ri"]].X[rows[j]["i"]] for j in idx], dtype=float)
    from scipy.stats import rankdata   # 同じ値は平均の順位(argsort だと同じ値の並びが行の順になり、見かけの相関が出る)
    rf = rankdata(f)
    best = (0.0, None)
    for c in range(X.shape[1]):
        col = X[:, c]
        ok = ~np.isnan(col)
        if ok.sum() < 100 or np.nanstd(col) == 0:
            continue
        rc = rankdata(col[ok])
        r = abs(float(np.corrcoef(rf[ok], rc)[0, 1]))
        if r > best[0]:
            best = (r, hp.V2N[c] if hasattr(hp, "V2N") else c)
    return {"n": len(idx), "max_abs_spearman": best[0], "feature": best[1]}


def stage2_power(rows, inc: dict, feat: str) -> dict:
    """6.5: Forward 1 ブロック = Dev の 1 年あたりの件数の 1/2。効果量 = Dev の点推定の半分、片側 0.025、上限 2 ブロック。"""
    if "se_pt" not in inc:
        return {}
    n_years = len(TARGET_YEARS[feat])
    eff = inc["diff_pt"] / 2
    res = {}
    for blocks in (1, 2):
        frac = (blocks * 0.5) / n_years           # Forward の件数 / Dev の件数
        se = inc["se_pt"] / math.sqrt(frac)
        res[f"{blocks}_block"] = float(1 - _ncdf(1.96 - abs(eff) / se)) if se > 0 else None
    res["effect_assumed_pt"] = eff
    return res


def main(argv: list[str]) -> int:
    if "--counts" in argv:
        out = run_counts()
        print(json.dumps({k: out[k] for k in ("rows", "races", "non_null", "groups", "status")}, ensure_ascii=False, indent=1))
        return 0
    if "--corr" in argv:
        # dev.json の v2_corr_max_abs は同じ値の順位の付け方の不具合があった(2026-10-10)。記述の量だけを正しい順位で出し直す
        rows, races = rows_of()
        out = {"commit": git_head(), "note": "dev.json の v2_corr_max_abs の訂正(同じ値に平均の順位)。判定・優先度には使わない記述の量",
               "v2_corr_max_abs": {k: v2_corr(rows, races, k) for k in FEATS}}
        _write("corr_fix.json", out)
        print(json.dumps(out, ensure_ascii=False, indent=1, default=float))
        return 0
    if "--dev" in argv:
        run_dev()
        print("reports/phase49_logs/dev.json に書きました")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
