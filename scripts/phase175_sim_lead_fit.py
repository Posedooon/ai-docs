"""phase175 展開のシミュレーション: 3 角の先頭を 4 角につなぐ π(keep_lead)と ρ_c・ρ_f の当てはめ(設計 reports/phase175_sim_lead_keep_design.md D2・D3)。

  uv run python scripts/phase175_sim_lead_fit.py counts   # 件数だけ(位置・着順・オッズの値は読まない)
  uv run python scripts/phase175_sim_lead_fit.py run      # 1 回。reports/phase175_logs/fit.json、門を満たせば config/race_sim.json

当てはめは中央 2021(phase172 と同じ窓)。門の確かめは中央 2024(phase170 の試しの期間)の 4 角の前・中・後(phase170 の基準 2)。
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
import phase172_sim_link_fit as f172  # noqa: E402

LOG = ROOT / "reports" / "phase175_logs"
OUT = race_sim.CONFIG
CHECK_HIST, CHECK = "2020-01-01", ("2024-01-01", "2024-12-31")
RHO_GRID = f172.GRID
PI_GRID = tuple(round(x, 2) for x in np.arange(0.0, 1.0001, 0.05))
DRAWS, CHECK_DRAWS = f172.DRAWS, fp.N_DRAWS


def params(r, hcfg, part):
    s3, k3 = fp.point_params(r["exp3"], r["nohist"], part, "p3")
    s4, k4 = fp.point_params(r["expl"], r["nohist"], part, "p4")
    return f168.hana_probs(r, hcfg["coef"], hcfg["p0"]), s3, k3, s4, k4


def unique_leader(r3: np.ndarray) -> int | None:
    """観測の 3 角の単独の先頭の馬の位置(同着の先頭なら None)。"""
    top = np.flatnonzero(r3 == r3.min())
    return int(top[0]) if len(top) == 1 else None


def obs_keep(races) -> tuple[float, int]:
    """3 角の単独の先頭が 4 角でも先頭(同着の先頭を含む)の割合。"""
    ks = []
    for r in races:
        i = unique_leader(r["r3"])
        if i is not None:
            ks.append(r["r4"][i] == r["r4"].min())
    return float(np.mean(ks)), len(ks)


def sim_stats(races, pre, rho_c, rho_f, pi, want_fin=False) -> dict:
    """引いた順位の (3 角の先頭が 4 角でも先頭の割合、Spearman(3 角, 4 角)、Spearman(4 角, 着順))のレースの平均。
    先頭を保つ割合は観測と同じく 3 角の先頭が単独のレースだけで平均する。"""
    keep, sp34, sp4f = [], [], []
    for r, (hp, s3, k3, s4, k4) in zip(races, pre):
        rng = np.random.default_rng(fp.race_seed("phase175:" + r["rid"]))  # 格子の間で同じ乱数
        a3, a4, af = race_sim.sample(hp, s3, k3, s4, k4, r["s_fin"], rho_c, rho_f, DRAWS, rng, keep_lead=pi)
        if unique_leader(r["r3"]) is not None:
            lead = np.argmin(a3, axis=1)
            keep.append(float((a4[np.arange(DRAWS), lead] == 1).mean()))
        sp34.append(float(race_sim.spearman_rows(a3.astype(float), a4.astype(float)).mean()))
        if want_fin:
            sp4f.append(float(race_sim.spearman_rows(a4.astype(float), af.astype(float)).mean()))
    return {"keep": float(np.mean(keep)), "sp34": float(np.mean(sp34)), "sp4f": float(np.mean(sp4f)) if want_fin else None}


def check_2024(rho_c: float, pi: float) -> dict:
    """中央 2024 の 4 角の前・中・後(2,000 回)の帯と対数損失。pi = 0 は phase170 の 4 角の見込みと同じ分布。"""
    from db_window import load_window
    conn = load_window(CHECK_HIST, CHECK[1])
    races = [r for r in f168.collect(conn, False, *CHECK)["races"] if r["r3"] is not None]
    hcfg, part = hana.load_config()["jra"], fp.load_config()["jra"]
    out = {}
    for name, p in (("phase170", 0.0), ("phase175", pi)):
        gs, ys = [], []
        for r in races:
            hp, s3, k3, s4, k4 = params(r, hcfg, part)
            rng = np.random.default_rng(fp.race_seed("phase175check:" + r["rid"]))
            _a3, a4, _af = race_sim.sample(hp, s3, k3, s4, k4, np.zeros(r["n"]), rho_c, 0.0, CHECK_DRAWS, rng, keep_lead=p)
            gs.append(fp.group_probs(a4))
            ys.append(f168.soft_groups(r["r4"], r["n"]))
        G, Y = np.vstack(gs), np.vstack(ys)
        bands, ok = {}, True
        for gi, gname in ((0, "front"), (2, "back")):
            rows = []
            for lo, hi in zip(f168.BANDS[:-1], f168.BANDS[1:]):
                k = (G[:, gi] >= lo) & (G[:, gi] < hi)
                n = int(k.sum())
                ratio = float(Y[k, gi].sum() / G[k, gi].sum()) if n else None
                if n >= f168.BAND_MIN and not (f168.RATIO_LO <= ratio <= f168.RATIO_HI):
                    ok = False
                rows.append({"band": f"{lo:.1f}-{min(hi, 1.0):.1f}", "n": n, "ratio": ratio})
            bands[gname] = rows
        out[name] = {"races": len(races), "horses": int(len(Y)), "bands": bands, "criterion2": ok,
                     "logloss": float(-(Y * np.log(np.maximum(G, f168.P_FLOOR))).sum() / len(Y))}
    return out


def counts() -> dict:
    conn, c = f172.load()
    a = f172.attach(conn, c["races"])  # オッズの欠けの数だけ(値は使わない)
    from db_window import load_window
    c24 = f168.collect(load_window(CHECK_HIST, CHECK[1]), False, *CHECK)
    return {"fit": [f172.START, f172.END], "races": len(a["races"]), "no_odds": a["no_odds"],
            "races_p3": sum(1 for r in a["races"] if r["r3"] is not None),
            "check": list(CHECK), "check_races_p3": sum(1 for r in c24["races"] if r["r3"] is not None)}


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
    hcfg, part = hana.load_config()["jra"], fp.load_config()["jra"]
    conn, c = f172.load()
    races = [r for r in f172.attach(conn, c["races"])["races"] if r["r3"] is not None]
    pre = [params(r, hcfg, part) for r in races]
    k_obs, k_n = obs_keep(races)
    sp_obs, sp_n = f172.obs_mean(races, ("r3", "r4"))
    curve = {}
    for rc in RHO_GRID:
        by_pi = {pi: sim_stats(races, pre, rc, 0.0, pi) for pi in PI_GRID}
        pi_best = min(PI_GRID, key=lambda p: (abs(by_pi[p]["keep"] - k_obs), p))
        curve[rc] = {"pi": pi_best, **by_pi[pi_best]}
    rc_best = min(RHO_GRID, key=lambda g: (abs(curve[g]["sp34"] - sp_obs), g))
    pi_best = curve[rc_best]["pi"]
    f_obs, f_n = f172.obs_mean(races, ("r4", "fin"))
    f_curve = {rf: sim_stats(races, pre, rc_best, rf, pi_best, want_fin=True)["sp4f"] for rf in RHO_GRID}
    rf_best = min(RHO_GRID, key=lambda g: (abs(f_curve[g] - f_obs), g))
    chk = check_2024(rc_best, pi_best)
    adopt = chk["phase175"]["criterion2"]
    res = {"head": head, "period": [f172.START, f172.END], "hist": f172.HIST, "draws": DRAWS, "races": len(races),
           "observed": {"keep": k_obs, "keep_races": k_n, "sp34": sp_obs, "sp34_races": sp_n, "sp4f": f_obs, "sp4f_races": f_n},
           "rho_c": rc_best, "keep_lead": pi_best, "rho_f": rf_best,
           "curve_rho_c": {str(k): v for k, v in curve.items()}, "curve_rho_f": {str(k): v for k, v in f_curve.items()},
           "check_2024": chk, "adopted": adopt,
           "notes": ["先頭を保つ割合は 3 角の先頭が単独のレースだけ。観測は 4 角の同着の先頭を含む。",
                     "門は 2024 の 4 角の前・後の 200 頭以上の帯で実績 ÷ 予測 0.85〜1.15(phase170 の基準 2)。対数損失は記録だけ。"]}
    (LOG / "fit.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if adopt:
        cfg = {"source": "reports/phase175_logs/fit.json", "head": head,
               "jra": {"rho_c": rc_best, "rho_f": rf_best, "keep_lead": pi_best, "fit": [f172.START, f172.END]}}
        OUT.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"observed": res["observed"], "rho_c": rc_best, "keep_lead": pi_best, "rho_f": rf_best,
                      "sim_at_best": curve[rc_best], "sp4f_at_best": f_curve[rf_best], "adopted": adopt,
                      "check": {k: {"criterion2": v["criterion2"], "logloss": v["logloss"]} for k, v in chk.items()}},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
