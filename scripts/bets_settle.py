"""自分の馬券の精算(phase126 段 2)。data/bets/bets.jsonl の各行を、keiba.db(中央)・keiba_nar.db(地方)の payouts と照合し、
data/bets/settled.json({id: settle の結果})に書く。読み取りだけ(DB は mode=ro)。払戻がまだ無いレースは未精算のまま。
使い方: uv run python scripts/bets_settle.py   (live_launcher が日中 1 時間ごとに動かす)
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from keiba_ai import user_bets

ROOT = Path(__file__).resolve().parents[1]
BETS = ROOT / "data" / "bets" / "bets.jsonl"
DBS = {"jra": ROOT / "keiba.db", "nar": ROOT / "keiba_nar.db"}


def payouts_of(conn: sqlite3.Connection, rid: str) -> list[tuple[str, str, int]]:
    try:
        return [(bt, comb, yen) for bt, comb, yen in
                conn.execute("SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id=?", (rid,))]
    except sqlite3.OperationalError:
        return []


def scratched_of(conn: sqlite3.Connection, rid: str) -> set[int]:
    """取消・除外の馬番(着順なし・単勝オッズなし。中央・地方とも weekend_batch.scratched_numbers と同じ基準)。"""
    try:
        return {n for (n,) in conn.execute("SELECT horse_number FROM entries WHERE race_id=? AND finish_position IS NULL "
                                           "AND win_odds IS NULL AND horse_number IS NOT NULL", (rid,))}
    except sqlite3.OperationalError:
        return set()


def run(bets_path: Path = BETS, dbs: dict[str, Path] | None = None, out: Path | None = None) -> dict:
    dbs = dbs or DBS
    out = out or bets_path.parent / "settled.json"
    recs = user_bets.load(bets_path)
    conns: dict[str, sqlite3.Connection | None] = {}
    for kind, p in dbs.items():
        conns[kind] = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=30) if p.exists() else None
    cache: dict[tuple[str, str], tuple[list, set]] = {}
    result: dict[str, dict] = {}
    for r in recs:
        key = (r.get("kind", "jra"), r["rid"])
        if key not in cache:
            c = conns.get(key[0])
            cache[key] = (payouts_of(c, r["rid"]), scratched_of(c, r["rid"])) if c is not None else ([], set())
        try:
            result[r["id"]] = user_bets.settle(r, cache[key][0], cache[key][1])
        except user_bets.BetError as exc:
            result[r["id"]] = {"settled": False, "error": str(exc), "cost": r.get("total_yen", 0), "hit": 0, "payout_yen": 0, "profit": None, "hits": []}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=0), encoding="utf-8")
    n_done = sum(1 for v in result.values() if v.get("settled"))
    return {"bets": len(recs), "settled": n_done, "out": str(out)}


def main() -> int:
    print(json.dumps(run(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
