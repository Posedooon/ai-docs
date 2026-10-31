"""phase172 展開のシミュレーションの地点の間のつながり ρ_c・ρ_f の当てはめ(設計 reports/phase172_race_sim_design.md D4)。

  uv run python scripts/phase172_sim_link_fit.py counts   # 件数だけ(着順・オッズの値は読まない)
  uv run python scripts/phase172_sim_link_fit.py run      # 1 回。reports/phase172_logs/fit.json と config/race_sim.json

期間は中央 2021-01-01〜2021-12-31 だけ(履歴は 2020-01-01〜)。H035 が保持する 2022〜2024 は読まない(load_window で窓を切る)。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import formation_prob as fp  # noqa: E402
from keiba_ai import hana  # noqa: E402
from keiba_ai import race_sim  # noqa: E402
import phase168_formation_fit as f168  # noqa: E402

LOG = ROOT / "reports" / "phase172_logs"
OUT = race_sim.CONFIG
HIST, START, END = "2020-01-01", "2021-01-01", "2021-12-31"
GRID = tuple(round(x, 2) for x in np.arange(0.0, 0.951, 0.05)) + (0.97, 0.99)  # v1.1 で 0.97・0.99 を足した(v1 は 0.95 が端)
DRAWS = 100


def load():
    from db_window import load_window
    conn = load_window(HIST, END)
    return conn, f168.collect(conn, False, START, END)


def attach(conn, races: list[dict]) -> dict:
    """着順と確定単勝オッズを足す(collect の馬の並び = 着順のある馬の馬番順)。オッズの欠けたレースは外す。"""
    kept, no_odds = [], 0
    for r in races:
        rows = conn.execute("select finish_position, win_odds from entries where race_id=? and finish_position is not null "
                            "order by horse_number", (r["rid"],)).fetchall()
        if len(rows) != r["n"]:
            raise SystemExit(f"{r['rid']}: 馬の数が合わない({len(rows)} != {r['n']})")
        if any(o is None or o <= 0 for _f, o in rows):
            no_odds += 1
            continue
        q = np.array([1.0 / o for _f, o in rows])
        kept.append({**r, "fin": np.array([f for f, _o in rows], float), "s_fin": np.log(q / q.sum())})
    return {"races": kept, "no_odds": no_odds}


def counts() -> dict:
    conn, c = load()
    return {"period": [START, END], "hist": HIST, "races": len(c["races"]),
            "races_p3": sum(1 for r in c["races"] if r["r3"] is not None), "skipped": c["skipped"]}


def sim_mean(races, hps, part, rho_c, rho_f, pair) -> float:
    """pair: ("r3", "r4") / ("r4", "fin") / ("r3", "fin") の、引いた順位の行ごとの Spearman の平均(レースの平均)。"""
    vals = []
    for r, hp in zip(races, hps):
        if pair[0] == "r3" and r["r3"] is None:
            continue
        s3, k3 = fp.point_params(r["exp3"], r["nohist"], part, "p3")
        s4, k4 = fp.point_params(r["expl"], r["nohist"], part, "p4")
        rng = np.random.default_rng(fp.race_seed("phase172:" + r["rid"]))  # 格子の間で同じ乱数
        a3, a4, af = race_sim.sample(hp, s3, k3, s4, k4, r["s_fin"], rho_c, rho_f, DRAWS, rng)
        got = {"r3": a3, "r4": a4, "fin": af}
        vals.append(float(race_sim.spearman_rows(got[pair[0]].astype(float), got[pair[1]].astype(float)).mean()))
    return float(np.mean(vals))


def obs_mean(races, pair) -> tuple[float, int]:
    vals = [race_sim.spearman(r[pair[0]], r[pair[1]]) for r in races if r.get(pair[0]) is not None]
    vals = [v for v in vals if v is not None]
    return float(np.mean(vals)), len(vals)


def fit(races, hps, part, pair, fixed: dict) -> dict:
    target, n = obs_mean(races, pair)
    curve = {}
    for g in GRID:
        rc, rf = (g, fixed.get("rho_f", 0.0)) if "rho_c" not in fixed else (fixed["rho_c"], g)
        curve[g] = sim_mean(races, hps, part, rc, rf, pair)
    best = min(GRID, key=lambda g: (abs(curve[g] - target), g))
    return {"pair": list(pair), "obs": target, "obs_races": n, "best": best, "sim_at_best": curve[best],
            "curve": {str(k): v for k, v in curve.items()}}


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    LOG.mkdir(exist_ok=True)
    if cmd == "counts":
        c = counts()
        (LOG / "counts.json").write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(c, ensure_ascii=False, indent=1))
        return
    if cmd != "run":
        print(__doc__)
        return
    if (LOG / "fit.json").exists():
        raise SystemExit("fit.json が既にある(run は 1 回だけ)。")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    hcfg = hana.load_config()["jra"]
    part = fp.load_config()["jra"]
    conn, c = load()
    a = attach(conn, c["races"])
    races = a["races"]
    hps = [f168.hana_probs(r, hcfg["coef"], hcfg["p0"]) for r in races]
    fc = fit(races, hps, part, ("r3", "r4"), {"rho_f": 0.0})
    ff = fit(races, hps, part, ("r4", "fin"), {"rho_c": fc["best"]})
    check_obs, check_n = obs_mean(races, ("r3", "fin"))
    check = {"pair": ["r3", "fin"], "obs": check_obs, "obs_races": check_n,
             "sim": sim_mean(races, hps, part, fc["best"], ff["best"], ("r3", "fin"))}
    res = {"head": head, "period": [START, END], "hist": HIST, "grid": list(GRID), "draws": DRAWS,
           "races": len(races), "skipped": {**c["skipped"], "no_odds": a["no_odds"]},
           "rho_c": fc, "rho_f": ff, "check_r3_fin": check,
           "notes": ["着順の段の得点は確定単勝オッズの 1/odds を正規化した物(当てはめだけの代わり。表示では本命の勝率)。",
                     "観測の Spearman は同着を平均の順位。引いた順位に同着は無い。ハナの確率は config/hana_model.json の jra。"]}
    (LOG / "fit.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    cfg = {"source": "reports/phase172_logs/fit.json", "head": head,
           "jra": {"rho_c": fc["best"], "rho_f": ff["best"], "fit": [START, END]}}
    OUT.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"rho_c": [fc["best"], fc["obs"], fc["sim_at_best"]], "rho_f": [ff["best"], ff["obs"], ff["sim_at_best"]],
                      "check": check}, ensure_ascii=False))


if __name__ == "__main__":
    main()
