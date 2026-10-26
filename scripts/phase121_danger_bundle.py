"""phase121 危険度(H090)の束ね方の材料(reports/phase121_danger_bundle_design.md)。読み取りのみ・ネットワークなし。

- 記述だけ(α なし、開発の再使用、phase116 の結果を見た後)。R = phase116 の R1〜R7 の和(R5 は訂正後の向き)。
- 主の量の案: 1〜3 番人気の中で R ≥ 2 − R ≤ 1 の 3着内の 実際 − 見込み の差(見込みの十分位でそろえる)。
- 使い方: python scripts/phase121_danger_bundle.py --counts(件数だけ)/ --run(1 回だけ、reports/phase121_logs/danger.json)
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase109_c2_overlap as pw  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402

LOG = ROOT / "reports" / "phase121_logs"
OUT, COUNTS = LOG / "danger.json", LOG / "counts.json"
DEV_YEARS = {"nar": 2.5, "jra": 4.0}
MAIN = "D2_p3"


# ---- 群の割り当て(テストあり。結果の列は使わない) ---------------------------------------------
def j_danger(r_sum: int, pop: int, max_pop: int, hi: int = 2) -> bool | None:
    """R ≥ hi(True)vs R ≤ 1(False)。人気が max_pop より下、R が間(hi = 3 のときの 2)は None。"""
    if pop > max_pop:
        return None
    if r_sum >= hi:
        return True
    return False if r_sum <= 1 else None


def j_n(r_sum: int, pop: int, want: str, max_pop: int = 3) -> bool | None:
    if pop > max_pop:
        return None
    return {"N0": r_sum == 0, "N1": r_sum == 1, "N2": r_sum == 2, "N3p": r_sum >= 3}[want]


def flags_for(x: dict, names) -> dict:
    r, pop = x["R_sum"], x["pop"]
    f = {"D2_p3": j_danger(r, pop, 3), "D3_p3": j_danger(r, pop, 3, hi=3), "D2_p1": j_danger(r, pop, 1),
         "pop3": pop <= 3, "pop1": pop == 1}
    for nm in ("N0", "N1", "N2", "N3p"):
        f[nm] = j_n(r, pop, nm)
    for nm in names:
        f["mat_" + nm] = (bool(x["R"].get(nm)) if pop <= 3 else None)
    return f


def rows_of(reg: dict) -> list[ha.Row]:
    rows = []
    for s in reg["races"]:
        for x in s["runners"]:
            rw = ha.Row(s["rid"], s["date"], x["hid"], x["exp3"], x["q"], bool(x["top3"]), bool(x["win"]),
                        x["win_ret"] if x["win_ret"] is not None else float("nan"),
                        x["place_ret"] if x["place_ret"] is not None else float("nan"))
            rw.flags = {**flags_for(x, reg["names"]), "year": s["year"]}
            rows.append(rw)
    return rows


# ---- 集計 ---------------------------------------------------------------------------------
def counts(rows: list[ha.Row], names) -> dict:
    p3 = [rw for rw in rows if rw.flags["pop3"]]
    return {"runners": len(rows), "pop3": len(p3), "races": len({rw.race_id for rw in rows}),
            "D2_p3": dict(Counter(rw.flags["D2_p3"] for rw in p3).most_common()),
            "N_dist_p3": {nm: sum(1 for rw in p3 if rw.flags[nm]) for nm in ("N0", "N1", "N2", "N3p")},
            "material_true_p3": {nm: sum(1 for rw in p3 if rw.flags["mat_" + nm]) for nm in names},
            "years": sorted({rw.flags["year"] for rw in rows})}


def fav_table(rows: list[ha.Row], rng) -> dict:
    """phase116 7 章の表の再掲(1 番人気、R ごとの 実際 − 見込み。対照なし)。"""
    out = {}
    fav = [rw for rw in rows if rw.flags["pop1"]]
    for g, nm in (("0", "N0"), ("1", "N1"), ("2", "N2"), ("3+", "N3p")):
        sel = [rw for rw in fav if rw.flags[nm]]
        for rw in sel:
            rw.flags["_tmp"] = True
        out[g] = le.flag_excess(rows, "_tmp", rng, le.N_SENS) if sel else {"n": 0}
        for rw in sel:
            rw.flags["_tmp"] = None
    return out


def analyze(reg: dict, region: str) -> dict:
    rows = rows_of(reg)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    res = {h: le.summarize(rows, h, deciles) for h in ("D2_p3", "D3_p3", "D2_p1")}
    res["by_n_p3"] = {nm: le.flag_excess(rows, nm, rng(), le.N_BOOT) for nm in ("N0", "N1", "N2", "N3p")}
    res["by_material_p3"] = {nm: le.flag_excess(rows, "mat_" + nm, rng(), le.N_SENS) for nm in reg["names"]}
    res["fav_by_R(phase116 7 章の再掲)"] = fav_table(rows, rng())
    if region == "nar":
        after = [rw for rw in rows if rw.date > le.NAR_FIT[1]]
        res["after_fit(記述)"] = ha.matched_diff(after, MAIN, deciles, rng(), le.N_SENS).get("excess_top3") or {}
    power = {}
    for h in ("D2_p3", "D2_p1"):
        e = res[h]["matched"].get("excess_top3") or {}
        if e:
            power[h] = {"diff": e["diff"], "ci95": e["ci95"], "n_dev": res[h]["matched"].get("n"),
                        **pw.power_table(e["diff"], tuple(e["ci95"]), dev_years=DEV_YEARS[region])}
    return {"counts": counts(rows, reg["names"]), "results": res, "power": power}


def run(counts_only: bool = False) -> dict:
    LOG.mkdir(parents=True, exist_ok=True)
    if not counts_only and OUT.exists():
        raise SystemExit("danger.json がある(1 回だけ)")
    t0 = time.time()
    nar, jra = p116.load_nar(with_model=False), p116.load_jra(with_model=False)
    for k, v in nar["loaded"].items():
        if v is not None and v > p116.NAR_PERIOD[1]:
            raise SystemExit(f"地方の読み込みの上限を超えた: {k} = {v}")
    for k, v in jra["loaded"].items():
        if v is not None and v > p116.JRA_PERIOD[1]:
            raise SystemExit(f"中央の読み込みの上限を超えた: {k} = {v}")
    base = {"commit": ml.git_head(), "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "phase116_code_sha256": p116.code_hash(), "loaded": {"nar": nar["loaded"], "jra": jra["loaded"]}, "hash": nar["hash"],
            "period": {"nar": p116.NAR_PERIOD, "jra": p116.JRA_PERIOD}, "main": MAIN}
    if counts_only:
        base["counts"] = {"nar": counts(rows_of(nar), nar["names"]), "jra": counts(rows_of(jra), jra["names"])}
        base["seconds"] = round(time.time() - t0, 1)
        COUNTS.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
        return base
    base["nar"], base["jra"] = analyze(nar, "nar"), analyze(jra, "jra")
    base["note"] = "記述(α なし、phase116 の結果を見た後)。単位は割合(0.01 = 1pt)。検出力は正規近似・片側"
    base["seconds"] = round(time.time() - t0, 1)
    OUT.write_text(json.dumps(base, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return base


if __name__ == "__main__":
    if "--counts" in sys.argv:
        res = run(counts_only=True)
        print(json.dumps({k: res[k] for k in ("counts", "loaded", "seconds")}, ensure_ascii=False, indent=1))
    elif "--run" in sys.argv:
        res = run()
        print("ok", OUT, res["seconds"])
    else:
        print(__doc__)
