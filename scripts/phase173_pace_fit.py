"""phase173 ペースの見込み: 標準・手掛かりの当てはめ、試しの評価(基準は設計 4 章に固定)、本番の当てはめ。

  uv run python scripts/phase173_pace_fit.py counts   # 件数だけ(前半 3F は有無だけ、値は集計しない)
  uv run python scripts/phase173_pace_fit.py run      # 1 回。reports/phase173_logs/fit.json と config/pace_prob.json

答えは RA の前半 3F(RA_FILES の 4 本だけ。同じフォルダの main_target(H115・H116 の過去ブロック)は開かない)。
手掛かりは本体の DB の過去走(通過順位・走破時計・上がり 3F)。着順は「走った馬」と完走馬の選び出しにだけ使い、値は読まない。
設計 reports/phase173_pace_prob_design.md。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "jvhist"))

from keiba_ai import hana  # noqa: E402
from keiba_ai import pace_prob as pp  # noqa: E402
from keiba_ai.pace import raw_pace_value  # noqa: E402
import phase137_hana_fit as h137  # noqa: E402
import records as rc  # noqa: E402  scripts/jvhist/records.py

LOG = ROOT / "reports" / "phase173_logs"
FIT_JSON = LOG / "fit.json"
COUNTS_JSON = LOG / "counts.json"
RAW_DIR = ROOT / "data" / "raw" / "jravan" / "race_hist"
RA_YEARS = tuple(range(2021, 2025))
RA_FILES = tuple(f"dev_target_{y}.txt.gz" for y in RA_YEARS)  # 設計 2 章
F3_SLICE = slice(969, 972)  # 前半 3F(仕様の位置 970〜972、0.1 秒)
PLAN = {"hist": "2020-01-01", "fit": ("2021-01-01", "2023-12-31"), "test": ("2024-01-01", "2024-12-31"),
        "final": ("2021-01-01", "2024-12-31")}
TABLES = {"races": "race_id, date, track_code, race_name, surface, distance_m, track_condition, head_count, conditions",
          "entries": "race_id, horse_id, horse_number, jockey_id, finish_position, time, passing_order, final_3f"}
BANDS = (0.0, 0.2, 0.4, 0.6, 1.0000001)
BAND_MIN, RATIO_LO, RATIO_HI = 200, 0.85, 1.15
CORR_FLOOR = 0.10
N_BOOT, SEED = 2000, 0
P_FLOOR = 1e-6


class GuardError(ValueError):
    """読んではいけないファイル・年に触れた。"""


def read_first3f(names: tuple[str, ...] = RA_FILES, base: Path = RAW_DIR) -> dict[str, float]:
    """{race_id: 前半 3F(秒)}。成績版(区分 7)・障害を除く・値 > 0。names は RA_FILES の中だけ、開催年は 2021〜2024 だけ。"""
    bad = [n for n in names if n not in RA_FILES]
    if bad:
        raise GuardError(f"読む対象の外のファイル: {bad}")
    out: dict[str, float] = {}
    for name in names:
        with gzip.open(base / name, "rb") as f:
            for line in f:
                _spec, rec = rc.split_line(line)
                rec = rc.body(rec)
                if rc.record_type(rec) != "RA":
                    continue
                ra = rc.parse_ra(rec)
                if int(ra.race_id[:4]) not in RA_YEARS:
                    raise GuardError(f"{name} に 2021〜2024 の外のレース: {ra.race_id}")
                if ra.kind != "7" or ra.is_jump:
                    continue
                v = rec[F3_SLICE].decode("ascii", "replace")
                if v.isdigit() and int(v) > 0:
                    out[ra.race_id] = int(v) / 10
    return out


def read_days(conn) -> dict[str, dict[str, dict]]:
    """{date: {race_id: {条件, "raw": 前半の速さ(pace.raw_pace_value), "ents": [(horse_id, jockey_id, 馬番, 通過順, 着順の有無)]}}}。"""
    sql = (f"SELECT r.date, r.race_id, r.track_code, r.surface, r.distance_m, {hana.HEADS_SQL}, r.track_condition, r.race_name, "
           "r.conditions, e.horse_id, e.jockey_id, e.horse_number, e.passing_order, e.finish_position, e.time, e.final_3f "
           f"FROM entries e JOIN races r USING(race_id) WHERE {hana.eligible_sql(False)} ORDER BY r.date, r.race_id, e.horse_number")
    days: dict[str, dict[str, dict]] = defaultdict(dict)
    times: dict[str, list[dict]] = defaultdict(list)
    for d, rid, tc, sf, dist, heads, tcond, name, cond, hid, jid, num, po, fin, t, f3 in conn.execute(sql):
        r = days[d].setdefault(rid, {"track_code": tc, "surface": sf, "dist": dist, "heads": heads, "going": tcond,
                                     "race_name": name, "conditions": cond, "ents": []})
        r["ents"].append((hid, jid, num, po, fin is not None))
        times[rid].append({"time": t, "final_3f": f3, "finish_position": fin})
    for d in days:
        for rid, r in days[d].items():
            r["raw"] = raw_pace_value(times[rid], r["dist"])
    return days


def pace_stats_for(days: dict, start: str, end: str) -> dict:
    return pp.pace_stats([(r["track_code"], r["surface"], r["dist"], r["raw"]) for d in days if start <= d <= end
                          for r in days[d].values() if r["raw"] is not None])


def std_row(r: dict) -> dict:
    return {k: r[k] for k in ("track_code", "surface", "dist", "heads", "going", "race_name", "conditions")}


def collect(days: dict, start: str, end: str, hpart: dict, stats: dict, short: dict) -> tuple[list[dict], dict]:
    """start〜end のレースの手掛かり(過去走は前日まで)。ハナの確率は config の係数と p0(運用と同じ)。"""
    runs: dict[str, list[hana.Run]] = defaultdict(list)
    hz: dict[str, list[tuple[str, float]]] = defaultdict(list)
    jk = h137.Jockeys()
    out, skipped = [], {"small": 0, "no_number": 0}
    for d in sorted(days):
        if start <= d <= end:
            for rid, r in days[d].items():
                fin = [x for x in r["ents"] if x[4]]
                if len(fin) < pp.MIN_HEADS:
                    skipped["small"] += 1
                    continue
                if any(not x[2] for x in fin):
                    skipped["no_number"] += 1
                    continue
                heads = int(r["heads"] or len(fin))
                rows = []
                for hid, jid, num, _po, _f in fin:
                    rides, leads = jk.get(jid, d)
                    rows.append(hana.horse_features(hana.recent(runs.get(hid, []), d), int(num), heads, r["dist"],
                                                    hana.jockey_rate(rides, leads, hpart["p0"])))
                hp = hana.softmax_probs(rows, hpart["coef"])
                zs = [pp.horse_pace(hz.get(x[0], []), d) for x in fin]
                sk = f"{r['track_code']}|{pp.surface_key(r['surface'])}|{int(r['dist'])}" if r["dist"] else ""
                out.append({"rid": rid, "date": d, "feats": pp.race_features(rows, hp, zs, short.get(sk, 0.0)),
                            "std": {**std_row(r), "heads": heads}})
        for r in days[d].values():  # その日の走を過去走に足す(同じ日のレースは使わない)
            z = pp.pace_z(r["raw"], r["track_code"], r["surface"], r["dist"], stats)
            for hid, jid, _num, po, ran in r["ents"]:
                if not ran:
                    continue
                run = hana.parse_run(d, po, r["heads"], r["dist"])
                if run is not None:
                    if hid:
                        runs[hid].append(run)
                    jk.add(jid, d, run.led)
                if hid and z is not None:
                    hz[hid].append((d, z))
    return out, skipped


def groups_of(e: np.ndarray, t1: float, t2: float) -> np.ndarray:
    return np.where(e <= t1, 0, np.where(e > t2, 2, 1))


def fit_all(rows: list[dict], f3: dict[str, float]) -> dict:
    """標準 → 残差 e → 3 分位 → 手掛かりの最小二乗。rows は前半 3F のあるレースだけ。"""
    std = pp.fit_standard([r["std"] for r in rows], [f3[r["rid"]] for r in rows])
    s = np.array([pp.standard_value(r["std"], std) for r in rows], dtype=float)
    e = np.array([f3[r["rid"]] for r in rows]) - s
    t1, t2 = (float(x) for x in np.quantile(e, [1 / 3, 2 / 3]))
    X = np.column_stack([np.ones(len(rows)), np.array([r["feats"] for r in rows])])
    b, *_ = np.linalg.lstsq(X, e, rcond=None)
    resid = e - X @ b
    model = {"b0": float(b[0]), "coef": {n: float(v) for n, v in zip(pp.FEATURES, b[1:])},
             "sigma": float(np.sqrt(np.sum(resid ** 2) / (len(rows) - X.shape[1])))}
    rates = np.bincount(groups_of(e, t1, t2), minlength=3) / len(e)
    return {"std": std, "t1": t1, "t2": t2, "model": model, "rates": [float(x) for x in rates], "n": len(rows)}


def boot_corr(x: np.ndarray, y: np.ndarray, day: list[str]) -> list[float]:
    """開催日ブロックのブートストラップの 95% 区間。"""
    uniq = sorted(set(day))
    idx = {u: [] for u in uniq}
    for i, d in enumerate(day):
        idx[d].append(i)
    blocks = [np.array(idx[u]) for u in uniq]
    rng = np.random.default_rng(SEED)
    vals = []
    for _ in range(N_BOOT):
        sel = np.concatenate([blocks[j] for j in rng.integers(0, len(blocks), len(blocks))])
        vals.append(float(np.corrcoef(x[sel], y[sel])[0, 1]))
    return [float(np.quantile(vals, 0.025)), float(np.quantile(vals, 0.975))]


def evaluate(rows: list[dict], f3: dict[str, float], fit: dict) -> dict:
    keep = [r for r in rows if pp.standard_value(r["std"], fit["std"]) is not None]
    s = np.array([pp.standard_value(r["std"], fit["std"]) for r in keep], dtype=float)
    e = np.array([f3[r["rid"]] for r in keep]) - s
    eh = np.array([pp.predict(r["feats"], fit["model"]) for r in keep])
    P = np.array([pp.group_probs(x, fit["model"]["sigma"], fit["t1"], fit["t2"]) for x in eh])
    g = groups_of(e, fit["t1"], fit["t2"])
    day = [r["date"] for r in keep]
    ll = float(-np.mean(np.log(np.maximum(P[np.arange(len(g)), g], P_FLOOR))))
    base = float(-np.mean(np.log(np.maximum(np.array(fit["rates"])[g], P_FLOOR))))
    bands = {}
    for k, name in ((0, "速め"), (2, "遅め")):
        for lo, hi in zip(BANDS[:-1], BANDS[1:]):
            m = (P[:, k] >= lo) & (P[:, k] < hi)
            n = int(m.sum())
            bands[f"{name}|{lo:.1f}-{min(hi, 1.0):.1f}"] = {
                "n": n, "pred": float(P[m, k].mean()) if n else None, "actual": float((g[m] == k).mean()) if n else None,
                "ratio": float((g[m] == k).mean() / P[m, k].mean()) if n else None}
    corr = float(np.corrcoef(eh, e)[0, 1])
    front = np.array([r["feats"][pp.FEATURES.index("front")] for r in keep])
    by = {}
    for key, fn in (("芝", lambda r: pp.surface_key(r["std"]["surface"]) == "芝"), ("ダ", lambda r: pp.surface_key(r["std"]["surface"]) == "ダ"),
                    ("〜1400", lambda r: r["std"]["dist"] <= 1400), ("1500〜1800", lambda r: 1500 <= r["std"]["dist"] <= 1800),
                    ("1900〜", lambda r: r["std"]["dist"] >= 1900)):
        m = np.array([fn(r) for r in keep])
        by[key] = {"n": int(m.sum()), "corr": float(np.corrcoef(eh[m], e[m])[0, 1]) if m.sum() > 2 else None}
    return {"n": len(keep), "dropped_no_std": len(rows) - len(keep), "corr": corr, "corr_ci": boot_corr(eh, e, day),
            "logloss": ll, "logloss_base": base, "bands": bands,
            "rec_front_corr": float(np.corrcoef(-front, e)[0, 1]),  # 記録: pace.py の pressure と同じ定義の量(符号は速い = 正)
            "rec_by": by, "rec_mean_max_prob": float(P.max(axis=1).mean()),
            "rec_going_missing": sum(1 for r in keep if (r["std"].get("going") or "") not in pp.GOINGS)}


def criteria(m: dict) -> dict:
    c1 = m["corr_ci"][0] > CORR_FLOOR
    c2 = m["logloss"] < m["logloss_base"]
    used = {k: v for k, v in m["bands"].items() if v["n"] >= BAND_MIN}
    c3 = all(RATIO_LO <= v["ratio"] <= RATIO_HI for v in used.values())
    return {"c1_corr_lower_gt_0.10": c1, "c2_logloss_lt_base": c2, "c3_bands_0.85_1.15": c3,
            "bands_used": sorted(used), "show": bool(c1 and c2 and c3)}


def head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_conn():
    from db_window import describe, load_window

    conn = load_window(PLAN["hist"], PLAN["final"][1], TABLES)
    return conn, describe(conn, PLAN["hist"], PLAN["final"][1], TABLES)


def counts() -> dict:
    conn, desc = load_conn()
    days = read_days(conn)
    has = set(read_first3f())  # 有無だけ(値は集計しない)
    short = pp.first_corner_short()
    by_year: dict[str, dict] = defaultdict(lambda: {"races": 0, "heads_ok": 0, "with_f3": 0, "going_blank": 0, "short1c": 0})
    for d in days:
        if not (PLAN["final"][0] <= d <= PLAN["final"][1]):
            continue
        for rid, r in days[d].items():
            y = by_year[d[:4]]
            y["races"] += 1
            if sum(1 for x in r["ents"] if x[4]) >= pp.MIN_HEADS:
                y["heads_ok"] += 1
                y["with_f3"] += int(rid in has)
                y["going_blank"] += int((r["going"] or "") not in pp.GOINGS)
                sk = f"{r['track_code']}|{pp.surface_key(r['surface'])}|{int(r['dist'])}" if r["dist"] else ""
                y["short1c"] += int(short.get(sk, 0.0) == 1.0)
    out = {"window": desc, "ra_files": {n: sha256(RAW_DIR / n) for n in RA_FILES}, "ra_races_with_f3": len(has),
           "by_year": dict(sorted(by_year.items())), "head": head()}
    LOG.mkdir(parents=True, exist_ok=True)
    COUNTS_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def run() -> dict:
    if FIT_JSON.exists():
        raise SystemExit(f"{FIT_JSON} がある(run は 1 回だけ)")
    conn, desc = load_conn()
    days = read_days(conn)
    f3 = read_first3f()
    short = pp.first_corner_short()
    hpart = hana.load_config()["jra"]
    stats_t = pace_stats_for(days, *PLAN["fit"])
    rows_t, skipped_t = collect(days, PLAN["fit"][0], PLAN["test"][1], hpart, stats_t, short)
    rows_t = [r for r in rows_t if r["rid"] in f3]
    fit_rows = [r for r in rows_t if r["date"] <= PLAN["fit"][1]]
    test_rows = [r for r in rows_t if PLAN["test"][0] <= r["date"] <= PLAN["test"][1]]
    trial = fit_all(fit_rows, f3)
    m = evaluate(test_rows, f3, trial)
    crit = criteria(m)
    stats_f = pace_stats_for(days, *PLAN["final"])
    rows_f, skipped_f = collect(days, *PLAN["final"], hpart, stats_f, short)
    final = fit_all([r for r in rows_f if r["rid"] in f3], f3)
    h = head()
    cfg = {"jra": {"show": crit["show"], "fit": list(PLAN["final"]), "trial_fit": list(PLAN["fit"]), "trial_test": list(PLAN["test"]),
                   "test": {"corr": m["corr"], "corr_ci": m["corr_ci"], "logloss": m["logloss"], "logloss_base": m["logloss_base"]},
                   "std": final["std"], "t1": final["t1"], "t2": final["t2"], "model": final["model"],
                   "pace_stats": {k: list(v) for k, v in stats_f.items()}, "head": h, "source": "reports/phase173_logs/fit.json"}}
    out = {"plan": PLAN, "window": desc, "ra_files": {n: sha256(RAW_DIR / n) for n in RA_FILES}, "head": h,
           "skipped": {"trial": skipped_t, "final": skipped_f}, "n_fit": len(fit_rows), "n_test": len(test_rows),
           "trial": {k: v for k, v in trial.items() if k != "std"}, "trial_std_levels": len(trial["std"]["levels"]),
           "test": m, "criteria": crit, "final": {k: v for k, v in final.items() if k != "std"},
           "final_std_levels": len(final["std"]["levels"])}
    LOG.mkdir(parents=True, exist_ok=True)
    FIT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    pp.CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "counts":
        print(json.dumps(counts(), ensure_ascii=False, indent=1))
    elif cmd == "run":
        out = run()
        print(json.dumps({"n_fit": out["n_fit"], "n_test": out["n_test"], "test": out["test"], "criteria": out["criteria"],
                          "trial_model": out["trial"]["model"]}, ensure_ascii=False, indent=1))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
