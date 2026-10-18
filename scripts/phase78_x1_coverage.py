"""phase78 段 B の前提 X1: 発走前の予想とオッズが残る割合の件数(reports/phase78_jockey_trial_plan.md 8.4.2)。

- 読むだけ: logs/jra_live/<日>.jsonl(版・結果・発走時刻・オッズの時刻)、keiba.db の predictions(印 auto の行の
  race_id・race_date・model_kind・odds_status・odds_as_of と、odds_json・jockey_adj_json が空かどうか)、races(中央の平地のレース数)。
- 読まない: probs_json の値、odds_json の値、entries の着順・オッズ・人気、payouts。
- 規則(結果を見る前に固定): c = 「印 auto で確定オッズでない予想があるレース / 中央の平地のレース」。c ≥ 0.8 なら段 B の主は発走前のオッズのまま。
- 1 回だけ(出力があれば止まる)。

使い方: python scripts/phase78_x1_coverage.py --start 2026-10-11 --end 2026-10-17
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "logs" / "jra_live"
DB = ROOT / "keiba.db"
OUT = ROOT / "reports" / "phase78_logs" / "x1_coverage.json"
C_RULE = 0.8


def days(start: str, end: str) -> list[str]:
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    return [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]


def minutes_before(post_time: str | None, as_of: str | None) -> float | None:
    if not post_time or not as_of:
        return None
    try:
        return (datetime.fromisoformat(post_time) - datetime.fromisoformat(as_of)).total_seconds() / 60
    except ValueError:
        return None


def quantiles(xs: list[float]) -> dict | None:
    if not xs:
        return None
    s = sorted(xs)
    q = lambda p: s[min(len(s) - 1, int(p * (len(s) - 1) + 0.5))]  # noqa: E731
    return {"n": len(s), "min": s[0], "q25": q(0.25), "median": q(0.5), "q75": q(0.75), "max": s[-1]}


def flat_races(conn, day: str) -> set[str]:
    out = set()
    for rid, sf, conds in conn.execute("SELECT race_id, surface, conditions FROM races WHERE date = ?", (day,)):
        if sf in ("芝", "ダート") and "障害" not in (conds or ""):
            out.add(rid)
    return out


def summarize_day(day: str, journal: list[dict], preds: list[tuple], flat: set[str], meta_dir: Path) -> dict:
    """preds: (race_id, model_kind, odds_status, odds_as_of, has_odds_json, has_jockey_adj)。"""
    res = Counter((r.get("version"), r.get("result")) for r in journal)
    post = {r["race_id"]: r.get("post_time") for r in journal if r.get("post_time")}
    pre30 = {r["race_id"] for r in journal if r.get("version") == "pre30" and r.get("result") == "recorded"}
    ok = defaultdict(set)  # race_id → 確定オッズでない予想がある model_kind
    as_of_last = {}
    odds_json_missing = 0
    for rid, kind, status, as_of, has_odds, _ in preds:
        if (status or "") == "final":
            continue
        ok[rid].add(kind)
        if not has_odds:
            odds_json_missing += 1
        if as_of and (rid not in as_of_last or as_of > as_of_last[rid]):
            as_of_last[rid] = as_of
    covered = {rid for rid in ok if rid in flat}
    both = {rid for rid in covered if "a1:general" in ok[rid] and "v2" in ok[rid]}
    mins = [m for rid in covered if (m := minutes_before(post.get(rid), as_of_last.get(rid))) is not None]
    n = len(flat)
    return {"flat_races": n, "journal": {f"{v}|{r}": c for (v, r), c in sorted(res.items())},
            "races_with_auto_nonfinal": len(covered), "c": (len(covered) / n) if n else None,
            "both_a1_v2": len(both), "pre30_recorded": len(pre30 & flat),
            "auto_rows_outside_flat": len(set(ok) - flat), "auto_rows_odds_json_missing": odds_json_missing,
            "minutes_odds_before_post": quantiles(mins), "minutes_unknown": len(covered) - len(mins),
            "meta_files": sum(1 for rid in flat if (meta_dir / f"{rid}.json").exists())}


def run(start: str, end: str, log_dir: Path = LOG_DIR, db: Path = DB, out: Path = OUT) -> dict:
    if out.exists():
        raise RuntimeError(f"既に実行済み({out})。1 回だけ")
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    per_day = {}
    for d in days(start, end):
        jp = log_dir / f"{d}.jsonl"
        journal = [json.loads(x) for x in jp.read_text(encoding="utf-8").splitlines() if x.strip()] if jp.exists() else []
        flat = flat_races(conn, d)
        preds = conn.execute(
            "SELECT race_id, model_kind, odds_status, odds_as_of, odds_json IS NOT NULL, jockey_adj_json IS NOT NULL "
            "FROM predictions WHERE pre_race_flag = 'auto' AND race_date = ?", (d,)).fetchall()
        if not flat and not journal and not preds:
            continue
        per_day[d] = summarize_day(d, journal, preds, flat, log_dir / "meta")
    conn.close()
    tot_flat = sum(v["flat_races"] for v in per_day.values())
    tot_cov = sum(v["races_with_auto_nonfinal"] for v in per_day.values())
    c = tot_cov / tot_flat if tot_flat else None
    result = {"made_at": datetime.now().isoformat(timespec="seconds"), "period": [start, end], "per_day": per_day,
              "total": {"flat_races": tot_flat, "races_with_auto_nonfinal": tot_cov, "c": c},
              "rule": f"c ≥ {C_RULE} なら段 B の主は発走前のオッズのまま。未満ならユーザーに相談(自動では変えない)",
              "rule_result": None if c is None else ("c ≥ 0.8" if c >= C_RULE else "c < 0.8(相談)"),
              "note": "件数だけ。予測の値・オッズの値・着順・払戻は読んでいない"}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    a = ap.parse_args(argv)
    r = run(a.start, a.end)
    print(json.dumps({"total": r["total"], "rule_result": r["rule_result"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
