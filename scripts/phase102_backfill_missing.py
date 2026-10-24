"""phase102: 10/18・10/24 のように T3 が朝の予想を出さず、odds_capture_runs に 1 行も無い日を、後日に欠けとして記録する(1 日 1 回)。

オッズ・予想の値は一切入れない。行は capture_status='not_attempted'・capture_reason='no_prediction'・区分1。
後日の行は worktree_summary の {"backfill_event": <event の seq>} で機械的に分けられる。
  .venv\\Scripts\\python.exe scripts\\phase102_backfill_missing.py --day 2026-10-24 --dry-run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from oddscap import db, state  # noqa: E402
from oddscap.capture import JRA_LIVE_LOGS, Capture, local_race_ids  # noqa: E402


class Stop(Exception):
    pass


def t3_reason(day: str, log: Path) -> str | None:
    import live_launcher
    s = live_launcher.t3_morning_summary(day, log)
    return s.get("reason") if s else None


def check(conn, day: str, jl: Path = JRA_LIVE_LOGS, log: Path = ROOT / "logs" / "odds_capture.log") -> dict:
    """守り: その日の記録が空・一覧と朝の版の件数が一致・T3 の理由がある。合わなければ Stop。"""
    n_runs = conn.execute("SELECT COUNT(*) FROM odds_capture_runs WHERE date=?", (day,)).fetchone()[0]
    n_pred = conn.execute("SELECT COUNT(*) FROM morning_predictions WHERE as_of=?", (day,)).fetchone()[0]
    if n_runs or n_pred:
        raise Stop(f"その日の記録がすでにある(runs {n_runs}・morning_predictions {n_pred})")
    if state.events(conn, day, "backfill_start") or state.events(conn, day, "morning_skipped"):
        raise Stop("その日はすでに欠けを記録した")
    races_file = jl / f"races_{day}.json"
    rids = local_race_ids(day, jl)
    if not rids:
        raise Stop(f"一覧 {races_file} が無いか空")
    morning = set()
    for line in (jl / f"{day}.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("version") == "morning" and r.get("result") == "recorded":
            morning.add(r["race_id"])
    if morning != set(rids):
        raise Stop(f"一覧 {len(rids)} 件と中央の朝の版 {len(morning)} 件が一致しない")
    reason = t3_reason(day, log)
    if not reason:
        raise Stop("odds_capture.log にその日の T3 の理由が無い")
    return {"races": len(rids), "race_ids": rids, "reason": reason,
            "input_sha256": hashlib.sha256(races_file.read_bytes()).hexdigest(), "source": races_file.relative_to(ROOT).as_posix()
            if races_file.is_relative_to(ROOT) else str(races_file)}


def backfill(conn, day: str, info: dict) -> int:
    cap = Capture(conn, day, "", session=object())  # 外部には問い合わせない(session は使わない)
    conn.execute("BEGIN IMMEDIATE")  # 途中で落ちたら何も残さない
    try:
        n = _write(conn, day, info, cap)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return n


def _write(conn, day: str, info: dict, cap) -> int:
    seq = state.add_event(conn, day, "backfill_start", {k: v for k, v in info.items() if k != "race_ids"} | {"phase": "phase102"},
                          cap.host)
    wt = json.dumps({"backfill_event": seq, "reason": info["reason"][:500]}, ensure_ascii=False)
    for rid in info["race_ids"]:
        cap.record_not_attempted(rid, "no_prediction", None, wt)
    n = conn.execute("SELECT COUNT(*) FROM odds_capture_runs WHERE date=?", (day,)).fetchone()[0]
    state.add_event(conn, day, "backfill_end", {"backfill_event": seq, "recorded": n}, cap.host)
    if n != info["races"]:
        raise Stop(f"記録した行 {n} 件が一覧 {info['races']} 件と合わない")
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    conn = db.connect(db.DB_PATH)
    try:
        info = check(conn, a.day)
        print(json.dumps({k: v for k, v in info.items() if k != "race_ids"} | {"reason": info["reason"][:120]}, ensure_ascii=False))
        if a.dry_run:
            return 0
        print(f"記録した: {backfill(conn, a.day, info)} 行")
        return 0
    except Stop as exc:
        print(f"止めた: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
