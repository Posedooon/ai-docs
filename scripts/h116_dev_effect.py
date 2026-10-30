"""phase163 §3 H116 の効果量の下調べ(1 回・α なし・開発期間 2021〜2024 の再使用。keiba_jv_hist_dev.db、確定人気の版)。

1〜3 番人気のうち R ≥ 2(R2〜R4 の JV 版)の馬 − R ≤ 1 の馬 の、3着内の 実際 − 見込み(M-a: phase37 dev の係数を固定)の差。
見込みの十分位でそろえる(horse_aptitude.matched_diff、phase121 と同じ)。半分の効果での検出力(片側 0.025)をブロックの n ごとに出す。
14.3 を満たさなければ H116 は登録しない(設計 §3「見込み」)。

使い方: python scripts/h116_dev_effect.py  → reports/phase163_logs/h116_dev_effect.json
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime
from pathlib import Path
from statistics import NormalDist

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import track_bias_check as tb  # noqa: E402
from jvhist import retro_common as rc  # noqa: E402

OUT = rc.LOG / "h116_dev_effect.json"
N_BOOT, SEED = 10_000, 0
BLOCK_NS = (3000, 4000, 5500, 7000)
ALPHA = 0.025
HALF = 0.5


def build_rows(conn, recs: list[dict], fixed: dict) -> tuple[list[ha.Row], dict]:
    """JV の記録 → ha.RaceRec(確定単勝・着順)→ M-a の見込み → 行。flags: D2_p3(1〜3 番人気: R ≥ 2 → True、R ≤ 1 → False、他 None)。"""
    races, meta = [], {"races": 0, "runners": 0, "no_finish": 0}
    for r in recs:
        fin = rc.finish_map(conn, r["rid"])
        runners = []
        for n, odds in r["odds"].items():
            hid = r["hid"][n]
            runners.append(ha.Runner(hid, int(n), fin.get(hid), None, None, None, float(odds)))
            meta["no_finish"] += fin.get(hid) is None
        races.append(ha.RaceRec(r["rid"], r["date"], None, r.get("surface") or "", r.get("distance"), r.get("cond"), runners))
        meta["races"] += 1
        meta["runners"] += len(runners)
    ha.market(races, fit_period=rc.DEV, fixed=fixed)
    by_rid = {r["rid"]: r for r in recs}
    rows = []
    for rr in races:
        r = by_rid[rr.race_id]
        for x in rr.runners:
            n = str(x.number)
            rw = ha.Row(rr.race_id, rr.date, x.horse_id, x.exp3, x.expw, x.top3, x.win, float("nan"), float("nan"))
            pop = r["ranks"][n]
            rs = r["rsum"][n]
            rw.flags = {"D2_p3": (rs >= 2) if pop <= 3 else None, "pop": pop, "rsum": rs, "year": rr.date[:4],
                        **{f"N{k}": (pop <= 3 and rs == k) for k in (0, 1)}, "N2": pop <= 3 and rs == 2, "N3p": pop <= 3 and rs >= 3,
                        **{f"mat_{k}": (r["R"][n].get(k) if pop <= 3 else None) for k in ("R2", "R3", "R4")}}
            rows.append(rw)
    return rows, meta


def power(diff: float, ci95, n_dev: int, n_block: int, alpha: float = ALPHA, share: float = HALF) -> float | None:
    """開発の区間の幅から SE を逆算し、ブロックの n での片側の検出力(効果は点の share 倍、向きはマイナス)。"""
    lo, hi = ci95
    se_dev = (hi - lo) / (2 * 1.96)
    if se_dev <= 0 or n_dev <= 0:
        return None
    se = se_dev * math.sqrt(n_dev / n_block)
    z = NormalDist().inv_cdf(1 - alpha)
    return round(1 - NormalDist().cdf(z - abs(diff) * share / se), 3)


def main() -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ)")
    if not rc.DEV_DB.exists():
        raise SystemExit(f"{rc.DEV_DB.name} が無い(fetch.py dev の後)")
    conn = rc.ro(rc.DEV_DB)
    recs, reasons = rc.collect(conn, rc.DEV, "final")
    fixed = tb._market(tb.P37_MARKET, "market")
    rows, meta = build_rows(conn, recs, fixed)
    conn.close()
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    rng = lambda s=SEED: np.random.default_rng(s)  # noqa: E731
    main_ = ha.matched_diff(rows, "D2_p3", deciles, rng(), N_BOOT)
    e = main_.get("excess_top3") or {}
    years = sorted({rw.flags["year"] for rw in rows})
    by_year = {}
    for i, y in enumerate(years):
        sub = [rw for rw in rows if rw.flags["year"] == y]
        by_year[y] = (ha.matched_diff(sub, "D2_p3", deciles, rng(SEED + 1 + i), 2000).get("excess_top3") or {})
    by_n = {}
    for nm in ("N0", "N1", "N2", "N3p"):
        sel = [rw for rw in rows if rw.flags["pop"] <= 3 and rw.flags[nm]]
        by_n[nm] = {"n": len(sel), "excess_top3": round(float(np.mean([rw.top3 - rw.exp3 for rw in sel])), 4) if sel else None}
    by_mat = {k: (ha.matched_diff(rows, f"mat_{k}", deciles, rng(SEED + 10), 2000).get("excess_top3") or {}) for k in ("R2", "R3", "R4")}
    out = {"made_at": datetime.now(rc.JST).isoformat(timespec="seconds"), "head": rc.head(), "period": list(rc.DEV), "version": "final",
           "market_fixed": fixed, "meta": meta, "reasons": reasons, "n_mark": main_.get("n"), "horses": main_.get("horses"),
           "main": {"diff_pt": round(e.get("diff", float("nan")) * 100, 3) if e else None, "ci95_pt": [round(v * 100, 3) for v in e.get("ci95", [])] if e else None,
                    "flag": e.get("flag"), "control": e.get("control"), "p_one_sided_negative": e.get("p_one_sided_negative")},
           "power_half_effect": {str(nb): power(e["diff"], e["ci95"], main_["n"], nb) for nb in BLOCK_NS} if e else None,
           "power_full_effect": {str(nb): power(e["diff"], e["ci95"], main_["n"], nb, share=1.0) for nb in BLOCK_NS} if e else None,
           "by_year": {y: {"diff_pt": round(v.get("diff", 0) * 100, 3), "n": None} for y, v in by_year.items() if v},
           "by_n_pop3": by_n, "by_material": {k: {"diff_pt": round(v.get("diff", 0) * 100, 3), "ci95_pt": [round(x * 100, 3) for x in v.get("ci95", [])]} for k, v in by_mat.items() if v},
           "note": "開発期間の再使用・α なし。登録の判断(14.3: 半分の効果で検出力 ≥ 50%)の材料だけ。副から新しい仮説は立てない"}
    rc.LOG.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("market_fixed",)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
