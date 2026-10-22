"""phase80 X5: 開催日・レース・騎手の相関の大きさ(設計効果)。reports/phase80_counts_deff_design.md 4 章。

- 段 A(phase78)と同じ行・同じ土台で、馬ごとの対数損失の差 d を作り、クラスタで頑健な平均の分散 ÷ 独立とみなした分散を出す。
- 量はどれも開発期間 2021〜2024 で既に値を見たもの(MA − M0、M±、MV1)。平均は段 A の記録と照らすためだけに出す。
- 使い方: python scripts/phase80_x5_deff.py --run   → reports/phase80_logs/x5_deff.json(1 回だけ)
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

OUT = ROOT / "reports" / "phase80_logs" / "x5_deff.json"


def cluster_deff(d: np.ndarray, groups) -> dict:
    """平均の分散の比(クラスタで頑健 ÷ 独立)。groups は d と同じ長さのクラスタの名前。"""
    d = np.asarray(d, dtype=float)
    n = len(d)
    if n < 2:
        return {"n": n, "clusters": 0, "deff": None}
    r = d - d.mean()
    var_iid = float((r ** 2).sum()) / n ** 2
    sums: dict = {}
    for g, x in zip(groups, r):
        sums[g] = sums.get(g, 0.0) + x
    var_cl = float(sum(v * v for v in sums.values())) / n ** 2
    return {"n": n, "clusters": len(sums), "mean": float(d.mean()), "se_iid": var_iid ** 0.5, "se_cluster": var_cl ** 0.5,
            "deff": var_cl / var_iid if var_iid > 0 else None}


def build() -> tuple[dict, dict]:
    """phase78_jockey_trial.build_eval と同じ行に、馬の key と騎手(結果の DB の jockey_id)を足す(元のスクリプトは変えない)。"""
    import db_window as dw
    import h036_jockey_market_excess as h36
    import jockey_lore as jl
    import m003_group_compare as mg
    import phase78_jockey_trial as tr
    races, info = h36.screen_races()
    by_year = {y: [r for r in races if r["year"] == y] for y in tr.EVAL_YEARS}

    def design_A(race, spec, knots):
        return np.hstack([mg.design(race, spec, knots), race["jcA"][tr.A_VARIANT][:, None]])

    spec = mg.versions()["mkt_full"]
    p0, pA = {}, {}
    for _name, tr_years, ev_year in mg.folds()[:4]:
        train = [r for r in races if r["year"] in tr_years]
        p0[ev_year] = mg.fit_version(train, by_year[ev_year], spec)
        pA[ev_year] = mg.fit_version(train, by_year[ev_year], spec, design_A)
    conn = dw.load_window("2020-01-01", "2024-12-31")
    jockey = {(rid, hid): jid for rid, hid, jid in conn.execute("SELECT race_id, horse_id, jockey_id FROM entries")}
    jl.WARMUP_END = "2019-12-31"
    lore_rows, _ = jl.load(conn)
    conn.close()
    lore = {(r.race_id, r.horse_id): r for r in lore_rows}
    conds = tr.conditions()
    cands = list(tr.CANDIDATES)
    cols = {k: [] for k in ("t0", "w0", "tA", "wA", "y3", "yw", "date", "race", "jockey")}
    hits = {c: [] for c in cands}
    miss = Counter()
    for y in tr.EVAL_YEARS:
        for i, r in enumerate(by_year[y]):
            row = r["row"]
            for j, k in enumerate(row.keys):
                h = tr.hits_for(lore.get((row.race_id, k)), conds, cands)
                for c in cands:
                    hits[c].append(h[c] and tr.CANDIDATES[c]["stage_a"])
                jid = jockey.get((row.race_id, k))
                if not jid:
                    miss["no_jockey_id"] += 1
                cols["t0"].append(p0[y]["p3"][i][j])
                cols["w0"].append(p0[y]["pw"][i][j])
                cols["tA"].append(pA[y]["p3"][i][j])
                cols["wA"].append(pA[y]["pw"][i][j])
                cols["y3"].append(r["y"][j])
                cols["yw"].append(r["y_win"][j])
                cols["date"].append(r["date"])
                cols["race"].append(row.race_id)
                cols["jockey"].append(jid or f"unknown:{row.race_id}:{k}")
    ev = {k: np.array(v) for k, v in cols.items()}
    ev["hits"] = {c: np.array(v, dtype=bool) for c, v in hits.items()}
    return ev, {"load": info, "missing": dict(miss)}


def quantities(ev: dict) -> dict:
    """(名前 → (d, 対象の馬の印))。d は ×1000/頭の対数損失の差(土台 − 腕)。"""
    import phase78_jockey_trial as tr
    n = len(ev["y3"])
    ll = tr.binary_ll
    base3, basew = ll(ev["t0"], ev["y3"]), ll(ev["w0"], ev["yw"])
    out = {"MA_top3_all": ((base3 - ll(ev["tA"], ev["y3"])) * 1000, np.ones(n, dtype=bool))}
    arms = tr.arms_stage_a()
    for arm, keys in (("M±", ("top3", "win")), ("MV1", ("top3",))):
        a = arms[arm]
        d3, ds, dw = tr.deltas(ev["hits"], a["cands"], a["scale"], n)
        r = tr.compose(ev["t0"], ev["w0"], d3, ds, dw)
        aff = np.zeros(n, dtype=bool)
        for c in a["cands"]:
            aff |= ev["hits"][c]
        if "top3" in keys:
            out[f"{arm}_top3_affected"] = ((base3 - ll(r["t"], ev["y3"])) * 1000, aff)
        if "win" in keys:
            out[f"{arm}_win_affected"] = ((basew - ll(r["w"], ev["yw"])) * 1000, aff)
    return out


def run() -> dict:
    if OUT.exists():
        raise SystemExit("x5_deff.json がある(1 回だけ)")
    t0 = time.time()
    ev, info = build()
    res = {}
    for name, (d, mask) in quantities(ev).items():
        sub = {k: ev[k][mask] for k in ("race", "date", "jockey")}
        dd = d[mask]
        res[name] = {"race": cluster_deff(dd, sub["race"]), "date": cluster_deff(dd, sub["date"]),
                     "jockey": cluster_deff(dd, sub["jockey"])}
    import subprocess
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out = {"commit": head, "n_horses": int(len(ev["y3"])), "n_races": int(len(set(ev["race"].tolist()))), "info": info,
           "deff": res, "elapsed_sec": round(time.time() - t0, 1),
           "note": "設計効果 = クラスタで頑健な平均の分散 ÷ 独立とみなした分散。量は段 A で既に見たもの(新しい仮説の量なし)"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        print(json.dumps(run(), ensure_ascii=False, default=float)[:4000])
    else:
        print(__doc__)
