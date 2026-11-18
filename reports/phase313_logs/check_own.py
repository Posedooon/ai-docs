"""phase313: 部品(scripts/site_nar_going.py)の g_own と側が、phase308 の g_own(fr.own.values)と同じになるかの確かめ(2026-11-19)。

- phase308 の評価の行(2024-10-01〜2026-06-30)から開催日を seed 313 で 80 日選び、その日の全部の馬について、
  phase308 の値(正式の馬場の群で作った g_own・今日の群での走の数)と、部品の past_runs + g_own(同じ写しの DB を読む)を比べる。
- 側は config/nar_going_shift.json の境で分ける。比べるのは今日の群が分かる馬だけ(正式の馬場が無いレースは phase308 でも 0)。
- 評価の行の着順・市場の見込みは読まない(読むのは過去走の正規化着順 = g_own の材料だけ。phase308 の counts と同じ)。

使い方(本体のフォルダで): uv run python -B reports/phase313_logs/check_own.py → check_own.json
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import time  # noqa: E402
from datetime import date as _date, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

N_DAYS, SEED = 80, 313


def main() -> None:
    import phase306_nar_going as p
    import phase308_nar_going_elements as q
    import site_nar_going as sg
    from db_window_nar import load_window_nar
    from keiba_ai import nar_model as nm

    guard = p.resource_guard(False)
    v = json.loads((ROOT / "config" / "nar_going_shift.json").read_text(encoding="utf-8"))["versions"][0]
    _art, data, _prod, fr = q._prepare(nm.NAR_DB, nm.JRA_DBS)
    fr.t_lo, fr.t_hi = q.own_thresholds(fr)
    if [fr.t_lo, fr.t_hi] != [v["thresholds"]["lo"], v["thresholds"]["hi"]]:
        raise SystemExit("config の境が phase308 の境と違う")
    grp_all = q.GRP_OF_RAW[fr.shuffle.raw_all]
    g308, n308 = fr.own.values(grp_all)
    today = grp_all[fr.race_all]  # 評価の行のレースの群の番号(無しは −1)
    dates = np.array([data.rows[i].date for i in fr.ev])
    pick = sorted(np.random.default_rng(SEED).choice(sorted(set(dates)), size=N_DAYS, replace=False))
    conn = load_window_nar(p.HIST_FROM, p.EVAL[1], nar_db=nm.NAR_DB)
    starts = np.concatenate([[0], np.cumsum(fr.n)])
    out = {"days": len(pick), "horses": 0, "skipped_no_group": 0, "max_abs_diff": 0.0, "n_in_mismatch": 0,
           "side_mismatch": 0, "sides_308": {"良い側": 0, "悪い側": 0}, "sec_per_day": []}
    try:
        for d in pick:
            ks = np.flatnonzero(dates == d)
            ids = {data.rows[fr.ev[k]].keys[j] for k in ks for j in range(fr.n[k])}
            t0 = time.monotonic()
            lo = (_date.fromisoformat(d) - timedelta(days=sg.WINDOW_DAYS)).isoformat()
            runs = sg.past_runs(conn, ids, lo, d)
            out["sec_per_day"].append(round(time.monotonic() - t0, 3))
            for k in ks:
                if today[k] < 0:
                    out["skipped_no_group"] += int(fr.n[k])
                    continue
                grp = p.GROUPS[today[k]]
                for j in range(fr.n[k]):
                    e = starts[k] + j
                    hid = data.rows[fr.ev[k]].keys[j]
                    mine = sg.g_own(runs.get(hid) or [], d, grp)
                    g_m, n_m = (0.0, 0) if mine is None else mine
                    if mine is not None and n_m == 0:
                        g_m = mine[0]
                    ref_g, ref_n = float(g308[e]), int(n308[e])
                    out["horses"] += 1
                    out["max_abs_diff"] = max(out["max_abs_diff"], abs(g_m - ref_g))
                    out["n_in_mismatch"] += int(n_m != ref_n)
                    s308 = None if ref_n < 1 else ("良い側" if ref_g <= fr.t_lo else ("悪い側" if ref_g >= fr.t_hi else None))
                    s_m = sg.side_of(mine, v)
                    out["side_mismatch"] += int(s308 != s_m)
                    if s308:
                        out["sides_308"][s308] += 1
    finally:
        conn.close()
    sec = out.pop("sec_per_day")
    out["sec_per_day"] = {"median": float(np.median(sec)), "max": float(np.max(sec))}
    out["guard"] = guard
    out["ok"] = out["max_abs_diff"] < 1e-12 and out["n_in_mismatch"] == 0 and out["side_mismatch"] == 0
    (HERE / "check_own.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
