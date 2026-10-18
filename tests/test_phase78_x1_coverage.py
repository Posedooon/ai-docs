import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import phase78_x1_coverage as x1  # noqa: E402


def _setup(tmp_path):
    log_dir = tmp_path / "jra_live"
    (log_dir / "meta").mkdir(parents=True)
    day = "2026-10-17"
    recs = [{"race_id": "r1", "version": "morning", "result": "recorded", "post_time": f"{day}T10:00:00+09:00"},
            {"race_id": "r1", "version": "pre30", "result": "recorded", "post_time": f"{day}T10:00:00+09:00"},
            {"race_id": "r2", "version": "morning", "result": "recorded", "post_time": f"{day}T11:00:00+09:00"},
            {"race_id": "r3", "version": "morning", "result": "failed"}]
    (log_dir / f"{day}.jsonl").write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    (log_dir / "meta" / "r1.json").write_text("{}", encoding="utf-8")
    db = tmp_path / "keiba.db"
    conn = sqlite3.connect(db)
    conn.execute("create table races (race_id, date, surface, conditions)")
    conn.executemany("insert into races values (?,?,?,?)", [("r1", day, "芝", ""), ("r2", day, "ダート", ""),
                                                             ("r3", day, "芝", ""), ("r4", day, None, "障害3歳以上")])
    conn.execute("create table predictions (race_id, race_date, model_kind, pre_race_flag, odds_status, odds_as_of, odds_json, "
                 "jockey_adj_json, probs_json)")
    rows = [("r1", day, "a1:general", "auto", "interim", f"{day}T09:40:00+09:00", "{}", None, "{}"),
            ("r1", day, "v2", "auto", "interim", f"{day}T09:40:00+09:00", "{}", None, "{}"),
            ("r2", day, "a1:general", "auto", "final", f"{day}T11:05:00+09:00", "{}", None, "{}"),
            ("r2", day, "a1:general", "batch", "final", None, None, None, "{}")]
    conn.executemany("insert into predictions values (?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return log_dir, db, day


def test_run_counts_and_rule(tmp_path):
    log_dir, db, day = _setup(tmp_path)
    out = tmp_path / "x1.json"
    r = x1.run(day, day, log_dir, db, out)
    d = r["per_day"][day]
    assert d["flat_races"] == 3                      # 障害を除く
    assert d["races_with_auto_nonfinal"] == 1        # r1 だけ(r2 は確定オッズ、batch は数えない)
    assert d["both_a1_v2"] == 1 and d["pre30_recorded"] == 1 and d["meta_files"] == 1
    assert d["minutes_odds_before_post"]["median"] == 20.0
    assert d["journal"]["morning|failed"] == 1
    assert abs(r["total"]["c"] - 1 / 3) < 1e-12 and r["rule_result"] == "c < 0.8(相談)"
    with pytest.raises(RuntimeError):
        x1.run(day, day, log_dir, db, out)           # 1 回だけ


def test_minutes_before_bad_input():
    assert x1.minutes_before(None, "x") is None and x1.minutes_before("bad", "2026-10-17T09:00:00+09:00") is None
