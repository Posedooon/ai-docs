"""phase290: keiba.db の中央の天候を JRA-VAN のレースの記録(keiba_jv.db)の値に直す(reports/phase290_weather_fix_design.md)。

  uv run python scripts/weather_fix.py check                    直す予定の件数と前後の組(書かない)
  uv run python scripts/weather_fix.py apply --trigger <名>      食い違いだけを直す(毎日のタスクは --trigger daily)
  uv run python scripts/weather_fix.py status                   最後の回の要約(skips_in_row が 2 以上なら書けていない)

- 書くのは keiba.db の races.weather だけ。中央(track_code 01〜10)・date >= FLOOR(SQL の下限と、書く前の日付の読み直しの 2 重)。
  下限より下(取り置き・v3 の指紋・T3 の試行)は書かない。WATCH_FROM〜FLOOR の前の日は食い違いを数えるだけ。
- keiba_jv.db に同じ race_id があり、天候が 6 つの値のどれかで、keiba.db と違う(NULL も)ときだけ書く。
  無い・値の外は書かずに数える(NULL で上書きしない)。
- 夜の一括処理(weekend_batch)の取り直しで結果ページのアイコンの値に戻るので、毎日 1 回直す(何度やっても同じ結果)。
  weekend_batch.lock か keiba_jv.lock(keiba_jv.db の書き手)があれば、その回は書かずに終わる(書く直前にもう一度見る)。
- 読むのと差分はトランザクションの外。直す行がある回だけ書く接続を開き、中は UPDATE だけ(keiba.db は WAL でないので短く)。
- 書く前に前後の値を changes.jsonl に追記する(元に戻す唯一の記録)。書けたかは runs.jsonl の同じ run_id の committed と moved で分かる。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import uuid
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import weather_live_common as C  # noqa: E402

from keiba_ai import jvdata as J  # noqa: E402

KEIBA_DB = ROOT / "keiba.db"
JV_DB = ROOT / "keiba_jv.db"
FLOOR = "2026-10-24"       # 結果ページの天候がアイコンの値になった最初のレースの日(phase288 の 11/15 夜の調べ)
WATCH_FROM = "2026-10-01"  # 取り置き(〜2026-09-30)の次の日。ここから FLOOR の前の日までは数えるだけ
VALID = tuple(J.WEATHER.values())  # 晴・曇・雨・小雨・雪・小雪
LOCKS = (ROOT / "logs" / "weekend_batch.lock", J.DB_LOCK)
OUT = C.DATA_DIR / "fix"
CENTRAL = "track_code BETWEEN '01' AND '10'"
WRITE_TIMEOUT = 10  # 書く接続の busy の待ち(秒)。長く待つほど他の読み手を待たせる
assert WATCH_FROM > J.HOLDOUT_CENTRAL[1] and FLOOR > WATCH_FROM


def _ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=30)


def _official(jv_db: Path) -> tuple[dict, dict]:
    """keiba_jv.db を読んで閉じる。(FLOOR からの race_id → 天候, WATCH_FROM〜FLOOR の前の日の race_id → 天候)。"""
    jv = _ro(jv_db)
    try:
        q = f"SELECT race_id, weather FROM races WHERE {CENTRAL} AND date >= ?"
        return dict(jv.execute(q, (FLOOR,))), dict(jv.execute(q + " AND date < ?", (WATCH_FROM, FLOOR)))
    finally:
        jv.close()


def plan(main_db: Path = KEIBA_DB, jv_db: Path = JV_DB) -> dict:
    """直す予定(書かない)。changes は date >= FLOOR の行だけ。"""
    official, below = _official(jv_db)
    main = _ro(main_db)
    try:
        rows = main.execute(f"SELECT race_id, date, weather FROM races WHERE {CENTRAL} AND date >= ? ORDER BY date, race_id",
                            (FLOOR,)).fetchall()
        below_rows = main.execute(f"SELECT race_id, weather FROM races WHERE {CENTRAL} AND date >= ? AND date < ?",
                                  (WATCH_FROM, FLOOR)).fetchall()
    finally:
        main.close()
    counts: Counter = Counter()
    changes = []
    for rid, day, cur in rows:
        if rid not in official:
            counts["no_jv"] += 1
        elif official[rid] not in VALID:
            counts["jv_invalid"] += 1
        elif cur == official[rid]:
            counts["same"] += 1
        else:
            counts["diff"] += 1
            changes.append({"race_id": rid, "date": day, "before": cur, "after": official[rid]})
    return {"changes": changes, "counts": dict(counts),
            "pairs": dict(Counter(f"{c['before']}→{c['after']}" for c in changes).most_common()),
            "by_date": dict(sorted(Counter(c["date"] for c in changes).items())),
            "below_floor_diff": sum(1 for rid, cur in below_rows if below.get(rid) in VALID and below[rid] != cur)}


def date_guard(changes: list[dict]) -> list[str]:
    """SQL とは別の守り: 書く行の日付を日付として読み直し、読めない・FLOOR より前の race_id を返す(1 つでもあれば書かない)。"""
    floor, bad = date.fromisoformat(FLOOR), []
    for c in changes:
        try:
            ok = date.fromisoformat(c["date"]) >= floor
        except (TypeError, ValueError):
            ok = False
        if not ok:
            bad.append(c["race_id"])
    return bad


def _busy(locks) -> list[dict]:
    now = time.time()
    return [{"lock": p.name, "age_h": round((now - os.path.getmtime(p)) / 3600, 1)} for p in locks if p.exists()]


def _finish(run: dict, out: Path) -> dict:
    """runs.jsonl に 1 行・status.json を置き換える。書けていない回が続いた数(skips_in_row)と最後に終わりまで見た時刻を持ち越す。"""
    prev = C.read_json(out / "status.json") or {}
    run["ended_at"] = C.now_iso()
    done = run["ok"] and not run.get("skipped")
    run["last_ok_at"] = run["ended_at"] if done else prev.get("last_ok_at")
    run["skips_in_row"] = 0 if done else int(prev.get("skips_in_row") or 0) + 1
    C.append_jsonl(out / "runs.jsonl", run)
    C.write_json(out / "status.json", run)
    return run


def apply(trigger: str, main_db: Path = KEIBA_DB, jv_db: Path = JV_DB, out: Path = OUT, locks=LOCKS) -> dict:
    run = {"run_id": uuid.uuid4().hex[:12], "trigger": trigger, "started_at": C.now_iso(), "ok": False, "committed": False,
           "changed": 0}
    if busy := _busy(locks):
        return _finish({**run, "ok": True, "skipped": "lock", "locks": busy}, out)
    try:
        p = plan(main_db, jv_db)
    except Exception as exc:  # noqa: BLE001 - 失敗は理由つきで記録し、次の日の回に任せる
        return _finish({**run, "error": f"{type(exc).__name__}: {exc}"}, out)
    run.update(counts=p["counts"], pairs=p["pairs"], by_date=p["by_date"], below_floor_diff=p["below_floor_diff"])
    if bad := date_guard(p["changes"]):
        return _finish({**run, "error": "date_guard", "bad_dates": bad[:20]}, out)
    if not p["changes"]:
        return _finish({**run, "ok": True}, out)
    for c in p["changes"]:  # 書く前に前後の値を残す(元に戻す唯一の記録)
        C.append_jsonl(out / "changes.jsonl", {**c, "run_id": run["run_id"], "trigger": trigger, "at": C.now_iso()})
    moved = []
    try:
        main = sqlite3.connect(main_db, timeout=WRITE_TIMEOUT, isolation_level=None)
        try:
            main.execute("BEGIN IMMEDIATE")
            try:
                if busy := _busy(locks):  # lock を見てから BEGIN までの間に一括処理・取り込みが始まった
                    main.execute("ROLLBACK")
                    return _finish({**run, "ok": True, "skipped": "lock_after_begin", "locks": busy}, out)
                for c in p["changes"]:
                    n = main.execute(f"UPDATE races SET weather=? WHERE race_id=? AND weather IS ? AND {CENTRAL} AND date >= ?",
                                     (c["after"], c["race_id"], c["before"], FLOOR)).rowcount
                    if n != 1:
                        moved.append(c["race_id"])  # 読んだ後に値が変わった。次の日の回が直す
                main.execute("COMMIT")
            except BaseException:
                if main.in_transaction:
                    main.execute("ROLLBACK")
                raise
        finally:
            main.close()
    except Exception as exc:  # noqa: BLE001
        return _finish({**run, "error": f"{type(exc).__name__}: {exc}"}, out)
    return _finish({**run, "ok": True, "committed": True, "changed": len(p["changes"]) - len(moved), "moved": moved}, out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("apply").add_argument("--trigger", required=True)
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        r = plan()
        r["date_guard"] = date_guard(r["changes"])
        r["changes"] = [f"{c['date']} {c['race_id']} {c['before']}→{c['after']}" for c in r["changes"]]
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "status":
        print(json.dumps(C.read_json(OUT / "status.json"), ensure_ascii=False, indent=1))
        return 0
    r = apply(a.trigger)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    import no_window  # 毎日のタスクから pythonw で起こす入口(tests/test_no_window.py)
    no_window.install()
    sys.exit(main())
