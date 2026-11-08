"""JV-Link の時間割(config/jvlink_schedule.json)を見る(phase200 設計 A3)。新しい取得・臨時の取得だけが使う。

blocked(now): 決まった取得の前 before_min・最中・後 after_min なら理由を返す(始めない)。
blocked_short(now): 1 回 60 秒以内の短い呼び出しの守り(phase240 Q2 案 B)。調教の取得の枠は phase247 で、
  その枠の取得が終わったと調教のログで分かれば始まりの done_after_min 分後から開ける。調教の取得の 1 回が取得中なら、いつでも呼ばない。
  調教のログが無い・読めない・判定で例外が出たときは今までどおり(枠の終わりの after_min 分後まで呼ばない)。
deadline(now): 次の決まった取得の始まり − deadline_margin_min(JV-Link の待ちと子のプロセスの上限に使う)。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEDULE = ROOT / "config" / "jvlink_schedule.json"
_LOG_CACHE: dict = {}  # 調教のログの path → (mtime_ns, size, 行)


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


# ---- phase247: 調教の取得のログ(data/raw/jravan/daily/fetch_log.jsonl、読むだけ。連なりは確かめない) ----------------------
def _t(x) -> datetime:
    """ログの時刻(+09:00 つき)→ 端末の時刻(naive)。無い・読めなければ ValueError(呼び手は今までどおりに倒す)。"""
    if not isinstance(x, str) or not x:
        raise ValueError(f"時刻が無い: {x!r}")
    t = datetime.fromisoformat(x)
    return t.astimezone().replace(tzinfo=None) if t.tzinfo else t


def training_rows(path: Path, tail: int) -> list[dict] | None:
    """調教の取得のログの最後の tail 行。無い・読めない・壊れた行があれば None(呼び手は今までどおりの守り)。"""
    try:
        st = path.stat()
        hit = _LOG_CACHE.get(path)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
        rows = [json.loads(x.decode("utf-8")) for x in path.read_bytes().splitlines()[-tail:] if x.strip()]
        if not all(isinstance(r, dict) for r in rows):
            return None
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    _LOG_CACHE[path] = (st.st_mtime_ns, st.st_size, rows)
    return rows


def _closes(r: dict, specs) -> bool:
    """調教の取得の 1 回を終える行: 最後の種類の end・stop・slot(待ったは除く)。"""
    t = r.get("type")
    return (t == "end" and r.get("spec") == specs[-1]) or t == "stop" or (t == "slot" and r.get("result") != "waited_jvlink_lock")


def training_running(rows: list[dict], now: datetime, specs, max_run_min: float) -> datetime | None:
    """調教の取得の 1 回(枠ごとの SLOP → WOOD のまとまり。reviewer 1: 種類の間のつなぎ目も取得中)が終わっていなければ、その始まり。
    始まり = 終わりの行の後の最初の start の行。始まりから max_run_min 分を過ぎた物は見ない。時刻が読めなければ ValueError。"""
    open_at = None
    for r in rows:
        if r.get("type") == "start" and open_at is None:
            open_at = _t(r.get("at"))
        elif _closes(r, specs):
            open_at = None
    if open_at is not None and timedelta(0) <= now - open_at <= timedelta(minutes=max_run_min):
        return open_at
    return None


def training_slot_done(rows: list[dict], slot: datetime, specs) -> bool:
    """枠 slot の取得が終わったか: 枠の時刻より後に始まった全部の種類の end の行、か、その枠の slot の行(待ったは除く)。"""
    done = set()
    for r in rows:
        if r.get("type") == "end":
            if _t(r.get("started")) >= slot:
                done.add(r.get("spec"))
        elif r.get("type") == "slot" and r.get("result") != "waited_jvlink_lock" and _t(r.get("slot")) == slot:
            return True
    return all(s in done for s in specs)


def blocked_short(now: datetime, sched: dict | None = None, log: Path | None = None) -> str | None:
    """phase240 Q2 案 B: 1 回 60 秒以内の短い呼び出しだけの守り(short_guard)。決まった取得の before_min 分前から、
    その枠の終わりの after_min 分後までは呼ばない。short_guard が無ければ普通の blocked と同じ。
    phase247: short_guard.training があれば、調教の取得の枠は、その枠の取得が終わったとログで分かれば始まりの done_after_min 分後から
    開ける。調教の取得の 1 回が取得中なら、いつでも呼ばない。ログが読めない・判定で例外が出たら今までどおり(reviewer 2)。"""
    sched = sched or load()
    g = sched.get("short_guard")
    if not g:
        return blocked(now, sched)
    tg = g.get("training")
    rows = None
    if tg:
        try:
            rows = training_rows(log or ROOT / tg["log"], int(tg["tail"]))
            if rows is not None:
                run = training_running(rows, now, tg["specs"], float(tg["max_run_min"]))
                if run is not None:
                    return f"調教の取得が取得中({run:%H:%M:%S} から、短い呼び出し)"
        except Exception:  # noqa: BLE001 - 調教の判定のどんな不具合でも今までどおりの守りに倒す(呼び手を止めない)
            rows = None
    for s, e, name in _starts(sched, now):
        if not (s - timedelta(minutes=g["before_min"]) <= now < e + timedelta(minutes=g["after_min"])):
            continue
        if rows is not None and name.startswith(tg["name_prefix"]) and now >= s + timedelta(minutes=tg["done_after_min"]):
            try:
                if training_slot_done(rows, s, tg["specs"]):
                    continue  # その枠の取得が終わったと分かった(phase247)
            except Exception:  # noqa: BLE001 - 読めない行があれば今までどおり
                pass
        return f"{name}({s:%m/%d %H:%M}〜{e:%H:%M})の前後(短い呼び出し)"
    return None


def deadline(now: datetime, sched: dict | None = None) -> datetime:
    sched = sched or load()
    nxt = min(s for s, _e, _n in _starts(sched, now) if s > now)
    return nxt - timedelta(minutes=sched["guard"]["deadline_margin_min"])
