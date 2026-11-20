"""総覧 21 予想3 の出方を数える道具(scripts/yosou3_center_count.py)のテスト 3 本。作り物のデータだけ(本物の DB・記録を読まない)。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import yosou3_center_count as m

JST = timezone(timedelta(hours=9))


def _world(tmp_path, v2=(), y3=(), jumps=()):
    """v2: (race_id, 日付, 印) / y3: (race_id, 日付, 発走, built_at) / jumps: 障害の race_id。"""
    db = tmp_path / "keiba.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE predictions (race_id TEXT, race_date TEXT, model_kind TEXT, pre_race_flag TEXT, odds_status TEXT)")
    con.executemany("INSERT INTO predictions VALUES (?, ?, 'v2', ?, 'interim')", list(v2))
    con.commit()
    con.close()
    logs, meta, state = tmp_path / "yosou3", tmp_path / "meta", tmp_path / "state"
    for p in (logs, meta, state):
        p.mkdir()
    for rid, d, post, built in y3:
        with (logs / f"{d[:7]}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"race_id": rid, "date": d, "post_time": post.isoformat(),
                                "built_at": built.isoformat(timespec="seconds"), "horses": {}}) + "\n")
    for rid in jumps:
        (meta / f"{rid}.json").write_text(json.dumps({"race": {"conditions": "障害３歳以上 未勝利"}}, ensure_ascii=False), encoding="utf-8")
    return {"log_dir": logs, "db": db, "meta_dir": meta, "state_dir": state}


def test_first_row_exactly_n_minutes_before_counts(tmp_path):
    """出た時刻を最初の行でなく最後の行の built_at で取るか、線の分(発走 N 分前)ちょうどを数えない(≦ を < に)と落ちる。"""
    d, line = "2026-11-21", timedelta(minutes=m.LINE_MIN)
    p1, p2 = datetime(2026, 11, 21, 10, 5, tzinfo=JST), datetime(2026, 11, 21, 10, 35, tzinfo=JST)
    w = _world(tmp_path, v2=[("R1", d, "auto"), ("R2", d, "auto")],
               y3=[("R1", d, p1, p1 - line), ("R1", d, p1, p1 - line / 2),
                   ("R2", d, p2, p2 - line + timedelta(seconds=1))])
    day = m.count(d, d, m.LINE_MIN, **w)["days"][0]
    assert (day["races"], day["by_line"], day["pre"]) == (2, 1, 2)


def test_denominator_is_flat_races_with_pre_race_v2(tmp_path):
    """分母の決め(発走前の予想2 があるか・障害を外すか)を緩めて、予想2 の無い・障害・一括だけのレースが分母に入ると落ちる。"""
    d = "2026-11-21"
    post = datetime(2026, 11, 21, 12, 0, tzinfo=JST)
    early = post - timedelta(minutes=40)
    w = _world(tmp_path, v2=[("FLAT", d, "auto"), ("JUMP", d, "auto"), ("BATCH", d, "batch")],
               y3=[("FLAT", d, post, early), ("NOV2", d, post, early)], jumps=["JUMP"])
    day = m.count(d, d, m.LINE_MIN, **w)["days"][0]
    assert (day["races"], day["by_line"], day["jump"]) == (1, 1, 1)


def test_whole_day_without_yosou3_fails_line_even_if_rate_ok(tmp_path):
    """予想3 が丸 1 日出ない開催日を数えない(開催日から落とす・丸 1 日の判定を外す)と、割合だけで「届いた」になって落ちる。"""
    days = ["2026-11-21", "2026-11-22", "2026-11-23", "2026-11-28"]
    v2, y3 = [("BAD", days[2], "auto")], []  # 11/23 は予想2 だけ = 予想3 が丸 1 日出ない
    for d in (days[0], days[1], days[3]):
        post = datetime.fromisoformat(f"{d}T12:00:00+09:00")
        for i in range(30):
            v2.append((f"{d}-{i}", d, "auto"))
            y3.append((f"{d}-{i}", d, post, post - timedelta(minutes=45)))
    r = m.count("2026-11-21", "2026-12-31", m.LINE_MIN, **_world(tmp_path, v2=v2, y3=y3))
    assert r["judged"] == days
    assert r["total"]["whole_days"] == 1 and r["total"]["rate"] >= m.LINE_RATE and r["ok"] is False
