"""phase334 騎手の距離の得意は続くか(記述)。設計 reports/phase334_jockey_distance_design.md

A 地方(主): 場 × 騎手 × 距離そのものの「組の超過 − その場のその騎手の全騎乗の超過」が前半から後半へ続くか。
B 中央・C 地方: phase90(H062・H063)と同じ作りのまま、距離の組だけを取り出す。
使い方: --counts(件数だけ)/ --run(1 回だけ。run.json があれば止まる)。
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_jockey_track as njt  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase334_logs"
MIN_CELL = 100  # 組は前半・後半それぞれ 100 騎乗以上
MIN_DISTS = 2  # 同じ場 × 騎手で 2 つ以上の距離が残る物だけ
N_BOOT = 10_000
TOP_SHARE = 0.20
MIN_FIT = 3000  # 感度 A2: 場 × 距離ごとの見込みの当てはめに要る騎乗数
P90_EXPECT = {"B": (983, 0.05227889833820499), "C": (1409, 0.019973959583585922)}  # phase90 の explore.json


# ---- A 地方 -------------------------------------------------------------------------------
def load_nar(db=njt.NAR_DB, frm: str = njt.FROM, to: str = njt.TO):
    """窓の中の騎乗 (場, 日付, 騎手, 距離, 3着内, Harville の3着内, 頭数の区分)。帯広・4 頭以下・取消は除く。"""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    races = {rid: (d, tc, m) for rid, d, tc, m in c.execute(
        "select race_id, date, track_code, distance_m from races where date between ? and ? and track_code <> '65'",
        (frm, to))}
    by_race = defaultdict(list)
    for rid, jid, fin, odds in c.execute("select race_id, jockey_id, finish_position, win_odds from entries"):
        if rid in races and odds and odds > 0:
            by_race[rid].append((jid, fin, odds))
    rows = []
    for rid, ents in by_race.items():
        if len(ents) < 5:
            continue
        d, tc, m = races[rid]
        inv = np.array([1 / e[2] for e in ents])
        h3 = njt.harville_top3(inv / inv.sum())
        hcb = 0 if len(ents) <= 7 else 1 if len(ents) <= 11 else 2
        for (jid, fin, _odds), hi in zip(ents, h3):
            rows.append((tc, d, jid, m, int(fin is not None and fin <= 3), float(hi), hcb))
    return rows


def expected_top3(rows, by_dist: bool = False) -> np.ndarray:
    """phase189 と同じ、場ごと・頭数の区分つきのロジスティック補正をかけた 3着内の見込み。
    by_dist(感度 A2): 場 × 距離ごとに当てはめる(MIN_FIT 騎乗に満たない距離はその場の残りでまとめる)。"""
    grp = [r[0] for r in rows]
    if by_dist:
        n = defaultdict(int)
        for r in rows:
            n[(r[0], r[3])] += 1
        grp = [(r[0], r[3]) if n[(r[0], r[3])] >= MIN_FIT else (r[0], None) for r in rows]
    tc_a = np.empty(len(rows), dtype=object)
    tc_a[:] = grp
    top_a, h_a = np.array([r[4] for r in rows], float), np.array([r[5] for r in rows], float)
    hcb_a = np.array([r[6] for r in rows], int)
    e3 = np.zeros(len(rows))
    for tc in set(grp):
        m = np.array([g == tc for g in grp])
        l3 = njt.logit(h_a[m])
        X = np.column_stack([np.ones(m.sum()), hcb_a[m] == 1, hcb_a[m] == 2, l3 ** 2, l3]).astype(float)
        e3[m] = 1 / (1 + np.exp(-X @ njt.fit_logistic(X, top_a[m])))
    return e3


def half_cells(rides) -> dict:
    """rides: (騎手, 場, 距離, 超過) の並び(1 つの半分)。
    (騎手, 場, 距離) → (騎乗数, 超過の和, その場のその騎手の全騎乗の超過の平均)。"""
    tot, cell = defaultdict(lambda: [0, 0.0]), defaultdict(lambda: [0, 0.0])
    for jid, tc, dist, ex in rides:
        if not jid or not dist:
            continue
        tot[(jid, tc)][0] += 1
        tot[(jid, tc)][1] += ex
        cell[(jid, tc, dist)][0] += 1
        cell[(jid, tc, dist)][1] += ex
    return {k: (n, s, tot[k[:2]][1] / tot[k[:2]][0]) for k, (n, s) in cell.items()}


def nar_halves(rows, split: str = njt.SPLIT, by_dist: bool = False):
    e3 = expected_top3(rows, by_dist)
    a = half_cells((r[2], r[0], r[3], r[4] - e) for r, e in zip(rows, e3) if r[1] < split)
    b = half_cells((r[2], r[0], r[3], r[4] - e) for r, e in zip(rows, e3) if r[1] >= split)
    return a, b


def nar_keys(a: dict, b: dict) -> list:
    ok = [k for k in a if k in b and a[k][0] >= MIN_CELL and b[k][0] >= MIN_CELL]
    per = defaultdict(int)
    for k in ok:
        per[k[:2]] += 1
    return sorted(k for k in ok if per[k[:2]] >= MIN_DISTS)


# ---- 続くか(A・B・C で同じ) ---------------------------------------------------------------
def deviations(keys, a, b):
    x = np.array([a[k][1] / a[k][0] - a[k][2] for k in keys])
    y = np.array([b[k][1] / b[k][0] - b[k][2] for k in keys])
    w = np.array([min(a[k][0], b[k][0]) for k in keys], float)
    return x, y, w


def persist(keys, a, b, n_boot: int = N_BOOT, seed: int = 0) -> dict:
    """前半の値と後半の値の重みつき相関・共分散(本当のばらつき)・傾き・上位 − 下位。区間は騎手ごとの復元抽出。"""
    x, y, w = deviations(keys, a, b)
    jock = sorted({k[0] for k in keys})
    jpos = {j: i for i, j in enumerate(jock)}
    blk = np.array([jpos[k[0]] for k in keys])
    lo_c, hi_c = np.quantile(x, [TOP_SHARE, 1 - TOP_SHARE])
    top, bot = x >= hi_c, x <= lo_c

    def stats(wt):
        mx, my = np.average(x, weights=wt), np.average(y, weights=wt)
        cov = np.average((x - mx) * (y - my), weights=wt)
        vx, vy = np.average((x - mx) ** 2, weights=wt), np.average((y - my) ** 2, weights=wt)
        tb = (np.average(y[top], weights=wt[top]) - np.average(y[bot], weights=wt[bot])
              if wt[top].sum() > 0 and wt[bot].sum() > 0 else np.nan)
        return cov / np.sqrt(vx * vy), cov, cov / vx, tb

    r, cov, slope, tb = stats(w)
    rng = np.random.default_rng(seed)
    cnt = rng.multinomial(len(jock), np.full(len(jock), 1 / len(jock)), size=n_boot)
    bs = np.array([stats(w * c[blk]) for c in cnt if (w * c[blk]).sum() > 0])
    q = lambda i: [float(v) for v in np.nanquantile(bs[:, i], [0.025, 0.975])]  # noqa: E731
    sd = lambda v: float(np.sqrt(max(v, 0.0)) * 100)  # noqa: E731
    cov_ci = q(1)
    return {"n_cells": len(keys), "n_jockeys": len(jock), "corr": float(r), "corr_ci95": q(0),
            "true_sd_pt": sd(cov), "true_sd_pt_upper": sd(cov_ci[1]), "cov": float(cov), "cov_ci95": cov_ci,
            "slope_b_on_a": float(slope), "slope_ci95": q(2),
            "top_minus_bottom_second_pt": float(tb * 100), "top_minus_bottom_ci95_pt": [v * 100 for v in q(3)],
            "top_cells": int(top.sum()), "bottom_cells": int(bot.sum()),
            "first_half_top_mean_pt": float(np.average(x[top], weights=w[top]) * 100),
            "first_half_bottom_mean_pt": float(np.average(x[bot], weights=w[bot]) * 100)}


def count_summary(keys, a, b) -> dict:
    """件数だけ(結果は出さない)。"""
    n = np.array([min(a[k][0], b[k][0]) for k in keys])
    out = {"n_cells": len(keys), "n_jockeys": len({k[0] for k in keys}),
           "rides_first": int(sum(a[k][0] for k in keys)), "rides_second": int(sum(b[k][0] for k in keys))}
    if len(keys):
        out["min_half_rides_quartiles"] = [int(v) for v in np.quantile(n, [0.25, 0.5, 0.75])]
    return out


# ---- B・C phase90 と同じ作り ------------------------------------------------------------------
def load_p90():
    spec = importlib.util.spec_from_file_location("phase90_lore_misc", ROOT / "scripts" / "archive" / "phase90_lore_misc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def p90_halves(p90):
    races, ents, dist, _ = p90.load_jra()
    nar = p90.load_nar()
    if max(r.date for r in races) > p90.JRA_PERIOD[1] or max(r.date for r in nar[0]) > p90.NAR_PERIOD[1]:
        raise SystemExit("期間の外を読んだ")
    jb = p90.jockey_part(races, ents, dist, (("2021-01-01", "2022-12-31"), ("2023-01-01", "2024-12-31")))
    nb = p90.jockey_part(nar[0], nar[1], nar[2], (("2024-01-01", "2025-03-31"), ("2025-04-01", "2026-06-30")))
    return {"B": jb, "C": nb}


def p90_keys(p90, a, b, only_dist: bool) -> list:
    keys = [k for k in a if k in b and a[k][0] >= p90.MIN_CELL and b[k][0] >= p90.MIN_CELL]
    return sorted(k for k in keys if not only_dist or k[1].startswith("dist:"))


# ---- 実行 ---------------------------------------------------------------------------------
def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def write(name: str, out: dict) -> str:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    data = json.dumps(out, ensure_ascii=False, indent=1, default=float).encode("utf-8")
    (OUT_DIR / name).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def main(mode: str) -> dict:
    if mode == "run" and (OUT_DIR / "run.json").exists():
        raise SystemExit("run.json がある(1 回だけ)")
    t0 = time.time()
    rows = load_nar()
    max_date = max(r[1] for r in rows)
    if max_date > njt.TO:
        raise SystemExit("期間の外を読んだ")
    a, b = nar_halves(rows)
    keys = nar_keys(a, b)
    p90 = load_p90()
    halves = p90_halves(p90)
    out = {"commit": git_head(), "mode": mode, "nar_period": [njt.FROM, njt.TO], "split": njt.SPLIT,
           "nar_rows": len(rows), "nar_max_date": max_date, "min_cell": MIN_CELL, "min_dists": MIN_DISTS}
    per_track = defaultdict(int)
    for k in keys:
        per_track[njt.TRACK.get(k[1], k[1])] += 1
    out["counts"] = {"A": {**count_summary(keys, a, b), "cells_per_track": dict(per_track)}}
    for name, (ha, hb) in halves.items():
        out["counts"][name] = {"all_cells": len(p90_keys(p90, ha, hb, False)),
                               **count_summary(p90_keys(p90, ha, hb, True), ha, hb)}
        if out["counts"][name]["all_cells"] != P90_EXPECT[name][0]:
            raise SystemExit(f"{name}: 全部の組の数が phase90 と合わない {out['counts'][name]['all_cells']}")
    if mode == "counts":
        out["elapsed_sec"] = round(time.time() - t0, 1)
        out["sha256"] = write("counts.json", out)
        return out
    prev = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))  # 守り: 前の段(counts)と件数が同じ
    if (prev["nar_rows"], prev["counts"]["A"]["n_cells"]) != (len(rows), len(keys)):
        raise SystemExit(f"A: counts.json と件数が合わない {len(rows)} 騎乗・{len(keys)} 組")
    res = {}
    for name, (ha, hb) in halves.items():  # 守り: 全部の組で前の相関を再現してから距離だけを読む
        allr = persist(p90_keys(p90, ha, hb, False), ha, hb)
        if abs(allr["corr"] - P90_EXPECT[name][1]) > 1e-6:
            raise SystemExit(f"{name}: 全部の組の相関が phase90 と合わない {allr['corr']}")
        res[name] = {"all_corr_reproduced": allr["corr"], "dist_only": persist(p90_keys(p90, ha, hb, True), ha, hb)}
    res["A"] = persist(keys, a, b)
    a2, b2 = nar_halves(rows, by_dist=True)  # 感度: 見込みを場 × 距離ごとに当てはめる(組は A と同じ)
    res["A2_fit_by_distance"] = persist(keys, a2, b2)
    out["results"] = res
    out["note"] = "記述(α なし)。値は割合(0.01 = 1pt)、*_pt は pt。主は A の相関"
    out["elapsed_sec"] = round(time.time() - t0, 1)
    sha = write("run.json", out)
    return {**out, "sha256": sha}


if __name__ == "__main__":
    if "--counts" in sys.argv:
        r = main("counts")
        print(json.dumps(r, ensure_ascii=False, indent=1, default=float))
    elif "--run" in sys.argv:
        r = main("run")
        print(json.dumps({"sha256": r["sha256"], "elapsed_sec": r["elapsed_sec"]}, ensure_ascii=False))
    else:
        raise SystemExit("--counts か --run")
