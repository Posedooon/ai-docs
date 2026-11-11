"""phase270: ばんえいの内枠・外枠は市場に織り込まれているか(記述。検定なし)。

設計 reports/phase270_banei_lane_design.md。期間・読み込み・除外は phase207 と同じ(帯広 2023-10-01〜2025-12-31)。
使ったレースの数が phase207 の 3,892R と違えば止まる。出力 reports/phase270_logs/lane.json(あれば止まる)。読み取りだけ。
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import load_window_nar  # noqa: E402
from market_band_roi import summarize  # noqa: E402
from phase207_banei_market import WIN, add, cell, load_races, read_moisture, starters  # noqa: E402

from keiba_ai.nar import BANEI_TRACK_CODE  # noqa: E402

OUT = ROOT / "reports" / "phase270_logs" / "lane.json"
EXPECT_RACES = 3892  # phase207 の banei の races_used
BANDS = (("in_1-3", 1, 3), ("mid_4-7", 4, 7), ("out_8-10", 8, 10))
MOIST_CUT = 1.7  # phase207 の中央値。1.7 以下 = 重い、より上 = 軽い(phase209 と同じ境)
QTY = ("win_ae", "top3_ae", "win_roi", "place_roi")


def band(hn: int) -> str | None:
    return next((lab for lab, lo, hi in BANDS if lo <= hn <= hi), None)


def harville_top3(p: np.ndarray) -> np.ndarray:
    """各馬の 3着内の Harville の見込み(p は和 1 の勝率)。"""
    n = len(p)
    out = np.zeros(n)
    for i in range(n):
        s = p[i]
        for j in range(n):
            if j == i:
                continue
            s += p[j] * p[i] / (1 - p[j])
            for k in range(n):
                if k in (i, j):
                    continue
                s += p[j] * p[k] / (1 - p[j]) * p[i] / (1 - p[j] - p[k])
        out[i] = s
    return out


def tally(races: list[tuple], moisture: dict[str, float | None]) -> dict:
    g = defaultdict(lambda: {q: cell() for q in QTY})
    used = skipped = no_moist = other_no = 0
    max_date = None
    for rid, d, rows, pay in races:
        st = starters(rows)
        if st is None or "単勝" not in pay or "複勝" not in pay:
            skipped += 1
            continue
        used += 1
        max_date = max(max_date or d, d)
        q = np.array([1.0 / r[2] for r in st])
        p = q / q.sum()
        h3 = harville_top3(p)
        m = moisture.get(rid)
        if m is None:
            no_moist += 1
        for (hn, fp, _wo, _pop), pi, hi in zip(st, p, h3):
            b = band(int(hn))
            if b is None:
                other_no += 1
                continue
            keys = [f"no{int(hn):02d}", f"band:{b}"]
            if len(st) == 10:
                keys.append(f"band10:{b}")
            if m is not None:
                keys.append(f"{'heavy' if m <= MOIST_CUT else 'light'}:{b}")
            w = pay["単勝"].get(str(hn), 0) or 0
            pl = pay["複勝"].get(str(hn), 0) or 0
            for k in keys:
                add(g[k]["win_ae"], d, float(pi), float(fp == 1), 1, int(fp == 1))
                add(g[k]["top3_ae"], d, float(hi), float(fp <= 3), 1, int(fp <= 3))
                add(g[k]["win_roi"], d, 100, w, 1, int(w > 0))
                add(g[k]["place_roi"], d, 100, pl, 1, int(pl > 0))
    res = {}
    for k in sorted(g):
        res[k] = {}
        for qn in QTY:
            c = g[k][qn]
            s = summarize(c)
            if qn.endswith("_ae"):
                s["expected"] = round(sum(v[0] for v in c.values()), 2)
                s["actual"] = int(sum(v[1] for v in c.values()))
            res[k][qn] = s
    return {"races_used": used, "races_skipped": skipped, "max_date": max_date,
            "races_without_moisture": no_moist, "horses_outside_1_10": other_no, "groups": res}


def main(argv: list[str] | None = None) -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT} がある(1 回だけ。消さずに止める)")
    t0 = datetime.now().isoformat(timespec="seconds")
    conn = load_window_nar(*WIN)
    try:
        allr = load_races(conn)
    finally:
        conn.close()
    banei = [r for r in allr if r[0][4:6] == BANEI_TRACK_CODE]
    moisture = read_moisture([r[0] for r in banei])
    out = tally(banei, moisture)
    if out["races_used"] != EXPECT_RACES:
        raise SystemExit(f"使ったレース {out['races_used']} が phase207 の {EXPECT_RACES} と違う")
    if out["max_date"] is None or out["max_date"] > WIN[1]:
        raise SystemExit(f"読んだ最大の日付 {out['max_date']} が窓の外")
    res = {"phase": "phase270", "created_at": t0, "window": list(WIN), "moist_cut": MOIST_CUT,
           "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), **out}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("races", out["races_used"], "skipped", out["races_skipped"], "no_moist", out["races_without_moisture"],
          "other_no", out["horses_outside_1_10"], "->", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
