"""phase108 H077: 長距離ほど騎手の重みが増すか(Stage 1 探索、設計 reports/phase108_long_distance_jockey_design.md)。

--counts: 距離帯 × 芝ダ × 年のレース数・頭数・騎手数だけ(着順・オッズは見ない)。
--run は counts の確認と oos_ledger の開始の行の後に追加する。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import db_window as dw  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
LAST_ALLOWED = "2024-12-31"  # 2025 は使い切り、2026-01〜09 は取り置き(読まない)
SHORT_MAX, LONG_MIN = 1400, 2200
LONG_MIN_S1 = 2400           # 感度 s1
MIN_RUNNERS = 5
MIN_RACES_MAIN = 300         # 未満のセルは記述だけ(設計 2 章)
OUT_DIR = ROOT / "reports" / "phase108_logs"


def band(dist: int | None) -> str | None:
    if not dist:
        return None
    return "短" if dist <= SHORT_MAX else "長" if dist >= LONG_MIN else "中"


def target(surface: str | None, conditions: str | None, race_name: str | None, n_runners: int) -> bool:
    """H036 の build と同じ除外(障害・新馬・芝ダ以外・5 頭未満)。"""
    if m2.is_jump_race(conditions) or m2.is_debut_race(conditions) or "新馬" in (race_name or ""):
        return False
    return surface in ("芝", "ダート") and n_runners >= MIN_RUNNERS


def run_counts(conn) -> dict:
    meta = {rid: (d, sf, dist, conds, name) for rid, d, sf, dist, conds, name in conn.execute(
        "SELECT race_id, date, surface, distance_m, conditions, race_name FROM races")}
    ent = defaultdict(list)
    for rid, j, fin, odds in conn.execute("SELECT race_id, jockey_id, finish_position, win_odds FROM entries"):
        if fin is not None or odds is not None:  # split_runners と同じ: 取消・除外を落とす
            ent[rid].append(j)
    cell = defaultdict(lambda: {"races": 0, "runners": 0, "jockeys": set()})
    s1, s3 = defaultdict(int), defaultdict(int)
    for rid, (d, sf, dist, conds, name) in meta.items():
        if not (DEV[0] <= d <= DEV[1]):
            continue
        js = ent.get(rid, [])
        b = band(dist)
        if b is None or not target(sf, conds, name, len(js)):
            continue
        for key in ((sf, b, d[:4]), (sf, b, "計")):
            c = cell[key]
            c["races"] += 1
            c["runners"] += len(js)
            c["jockeys"].update(j for j in js if j)
        if dist >= LONG_MIN_S1:
            s1[sf] += 1
        if 10 <= len(js) <= 16:
            s3[f"{sf}|{b}"] += 1
    out = {"period": DEV, "bands": {"短": f"<= {SHORT_MAX}", "中": f"{SHORT_MAX + 1}-{LONG_MIN - 1}", "長": f">= {LONG_MIN}"},
           "cells": {f"{sf}|{b}|{y}": {"races": c["races"], "runners": c["runners"], "jockeys": len(c["jockeys"])}
                     for (sf, b, y), c in sorted(cell.items())},
           "s1_long_ge_2400_races": dict(s1), "s3_10to16_races": dict(sorted(s3.items()))}
    out["main_cells"] = {k: v["races"] >= MIN_RACES_MAIN for k, v in out["cells"].items() if k.endswith("|計")}
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--counts", action="store_true")
    a = ap.parse_args(argv)
    if not a.counts:
        ap.error("--counts だけ(--run は確認の後に追加)")
    assert DEV[1] <= LAST_ALLOWED
    conn = dw.load_window(DEV[0], DEV[1])
    out = run_counts(conn)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "counts.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in out["cells"].items():
        if k.endswith("|計"):
            print(k, v)
    print("s1 (>=2400m):", out["s1_long_ge_2400_races"])
    print("s3 (10-16頭):", out["s3_10to16_races"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
