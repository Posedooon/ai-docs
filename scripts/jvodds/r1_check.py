"""phase130 R1 品質の試験(設計 5 章)。件数と一致率だけを reports/phase130_logs/r1.json に書く。

読む物: keiba_jv_odds.db(odds_ts・fetch_log)、keiba_odds.db(T3: odds_capture_runs の odds_as_of、odds_capture_quotes の単勝)、
keiba.db・keiba_hist.db の entries の **race_id・horse_number・win_odds だけ**(着順・払戻の列と表は開かない。テストで守る)。
使い方: python scripts/jvodds/r1_check.py [--out reports/phase130_logs/r1.json]
"""
from __future__ import annotations

import argparse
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
MAIN_DBS = (ROOT / "keiba.db", ROOT / "keiba_hist.db")
FORBIDDEN_COLUMNS = ("finish_position", "payout", "time", "passing_order")  # 開かない(結果)
TOL = 0.1 + 1e-9  # 0.1 倍まで一致とみなす(浮動小数の誤差の分を足す)
T3_WINDOW_SEC = 180


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def final_odds(conn_main: sqlite3.Connection, race_ids: list[str]) -> dict[tuple[str, int], float]:
    """entries の確定の単勝(netkeiba)。読む列は race_id・horse_number・win_odds だけ。"""
    out = {}
    for i in range(0, len(race_ids), 500):
        chunk = race_ids[i:i + 500]
        ph = ",".join("?" * len(chunk))
        for rid, num, odds in conn_main.execute(f"SELECT race_id, horse_number, win_odds FROM entries WHERE race_id IN ({ph})", chunk):
            if num is not None and odds:
                out[(rid, int(num))] = float(odds)
    return out


def check(jv: sqlite3.Connection, t3: sqlite3.Connection | None, mains: list[sqlite3.Connection]) -> dict:
    rep: dict = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    races = [r for (r,) in jv.execute("SELECT DISTINCT race_id FROM odds_ts")]
    rep["races"] = len(races)
    rep["fetch_log"] = dict(jv.execute("SELECT ok, count(*) FROM fetch_log GROUP BY ok").fetchall())
    rep["failed_races_without_ok"] = jv.execute(
        "SELECT count(DISTINCT race_id) FROM fetch_log f WHERE ok=0 AND NOT EXISTS (SELECT 1 FROM fetch_log g WHERE g.race_id=f.race_id AND g.ok=1)").fetchone()[0]
    rep["error_kinds"] = Counter(str((e or "")[:40]) for (e,) in jv.execute("SELECT error FROM fetch_log WHERE ok=0")).most_common(10)
    rep["by_year"] = dict(jv.execute("SELECT substr(race_id,1,4), count(DISTINCT race_id) FROM odds_ts GROUP BY 1").fetchall())
    # 刻みの分布(中間の時点の間隔、分)
    gaps = Counter()
    pts_per_race = []
    cur, prev = None, None
    for rid, at in jv.execute("SELECT race_id, announced_at FROM odds_ts WHERE data_kind='1' GROUP BY race_id, announced_at ORDER BY race_id, announced_at"):
        if rid != cur:
            if cur is not None:
                pts_per_race.append(n)
            cur, prev, n = rid, None, 0
        n += 1
        if prev:
            g = round((datetime.fromisoformat(at) - datetime.fromisoformat(prev)).total_seconds() / 60)
            gaps[min(g, 60)] += 1
        prev = at
    if cur is not None:
        pts_per_race.append(n)
    pts_per_race.sort()
    rep["time_points_per_race"] = {"min": pts_per_race[0], "median": pts_per_race[len(pts_per_race) // 2], "max": pts_per_race[-1]} if pts_per_race else None
    rep["gap_minutes_top"] = gaps.most_common(8)
    # 確定(区分 4)と entries の単勝の一致
    fin = {}
    for rid, num, odds in jv.execute("SELECT race_id, horse_number, win_odds FROM odds_ts WHERE data_kind='4' AND win_odds IS NOT NULL"):
        fin[(rid, int(num))] = float(odds)
    fo = {}
    for m in mains:
        fo.update(final_odds(m, races))
    both = [k for k in fin if k in fo]
    agree = sum(1 for k in both if abs(fin[k] - fo[k]) <= TOL)
    rep["final_vs_entries"] = {"compared": len(both), "agree_within_0.1": agree, "rate": round(agree / len(both), 4) if both else None,
                               "jv_final_rows": len(fin), "entries_rows": len(fo)}
    # T3(T−10 の JRA 公式)との同時刻の一致
    if t3 is not None:
        runs = {rid: at for rid, at in t3.execute("SELECT race_id, odds_as_of FROM odds_capture_runs WHERE odds_as_of IS NOT NULL")}
        quotes = defaultdict(dict)
        for rid, num, odds in t3.execute("SELECT race_id, horse_number, odds_low FROM odds_capture_quotes WHERE bet_type='win' AND odds_low IS NOT NULL"):
            quotes[rid][int(num)] = float(odds)
        compared = agree = 0
        no_match = 0
        dts = []
        for rid, at in runs.items():
            if rid not in quotes:
                continue
            row = jv.execute("SELECT announced_at FROM odds_ts WHERE race_id=? AND data_kind='1' ORDER BY abs(strftime('%s', announced_at) - strftime('%s', ?)) LIMIT 1",
                             (rid, at)).fetchone()
            if not row:
                no_match += 1
                continue
            dt = (datetime.fromisoformat(row[0]) - datetime.fromisoformat(at)).total_seconds()
            if abs(dt) > T3_WINDOW_SEC:
                no_match += 1
                continue
            dts.append(round(dt))
            jvq = {int(n): float(o) for n, o in jv.execute("SELECT horse_number, win_odds FROM odds_ts WHERE race_id=? AND data_kind='1' AND announced_at=? AND win_odds IS NOT NULL", (rid, row[0]))}
            for num, o in quotes[rid].items():
                if num in jvq:
                    compared += 1
                    agree += int(abs(jvq[num] - o) <= TOL)
        rep["t3_vs_jv"] = {"t3_races": len(runs), "races_matched_within_180s": len(dts), "races_no_match": no_match,
                           "horses_compared": compared, "agree_within_0.1": agree, "rate": round(agree / compared, 4) if compared else None,
                           "dt_seconds_min_median_max": (min(dts), sorted(dts)[len(dts) // 2], max(dts)) if dts else None}
    return rep


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "reports" / "phase130_logs" / "r1.json"))
    a = ap.parse_args(argv)
    jv = jdb.connect_ro()
    t3 = ro(T3_DB) if T3_DB.exists() else None
    mains = [ro(p) for p in MAIN_DBS if p.exists()]
    rep = check(jv, t3, mains)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
