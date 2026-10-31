"""phase163 H116(中央 Stage 2、族 (a) 片側 0.025): 1〜3 番人気のうち R ≥ 2 の馬は R ≤ 1 の馬より市場の見込みに対して 3着内が少ないか(H090 の中央版)。
過去ブロック 中央 2014-06-07〜2019-12-28(取得の前に登録)。R = R2 前走逃げ勝ち・R3 前走大敗・R4 休み明け ≥ 90 日(JV 版、rules.py)。

使い方:
  python scripts/h116_danger_retro.py counts [--dry]   件数だけ(1 回。着順は読まない)
  python scripts/h116_danger_retro.py run    [--dry]   判定(1 回)

主: 3着内の 実際 − 見込み の差(R ≥ 2 − R ≤ 1)。見込みは M-a(phase37 dev の係数を固定)。見込みの十分位でそろえる(phase121 と同じ)。
開催日ブロックのブートストラップ 10,000 回・seed 0。残す規則: 差の 95% 区間の上限 < 0 かつ 点 ≤ M(M = −1.5pt)。
副: 年ごとの向き、人気 1・2・3 ごと、R の本数ごと、材料ごと、混入を除いた版。再試はしない。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import h116_dev_effect as de  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import track_bias_check as tb  # noqa: E402
from jvhist import retro_common as rc  # noqa: E402
from jvhist import retro_io as io  # noqa: E402

NAME = "h116"
SPEC = {"n_target": 400, "max_missing_share": 0.05, "alpha_one_sided": 0.025, "n_boot": 10_000, "seed": 0, "M_pt": -1.5, "top_k": 3,
        "mark": "1〜3 番人気で R ≥ 2(R2〜R4 の JV 版)", "ctrl": "1〜3 番人気で R ≤ 1",
        "keep_rule": "差(印 − 対照)の 95% 区間の上限 < 0 かつ 点 ≤ −1.5pt",
        "n_expected": 650, "note": "v1.3 で固定(2026-10-31、設計 §9 D15): n_target 400 は判定の下限、見込み 650(dev 4 年 468 → 5.5 年)。半分の効果 −4.7pt の検出力 74%(n 650)"}


def mark_records(recs: list[dict]) -> list[dict]:
    out = []
    for r in recs:
        marks = [int(n) for n, rk in r["ranks"].items() if rk <= SPEC["top_k"] and r["rsum"][n] >= 2]
        ctrl = [int(n) for n, rk in r["ranks"].items() if rk <= SPEC["top_k"] and r["rsum"][n] <= 1]
        out.append({**r, "marks": marks, "ctrl": ctrl})
    return out


def tally(recs: list[dict], reasons: dict) -> dict:
    n_mark = sum(len(r["marks"]) for r in recs)
    n_ctrl = sum(len(r["ctrl"]) for r in recs)
    missing = sum(reasons.values())
    share = missing / (len(recs) + missing) if (len(recs) + missing) else 0.0
    return {"races": len(recs), "marks": n_mark, "ctrl": n_ctrl, "missing": missing, "missing_share": round(share, 4), "reasons": reasons,
            "by_year": rc.by_year(recs, lambda r: {"races": 1, "marks": len(r["marks"]), "ctrl": len(r["ctrl"])}),
            "by_material": {k: sum(1 for r in recs for n in r["marks"] if r["R"][str(n)].get(k)) for k in ("R2", "R3", "R4")}}


def gate(t: dict) -> dict:
    ok_n = t["marks"] >= SPEC["n_target"]
    ok_miss = t["missing_share"] <= SPEC["max_missing_share"]
    return {"n_ok": ok_n, "missing_ok": ok_miss, "pass": ok_n and ok_miss}


def run_counts(dry: bool, version: str | None) -> dict:
    p = io.Paths(NAME, dry)
    version = version or (rc.load_registration()["version"] if not dry else "final")
    conn, jv, period = io.open_inputs(dry, version)
    recs, reasons = rc.collect(conn, period, version, jv)
    conn.close()
    recs = mark_records(recs)
    t = tally(recs, reasons)
    return io.write_counts(p, recs, {**t, "gate": gate(t), "spec": SPEC}, version, period)


def reading(e: dict) -> dict:
    if not e:
        return {"axis": "区別できない", "keep": False}
    lo, hi = e["ci95"]
    d = e["diff"]
    axis = "差は 0 より悪い(R ≥ 2 は 3着内が少ない)" if hi < 0 else ("差は 0 より良い" if lo > 0 else "区別できない")
    return {"axis": axis, "keep": bool(hi < 0 and d * 100 <= SPEC["M_pt"])}


def _pt(e: dict) -> dict:
    return {"diff_pt": round(e["diff"] * 100, 3), "ci95_pt": [round(v * 100, 3) for v in e["ci95"]], "flag": e["flag"], "control": e["control"],
            "p_one_sided_negative": e.get("p_one_sided_negative")} if e else {}


def run_judge(dry: bool) -> dict:
    p = io.Paths(NAME, dry)
    c, recs = io.check_run(p)
    conn = rc.ro(rc.DEV_DB if dry else rc.HIST_DB)
    fixed = tb._market(tb.P37_MARKET, "market")
    rows, meta = de.build_rows(conn, recs, fixed)
    conn.close()
    nb, sd = SPEC["n_boot"], SPEC["seed"]
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    rng = lambda s: np.random.default_rng(s)  # noqa: E731
    main = ha.matched_diff(rows, "D2_p3", deciles, rng(sd), nb)
    e = main.get("excess_top3") or {}
    years = sorted({rw.flags["year"] for rw in rows})
    mix = io.mix_ids()
    for rw in rows:
        rw.flags["D2_p3_nomix"] = None if rw.race_id in mix else rw.flags["D2_p3"]
        for k in (1, 2, 3):
            rw.flags[f"D2_pop{k}"] = rw.flags["D2_p3"] if rw.flags["pop"] == k else None
    out = {"meta": meta, "n_mark": main.get("n"), "horses": main.get("horses"), "main": _pt(e), "reading": reading(e), "keep_rule": SPEC["keep_rule"],
           "spec": SPEC,
           "secondary": {
               "by_year": {y: _pt(ha.matched_diff([rw for rw in rows if rw.flags["year"] == y], "D2_p3", deciles, rng(sd + 20 + i), 2000).get("excess_top3") or {})
                           for i, y in enumerate(years)},
               "by_pop": {str(k): _pt(ha.matched_diff(rows, f"D2_pop{k}", deciles, rng(sd + 2 + k), 2000).get("excess_top3") or {}) for k in (1, 2, 3)},
               "by_n_pop3": {nm: {"n": sum(1 for rw in rows if rw.flags["pop"] <= 3 and rw.flags[nm]),
                                  "excess_top3_pt": round(float(np.mean([rw.top3 - rw.exp3 for rw in rows if rw.flags["pop"] <= 3 and rw.flags[nm]])) * 100, 3)
                                  if any(rw.flags["pop"] <= 3 and rw.flags[nm] for rw in rows) else None} for nm in ("N0", "N1", "N2", "N3p")},
               "by_material": {k: _pt(ha.matched_diff(rows, f"mat_{k}", deciles, rng(sd + 10), 2000).get("excess_top3") or {}) for k in ("R2", "R3", "R4")},
               "without_mix": _pt(ha.matched_diff(rows, "D2_p3_nomix", deciles, rng(sd + 3), nb).get("excess_top3") or {}),
               "mix_excluded_races": len({rw.race_id for rw in rows if rw.race_id in mix})},
           "note": "副から新しい仮説は立てない。再試はしない(設計 §3)"}
    return io.write_run(p, out, c)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--version", choices=rc.VERSIONS, default=None)
    a = ap.parse_args(argv)
    out = run_counts(a.dry, a.version) if a.mode == "counts" else run_judge(a.dry)
    io.print_json(io.strip_secondary(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
