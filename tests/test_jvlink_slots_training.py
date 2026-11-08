"""phase247 調教の取得の枠の短い呼び出しの守り(jvlink_slots.blocked_short)。調教のログは合成の行だけ。"""
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import jvlink_slots as S  # noqa: E402

D = datetime(2026, 11, 14)
TRAIN = {"name_prefix": "調教の取得", "done_after_min": 3, "log": "unused", "tail": 200, "specs": ["SLOP", "WOOD"], "max_run_min": 60}


def sched(training=True):
    g = {"before_min": 2, "after_min": 0, **({"training": TRAIN} if training else {})}
    return {"guard": {"before_min": 60, "after_min": 15, "deadline_margin_min": 15}, "short_guard": g,
            "fixed": [{"name": "調教の取得(scripts/training/trial_launcher.py)", "weekday": None, "start": "08:00", "minutes": 15},
                      {"name": "調教の取得", "weekday": None, "start": "11:00", "minutes": 15},
                      {"name": "時系列オッズの週次 0B41→0B42", "weekday": None, "start": "22:00", "minutes": 180}]}


def at(h, m, s=0):
    return D.replace(hour=h, minute=m, second=s)


def iso(h, m, s=0):
    return f"2026-11-14T{h:02d}:{m:02d}:{s:02d}.000+09:00"


def start(spec, h, m, s):
    return {"type": "start", "spec": spec, "at": iso(h, m, s), "raw": f"{spec}_x.txt"}


def end(spec, h, m, s):
    return {"type": "end", "spec": spec, "started": iso(h, m, s), "ended": iso(h, m, s + 8), "raw": f"{spec}_x.txt"}


def full(h, m):
    return [start("SLOP", h, m, 15), end("SLOP", h, m, 15), start("WOOD", h, m, 25), end("WOOD", h, m, 25)]


def log(tmp_path, rows, name="fetch_log.jsonl", tail_text=""):
    p = tmp_path / name
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + tail_text, encoding="utf-8")
    return p


def test_done_slot_opens_three_minutes_after(tmp_path):
    p = log(tmp_path, full(11, 0))
    assert S.blocked_short(at(10, 58), sched(), log=p) is not None  # 2 分前からは今までどおり
    assert S.blocked_short(at(11, 2, 59), sched(), log=p) is not None  # 3 分後までは今までどおり
    assert S.blocked_short(at(11, 3), sched(), log=p) is None  # 終わったと分かったので開ける
    assert S.blocked_short(at(11, 10), sched(), log=p) is None


def test_not_done_keeps_old_window(tmp_path):
    p = log(tmp_path, full(11, 0)[:2])  # WOOD がまだ
    assert S.blocked_short(at(11, 5), sched(), log=p) is not None
    p2 = log(tmp_path, [{"type": "slot", "slot": iso(11, 0), "result": "waited_jvlink_lock", "wait_sec": 30}], name="w.jsonl")
    assert S.blocked_short(at(11, 5), sched(), log=p2) is not None  # 待った行は終わりに数えない
    p3 = log(tmp_path, full(8, 0), name="prev.jsonl")
    assert S.blocked_short(at(11, 5), sched(), log=p3) is not None  # 前の枠の end では開けない
    p4 = log(tmp_path, full(11, 0)[:2], name="slop_only_old.jsonl")
    assert "取得中" in S.blocked_short(at(11, 15), sched(), log=p4)  # 枠の外でも 1 回が終わっていなければ取得中


def test_skipped_slot_counts_as_done(tmp_path):
    p = log(tmp_path, [{"type": "slot", "slot": iso(11, 0), "result": "skipped_target_running"}])
    assert S.blocked_short(at(11, 3), sched(), log=p) is None


def test_running_blocks_any_time_including_gap_between_specs(tmp_path):
    p = log(tmp_path, full(11, 0)[:2])  # SLOP の end の後、WOOD の start の前(reviewer 1)
    assert "取得中" in S.blocked_short(at(11, 0, 30), sched(), log=p)
    assert "取得中" in S.blocked_short(at(11, 20), sched(), log=p)  # 枠の外でも取得中なら呼ばない
    assert S.blocked_short(at(12, 1), sched(), log=p) is None  # 始まりから 60 分を過ぎた物は見ない
    p2 = log(tmp_path, [start("SLOP", 9, 30, 0)], name="manual.jsonl")  # 手で起こした枠の外の取得
    assert "取得中" in S.blocked_short(at(9, 31), sched(), log=p2)
    p3 = log(tmp_path, [start("SLOP", 9, 30, 0), end("SLOP", 9, 30, 0), {"type": "stop", "slot": iso(9, 30), "spec": "SLOP"}],
             name="stop.jsonl")
    assert S.blocked_short(at(9, 31), sched(), log=p3) is None  # 止まった行で 1 回は終わり
    p4 = log(tmp_path, full(9, 30), name="done.jsonl")
    assert S.blocked_short(at(9, 31), sched(), log=p4) is None


def test_missing_broken_or_odd_log_keeps_old(tmp_path):
    assert S.blocked_short(at(11, 5), sched(), log=tmp_path / "none.jsonl") is not None
    p = log(tmp_path, full(11, 0), tail_text="{broken\n")
    assert S.blocked_short(at(11, 5), sched(), log=p) is not None  # 壊れた行があれば今までどおり
    for i, odd in enumerate(([{"type": "end", "spec": "SLOP", "started": None}], [{"type": "start", "spec": "SLOP"}],
                             [{"type": "end", "spec": "WOOD", "started": "11 時ごろ"}], ["文字の行"])):
        q = log(tmp_path, full(11, 0) + odd, name=f"odd{i}.jsonl")
        assert S.blocked_short(at(11, 5), sched(), log=q) is not None, odd  # 意味の壊れた行も今までどおり(reviewer 2)
    ok = log(tmp_path, full(11, 0), name="ok.jsonl")
    assert S.blocked_short(at(11, 5), sched(training=False), log=ok) is not None  # training が無い config は今までどおり
    naive = log(tmp_path, [{**r, **{k: r[k].replace(".000+09:00", "") for k in ("at", "started", "ended") if k in r}} for r in full(11, 0)],
                name="naive.jsonl")
    assert S.blocked_short(at(11, 5), sched(), log=naive) is None  # 時刻に +09:00 が無くても端末の時刻として読む


def test_other_fixed_slots_and_normal_guard_unchanged(tmp_path):
    ok = log(tmp_path, full(22, 0))
    assert S.blocked_short(at(22, 5), sched(), log=ok) is not None  # 調教でない枠は終わりの行があっても開けない
    assert S.blocked(at(11, 5), sched()) is not None and S.blocked(at(10, 30), sched()) is not None  # 普通の守りは変えない


def test_real_config_has_training():
    real = S.load()
    t = real["short_guard"]["training"]
    assert t["done_after_min"] == 3 and t["specs"] == ["SLOP", "WOOD"] and t["max_run_min"] == 60 and t["name_prefix"] == "調教の取得"
    assert (ROOT / t["log"]) == ROOT / "data" / "raw" / "jravan" / "daily" / "fetch_log.jsonl"
    assert real["short_guard"]["before_min"] == 2 and real["short_guard"]["after_min"] == 0
    assert all(f["name"].startswith("調教の取得") for f in real["fixed"] if f["start"] in ("08:00", "11:00", "14:00", "18:00", "23:30"))
