"""phase78 V1 の K1: 3 仮説の条件に当たる騎乗の件数だけを数える(reports/phase78_v1_power_estimation_plan.md 2.1・2.5・5 章)。

- 開発 2021-01-01〜2024-12-31 だけ(scripts/db_window で写す。2025 以降は読まない)。
- 数えるのは年ごとの騎乗数・レース数・開催日数。着順・オッズの値・払戻・タイム・超過は読まない。
  取消・除外は「着順もオッズも空」(model_v2.split_runners と同じ判定)を SQL の真偽だけで判定し、値は取り出さない。
- 人気は N1b(三浦 × ダートの R1 との重なり)だけに使う。開発期間の人気は確定オッズの人気なので「参考」。
- 騎手はレース後の entries の jockey_id(予測の時点の騎手ではない。計画書 5.5.4)。
- 1 回だけ: 出力があれば止まる。

使い方: python scripts/phase78_k1_counts.py
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

WINDOW = ("2021-01-01", "2024-12-31")
OUT = ROOT / "reports" / "phase78_logs" / "k1_counts.json"
YEARS = ("2021", "2022", "2023", "2024")

# K2a(2026-10-18 確定)の条件
HYPOTHESES = {
    "H-a": {"jockey_id": "05339", "label": "ルメール × 芝・2000m 以上"},
    "H-b": {"jockey_id": "01122", "label": "三浦皇成 × ダート"},
    "H-c": {"jockey_id": "01088", "label": "川田将雅 × 芝・ダートを問わず 1600m 以上"},
}


def is_flat_target_race(surface: str | None, conditions: str | None, race_name: str | None) -> bool:
    """障害・新馬は対象外、芝・ダート以外も対象外(H010・H036 と同じ除き方)。"""
    if m2.is_jump_race(conditions) or m2.is_debut_race(conditions) or "新馬" in (race_name or ""):
        return False
    return surface in ("芝", "ダート")


def matches(hyp: str, surface: str, distance: int | None) -> bool:
    if hyp == "H-a":
        return surface == "芝" and distance is not None and distance >= 2000
    if hyp == "H-b":
        return surface == "ダート"
    if hyp == "H-c":
        return distance is not None and distance >= 1600
    raise ValueError(hyp)


def pop_part(pop: int | None) -> str:
    """N1b の区分(確定オッズの人気、参考)。"""
    if pop is None:
        return "人気なし"
    return "R1 と重なる(1〜3番人気)" if pop <= 3 else "R1 の対象外(4番人気以下)"


def count(rows) -> dict:
    """rows: (date, race_id, jockey_id, surface, distance, conditions, race_name, scratched, popularity)。"""
    rides = {h: defaultdict(int) for h in HYPOTHESES}
    races = {h: defaultdict(set) for h in HYPOTHESES}
    days = {h: defaultdict(set) for h in HYPOTHESES}
    by_surface = {h: defaultdict(int) for h in HYPOTHESES}
    parts = defaultdict(lambda: defaultdict(int))
    excluded = defaultdict(int)
    jid_of = {v["jockey_id"]: h for h, v in HYPOTHESES.items()}
    for date, rid, jid, sf, dist, conds, name, scratched, pop in rows:
        h = jid_of.get(str(jid or ""))
        if h is None:
            continue
        if not is_flat_target_race(sf, conds, name):
            excluded[f"{h}|障害・新馬・芝ダ以外"] += 1
            continue
        if scratched:
            excluded[f"{h}|取消・除外"] += 1
            continue
        if not matches(h, sf, dist):
            continue
        y = date[:4]
        rides[h][y] += 1
        races[h][y].add(rid)
        days[h][y].add(date)
        by_surface[h][f"{y}|{sf}"] += 1
        if h == "H-b":
            parts[y][pop_part(pop)] += 1
    out = {}
    for h, v in HYPOTHESES.items():
        out[h] = {**v,
                  "rides": {y: rides[h][y] for y in YEARS},
                  "races": {y: len(races[h][y]) for y in YEARS},
                  "meeting_days": {y: len(days[h][y]) for y in YEARS},
                  "rides_total": sum(rides[h][y] for y in YEARS),
                  "rides_per_year_mean": sum(rides[h][y] for y in YEARS) / len(YEARS),
                  "by_surface": dict(sorted(by_surface[h].items()))}
    out["H-b"]["r1_overlap_reference"] = {y: dict(parts[y]) for y in YEARS}
    out["excluded"] = dict(sorted(excluded.items()))
    return out


SQL = """
SELECT r.date, r.race_id, e.jockey_id, r.surface, r.distance_m, r.conditions, r.race_name,
       (e.finish_position IS NULL AND e.win_odds IS NULL) AS scratched, e.popularity
FROM entries e JOIN races r ON r.race_id = e.race_id
WHERE e.jockey_id IN ('05339', '01122', '01088')
"""


def main() -> int:
    if OUT.exists():
        print(f"既に実行済み({OUT})。1 回だけの決まりで止める。")
        return 1
    started = datetime.now().isoformat(timespec="seconds")
    conn = dw.load_window(*WINDOW)
    dw.check_window(conn, *WINDOW)
    window = dw.describe(conn, *WINDOW)
    result = count(conn.execute(SQL))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "started_at": started, "finished_at": datetime.now().isoformat(timespec="seconds"),
        "window": window, "plan": "reports/phase78_v1_power_estimation_plan.md(K2a 確定 2026-10-18)",
        "note": "件数だけ。騎手はレース後の entries の jockey_id、H-b の人気の区分は確定オッズの人気(参考)。着順・オッズの値・払戻は読んでいない",
        "counts": result}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
