"""phase130 R1 の補い: T3(JRA 公式の T−10 の単勝)と 0B41 の中間の値のずれの中身(2026-10-29)。

R1 の t3_vs_jv の一致(0.1 倍以内)が 62.7% だったので、ずれの大きさ・帯・時刻の差を件数と分布だけで出す。
読む物は r1_check と同じ(keiba_odds.db の odds_capture_runs・odds_capture_quotes の単勝、keiba_jv_odds.db の odds_ts の区分 1)。
着順・払戻は読まない。出力 reports/phase130_logs/r1_t3_detail.json。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402

T3_DB = ROOT / "keiba_odds.db"
OUT = ROOT / "reports" / "phase130_logs" / "r1_t3_detail.json"
TOL = 0.1 + 1e-9
BANDS = ((0, 5), (5, 10), (10, 20), (20, 50), (50, 1e9))


def band(o: float) -> str:
    for lo, hi in BANDS:
        if lo <= o < hi:
            return f"{lo}-{hi if hi < 1e9 else 'inf'}"
    return "?"


def quantiles(xs: list[float]) -> dict:
    if not xs:
        return {}
    s = sorted(xs)
    pick = lambda q: round(s[min(len(s) - 1, int(q * (len(s) - 1)))], 4)  # noqa: E731
    return {"n": len(s), "p50": pick(0.5), "p90": pick(0.9), "p99": pick(0.99), "max": round(s[-1], 4)}


def main() -> int:
    t3 = sqlite3.connect(f"file:{T3_DB.as_posix()}?mode=ro", uri=True)
    jv = jdb.connect_ro()
    runs = {rid: at for rid, at in t3.execute("SELECT race_id, odds_as_of FROM odds_capture_runs WHERE odds_as_of IS NOT NULL")}
    quotes = defaultdict(dict)
    for rid, num, odds in t3.execute("SELECT race_id, horse_number, odds_low FROM odds_capture_quotes WHERE bet_type='win' AND odds_low IS NOT NULL"):
        quotes[rid][int(num)] = float(odds)
    rep: dict = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "t3_races": len(runs)}
    near_ok = best_ok = prev_ok = next_ok = total = 0
    rel_near, rel_best = [], []
    by_band = defaultdict(lambda: [0, 0])  # band -> [compared, agree_near]
    which_best = Counter()
    dt_hist = Counter()
    for rid, at in runs.items():
        if rid not in quotes:
            continue
        t = datetime.fromisoformat(at)
        ats = [a for (a,) in jv.execute("SELECT DISTINCT announced_at FROM odds_ts WHERE race_id=? AND data_kind='1' ORDER BY announced_at", (rid,))]
        if not ats:
            continue
        before = [a for a in ats if datetime.fromisoformat(a) <= t]
        after = [a for a in ats if datetime.fromisoformat(a) > t]
        cands = {}
        if before:
            cands["prev"] = before[-1]
        if after:
            cands["next"] = after[0]
        near = min(cands.values(), key=lambda a: abs((datetime.fromisoformat(a) - t).total_seconds()))
        dt_hist[round((datetime.fromisoformat(near) - t).total_seconds() / 30) * 30] += 1
        vals = {}
        for k, a in cands.items():
            vals[k] = {int(n): float(o) for n, o in jv.execute(
                "SELECT horse_number, win_odds FROM odds_ts WHERE race_id=? AND data_kind='1' AND announced_at=? AND win_odds IS NOT NULL", (rid, a))}
        vn = vals["prev"] if cands.get("prev") == near else vals["next"]
        for num, o in quotes[rid].items():
            if num not in vn:
                continue
            total += 1
            ok_near = abs(vn[num] - o) <= TOL
            near_ok += ok_near
            by_band[band(o)][0] += 1
            by_band[band(o)][1] += ok_near
            rel_near.append(abs(vn[num] - o) / o)
            p_ok = "prev" in vals and num in vals["prev"] and abs(vals["prev"][num] - o) <= TOL
            n_ok = "next" in vals and num in vals["next"] and abs(vals["next"][num] - o) <= TOL
            prev_ok += p_ok
            next_ok += n_ok
            best_ok += (p_ok or n_ok)
            diffs = [abs(v[num] - o) / o for v in vals.values() if num in v]
            rel_best.append(min(diffs))
            which_best["prev" if p_ok and not n_ok else "next" if n_ok and not p_ok else "both" if p_ok else "neither"] += 1
    rep.update({
        "horses_compared": total,
        "agree_nearest": near_ok, "agree_prev": prev_ok, "agree_next": next_ok, "agree_prev_or_next": best_ok,
        "rate_nearest": round(near_ok / total, 4) if total else None,
        "rate_prev_or_next": round(best_ok / total, 4) if total else None,
        "which_agrees": dict(which_best),
        "rel_diff_nearest": quantiles(rel_near), "rel_diff_best_of_prev_next": quantiles(rel_best),
        "agree_nearest_by_t3_band": {b: {"compared": c, "agree": a, "rate": round(a / c, 4)} for b, (c, a) in sorted(by_band.items())},
        "nearest_minus_t3_seconds_hist30": dict(sorted(dt_hist.items())),
    })
    OUT.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
