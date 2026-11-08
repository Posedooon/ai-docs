"""phase244 期間の印(scripts/ipat_period.py)と、送り手の封・係の鍵・通知。偽の place・偽の時計・tmp の置き場だけ。
本物の IPATGO・印・認証は触らない(期間の印の DPAPI は可逆の偽物、認証の DPAPI は呼ぶと落ちる)。"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ipat_auto as a  # noqa: E402
import ipat_buy as m  # noqa: E402
import ipat_period as p  # noqa: E402
import plan_up_wide as w  # noqa: E402
from notify import bets  # noqa: E402

JST = m.JST
DAY = "2026-11-14"  # 土曜
RID = "202605050301"
POST = datetime(2026, 11, 14, 10, 5, tzinfo=JST)
SEAL_T = datetime(2026, 11, 14, 8, 45, tzinfo=JST)
MADE = datetime(2026, 11, 10, 20, 0, tzinfo=JST)  # 期間の印を作った時刻
CRED = {k: f"SENTINEL_{i}" for i, k in enumerate(m.ENV_KEYS)}


def fake_dpapi(data: bytes, protect: bool, entropy: bytes) -> bytes:
    assert entropy == p.ENTROPY
    if protect:
        return b"P:" + data
    if not data.startswith(b"P:"):
        raise ValueError("戻せない")
    return data[2:]


@pytest.fixture
def env(tmp_path, monkeypatch):
    d = tmp_path / "ipat"
    d.mkdir()
    monkeypatch.setattr(m, "DIR", d)
    monkeypatch.setattr(m, "STOP", d / "STOP")
    monkeypatch.setattr(m, "LOCK", d / "ipat.lock")
    cfgp = tmp_path / "ipat.json"
    cfgp.write_text(json.dumps({"bet_max": 1000, "race_max": 3000, "day_max": 30000, "auto": {"bet_max": 100}}), encoding="utf-8")
    monkeypatch.setattr(m, "CONFIG", cfgp)
    monkeypatch.setattr(a, "dpapi", lambda *x, **k: (_ for _ in ()).throw(AssertionError("認証の DPAPI を呼んではいけない")))
    monkeypatch.setattr(a, "_flush_input", lambda: None)
    monkeypatch.setattr(p, "dpapi", fake_dpapi)
    nc = tmp_path / "notify.json"
    nc.write_text(json.dumps({"enabled": True}), encoding="utf-8")
    monkeypatch.setattr(p, "NOTIFY_CONFIG", nc)
    return d


def period(frm=DAY, to="2026-11-29", cap=3600, at=MADE, strategies=None):
    obj = {"from": frm, "to": to, "day_cap": cap, "strategies": list(strategies or p.STRATEGIES),
           "at": at.isoformat(timespec="seconds")}
    p.save_period(obj)
    return obj


def beat(t=SEAL_T - timedelta(minutes=5), day=DAY, dry=False):
    p.beat_path(day).write_text(json.dumps({"at": t.isoformat(timespec="seconds"), "date": day, "dry": dry}), encoding="utf-8")


def plan_rows(strategy="up_wide3", pairs=((3, 7), (3, 9), (7, 9))):
    for x in pairs:
        a.add_plan(DAY, RID, "WIDE", list(x), 100, strategy=strategy, post="10:05",
                   now=lambda: SEAL_T - timedelta(minutes=30))


def ready():
    period()
    plan_rows()
    beat()


class FakePlace:
    def __init__(self):
        self.calls, self.envs = [], []

    def __call__(self, bets_, env=None):
        self.calls.extend(bets_)
        self.envs.append(dict(env or {}))
        return [{"kind": "result", "live": True, "status": "ok"}]


# ---- 封 -----------------------------------------------------------------------------------------
def test_seal_makes_arm_bound_to_the_same_read_and_marks_once(env):
    ready()
    assert p.seal(DAY, SEAL_T) == "sealed"
    arm = a.read_arm(DAY)
    rows, lines = a.read_plan(DAY)
    assert arm["by"] == "period" and arm["day_cap"] == 3600 and arm["date"] == DAY and arm["period_at"] == MADE.isoformat()
    assert a._bound(DAY, lines, arm) == (len(lines), False)
    assert m.armed_cap(DAY, m.load_config()) == 3600
    mk = json.loads(p.mark_path(DAY).read_text(encoding="utf-8"))
    assert mk["status"] == "sealed" and mk["rows"] == 3 and mk["day_cap"] == 3600 and mk["replaced"] is False
    assert p.seal(DAY, SEAL_T + timedelta(seconds=20)) == "done_today"


def _stop():
    m.STOP.write_text("hand", encoding="utf-8")


def _notify_off():
    p.NOTIFY_CONFIG.write_text(json.dumps({"enabled": False}), encoding="utf-8")


def _partial():
    with a.plan_path(DAY).open("a", encoding="utf-8") as f:
        f.write('{"id": "zz", "race_id": "')


def _other():
    a.add_plan(DAY, RID, "WIDE", [1, 2], 100, strategy="auto", post="10:05", now=lambda: SEAL_T - timedelta(minutes=20))


def _bad_row():
    with a.plan_path(DAY).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": "bad1", "race_id": RID, "bet_type": "WIDE", "numbers": [3], "amount": 100,
                            "strategy": "up_wide3"}) + "\n")


def _no_rows():
    for r in a.read_plan(DAY)[0]:
        a.drop_plan(DAY, r["id"], now=lambda: SEAL_T - timedelta(minutes=10))


@pytest.mark.parametrize("setup,t,code", [
    (None, SEAL_T.replace(hour=8, minute=39), "too_early"),
    (None, SEAL_T.replace(hour=17, minute=30), "too_late"),
    (_stop, SEAL_T, "stop"),
    (_notify_off, SEAL_T, "notify_off"),
    (lambda: beat(SEAL_T - timedelta(minutes=21)), SEAL_T, "writer_not_fresh"),
    (lambda: beat(dry=True), SEAL_T, "writer_not_fresh"),
    (lambda: beat(SEAL_T + timedelta(minutes=1)), SEAL_T, "writer_not_fresh"),
    (lambda: p.beat_path(DAY).unlink(), SEAL_T, "writer_not_fresh"),
    (_partial, SEAL_T, "plan_partial"),
    (_other, SEAL_T, "other_strategy"),
    (_bad_row, SEAL_T, "bad_rows"),
    (_no_rows, SEAL_T, "no_rows"),
])
def test_seal_does_not_arm_unless_every_condition_holds(env, setup, t, code):
    ready()
    if setup:
        setup()
    assert p.seal(DAY, t) == code
    assert not m.arm_path(DAY).exists() and not p.mark_path(DAY).exists()


def test_seal_waits_while_the_writer_holds_the_lock(env):
    ready()
    h = a.acquire(a.writer_lock_path())
    try:
        assert p.seal(DAY, SEAL_T) == "writer_busy" and not m.arm_path(DAY).exists()
    finally:
        a.release(h)
    assert p.seal(DAY, SEAL_T + timedelta(seconds=20)) == "sealed"


def test_period_shape_is_checked_again_at_every_seal(env):
    plan_rows()
    beat()
    for bad in ({"to": "2026-12-15"}, {"cap": 4900}, {"cap": 99}, {"strategies": ["auto"]},
                {"frm": "2026-11-09", "to": "2026-11-20"}, {"frm": "2026-11-20", "to": "2026-11-14"}):
        period(**bad)
        assert p.seal(DAY, SEAL_T) == "bad_period", bad
    p.bin_path().write_bytes(json.dumps({"from": DAY, "to": DAY, "day_cap": 100, "strategies": ["up_wide3"],
                                         "at": MADE.isoformat()}).encode())  # 素の JSON(DPAPI で包んでいない)は通らない
    assert p.seal(DAY, SEAL_T) == "bad_period"
    assert not m.arm_path(DAY).exists()


def test_out_of_period_not_today_and_no_period(env):
    assert p.seal(DAY, SEAL_T) == "no_period"
    period(frm="2026-11-21", to="2026-11-22")
    plan_rows()
    beat()
    assert p.seal(DAY, SEAL_T) == "out_of_period"
    assert p.seal("2026-11-21", SEAL_T) == "not_today"
    assert not m.arm_path(DAY).exists()


def test_todays_manual_arm_is_respected_and_premade_arm_is_replaced(env):
    ready()
    a.arm(DAY, 1000, now=lambda: SEAL_T - timedelta(minutes=10))  # 今日の手の印
    assert p.seal(DAY, SEAL_T) == "manual_arm"
    assert a.read_arm(DAY)["day_cap"] == 1000 and "by" not in a.read_arm(DAY)
    assert json.loads(p.mark_path(DAY).read_text(encoding="utf-8"))["status"] == "manual"
    assert p.seal(DAY, SEAL_T + timedelta(seconds=20)) == "done_today"


def test_premade_arm_bound_to_an_empty_plan_is_replaced_by_the_seal(env):
    a.arm(DAY, 1000, now=lambda: datetime(2026, 11, 8, 13, 26, tzinfo=JST))  # 11/15 の物と同じ形(空の計画に結びつく)
    ready()
    assert p.seal(DAY, SEAL_T) == "sealed"
    assert a.read_arm(DAY)["by"] == "period" and a.read_arm(DAY)["plan_lines"] == 3
    assert json.loads(p.mark_path(DAY).read_text(encoding="utf-8"))["replaced"] is True


def test_disarm_date_after_the_seal_is_not_undone(env):
    ready()
    assert p.seal(DAY, SEAL_T) == "sealed"
    m.arm_path(DAY).unlink()  # ipat_buy.py disarm --date
    assert p.seal(DAY, SEAL_T + timedelta(minutes=1)) == "done_today" and not m.arm_path(DAY).exists()


def test_write_false_only_evaluates(env):
    ready()
    assert p.seal(DAY, SEAL_T, write=False) == "would_seal"
    a.arm(DAY, 1000, now=lambda: SEAL_T - timedelta(minutes=10))
    assert p.seal(DAY, SEAL_T, write=False) == "manual_arm"
    assert not p.mark_path(DAY).exists() and "by" not in a.read_arm(DAY)


# ---- 送り手から -----------------------------------------------------------------------------------
def test_run_seals_then_sends_live_in_the_same_round(env):
    ready()
    beat(datetime(2026, 11, 14, 9, 55, tzinfo=JST))
    fp = FakePlace()
    t = datetime(2026, 11, 14, 10, 0, tzinfo=JST)
    assert a.run(DAY, now=lambda: t, sleep=lambda s: None, place=fp, cred=lambda: dict(CRED),
                 posts={RID: POST.isoformat()}, max_loops=1) == 0
    st = json.loads(a.status_path(DAY).read_text(encoding="utf-8"))
    assert st["period"] == "sealed" and st["live"] is True and st["sent"] == 3
    assert len(fp.calls) == 3 and all(e.get(k) == v for e in fp.envs for k, v in CRED.items())
    assert "SENTINEL" not in a.status_path(DAY).read_text(encoding="utf-8")


def test_run_dry_evaluates_without_arming(env):
    ready()
    beat(datetime(2026, 11, 14, 9, 55, tzinfo=JST))
    fp = FakePlace()
    a.run(DAY, now=lambda: datetime(2026, 11, 14, 10, 0, tzinfo=JST), sleep=lambda s: None, place=fp,
          posts={RID: POST.isoformat()}, dry=True, max_loops=1)
    st = json.loads(a.status_path(DAY).read_text(encoding="utf-8"))
    assert st["period"] == "would_seal" and st["live"] is False and not m.arm_path(DAY).exists()


def test_seal_error_does_not_stop_the_sender(env, monkeypatch):
    plan_rows()
    monkeypatch.setattr(p, "seal", lambda *x, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    a.run(DAY, now=lambda: datetime(2026, 11, 14, 9, 0, tzinfo=JST), sleep=lambda s: None, place=FakePlace(),
          posts={RID: POST.isoformat()}, max_loops=1)
    st = json.loads(a.status_path(DAY).read_text(encoding="utf-8"))
    assert st["period"] == "error:RuntimeError" and st["plan"] == 3 and "boom" not in json.dumps(st)


def test_no_period_writes_no_period_key(env):
    plan_rows()
    a.run(DAY, now=lambda: datetime(2026, 11, 14, 9, 0, tzinfo=JST), sleep=lambda s: None, place=FakePlace(),
          posts={RID: POST.isoformat()}, max_loops=1)
    assert "period" not in json.loads(a.status_path(DAY).read_text(encoding="utf-8"))


# ---- 係の鍵 ---------------------------------------------------------------------------------------
def test_plan_writer_skips_the_round_while_the_lock_is_held(env):
    h = a.acquire(a.writer_lock_path())
    slept = []
    try:
        out = w.plan(DAY, now=lambda: SEAL_T, sleep=slept.append)
    finally:
        a.release(h)
    assert out["skipped"] == "lock" and len(slept) == w.LOCK_WAIT_SEC and not p.beat_path(DAY).exists()
    h2 = w._writer_lock(sleep=lambda s: None)
    assert h2 is not None
    a.release(h2)


# ---- 命令 ---------------------------------------------------------------------------------------
def arm_args(frm="2026-11-10", to="2026-11-16", cap=3600):
    return NS(frm=frm, to=to, day_cap=cap)


NOW = datetime(2026, 11, 10, 20, 0, tzinfo=JST)


def test_cmd_arm_gate(env):
    out = []
    assert p.cmd_arm(arm_args(), is_console=lambda: True, ask=lambda q: "y", out=out.append, env={"CLAUDECODE": "1"},
                     now=lambda: NOW) == 1
    assert p.cmd_arm(arm_args(), is_console=lambda: False, ask=lambda q: "y", out=out.append, env={}, now=lambda: NOW) == 1
    assert p.cmd_arm(arm_args(), is_console=lambda: True, ask=lambda q: "n", out=out.append, env={}, now=lambda: NOW) == 1
    assert not p.bin_path().exists() and not p.info_path().exists()


@pytest.mark.parametrize("args", [arm_args(frm="2026-11-09"), arm_args(frm="2026-11-16", to="2026-11-14"),
                                  arm_args(to="2026-12-11"), arm_args(cap=99), arm_args(cap=4900)])
def test_cmd_arm_refuses_bad_shapes_before_asking(env, args):
    asked = []
    assert p.cmd_arm(args, is_console=lambda: True, ask=lambda q: asked.append(q) or "y", out=lambda s: None, env={},
                     now=lambda: NOW) == 1
    assert asked == [] and not p.bin_path().exists()


def test_cmd_arm_writes_period_and_removes_only_premade_arms(env):
    a.arm("2026-11-15", 3600, now=lambda: datetime(2026, 11, 8, 13, 26, tzinfo=JST))  # 前もって作った印
    a.arm("2026-11-10", 1000, now=lambda: datetime(2026, 11, 10, 9, 0, tzinfo=JST))  # 今日作った印
    asked, out = [], []
    assert p.cmd_arm(arm_args(), is_console=lambda: True, ask=lambda q: asked.append(q) or "y", out=out.append, env={},
                     now=lambda: NOW) == 0
    (pre,) = [x for x in asked[0].splitlines() if x.startswith("前もって")]
    assert "2026-11-15" in pre and "2026-11-10" not in pre and "3,600 円" in asked[0]
    got = p.read_period()
    assert got["from"] == "2026-11-10" and got["to"] == "2026-11-16" and got["day_cap"] == 3600
    assert json.loads(p.info_path().read_text(encoding="utf-8"))["to"] == "2026-11-16"
    assert not m.arm_path("2026-11-15").exists() and m.arm_path("2026-11-10").exists()
    assert p.bin_path().read_bytes().startswith(b"P:")  # 包んだ物(素の JSON ではない)


def test_cmd_disarm_also_removes_todays_period_arm_but_keeps_manual(env):
    ready()
    assert p.seal(DAY, SEAL_T) == "sealed"
    out = []
    p.cmd_disarm(NS(keep_today=False), out=out.append, now=lambda: SEAL_T)
    assert not p.bin_path().exists() and not p.info_path().exists() and not m.arm_path(DAY).exists()
    assert "外した" in out[0]


def test_cmd_disarm_keep_today_and_manual_arm_stay(env):
    ready()
    assert p.seal(DAY, SEAL_T) == "sealed"
    p.cmd_disarm(NS(keep_today=True), out=lambda s: None, now=lambda: SEAL_T)
    assert m.arm_path(DAY).exists() and not p.bin_path().exists()
    m.arm_path(DAY).unlink()
    period()
    a.arm(DAY, 1000, now=lambda: SEAL_T)
    out = []
    p.cmd_disarm(NS(keep_today=False), out=out.append, now=lambda: SEAL_T)
    assert m.arm_path(DAY).exists() and "残した" in out[0]


def test_cmd_check_and_status_write_nothing(env):
    ready()
    out = []
    p.cmd_check(NS(date=None), out=out.append, now=lambda: SEAL_T)
    assert "would_seal" in out[0] and not m.arm_path(DAY).exists() and not p.mark_path(DAY).exists()
    p.cmd_status(NS(), out=out.append)
    assert '"day_cap": 3600' in out[1] and "正しい" in out[1]


# ---- 通知 ---------------------------------------------------------------------------------------
def _events(root, now, mem):
    return {(e.cond, e.target): e for e in bets.check(root, now, {}, mem)}


def test_notify_period_seal_is_an_immediate_warning_and_eve_end_are_info(tmp_path, monkeypatch):
    monkeypatch.setattr(bets, "proc_info", lambda pid: (False, None))
    root = tmp_path / "root"
    d = root / "data" / "ipat"
    d.mkdir(parents=True)
    (d / "armed_period_info.json").write_text(json.dumps({"from": "2026-11-14", "to": "2026-11-29", "day_cap": 3600}),
                                              encoding="utf-8")
    (d / "period_20261114.json").write_text(json.dumps({"status": "sealed", "rows": 3, "day_cap": 3600}), encoding="utf-8")
    mem = {}
    got = _events(root, datetime(2026, 11, 14, 8, 46), mem)
    e = got[("P3", "ipat:period:20261114")]
    assert e.level == "warning" and "3 件" in e.text and "3,600 円" in e.text and "ipat_" not in e.text
    assert ("P3", "ipat:period:20261114") not in _events(root, datetime(2026, 11, 14, 8, 47), mem)
    fri = _events(root, datetime(2026, 11, 20, 21, 5), {})
    assert fri[("P3", "ipat:period_eve:20261121")].level == "info"
    sun = _events(root, datetime(2026, 11, 15, 21, 5), {})
    assert not any(k[1].startswith("ipat:period_eve") for k in sun)  # 明日は月曜(開催でない)
    last = _events(root, datetime(2026, 11, 29, 9, 0), {})
    assert last[("P3", "ipat:period_end:20261129")].level == "info"
