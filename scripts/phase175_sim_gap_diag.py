"""phase175 展開のシミュレーションの 3 角 → 4 角の入れ替わりの多さの切り分け(記述、表示だけ)。

  uv run python scripts/phase175_sim_gap_diag.py   # 1 回。reports/phase175_logs/diag.json

phase172 と同じ中央 2021(履歴 2020〜、3 角のあるレース)で、Spearman(3 角, 4 角)の再現 0.856 と観測 0.944 の差を分ける。
- 粗さ: 観測の通過順位は同着が多い(中央の 62% の馬)。引いた順位をそのレースの観測の同着の形に当てはめてから比べる。
- ハナ: 3 角でハナの馬を先頭に置くが、4 角にはつながっていない。4 角でも先頭に置いたときの上限。
- 得点: 3 角(過去の 3 角の平均)と 4 角(過去の最後のコーナーの平均)の得点・ぶれの幅の違い。4 角に 3 角の得点を使ったとき。
着順・オッズは読まない。ρ_c は config/race_sim.json の値。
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
DRAWS = 100
VARIANTS = ("now", "lead4", "same_s", "lead4_same_s")


def draw(hp, s3, k3, s4, k4, rho_c, variant, rng):
    """(3 角, 4 角) の順位 (DRAWS, 頭数)。"""
    h = len(s3)
    gh, g3, g4, _gf = race_sim.linked_gumbels(DRAWS, h, rho_c, 0.0, rng)
    lead = np.argmax(np.log(np.maximum(hp, 1e-300))[None, :] + gh, axis=1)
    z3 = s3[None, :] + k3[None, :] * g3
    z3[np.arange(DRAWS), lead] = np.inf
    if variant in ("same_s", "lead4_same_s"):
        s4, k4 = s3, k3
    z4 = s4[None, :] + k4[None, :] * g4
    if variant in ("lead4", "lead4_same_s"):
        z4[np.arange(DRAWS), lead] = np.inf
    return race_sim._ranks(z3), race_sim._ranks(z4)


def coarse(ranks: np.ndarray, observed: np.ndarray) -> np.ndarray:
    """引いた順位 k を、観測の位置を小さい順に並べた k 番目の平均の順位に置き換える(同着の形をそろえる)。"""
    avg_sorted = race_sim.avg_ranks(np.sort(np.asarray(observed, float)))
    return avg_sorted[ranks - 1]


def main() -> None:
    LOG.mkdir(exist_ok=True)
    out_path = LOG / "diag.json"
    if out_path.exists():
        raise SystemExit("diag.json が既にある(1 回だけ)。")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    rho_c = float(race_sim.load_config()["jra"]["rho_c"])
    hcfg = hana.load_config()["jra"]
    part = fp.load_config()["jra"]
    conn, c = f172.load()
    races = [r for r in c["races"] if r["r3"] is not None]
    obs = [race_sim.spearman(r["r3"], r["r4"]) for r in races]
    tie3 = float(np.mean([1 - len(np.unique(r["r3"])) / r["n"] for r in races]))
    res = {v: {"fine": [], "coarse": []} for v in VARIANTS}
    for r in races:
        hp = f168.hana_probs(r, hcfg["coef"], hcfg["p0"])
        s3, k3 = fp.point_params(r["exp3"], r["nohist"], part, "p3")
        s4, k4 = fp.point_params(r["expl"], r["nohist"], part, "p4")
        for v in VARIANTS:
            rng = np.random.default_rng(fp.race_seed("phase175:" + r["rid"]))  # 型の間で同じ乱数
            a3, a4 = draw(hp, s3, k3, s4, k4, rho_c, v, rng)
            res[v]["fine"].append(float(race_sim.spearman_rows(a3.astype(float), a4.astype(float)).mean()))
            res[v]["coarse"].append(float(np.nanmean(race_sim.spearman_rows(coarse(a3, r["r3"]), coarse(a4, r["r4"])))))
    keep = [o is not None for o in obs]
    out = {"head": head, "period": [f172.START, f172.END], "hist": f172.HIST, "rho_c": rho_c, "draws": DRAWS,
           "races": len(races), "races_obs": int(sum(keep)), "tie_share_p3": tie3,
           "observed": float(np.mean([o for o in obs if o is not None])),
           "sim": {v: {k: float(np.mean([x for x, ok in zip(res[v][k], keep) if ok])) for k in ("fine", "coarse")}
                   for v in VARIANTS},
           "notes": ["fine = 引いた順位のまま(phase172 の再現と同じ)。coarse = 観測の同着の形に当てはめた順位。",
                     "lead4 = 3 角のハナの馬を 4 角でも先頭に置く。same_s = 4 角に 3 角の得点・ぶれの幅を使う。",
                     "着順・オッズは読んでいない。tie_share_p3 = 3 角の (1 − 異なる位置の数 / 頭数) の平均。"]}
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("races", "observed", "tie_share_p3", "sim")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
