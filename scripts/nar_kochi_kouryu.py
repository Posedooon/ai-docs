"""phase292 の札「人気以上に来る(高知馬)」の前向きの数え(設計 reports/phase292_nar_kochi_kouryu_tag_design.md 2 章)。

- start(config/nar_kochi_kouryu.json)以降の地方のレースだけを読む。start より前の行は写さない(取り置き 2026-07〜09 に触らない)。
- 札の馬は結果の表(entries.affiliation)で同じ定義で選び直す: 高知競馬場・帯広以外、オッズのある馬の所属が 2 種類以上、高知の所属。
  report のレースは市場の物差しと同じ(芝・ダート、新馬を除く、オッズのある馬が 5 頭以上、horse_aptitude.load_races)。
  counts はその絞りの前の数(report の n より少し多い)。
- counts: 件数だけ(札の馬の走・レース・日、結果の無い走)。着順・払戻の値は読まない。
- report: 札の馬が 100 走以上で中間、200 走以上で最後(それぞれ 1 回、出力があれば止まる)。量 = 3着内の 実際 − 見込み
  (市場は reports/nar_origin_2026-11-15_logs/nar_origin.json の推定値で固定)、開催日ブロックの 95%。参考 = 複勝の回収率
  (確定オッズ、的中の本数・最大の 1 本を除く)。
使い方: uv run python scripts/nar_kochi_kouryu.py counts | report
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from hist_recheck import TABLES  # noqa: E402

NAR_DB = ROOT / "keiba_nar.db"
CONFIG = ROOT / "config" / "nar_kochi_kouryu.json"
MARKET = ROOT / "reports" / "nar_origin_2026-11-15_logs" / "nar_origin.json"
OUT_DIR = ROOT / "reports" / "phase292_logs"
FLOOR = "2026-10-01"  # これより前は読まない(取り置き 2026-07〜09・開発の窓)
SRC = "高知"
SKIP_TRACKS = ("54", "65")
MID, FINAL = 100, 200
N_BOOT = 10_000


def start_date(cfg_path: Path = CONFIG) -> str:
    s = json.loads(Path(cfg_path).read_text(encoding="utf-8"))["start"]
    if s < FLOOR:
        raise SystemExit(f"start {s} は {FLOOR} より前(読まない)")
    return s


def load_since(start: str, nar_db: Path = NAR_DB) -> sqlite3.Connection:
    """start 以降のレースの races・entries・payouts だけをメモリの DB に写す(元は読み取り専用)。"""
    if start < FLOOR:
        raise SystemExit(f"start {start} は {FLOOR} より前(読まない)")
    conn = sqlite3.connect(":memory:", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{Path(nar_db).as_posix()}?mode=ro' AS n")
    conn.execute(f"CREATE TABLE races AS SELECT {TABLES['races']} FROM n.races WHERE date >= ? AND track_code NOT IN ('65')", (start,))
    for t in ("entries", "payouts"):
        conn.execute(f"CREATE TABLE {t} AS SELECT {TABLES[t]} FROM n.{t} WHERE race_id IN (SELECT race_id FROM races)")
    conn.commit()
    conn.execute("DETACH DATABASE n")
    lo = conn.execute("SELECT min(date) FROM races").fetchone()[0]
    if lo is not None and lo < start:
        raise SystemExit(f"start より前の行が写った: {lo}")
    return conn


def tagged(conn) -> set[tuple[str, str]]:
    """札の馬の (race_id, horse_id)。オッズのある馬だけで所属を数える(調べたときと同じ)。"""
    rows = conn.execute("SELECT e.race_id, r.track_code, e.horse_id, e.affiliation FROM entries e JOIN races r USING(race_id) "
                        "WHERE e.win_odds IS NOT NULL AND e.horse_id IS NOT NULL").fetchall()
    kinds = defaultdict(set)
    for rid, tc, hid, a in rows:
        if a:
            kinds[rid].add(a)
    return {(rid, hid) for rid, tc, hid, a in rows if tc not in SKIP_TRACKS and a == SRC and len(kinds[rid]) >= 2}


def counts(conn) -> dict:
    """件数だけ。結果が入っているかは着順の欄が空かどうかだけで見る(値は読まない)。"""
    tg = tagged(conn)
    has_res = {rid for (rid,) in conn.execute("SELECT DISTINCT race_id FROM entries WHERE finish_position IS NOT NULL")}
    dates = dict(conn.execute("SELECT race_id, date FROM races"))
    return {"tagged_runs": len(tg), "tagged_runs_with_result": sum(1 for rid, _ in tg if rid in has_res),
            "races": len({rid for rid, _ in tg}), "days": len({dates[rid] for rid, _ in tg}),
            "max_date": conn.execute("SELECT max(date) FROM races").fetchone()[0]}


def roi_block(vals: list[float]) -> dict:
    v = [x for x in vals if not math.isnan(x)]
    if not v:
        return {"n": 0}
    top = max(v)
    return {"n": len(v), "hits": sum(1 for x in v if x > 0), "roi": sum(v) / len(v), "max_single": top,
            "roi_without_max": (sum(v) - top) / (len(v) - 1) if len(v) > 1 else None}


def report(conn, start: str, out_dir: Path = OUT_DIR) -> dict:
    import numpy as np

    import horse_aptitude as ha
    import market_lore_check as ml
    mk_text = MARKET.read_text(encoding="utf-8")
    mk = json.loads(mk_text)["market"]
    tg = tagged(conn)
    races = ha.load_races(conn, end="9999-12-31")
    ha.market(races, fixed=mk)
    sel = [(r, x) for r in races for x in r.runners if (r.race_id, x.horse_id) in tg]
    n = len(sel)
    stage = "final" if n >= FINAL else "mid" if n >= MID else None
    if stage is None:
        raise SystemExit(f"札の馬は {n} 走(中間は {MID} 走から)")
    out = Path(out_dir) / f"report_{stage}.json"
    if out.exists():
        raise SystemExit(f"{out.name} がある(1 回だけ)")
    v = np.array([float(x.top3) - x.exp3 for r, x in sel])
    res = {"stage": stage, "start": start, "n": n, "horses": len({x.horse_id for r, x in sel}),
           "max_date": max(r.date for r, x in sel), "market_sha256": hashlib.sha256(mk_text.encode("utf-8")).hexdigest(),
           "expected_top3": float(np.mean([x.exp3 for r, x in sel])), "actual_top3": float(np.mean([x.top3 for r, x in sel])),
           "excess_top3": ml.block_mean_ci(v, [r.date for r, x in sel], np.random.default_rng(0), N_BOOT),
           "place": roi_block([(r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else float("nan") for r, x in sel]),
           "win": roi_block([(r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else float("nan") for r, x in sel]),
           "note": "表示だけの札の前向きの記述。回収率は確定オッズで参考"}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return res


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd not in ("counts", "report"):
        print(__doc__)
        raise SystemExit(0)
    s = start_date()
    c = load_since(s)
    print(json.dumps(counts(c) if cmd == "counts" else report(c, s), ensure_ascii=False, indent=1, default=float))
