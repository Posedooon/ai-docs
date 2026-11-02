"""phase181 B2 実データの日付の点検(件数だけ)。設計 reports/phase181_ceiling_leak_design.md 1 章 B2。
読み取りのみ(mode=ro)・ネットワークなし。読む列は race_id・date・horse_id と predictions の race_date・predicted_at・pre_race_flag
だけ(着順・タイム・オッズ・払戻の列は読まない)。出力は reports/phase181_logs/date_check.json。

使い方:
  uv run python scripts/phase181_date_check.py      keiba.db は静かな時間だけ(market_d_explore.check_quiet_time と同じ守り)

点検(記事の「日付の近似で未来の結果が混ざった」と同じ形の誤りの手掛かり):
  - races の date の欠け・形の誤り(YYYY-MM-DD でない)・race_id の年 ≠ date の年
  - 中央: 同じ(年・場・回・日)で date が 2 つ以上、(年・場・回)の中で日の番号が増えるのに date が戻る
  - 地方: race_id の 7〜10 桁(月日)と date の月日の一致の割合(形の確かめ。一致しない行の例)
  - 同じ馬が同じ日に 2 走(別の race_id)
  - predictions: race_date の欠け、races の date との違い、予想の時刻の日付 > race_date(pre_race_flag ごと)
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_d_explore as mde  # noqa: E402

OUT = ROOT / "reports" / "phase181_logs" / "date_check.json"
DBS = {"keiba_hist": ROOT / "keiba_hist.db", "keiba": ROOT / "keiba.db", "keiba_nar": ROOT / "keiba_nar.db"}
EXAMPLES = 20
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}


def valid_date(s) -> bool:
    try:
        return isinstance(s, str) and len(s) == 10 and date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


def check_races(rows: list[tuple[str, str | None]], nar: bool) -> dict:
    """rows = [(race_id, date)]。件数と例(race_id)だけ。"""
    c, ex = Counter(), defaultdict(list)

    def hit(name: str, rid: str) -> None:
        c[name] += 1
        if len(ex[name]) < EXAMPLES:
            ex[name].append(rid)

    by_day: dict[tuple, set] = defaultdict(set)
    by_kai: dict[tuple, list] = defaultdict(list)
    for rid, d in rows:
        c["races"] += 1
        if d is None:
            hit("date_null", rid)
            continue
        if not valid_date(d):
            hit("date_bad_format", rid)
            continue
        if rid[:4] != d[:4]:
            hit("year_mismatch", rid)
        if nar:
            c["nar_mmdd_checked"] += 1
            if rid[6:10] == d[5:7] + d[8:10]:
                c["nar_mmdd_match"] += 1
            else:
                hit("nar_mmdd_mismatch", rid)
        elif len(rid) == 12 and rid[4:6] in JRA_TRACKS:
            by_day[(rid[:4], rid[4:6], rid[6:8], rid[8:10])].add(d)
            by_kai[(rid[:4], rid[4:6], rid[6:8])].append((rid[8:10], d, rid))
    for key, ds in by_day.items():
        if len(ds) > 1:
            hit("jra_same_day_number_two_dates", "".join(key))
    for key, items in by_kai.items():
        last = None
        for day_no, d, rid in sorted(items):
            if last is not None and d < last:
                hit("jra_day_number_date_goes_back", rid)
            last = max(last or d, d)
    out = dict(c)
    if nar and c["nar_mmdd_checked"]:
        out["nar_mmdd_match_share"] = c["nar_mmdd_match"] / c["nar_mmdd_checked"]
    return {"counts": out, "examples": dict(ex)}


def check_double_runs(rows: list[tuple[str, str, str]]) -> dict:
    """rows = [(horse_id, date, race_id)]。同じ馬・同じ日に別の race_id。"""
    seen: dict[tuple, set] = defaultdict(set)
    for hid, d, rid in rows:
        if hid and d:
            seen[(hid, d)].add(rid)
    bad = sorted((k, sorted(v)) for k, v in seen.items() if len(v) > 1)
    return {"count": len(bad), "examples": [{"horse_id": k[0], "date": k[1], "race_ids": v} for k, v in bad[:EXAMPLES]]}


def check_predictions(rows: list[tuple], race_dates: dict[str, str | None]) -> dict:
    """rows = [(race_id, race_date, predicted_at, pre_race_flag)]。"""
    c, ex = Counter(), defaultdict(list)
    for rid, rd, at, flag in rows:
        c["rows"] += 1
        key = None
        if rd is None:
            key = "race_date_null"
        elif rid in race_dates and race_dates[rid] is not None and race_dates[rid] != rd:
            key = "race_date_differs_from_races"
        elif at and str(at)[:10] > rd:
            key = f"predicted_after_race_day|{flag}"
        if key:
            c[key] += 1
            if len(ex[key]) < EXAMPLES:
                ex[key].append(rid)
    return {"counts": dict(c), "examples": dict(ex)}


def connect_ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def main() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    cfg, _sha = mde.load_config()
    quiet = mde.check_quiet_time(cfg)
    out = {"made_at": datetime.now(mde.JST).isoformat(timespec="seconds"), "commit": mde.git_state()[0], "quiet_check": quiet,
           "columns_read": "races(race_id, date)・entries(horse_id, race_id)・predictions(race_id, race_date, predicted_at, pre_race_flag)",
           "dbs": {}}
    for name, p in DBS.items():
        if not p.exists():
            out["dbs"][name] = {"missing": True}
            continue
        conn = connect_ro(p)
        try:
            races = conn.execute("SELECT race_id, date FROM races").fetchall()
            res = {"races": check_races(races, nar=(name == "keiba_nar")),
                   "double_runs": check_double_runs(conn.execute(
                       "SELECT e.horse_id, r.date, r.race_id FROM entries e JOIN races r USING(race_id) WHERE e.horse_id IS NOT NULL").fetchall())}
            if has_table(conn, "predictions"):
                res["predictions"] = check_predictions(
                    conn.execute("SELECT race_id, race_date, predicted_at, pre_race_flag FROM predictions").fetchall(), dict(races))
        finally:
            conn.close()
        out["dbs"][name] = res
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({n: {k: (v["counts"] if isinstance(v, dict) and "counts" in v else v.get("count") if isinstance(v, dict) else v)
                          for k, v in r.items()} for n, r in out["dbs"].items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
