"""phase240 中央の締切前の最後のオッズの記録(late_odds.py)。JV-Link・lock・TARGET は差し替える。"""
import contextlib
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import jvlink_lock  # noqa: E402
import jvlink_slots  # noqa: E402
import late_odds as lo  # noqa: E402
from jvodds import o1  # noqa: E402

JST = timezone(timedelta(hours=9))
DAY = "2026-11-14"
RID = "202605050501"
POST = datetime(2026, 11, 14, 12, 0, tzinfo=JST)
CFG = lo.load_config()


def o1_line(announced: str, win: dict, place: dict | None = None, sold: int = 1000) -> str:
    """仕様どおりの O1(960 文字)。announced = MMDDHHMM、win = {馬番: 倍率}。"""
    head = "O1" + "1" + "20261114" + "2026" + "1114" + "05" + "05" + "05" + "01" + announced + f"{len(win):02d}{len(win):02d}" + "777" + " "
    assert len(head) == 43
    w = "".join(f"{n:02d}{int(round(v * 10)):04d}{i + 1:02d}" for i, (n, v) in enumerate(sorted(win.items())))
    w = w.ljust(224)
    place = place or {n: (1.1, 1.5) for n in win}
    p = "".join(f"{n:02d}{int(round(a * 10)):04d}{int(round(b * 10)):04d}{i + 1:02d}" for i, (n, (a, b)) in enumerate(sorted(place.items())))
    p = p.ljust(336)
    rec = head + w + p + " " * 324 + f"{sold:011d}" + f"{sold:011d}" + f"{0:011d}"
    assert len(rec) == o1.RECORD_LEN
    return rec


def test_o1_line_parses():
    r = o1.parse_o1(o1_line("11141150", {1: 2.5, 2: 6.0}))
    assert r.race_id == RID and r.announced_at == "2026-11-14T11:50:00+09:00" and r.win[1][1].value == 6.0 and r.win_sold == 1000


class FakeProc:
    def __init__(self, pid=4242, hang=False):
        self.pid, self.hang, self.killed = pid, hang, False

    def wait(self, timeout=None):
        if self.hang:
            import subprocess
            raise subprocess.TimeoutExpired("ps", timeout)
        return 0

    def kill(self):
        self.killed = True


def fake_popen(summary: dict, lines: list[str], hang=False, seen=None):
    def popen(key, raw, summ):
        if seen is not None:
            seen.append(key)
        raw.write_text("\n".join(f"x\t{ln}" for ln in lines), encoding="cp932")
        summ.write_text(json.dumps(summary), encoding="utf-8")
        return FakeProc(hang=hang)
    return popen


class FakeHolder:
    def __init__(self):
        self.child = None

    def note_child(self, pid):
        self.child = pid


def fake_hold(holder=None, busy=False, seen=None):
    @contextlib.contextmanager
    def hold(who, until=None, blocked=None):
        if seen is not None:
            seen.append((who, until))
        if busy:
            raise jvlink_lock.LockBusy("JV-Link を取れない(時間割: 調教の取得の前後)")
        yield holder or FakeHolder()
    return hold


def attempt(slot="T10", n=1):
    t = CFG["slots"][slot][n - 1]
    return {"race_id": RID, "slot": slot, "attempt": n, "post": POST, "at": POST + timedelta(seconds=t["at_sec"]),
            "until": POST + timedelta(seconds=t["until_sec"]), "missed": False}


def test_next_attempts_order_retry_and_missed():
    posts = {RID: POST, "202608050501": POST + timedelta(minutes=8)}
    todo = lo.next_attempts(posts, [], CFG, POST - timedelta(minutes=11))
    # 始められる最後の時刻の順: 東京 T10(11:50:30)→ 東京 T2(11:58:20)→ 京都 T10(11:58:30)→ 京都 T2(12:06:20)
    assert [(a["race_id"][4:6], a["slot"]) for a in todo] == [("05", "T10"), ("05", "T2"), ("08", "T10"), ("08", "T2")]
    assert todo[0]["at"] == POST - timedelta(minutes=10) and not any(a["missed"] for a in todo)
    rows = [{"kind": "result", "race_id": RID, "slot": "T10", "class": "temp"}]
    t10 = next(a for a in lo.next_attempts(posts, rows, CFG, POST - timedelta(minutes=10)) if a["race_id"] == RID and a["slot"] == "T10")
    assert t10["attempt"] == 2 and t10["at"] == POST - timedelta(seconds=540)  # 取り直しは 9 分前
    rows.append({"kind": "result", "race_id": RID, "slot": "T10", "class": "ok"})
    assert not [a for a in lo.next_attempts(posts, rows, CFG, POST) if a["race_id"] == RID and a["slot"] == "T10"]  # ok で終わり
    late = lo.next_attempts({RID: POST}, [], CFG, POST - timedelta(seconds=90))
    assert {(a["slot"], a["missed"]) for a in late} == {("T10", True), ("T2", True)}  # 2 分前の 1 回目も始められる時刻を過ぎた


def test_call_once_ok_writes_two_rows_and_parses(tmp_path):
    holder, seen_hold, seen_key = FakeHolder(), [], []
    now = lambda: POST - timedelta(minutes=10)  # noqa: E731
    row = lo.call_once(DAY, attempt("T10"), CFG, base=tmp_path, now=now,
                       popen=fake_popen({"init_rc": 0, "open_rc": 0, "read_rc": 0}, [o1_line("11141149", {1: 3.0}), o1_line("11141150", {1: 2.5, 2: 6.0})], seen=seen_key),
                       hold=fake_hold(holder, seen=seen_hold), target=lambda: False)
    assert row["class"] == "ok" and row["called"] and row["latest"] == "2026-11-14T11:50:00+09:00" and row["latest_minus_post_min"] == -10.0
    assert row["win"] == {"1": 2.5, "2": 6.0} and row["place"]["2"] == [1.1, 1.5] and row["sec_to_close"] == 540  # 最新の発表を使う
    assert seen_key == [o1.rt_key(RID, DAY)] and holder.child == 4242 and seen_hold[0][0] == lo.WHO
    assert seen_hold[0][1].tzinfo is None  # lock の締め切りは端末の時刻(naive)で渡す
    rows = lo.read_rows(DAY, tmp_path)
    assert [r["kind"] for r in rows] == ["start", "result"]  # 呼ぶ前に開始の行


def test_call_once_skips_target_lock_and_temp(tmp_path):
    now = lambda: POST - timedelta(minutes=10)  # noqa: E731
    pop = fake_popen({"init_rc": 0, "open_rc": 0}, [o1_line("11141150", {1: 2.5, 2: 6.0})])
    assert lo.call_once(DAY, attempt(), CFG, base=tmp_path, now=now, popen=pop, hold=fake_hold(), target=lambda: True)["why"] == "TARGET が動いている"
    assert "確かめられない" in lo.call_once(DAY, attempt(), CFG, base=tmp_path, now=now, popen=pop, hold=fake_hold(), target=lambda: None)["why"]
    r = lo.call_once(DAY, attempt(), CFG, base=tmp_path, now=now, popen=pop, hold=fake_hold(busy=True), target=lambda: False)
    assert r["class"] == "skipped" and "時間割" in r["why"] and not r["called"]
    r2 = lo.call_once(DAY, attempt(), CFG, base=tmp_path, now=now, popen=fake_popen({"init_rc": 0, "open_rc": -1}, []), hold=fake_hold(),
                      target=lambda: False)
    assert r2["class"] == "temp" and r2["called"]  # データなしは一時的
    r3 = lo.call_once(DAY, attempt(), CFG, base=tmp_path, now=now, popen=fake_popen({"init_rc": 0, "open_rc": 0}, []), hold=fake_hold(),
                      target=lambda: False)
    assert r3["class"] == "temp" and "レコードが無い" in r3["why"]
    r4 = lo.call_once(DAY, attempt(), CFG, base=tmp_path, now=now, popen=fake_popen({"init_rc": -201}, []), hold=fake_hold(), target=lambda: False)
    assert r4["class"] == "perm"
    r5 = lo.call_once(DAY, attempt(), CFG, base=tmp_path, now=now, popen=fake_popen({}, [], hang=True), hold=fake_hold(), target=lambda: False)
    assert r5["class"] == "timeout" and r5["called"]


class Clock:
    def __init__(self, t):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


def test_run_two_calls_then_end(tmp_path):
    clock = Clock(POST - timedelta(minutes=15))
    calls = []

    def call(day, a, cfg, base, now):
        calls.append((a["slot"], now()))
        lines = [o1_line("11141150" if a["slot"] == "T10" else "11141157", {1: 2.5, 2: 6.0})]
        row = lo.call_once(day, a, cfg, base=base, now=now, popen=fake_popen({"init_rc": 0, "open_rc": 0}, lines), hold=fake_hold(),
                           target=lambda: False)
        clock.sleep(5)
        return row
    s = lo.run(DAY, CFG, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {RID: POST.isoformat()}, call=call, max_loops=500)
    assert s["end"] == "その日の回は全部済み" and s["calls"] == 2 and s["ok"] == 2
    assert [c[0] for c in calls] == ["T10", "T2"]
    assert POST - timedelta(seconds=600) <= calls[0][1] <= POST - timedelta(seconds=570)
    assert POST - timedelta(seconds=120) <= calls[1][1] <= POST - timedelta(seconds=100)
    # 起こし直しても同じ回は呼ばない
    s2 = lo.run(DAY, CFG, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {RID: POST.isoformat()}, call=call, max_loops=50)
    assert s2["calls"] == 0 and len(calls) == 2


def test_run_stops_on_perm_and_timeouts_and_stop_file(tmp_path):
    posts = lambda d: {RID: POST.isoformat(), "202608050501": (POST + timedelta(minutes=30)).isoformat()}  # noqa: E731
    clock = Clock(POST - timedelta(minutes=11))

    def perm(day, a, cfg, base, now):
        return lo.call_once(day, a, cfg, base=base, now=now, popen=fake_popen({"init_rc": -201}, []), hold=fake_hold(), target=lambda: False)
    s = lo.run(DAY, CFG, base=tmp_path / "a", now=clock.now, sleep=clock.sleep, post_times=posts, call=perm, max_loops=500)
    assert s["calls"] == 1 and "その日は止めた" in lo.run(DAY, CFG, base=tmp_path / "a", now=clock.now, sleep=clock.sleep, post_times=posts,
                                                         call=perm, max_loops=5)["end"]
    clock2 = Clock(POST - timedelta(minutes=11))

    def hang(day, a, cfg, base, now):
        r = lo.call_once(day, a, cfg, base=base, now=now, popen=fake_popen({}, [], hang=True), hold=fake_hold(), target=lambda: False)
        clock2.sleep(60)
        return r
    s2 = lo.run(DAY, CFG, base=tmp_path / "b", now=clock2.now, sleep=clock2.sleep, post_times=posts, call=hang, max_loops=500)
    assert s2["calls"] == 2 and "時間切れが 2 回" in (lo.stopped_today(DAY, tmp_path / "b") or "")
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "STOP").write_text("x", encoding="utf-8")
    assert lo.run(DAY, CFG, base=tmp_path / "c", now=clock.now, sleep=clock.sleep, post_times=posts, call=perm)["end"] == "STOP"


def test_run_no_posts_and_day_cap(tmp_path):
    clock = Clock(datetime(2026, 11, 14, 9, 0, tzinfo=JST))
    s = lo.run(DAY, CFG, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {}, max_loops=100)
    assert "開催が無い" in s["end"] and clock.t >= datetime(2026, 11, 14, 10, 0, tzinfo=JST)  # 10:00 まで待ってから終わる
    rows = [{"kind": "result", "race_id": f"2026050505{i:02d}", "slot": "T10", "class": "ok", "called": True} for i in range(1, 13)] * 10
    for r in rows:
        lo.append_row(DAY, r, tmp_path)
    s2 = lo.run(DAY, CFG, base=tmp_path, now=lambda: POST - timedelta(minutes=10), sleep=lambda s: None,
                post_times=lambda d: {RID: POST.isoformat()}, call=lambda *a, **k: pytest.fail("上限を超えて呼んだ"), max_loops=5)
    assert "上限" in s2["end"]


def _ok(slot, latest, win):
    return {"kind": "result", "race_id": RID, "slot": slot, "post": POST.isoformat(), "class": "ok", "latest": latest, "win": win}


def test_valid_horses_counts_and_count_from(tmp_path):
    t10 = _ok("T10", "2026-11-14T11:50:00+09:00", {"1": 6.0, "2": 6.0, "3": 30.0, "4": 3.0})
    t2 = _ok("T2", "2026-11-14T11:57:00+09:00", {"1": 4.0, "2": 4.1, "3": 12.0})
    view = lo.race_view([t10, t2], CFG)
    assert view[RID]["valid"]
    hs = {h["num"]: h for h in lo.horses(view, CFG)}
    assert hs[1]["big"] and not hs[2]["big"] and hs[3]["big"] and 4 not in hs  # 4.0 = 6.0 × 2/3 は入る、4.1 は入らない、T2 の無い馬は数えない
    assert hs[1]["band"] == "5〜10倍" and hs[3]["band"] == "20〜50倍"
    stale = lo.race_view([t10, _ok("T2", "2026-11-14T11:50:00+09:00", {"1": 4.0})], CFG)
    assert not stale[RID]["valid"] and "新しくない" in stale[RID]["why"]  # T2 が T10 と同じ発表
    early = lo.race_view([_ok("T10", "2026-11-14T11:40:00+09:00", {"1": 6.0}), t2], CFG)
    assert not early[RID]["valid"] and "12〜8 分前" in early[RID]["why"]
    for r in (t10, t2):
        lo.append_row(DAY, r, tmp_path)
        lo.append_row("2026-11-08", r, tmp_path)  # 数え始めの前の日は入れない
    c = lo.counts(tmp_path, CFG)
    assert c["big"] == 2 and c["compare"] == 1 and c["valid_races"] == 1 and c["count_from"] == "2026-11-14"


def _db(path, rids, finishes):
    conn = sqlite3.connect(path)
    conn.execute("create table entries (race_id text, horse_number integer, finish_position integer, win_odds real)")
    conn.execute("create table payouts (race_id text, bet_type text, combination text, payout_yen integer)")
    for rid in rids:
        for n, f in finishes.items():
            conn.execute("insert into entries values (?,?,?,?)", (rid, n, f, None if f is None else 5.0))
        conn.execute("insert into payouts values (?,?,?,?)", (rid, "単勝", "1", 400))
        conn.execute("insert into payouts values (?,?,?,?)", (rid, "複勝", "1", 160))
    conn.commit()
    conn.close()


def test_report_only_at_looks(tmp_path):
    base, logs, db = tmp_path / "late", tmp_path / "logs", tmp_path / "k.db"
    rids = [f"2026050505{i:02d}" for i in range(1, 11)]
    for i, rid in enumerate(rids):
        post = POST + timedelta(minutes=30 * i)
        for slot, m, w in (("T10", -10, {"1": 6.0, "2": 6.0}), ("T2", -3, {"1": 3.0, "2": 6.0})):
            lo.append_row(DAY, {"kind": "result", "race_id": rid, "slot": slot, "post": post.isoformat(), "class": "ok",
                                "latest": (post + timedelta(minutes=m)).isoformat(), "win": w}, base)
    _db(db, rids[:9], {1: 1, 2: 4})
    r = lo.report(base, CFG, db=db, logs=logs)
    assert not r["ran"] and r["big_with_results"] == 9 and not (logs / "report_10.json").exists()  # 10 頭に届かない → 表を作らない
    db.unlink()
    _db(db, rids, {1: 1, 2: 4})
    r2 = lo.report(base, CFG, db=db, logs=logs)
    assert r2["ran"] and r2["look"] == 10 and (logs / "report_10.json").exists()
    big = r2["table"]["5〜10倍"]["big"]
    assert big == {"n": 10, "win": 10, "win_pay": 4000, "top3": 10, "place_pay": 1600}
    assert r2["table"]["5〜10倍"]["compare"]["n"] == 10 and r2["table"]["5〜10倍"]["compare"]["win"] == 0
    assert not lo.report(base, CFG, db=db, logs=logs)["ran"]  # 同じ look は 2 回作らない
    assert [json.loads(x)["look"] for x in (base / "report_runs.jsonl").read_text(encoding="utf-8").splitlines()] == [10]


def test_blocked_short_window():
    sched = {"guard": {"before_min": 60, "after_min": 15, "deadline_margin_min": 15},
             "short_guard": {"before_min": 2, "after_min": 0},
             "fixed": [{"name": "調教の取得", "weekday": None, "start": "11:00", "minutes": 15}]}
    d = datetime(2026, 11, 14)
    assert jvlink_slots.blocked(d.replace(hour=10, minute=30), sched) is not None  # 普通の守り: 60 分前から
    assert jvlink_slots.blocked_short(d.replace(hour=10, minute=30), sched) is None  # 短い呼び出し: 2 分前まではよい
    assert jvlink_slots.blocked_short(d.replace(hour=10, minute=58), sched) is not None
    assert jvlink_slots.blocked_short(d.replace(hour=11, minute=14), sched) is not None
    assert jvlink_slots.blocked_short(d.replace(hour=11, minute=15), sched) is None  # 枠の終わり(始まりの 15 分後)から
    real = jvlink_slots.load()
    assert real["short_guard"] == {**real["short_guard"], "before_min": 2, "after_min": 0} and real["guard"]["before_min"] == 60
