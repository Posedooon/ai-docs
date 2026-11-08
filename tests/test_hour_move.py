"""phase246 1 時間で急に売れた馬の札の材料(hour_move.py の定義・hour_move_run.py の運用)。JV-Link・lock・TARGET・phase240/242 の行は差し替える。"""
import contextlib
import gzip
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import hour_move as hm  # noqa: E402
import hour_move_run as hr  # noqa: E402
import jvlink_lock  # noqa: E402
from jvodds import o1  # noqa: E402

JST = timezone(timedelta(hours=9))
DAY = "2026-11-14"
RID = "202605050501"
POST = datetime(2026, 11, 14, 12, 0, tzinfo=JST)
CFG = hm.load_config()
OPS = hr.load_ops()


def o1_line(announced: str, win: dict, sold: int = 1000) -> str:
    """仕様どおりの O1(960 文字)。announced = MMDDHHMM、win = {馬番: 倍率}(test_late_odds と同じ形)。"""
    head = "O1" + "1" + "20261114" + "2026" + "1114" + "05" + "05" + "05" + "01" + announced + f"{len(win):02d}{len(win):02d}" + "777" + " "
    w = "".join(f"{n:02d}{int(round(v * 10)):04d}{i + 1:02d}" for i, (n, v) in enumerate(sorted(win.items()))).ljust(224)
    p = "".join(f"{n:02d}{11:04d}{15:04d}{i + 1:02d}" for i, n in enumerate(sorted(win))).ljust(336)
    rec = head + w + p + " " * 324 + f"{sold:011d}" + f"{sold:011d}" + f"{0:011d}"
    assert len(rec) == o1.RECORD_LEN
    return rec


def field(over: dict | None = None, base: float = 10.0, n: int = 10) -> dict:
    d = {i: base + i for i in range(1, n + 1)}
    d.update(over or {})
    return d


def lines_for(t60: dict, t10: dict, at60="11141100", at10="11141149") -> list[str]:
    return [o1_line("11141030", field()), o1_line(at60, t60), o1_line(at10, t10)]


def snaps(t60, t10, **kw):
    return hm.snaps_of([f"x\t{ln}" for ln in lines_for(t60, t10, **kw)])


# ---- 定義 -------------------------------------------------------------------------------------
def test_judge_boundary_rank_and_missing():
    a = field({1: 12.0, 2: 9.0, 3: 30.0})
    b = field({1: 8.0, 2: 6.1, 3: 20.0})  # 1: 8.0 ≤ 12.0×2/3 = 8.0 → 札(境は入る)、2: 6.1 > 6.0 → なし、3: 20 ≤ 20 → 札
    j = hm.judge(snaps(a, b), POST, CFG)
    assert j["valid"] and j["t60_at"] == "2026-11-14T11:00:00+09:00" and j["t10_at"] == "2026-11-14T11:49:00+09:00"
    assert j["horses"]["1"]["show"] and not j["horses"]["2"]["show"] and j["horses"]["3"]["show"] and j["n_show"] == 2
    assert j["horses"]["2"]["rank"] == 1 and j["horses"]["1"]["rank"] == 2  # 人気 = 10 分前のオッズの順
    j2 = hm.judge(snaps(a, b, at60="11141045"), POST, CFG)  # 60 分前の発表が 70 分前より古い → 欠け(呼び直さない)
    assert not j2["valid"] and j2["invalid_why"] == "60 分前の発表が無い" and not hr.needs_retry({"class": "ok", **j2})
    j3 = hm.judge(snaps(a, b, at10="11141144"), POST, CFG)  # 10 分前の発表が 15 分前より古い(11 分前の発表がまだ) → 呼び直す
    assert j3["invalid_why"] == "10 分前の発表が無い" and hr.needs_retry({"class": "ok", **j3})
    j4 = hm.judge(snaps(field(n=7), field(n=7)), POST, CFG)
    assert j4["invalid_why"].startswith("60 分前の値が 8 頭未満")


def test_judge_skips_scratched_and_uses_latest_before_t():
    a, b = field(), field()
    del b[4]  # 取消(10 分前に値が無い)は札なし・比べにも入れない
    s = snaps(a, b) + [(POST - timedelta(minutes=6), field({1: 1.5}))]  # 10 分前より後の発表は使わない
    j = hm.judge(s, POST, CFG)
    assert "4" not in j["horses"] and j["horses"]["1"]["o10"] == 11.0 and not j["horses"]["1"]["show"]


def test_reason_of_words():
    assert hm.reason_of(None) == "記録が無い(取得が動いていない)"
    assert hm.reason_of({"class": "ok", "invalid_why": "10 分前の発表が無い"}) == "10分前の発表が無かった"
    assert hm.reason_of({"class": "skipped", "why": "JV-Link を取れない(時間割: 調教の取得の前後)"}) == "調教の取得の時間と重なった"
    assert hm.reason_of({"class": "skipped", "why": "JV-Link を取れない(守る窓: x)"}) == "ほかの記録の呼び出しと重なった"
    assert hm.reason_of({"class": "skipped", "why": "TARGET が動いている"}) == "TARGET が動いていた"
    assert hm.reason_of({"class": "timeout"}) == "取得に失敗した"


# ---- 予定と順を譲る --------------------------------------------------------------------------------
def others(late=(), drop=(), late_active=True, drop_active=True):
    return {"late": list(late), "late_active": late_active, "drop": list(drop), "drop_active": drop_active}


def test_plan_waits_for_phase242_t10_then_starts_at_minus_540():
    posts = {RID: POST}
    a = hr.plan(posts, [], others(), OPS, POST - timedelta(seconds=600))[0]
    assert a["attempt"] == 1 and a["start"] == POST - timedelta(seconds=450) and a["until"] == POST - timedelta(seconds=330)
    ok = [{"kind": "result", "race_id": RID, "slot": "T10", "class": "ok"}]
    assert hr.plan(posts, [], others(drop=ok), OPS, POST - timedelta(seconds=600))[0]["start"] == POST - timedelta(seconds=540)
    temp1 = [{"kind": "result", "race_id": RID, "slot": "T10", "class": "temp"}]  # phase242 は取り直す → まだ待つ
    assert hr.plan(posts, [], others(drop=temp1), OPS, POST - timedelta(seconds=600))[0]["start"] == POST - timedelta(seconds=450)
    assert hr.plan(posts, [], others(drop=temp1 * 2), OPS, POST - timedelta(seconds=600))[0]["start"] == POST - timedelta(seconds=540)
    assert hr.plan(posts, [], others(drop_active=False), OPS, POST - timedelta(seconds=600))[0]["start"] == POST - timedelta(seconds=540)
    assert hr.plan(posts, [], others(), OPS, POST - timedelta(seconds=300))[0]["missed"]


def test_plan_retry_rules_and_cap_reserve():
    posts = {RID: POST}
    ok = {"kind": "result", "race_id": RID, "class": "ok", "valid": True, "called": True, "at": (POST - timedelta(seconds=530)).isoformat()}
    assert hr.plan(posts, [ok], others(), OPS, POST - timedelta(seconds=500)) == []
    stale = {**ok, "valid": False, "invalid_why": "10 分前の発表が無い"}
    r = hr.plan(posts, [stale], others(), OPS, POST - timedelta(seconds=500))
    assert r[0]["attempt"] == 2 and r[0]["start"] == POST - timedelta(seconds=485)  # 45 秒後から
    assert hr.plan(posts, [stale, {**stale, "at": (POST - timedelta(seconds=480)).isoformat()}], others(), OPS,
                   POST - timedelta(seconds=470)) == []  # 2 回で終わり
    no60 = {**ok, "valid": False, "invalid_why": "60 分前の発表が無い"}
    assert hr.plan(posts, [no60], others(), OPS, POST - timedelta(seconds=500)) == []
    many = {f"2026050505{i:02d}": POST + timedelta(minutes=30 * i) for i in range(2, 51)}  # 他に 49 レース + RID = 50
    rows = [{"kind": "result", "race_id": RID, "class": "temp", "called": True, "at": (POST - timedelta(seconds=530)).isoformat()}]
    assert not [x for x in hr.plan({**many, RID: POST}, rows, others(), OPS, POST - timedelta(seconds=500)) if x["race_id"] == RID]


def test_windows_protect_phase240_and_242():
    posts = {RID: POST, "202608050501": POST + timedelta(minutes=5)}
    w = hr.windows(posts, others(), OPS)
    names = [x[2] for x in w]
    assert "202608050501 の phase240 T10 の1 回目" in names and f"{RID} の phase242 の TL と送り" in names
    late = [{"kind": "result", "race_id": "202608050501", "slot": "T10", "class": "temp"}]
    w2 = {x[2]: x for x in hr.windows(posts, others(late=late), OPS)}
    assert w2["202608050501 の phase240 T10 の取り直し"][0] == POST + timedelta(minutes=5) - timedelta(seconds=542)
    assert not hr.windows(posts, others(late_active=False, drop_active=False), OPS)
    t = POST + timedelta(minutes=5) - timedelta(seconds=615)  # 5 分後のレースの phase240 T10 の 1 回目(−602 秒)に 35 秒の呼び出しがかかる
    assert "phase240 T10" in hr.conflict(t, w, OPS)
    assert hr.conflict(POST - timedelta(seconds=500), hr.windows({RID: POST}, others(), OPS), OPS) is None


def test_make_blocked_rechecks_windows_and_schedule():
    now = lambda: POST - timedelta(seconds=500)  # noqa: E731
    posts = {RID: POST, "202608050501": POST + timedelta(seconds=112)}  # もう 1 レースの phase240 T10 の 1 回目(−602 秒)が 10 秒後
    assert "守る窓" in hr.make_blocked(DAY, posts, OPS, now, state=lambda d: others(), short=lambda tl: None)(None)
    assert hr.make_blocked(DAY, {RID: POST}, OPS, now, state=lambda d: others(), short=lambda tl: "調教の取得の前後")(None) == "調教の取得の前後"
    assert hr.make_blocked(DAY, {RID: POST}, OPS, now, state=lambda d: others(), short=lambda tl: None)(None) is None


def test_others_state_reads_dirs_from_ops(tmp_path, monkeypatch):
    monkeypatch.setattr(hr, "ROOT", tmp_path)
    ops = {**OPS, "others": {"phase240_dir": "a", "phase242_dir": "b"}}
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / f"calls_{DAY}.jsonl").write_text(json.dumps({"kind": "start", "race_id": RID}) + "\n", encoding="utf-8")
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "STOP").write_text("", encoding="utf-8")
    s = hr.others_state(DAY, ops)
    assert len(s["late"]) == 1 and s["late_active"] and s["drop"] == [] and not s["drop_active"]
    # このファイルに phase242 の送り手の名前を書かない(test_ipat_buy の守り)
    assert "late" + "_drop" not in (ROOT / "scripts" / "hour_move_run.py").read_text(encoding="utf-8")


def test_waited_on_me_hard_and_soft_and_stop_only_at_third(tmp_path):
    hf, ht = POST - timedelta(seconds=500), POST - timedelta(seconds=494)
    at_in = (POST - timedelta(seconds=496)).isoformat()
    late = [{"kind": "start", "race_id": "x", "slot": "T10", "at": at_in},
            {"kind": "start", "race_id": "y", "slot": "T2", "at": (POST - timedelta(seconds=300)).isoformat()}]
    drop = [{"kind": "start", "race_id": "z", "slot": "T10", "at": at_in}, {"kind": "start", "race_id": "w", "slot": "TL", "at": at_in}]
    hard, soft = hr.waited_on_me(others(late=late, drop=drop), hf, ht, OPS)
    assert hard == [f"phase240 x T10 {at_in}", f"phase242 w TL {at_in}"] and soft == [f"phase242 z T10 {at_in}"]
    assert hr.waited_on_me(others(), hf, ht, OPS) == ([], [])
    row = {"race_id": RID, "held_from": hf.isoformat(), "held_to": ht.isoformat()}
    # phase242 の T10 が数秒待っただけ(困らない)なら記録だけで止めない
    assert hr.check_waited(DAY, row, OPS, tmp_path, state=lambda d: others(drop=drop[:1]), now=lambda: ht) is False
    assert hr.lo.stopped_today(DAY, tmp_path) is None
    # 困る待たせ方も 1・2 回目は止めない。3 回目でその日は止める(歯止め)
    st = lambda d: others(late=late)  # noqa: E731
    assert hr.check_waited(DAY, row, OPS, tmp_path, state=st, now=lambda: ht) is False
    assert hr.check_waited(DAY, row, OPS, tmp_path, state=st, now=lambda: ht) is False and hr.lo.stopped_today(DAY, tmp_path) is None
    assert hr.check_waited(DAY, row, OPS, tmp_path, state=st, now=lambda: ht) is True
    assert "3 回" in hr.lo.stopped_today(DAY, tmp_path)
    kinds = [r for r in hm.read_rows(DAY, tmp_path) if r["kind"] == "interfere"]
    assert len(kinds) == 4 and kinds[0]["soft"] and not kinds[0]["hard"]


# ---- 1 回の呼び出し -------------------------------------------------------------------------------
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
    def popen(key, raw, summ, spec="0B41"):
        if seen is not None:
            seen.append((key, spec))
        if summary.get("open_rc") == 0:  # jv_rt_fetch.ps1 は JVRTOpen が 0 のときだけ生のファイルを作る
            raw.write_text("\n".join(f"x\t{ln}" for ln in lines), encoding="cp932")
        summ.write_text(json.dumps(summary), encoding="utf-8")
        return FakeProc(hang=hang)
    return popen


class FakeHolder:
    def __init__(self):
        self.child = None

    def note_child(self, pid):
        self.child = pid


def fake_hold(busy=False, seen=None):
    @contextlib.contextmanager
    def hold(who, until=None, blocked=None, **kw):
        if seen is not None:
            seen.append((who, until, blocked))
        if busy:
            raise jvlink_lock.LockBusy("JV-Link を取れない(守る窓: …)")
        yield FakeHolder()
    return hold


def attempt(n=1):
    return {"race_id": RID, "attempt": n, "post": POST, "start": POST - timedelta(seconds=540), "until": POST - timedelta(seconds=330),
            "missed": False}


def test_call_once_ok_records_gzips_and_marks(tmp_path):
    seen, seen_hold = [], []
    row = hr.call_once(DAY, attempt(), CFG, OPS, {RID: POST}, base=tmp_path, now=lambda: POST - timedelta(seconds=530),
                       popen=fake_popen({"init_rc": 0, "open_rc": 0, "read_rc": 0}, lines_for(field({1: 12.0}), field({1: 7.5})), seen=seen),
                       hold=fake_hold(seen=seen_hold), blocked=lambda t: None, target=lambda: False)
    assert row["class"] == "ok" and row["valid"] and row["horses"]["1"]["show"] and row["n_show"] == 1 and row["called"]
    assert row["latest"] == "2026-11-14T11:49:00+09:00" and row["latest_minus_post_min"] == -11.0 and row["sec_to_post"] == 530
    assert row["held_from"] == row["held_to"] == (POST - timedelta(seconds=530)).isoformat()
    assert seen == [(o1.rt_key(RID, DAY), "0B41")] and seen_hold[0][0] == hr.WHO and seen_hold[0][1].tzinfo is None
    assert row["config_sha"] == CFG["_sha256"] and row["ops_sha"] == OPS["_sha256"] and row["raw"].endswith(".txt.gz")
    with gzip.open(tmp_path / row["raw"], "rt", encoding="cp932") as f:
        assert len(f.read().splitlines()) == 3  # 生の応答は gzip で残す
    assert [r["kind"] for r in hm.read_rows(DAY, tmp_path)] == ["start", "result"]
    assert json.loads((tmp_path / "latest.json").read_text(encoding="utf-8")) == {"at": row["at"], "race_id": RID, "valid": True}


def test_call_once_skips_and_failures(tmp_path):
    now = lambda: POST - timedelta(seconds=530)  # noqa: E731
    pop = fake_popen({"init_rc": 0, "open_rc": 0}, lines_for(field(), field()))
    kw = dict(base=tmp_path, now=now, blocked=lambda t: None)
    assert hr.call_once(DAY, attempt(), CFG, OPS, {RID: POST}, popen=pop, hold=fake_hold(), target=lambda: True, **kw)["why"] == "TARGET が動いている"
    r = hr.call_once(DAY, attempt(), CFG, OPS, {RID: POST}, popen=pop, hold=fake_hold(busy=True), target=lambda: False, **kw)
    assert r["class"] == "skipped" and not r["called"] and hr.needs_retry(r) and "held_from" not in r
    r2 = hr.call_once(DAY, attempt(), CFG, OPS, {RID: POST}, popen=fake_popen({"init_rc": 0, "open_rc": -1}, []), hold=fake_hold(),
                      target=lambda: False, **kw)
    assert r2["class"] == "temp" and r2["called"] and r2["raw"] is None
    r3 = hr.call_once(DAY, attempt(), CFG, OPS, {RID: POST}, popen=fake_popen({"init_rc": -201}, []), hold=fake_hold(),
                      target=lambda: False, **kw)
    assert r3["class"] == "perm"
    r4 = hr.call_once(DAY, attempt(), CFG, OPS, {RID: POST}, popen=fake_popen({}, [], hang=True), hold=fake_hold(), target=lambda: False, **kw)
    assert r4["class"] == "timeout" and r4["called"] and r4["held_to"]


# ---- 常駐 -----------------------------------------------------------------------------------
class Clock:
    def __init__(self, t):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


def test_run_one_call_per_race_and_restart(tmp_path):
    clock = Clock(POST - timedelta(minutes=15))
    calls = []

    def call(day, a, cfg, ops, posts, base, now):
        calls.append(now())
        row = hr.call_once(day, a, cfg, ops, posts, base=base, now=now,
                           popen=fake_popen({"init_rc": 0, "open_rc": 0}, lines_for(field(), field())),
                           hold=fake_hold(), blocked=lambda t: None, target=lambda: False)
        clock.sleep(5)
        return row
    st = lambda d: others(drop=[{"kind": "result", "race_id": RID, "slot": "T10", "class": "ok"}])  # noqa: E731
    kw = dict(base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {RID: POST.isoformat()}, call=call, state=st)
    s = hr.run(DAY, CFG, OPS, max_loops=500, **kw)
    assert s["end"] == "その日の回は全部済み" and s["calls"] == 1 and s["valid"] == 1
    assert POST - timedelta(seconds=540) <= calls[0] <= POST - timedelta(seconds=510)
    s2 = hr.run(DAY, CFG, OPS, max_loops=50, **kw)
    assert s2["calls"] == 0 and len(calls) == 1  # 起こし直しても同じレースは呼ばない


def test_run_keeps_going_after_waiting_phase240_and_stops_at_third(tmp_path):
    clock = Clock(POST - timedelta(minutes=10))
    posts = {RID: POST, **{f"20260505050{i}": POST + timedelta(minutes=30 * i) for i in range(2, 6)}}
    late = []

    def call(day, a, cfg, ops, ps, base, now):
        t = now()
        late.append({"kind": "start", "race_id": "zz", "slot": "T10", "at": t.isoformat()})  # こちらが持っている間に phase240 が始めた
        row = {"kind": "result", "race_id": a["race_id"], "attempt": a["attempt"], "post": a["post"].isoformat(), "at": t.isoformat(),
               "class": "ok", "valid": True, "called": True, "held_from": t.isoformat(), "held_to": (t + timedelta(seconds=4)).isoformat()}
        hm.append_row(day, row, base)
        clock.sleep(5)
        return row
    s = hr.run(DAY, CFG, OPS, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {k: v.isoformat() for k, v in posts.items()},
               call=call, state=lambda d: others(late=late, drop_active=False), max_loops=5000)
    assert "待たせた" in s["end"] and sum(1 for r in hm.read_rows(DAY, tmp_path) if r.get("called")) == 3  # 1・2 回目は続け、3 回目で止める


def test_run_stops_on_timeouts_stop_file_and_no_posts(tmp_path):
    clock = Clock(POST - timedelta(minutes=10))
    posts = {RID: POST, "202605050502": POST + timedelta(minutes=30), "202605050503": POST + timedelta(minutes=60)}

    def timeout_call(day, a, cfg, ops, ps, base, now):
        row = {"kind": "result", "race_id": a["race_id"], "attempt": a["attempt"], "post": a["post"].isoformat(), "at": now().isoformat(),
               "class": "timeout", "called": True}
        hm.append_row(day, row, base)
        clock.sleep(40)
        return row
    s = hr.run(DAY, CFG, OPS, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {k: v.isoformat() for k, v in posts.items()},
               call=timeout_call, state=lambda d: others(drop_active=False), max_loops=2000)
    assert "時間切れが 2 回続いた" in s["end"]
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "STOP").write_text("", encoding="utf-8")
    assert hr.run(DAY, CFG, OPS, base=tmp_path / "x", now=clock.now, sleep=clock.sleep, post_times=lambda d: {}, max_loops=5)["end"] == "STOP"
    c2 = Clock(datetime(2026, 11, 14, 10, 1, tzinfo=JST))
    assert "開催が無い" in hr.run(DAY, CFG, OPS, base=tmp_path / "y", now=c2.now, sleep=c2.sleep, post_times=lambda d: {}, max_loops=5)["end"]


def test_launcher_rebuilds_when_mark_changes(tmp_path, monkeypatch):
    import live_launcher as ll
    assert ll.HOUR_MOVE_MARK in ll.SITE_INPUTS and ll.HOUR_MOVE_MARK == hm.BASE / "latest.json"
    for k, v in {"DIR": tmp_path / "ll", "STATUS": tmp_path / "status.json", "BLOCKED": tmp_path / "blocked",
                 "BATCH_LOCK": tmp_path / "wb.lock", "LOGS": tmp_path}.items():
        monkeypatch.setattr(ll, k, v)
    mark = tmp_path / "latest.json"
    monkeypatch.setattr(ll, "SITE_INPUTS", (mark,))
    la = ll.Launcher(clock=lambda: datetime(2026, 11, 14, 12, 0, tzinfo=ll.JST), spawn=lambda *a: None, cmdlines=lambda: [],
                     build_site=False, mono=lambda: 1000.0, port_check=lambda: False, worktree_check=lambda: [], pin_check=lambda: [])
    la.check_hour_move(mark)  # 無ければ何もしない
    assert la.hour_move_seen is None and la.need_build is False
    mark.write_text("{}", encoding="utf-8")
    la.check_hour_move(mark)
    assert la.need_build is False and la.hour_move_seen is not None  # 起動の時点の物では作り直さない
    la.built_stamp, la.built_at = ll.site_inputs_stamp(), 1000.0
    t = la.hour_move_seen + 10**9
    os.utime(mark, ns=(t, t))
    la.check_hour_move(mark)
    assert la.need_build is True


# ---- 数える・表 -------------------------------------------------------------------------------
def _db(path, rids, finishes, surface="芝"):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE races (race_id TEXT, surface TEXT)")
    conn.execute("CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL)")
    conn.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    for rid in rids:
        conn.execute("INSERT INTO races VALUES (?, ?)", (rid, surface))
        for n, f in finishes.items():
            conn.execute("INSERT INTO entries VALUES (?, ?, ?, ?)", (rid, n, f, 5.0))
        conn.execute("INSERT INTO payouts VALUES (?, '単勝', '1', 750)", (rid,))
        conn.execute("INSERT INTO payouts VALUES (?, '複勝', '1', 210)", (rid,))
    conn.commit()
    conn.close()


def _valid_row(rid, show_nums=(1,)):
    hs = {str(n): {"o60": 12.0, "o10": 7.5 if n in show_nums else 11.0, "rank": n, "show": n in show_nums} for n in range(1, 11)}
    return {"kind": "result", "race_id": rid, "class": "ok", "valid": True, "called": True, "horses": hs}


def test_counts_missing_by_reason_and_report_only_at_looks(tmp_path):
    rids = [f"2026050505{i:02d}" for i in range(1, 13)]
    for rid in rids:
        hm.append_row(DAY, _valid_row(rid, show_nums=tuple(range(1, 10))), tmp_path)  # 1 レース 9 頭の札 → 12 レースで 108 頭
    hm.append_row(DAY, {"kind": "result", "race_id": "202605050601", "class": "skipped", "why": "JV-Link を取れない(時間割: x)"}, tmp_path)
    hm.append_row("2026-11-08", _valid_row("202605050212"), tmp_path)  # count_from より前は数えない
    db = tmp_path / "k.db"
    _db(db, rids, {n: n for n in range(1, 11)})
    c = hm.counts(tmp_path, CFG, db=db, posts={DAY: {**{r: POST for r in rids}, "202605050701": POST}})
    assert c["races"] == 14 and c["show"] == 108 and c["compare"] == 12
    assert c["missing"] == {"調教の取得の時間と重なった": 1, "記録が無い(取得が動いていない)": 1}
    r = hm.report(tmp_path, CFG, db=db, logs=tmp_path / "logs")
    assert r["ran"] and r["look"] == 100 and r["table"]["全体"]["show"]["n"] == 108 and r["table"]["全体"]["show"]["win"] == 12
    assert hm.report(tmp_path, CFG, db=db, logs=tmp_path / "logs")["ran"] is False  # 同じ見る時は 1 回だけ
    db2 = tmp_path / "jump.db"
    _db(db2, rids, {n: n for n in range(1, 11)}, surface="障害")
    assert hm.counts(tmp_path, CFG, db=db2)["show"] == 0  # 障害は数えない
