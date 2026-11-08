"""JV-Link の時間割(config/jvlink_schedule.json)を見る(phase200 設計 A3)。新しい取得・臨時の取得だけが使う。

blocked(now): 決まった取得の前 before_min・最中・後 after_min なら理由を返す(始めない)。
deadline(now): 次の決まった取得の始まり − deadline_margin_min(JV-Link の待ちと子のプロセスの上限に使う)。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEDULE = ROOT / "config" / "jvlink_schedule.json"


def load(path: Path = SCHEDULE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _starts(sched: dict, around: datetime) -> list[tuple[datetime, datetime, str]]:
    """around の前後 2 日の、決まった取得の (始まり, 終わり, 名前)。"""
    out = []
    for d in range(-2, 3):
        day = (around + timedelta(days=d)).date()
        for f in sched["fixed"]:
            if f["weekday"] is not None and day.weekday() != f["weekday"]:
                continue
            hh, mm = map(int, f["start"].split(":"))
            s = datetime(day.year, day.month, day.day, hh, mm)
            out.append((s, s + timedelta(minutes=f["minutes"]), f["name"]))
    return sorted(out)


def blocked(now: datetime, sched: dict | None = None) -> str | None:
    sched = sched or load()
    g = sched["guard"]
    for s, e, name in _starts(sched, now):
        if s - timedelta(minutes=g["before_min"]) <= now < e + timedelta(minutes=g["after_min"]):
            return f"{name}({s:%m/%d %H:%M}〜{e:%H:%M})の前後"
    return None


def blocked_short(now: datetime, sched: dict | None = None) -> str | None:
    """phase240 Q2 案 B: 1 回 60 秒以内の短い呼び出しだけの守り(short_guard)。決まった取得の before_min 分前から、
    その枠の終わりの after_min 分後までは呼ばない。short_guard が無ければ普通の blocked と同じ。"""
    sched = sched or load()
    g = sched.get("short_guard")
    if not g:
        return blocked(now, sched)
    for s, e, name in _starts(sched, now):
        if s - timedelta(minutes=g["before_min"]) <= now < e + timedelta(minutes=g["after_min"]):
            return f"{name}({s:%m/%d %H:%M}〜{e:%H:%M})の前後(短い呼び出し)"
    return None


def deadline(now: datetime, sched: dict | None = None) -> datetime:
    sched = sched or load()
    nxt = min(s for s, _e, _n in _starts(sched, now) if s > now)
    return nxt - timedelta(minutes=sched["guard"]["deadline_margin_min"])
