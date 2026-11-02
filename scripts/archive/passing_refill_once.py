"""通過順位が全頭空のまま残った中央のレースを、キャッシュを使わずに取り直して表から埋める(1 回だけの補修)。

weekend_batch の取り直し(refetch_fresh → passing_fill.fill_race)と同じ手順を、指定のレースだけに今すぐ行う。
変える前の races・entries の行を logs/passing_refill/<時刻>_before.json に保存し、前後の件数を同じ場所に残す。
    uv run python scripts/passing_refill_once.py RACE_ID [RACE_ID ...]
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import passing_fill as pf  # noqa: E402
import weekend_batch as wb  # noqa: E402
from keiba_ai import cli  # noqa: E402
from keiba_ai.cache import TwoStageCache  # noqa: E402

OUT = ROOT / "logs" / "passing_refill"


def snapshot(conn, rid: str) -> dict:
    conn.row_factory = sqlite3.Row
    race = conn.execute("select * from races where race_id=?", (rid,)).fetchone()
    ents = conn.execute("select * from entries where race_id=? order by horse_number", (rid,)).fetchall()
    conn.row_factory = None
    return {"race": dict(race) if race else None, "entries": [dict(e) for e in ents]}


def counts(conn, rid: str) -> dict:
    n, p, f = conn.execute("select count(*), sum(passing_order is not null), sum(finish_position is not null) from entries where race_id=?",
                           (rid,)).fetchone()
    s = conn.execute("select surface, distance_m from races where race_id=?", (rid,)).fetchone()
    return {"entries": n, "passing": p or 0, "finish": f or 0, "surface": s[0] if s else None, "distance_m": s[1] if s else None}


def main(rids: list[str]) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    conn = sqlite3.connect(ROOT / "keiba.db")
    (OUT / f"{stamp}_before.json").write_text(json.dumps({r: snapshot(conn, r) for r in rids}, ensure_ascii=False, default=str), encoding="utf-8")
    cache = TwoStageCache(conn)
    fetcher = cli.build_default_fetcher(min_interval_seconds=3.0, max_requests_per_day=50)
    result = {}
    for rid in rids:
        before = counts(conn, rid)
        iso = conn.execute("select date from races where race_id=?", (rid,)).fetchone()[0]
        try:
            wb.refetch_fresh(conn, cache, fetcher, rid, iso)
            how = "column" if not wb.passing_missing(conn, rid) else pf.fill_race(conn, cache, rid)
        except Exception as exc:  # noqa: BLE001 - 1 レースの失敗で止めない
            how = f"error:{type(exc).__name__}: {exc}"
        result[rid] = {"before": before, "after": counts(conn, rid), "how": how}
        print(rid, json.dumps(result[rid], ensure_ascii=False))
    (OUT / f"{stamp}_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
