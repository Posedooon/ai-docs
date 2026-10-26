"""phase109 8 章: H078 C2 から H003 の形(前走 4角先頭で 1着)を抜いた版と、Stage 2 の検出力。読み取りのみ・ネットワークなし。

- 探索の記述(α なし、結果を見た後の分解)。行・物差し・前走は phase109 と同じ(load_jra / load_nar、判定の表だけ差し替え)。
- 検出力は DB を読まず、explore.json と今回の 95% 区間から正規近似で出す(開発 4 年の区間 → 1 年あたりの標準誤差)。
- 使い方: python scripts/phase109_c2_overlap.py --run(1 回だけ、reports/phase109_logs/c2_overlap.json。C2 の件数が explore.json と一致しなければ止まる)
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path
from statistics import NormalDist

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase109_prev_decompose as p  # noqa: E402

OUT = ROOT / "reports" / "phase109_logs" / "c2_overlap.json"
DEV_YEARS = 4  # 中央の開発期間 2021〜2024
ALPHAS = (0.025, 0.05)  # 片側
YEARS = (1.0, 2.0)
POWER_TARGETS = (0.5, 0.8)
N = NormalDist()


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def j_c2_split(pv: dict | None, pop: int, lead: bool, max_pop: int | None = None) -> bool | None:
    """C2(前走で前: 1着 vs 4着以下)を、前走の 4角先頭(lead)の有無で分ける。True = 1着 / False = 4着以下 / None = 外す。"""
    if not p._ok(pv, pop, max_pop) or pv["pos"] != "前" or bool(pv["lead"]) != lead:
        return None
    return True if pv["fin"] == "1" else (False if pv["fin"] == "4+" else None)


def fn_table() -> dict:
    return {
        "C2": lambda pv, pp: p.j_main(pv, pp, "C2"),  # 再現の確認
        "C2_p3": lambda pv, pp: p.j_main(pv, pp, "C2", p.MAX_POP),
        "C2_nolead": lambda pv, pp: j_c2_split(pv, pp, False),
        "C2_nolead_p3": lambda pv, pp: j_c2_split(pv, pp, False, p.MAX_POP),
        "C2_lead": lambda pv, pp: j_c2_split(pv, pp, True),
        "C2_lead_p3": lambda pv, pp: j_c2_split(pv, pp, True, p.MAX_POP),
    }


# ---- 検出力(正規近似。入力は差と 95% 区間だけ) -----------------------------------------------
def power_table(diff: float, ci95: tuple[float, float], dev_years: float = DEV_YEARS) -> dict:
    """開発期間の区間の幅から標準誤差を逆算し、Forward years 年(年あたりの件数は開発期間と同じと置く)の片側の検出力。
    効果量は (i) 点推定の半分、(ii) 区間の 0 に近い側。最小検出効果(検出力 50% / 80%)も出す。単位は入力と同じ(割合)。"""
    lo, hi = ci95
    se_dev = (hi - lo) / (2 * 1.96)
    near0 = min(abs(lo), abs(hi)) if lo * hi > 0 else 0.0  # 区間が 0 をまたげば 0
    effects = {"half": abs(diff) / 2, "ci_near_zero": near0}
    out = {"se_dev": se_dev, "effects": effects, "power": {}, "mde": {}}
    for y in YEARS:
        se = se_dev * (dev_years / y) ** 0.5
        for a in ALPHAS:
            z = N.inv_cdf(1 - a)
            out["power"][f"{y:g}y_alpha{a}"] = {k: (1 - N.cdf(z - e / se)) if se > 0 else None for k, e in effects.items()}
            out["mde"][f"{y:g}y_alpha{a}"] = {f"power{int(t * 100)}": (z + N.inv_cdf(t)) * se for t in POWER_TARGETS}
    return out


def run() -> dict:
    if OUT.exists():
        raise SystemExit("c2_overlap.json がある(1 回だけ)")
    t0 = time.time()
    p.fn_table = fn_table
    jra, nar = p.load_jra(), p.load_nar()
    loaded = {"jra_days": jra["max_date"], "jra_rows": max(rw.date for rw in jra["rows"]),
              "nar_days": nar["max_date"], "nar_rows": max(rw.date for rw in nar["rows"]), "nar_jra_runs": nar["jra_runs_max_date"]}
    p.check_dates(loaded, {"jra_days": p.p87.JRA_PERIOD[1], "jra_rows": p.p87.JRA_PERIOD[1], "nar_days": p.p86.PERIOD[1],
                           "nar_rows": p.p86.PERIOD[1], "nar_jra_runs": p.p86.PERIOD[1]})
    ref = json.loads(p.OUT.read_text(encoding="utf-8"))["counts"]
    cj, cn = p.counts(jra), p.counts(nar)
    for name, c in (("jra", cj), ("nar", cn)):
        got, want = (c["C2"]["true"], c["C2"]["false"]), (ref[name]["C2"]["true"], ref[name]["C2"]["false"])
        if got != want:
            raise SystemExit(f"C2 の件数が explore.json と一致しない({name}): {got} != {want}")
    res = {}
    for name, reg in (("jra", jra), ("nar", nar)):
        rows = reg["rows"]
        deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
        res[name] = {h: le.summarize(rows, h, deciles) for h in fn_table() if h != "C2" and h != "C2_p3" and any(rw.flags.get(h) for rw in rows)}
    # 検出力: 中央の C2・C2_p3(explore.json)と C2_nolead・C2_nolead_p3(今回)
    ex = json.loads(p.OUT.read_text(encoding="utf-8"))["results"]["jra"]
    power = {}
    for h, src in (("C2", ex), ("C2_p3", ex), ("C2_nolead", res["jra"]), ("C2_nolead_p3", res["jra"])):
        e = (src.get(h) or {}).get("matched", {}).get("excess_top3") or {}
        if e:
            power[h] = {"diff": e["diff"], "ci95": e["ci95"], "n_dev": src[h]["matched"].get("n"), **power_table(e["diff"], tuple(e["ci95"]))}
    out = {"commit": ml.git_head(), "loaded": loaded, "counts": {"jra": cj, "nar": cn}, "C2_reproduced": {k: ref[k]["C2"] for k in ("jra", "nar")},
           "results": res, "power(中央)": power, "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "note": "探索の記述(結果を見た後の分解、確認に使わない)。単位は割合(0.01 = 1pt)。検出力は正規近似(開発 4 年の区間から)、片側",
           "elapsed_sec": round(time.time() - t0, 1)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
