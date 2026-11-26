"""phase218 送り手(scripts/ipat_auto.py)。偽の place・偽の時計・tmp の置き場だけ。本物の IPATGO・DPAPI は呼ばない。"""

import functools
import hashlib
import io
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ipat_auto as a  # noqa: E402
import ipat_buy as m  # noqa: E402

DAY = "2026-11-07"
RID, RID2 = "202605050601", "202605050602"
POST = datetime(2026, 11, 7, 10, 5, tzinfo=m.JST)
POST2 = datetime(2026, 11, 7, 10, 35, tzinfo=m.JST)
S = "SENTINELSECRET"
CRED = {k: f"{S}_{i}" for i, k in enumerate(m.ENV_KEYS)}


@pytest.fixture
def env(tmp_path, monkeypatch):
    d = tmp_path / "ipat"
    monkeypatch.setattr(m, "DIR", d)
    monkeypatch.setattr(m, "STOP", d / "STOP")
    monkeypatch.setattr(m, "LOCK", d / "ipat.lock")
    cfgp = tmp_path / "ipat.json"
    cfgp.write_text(json.dumps({"bet_max": 1000, "race_max": 3000, "day_max": 30000, "auto": {"bet_max": 100}}), encoding="utf-8")
    monkeypatch.setattr(m, "CONFIG", cfgp)
    monkeypatch.setattr(a, "dpapi", lambda *x, **k: (_ for _ in ()).throw(AssertionError("DPAPI を呼んではいけない")))
    return d


class FakePlace:
    """place の代わり: 渡された Bet と env を覚え、台帳に intent と result を書く(本物と同じ形)。"""

    def __init__(self, status="ok", refuse=None):
        self.calls, self.envs, self.status, self.refuse = [], [], status, refuse

    def __call__(self, bets, env=None, **k):
        self.calls += bets
        self.envs.append(dict(env or {}))
        out = []
        for b in bets:
            live = m.armed_cap(b.race_date, m.load_config()) is not None
            base = {"at": "x", "key": b.key(), "race_id": b.race_id, "strategy": b.strategy}
            if self.refuse:
                row = {**base, "kind": "refused", "reason": self.refuse, "live": live}
                m.append(b.race_date, row)
                out.append(row)
                continue
            m.append(b.race_date, {**base, "kind": "intent", "live": live, "amount": b.amount, "line": "L"})
            row = {**base, "kind": "result", "live": live, "status": "dry" if not live else self.status}
            m.append(b.race_date, row)
            out.append(row)
        return out


def clock(*ts):
    it = iter(ts)
    last = [ts[0]]

    def now():
        try:
            last[0] = next(it)
        except StopIteration:
            pass
        return last[0]
    return now


def posts():
    return {RID: POST.isoformat(), RID2: POST2.isoformat()}


def cfg(**k):
    return {**a.AUTO_DEFAULTS, **k}


def ledger(day=DAY):
    return m.read_ledger(day)


# ---- 計画 ---------------------------------------------------------------------------------------
def test_add_checks_shape_cap_and_duplicate(env):
    row = a.add_plan(DAY, RID, "TANSYO", [5], 100, now=lambda: POST - timedelta(hours=2))
    assert set(row) >= {"id", "at", "race_id", "bet_type", "numbers", "amount", "strategy"} and row["strategy"] == "auto"
    with pytest.raises(a.PlanError):
        a.add_plan(DAY, RID, "TANSYO", [5], 100)  # 同じ買い目
    with pytest.raises(a.PlanError):
        a.add_plan(DAY, RID, "TANSYO", [6], 200)  # auto.bet_max
    with pytest.raises(m.BetError):
        a.add_plan(DAY, RID, "TANSYO", [6], 50)  # 100 円単位(to_line の守り)
    with pytest.raises(m.BetError):
        a.add_plan(DAY, "202644110711", "TANSYO", [6], 100)  # 地方の race_id
    a.add_plan(DAY, RID, "UMAREN", [7, 3], 100, post="10:05")
    rows, lines = a.read_plan(DAY)
    assert [r["bet_type"] for r in rows] == ["TANSYO", "UMAREN"] and rows[1]["post"] == f"{DAY}T10:05:00+09:00"
    assert a.drop_plan(DAY, rows[0]["id"]) and not a.drop_plan(DAY, "nope")
    rows, lines = a.read_plan(DAY)
    assert [r["bet_type"] for r in rows] == ["UMAREN"] and len(lines) == 3


# ---- 送る時刻・窓 ---------------------------------------------------------------------------------
def test_sends_at_post_minus_300s_one_by_one_and_not_before(env):
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.add_plan(DAY, RID2, "TANSYO", [6], 100)
    fp = FakePlace()
    st = a.once(DAY, POST - timedelta(seconds=400), cfg(), place=fp, posts=posts())
    assert fp.calls == [] and st["pending"] == 2 and not st["done"]
    st = a.once(DAY, POST - timedelta(seconds=300), cfg(), place=fp, posts=posts())
    assert [b.race_id for b in fp.calls] == [RID] and st["dry"] == 1 and st["pending"] == 1
    assert fp.calls[0].post == POST.isoformat() and fp.calls[0].amount == 100
    st = a.once(DAY, POST - timedelta(seconds=280), cfg(), place=fp, posts=posts())
    assert len(fp.calls) == 1  # 台帳に intent があるので 2 回渡さない
    st = a.once(DAY, POST2 - timedelta(seconds=290), cfg(), place=fp, posts=posts())
    assert [b.race_id for b in fp.calls] == [RID, RID2] and st["done"]


def test_window_passed_is_refused_not_sent(env):
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    fp = FakePlace()
    st = a.once(DAY, POST - timedelta(seconds=170), cfg(), place=fp, posts=posts())  # 300 − 120 = 180 秒を過ぎた
    assert fp.calls == [] and st["refused"] == 1 and st["done"]
    assert [r["reason"] for r in ledger() if r["kind"] == "refused"] == ["too_late_for_auto"]
    st = a.once(DAY, POST - timedelta(seconds=160), cfg(), place=fp, posts=posts())
    assert st["refused"] == 0 and st["done"]  # 断りは 1 回だけ(台帳から済みと分かる)


def test_no_post_waits_then_refused_at_end_time(env):
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    fp = FakePlace()
    st = a.once(DAY, datetime(2026, 11, 7, 9, 0, tzinfo=m.JST), cfg(), place=fp, posts={})
    assert st["pending"] == 1 and st["no_post"] == 1 and not st["done"]
    st = a.once(DAY, datetime(2026, 11, 7, 17, 30, tzinfo=m.JST), cfg(), place=fp, posts={})
    assert st["done"] and [r["reason"] for r in ledger() if r["kind"] == "refused"] == ["no_post_time"] and fp.calls == []


def test_post_conflict_and_out_of_range_are_refused(env):
    a.add_plan(DAY, RID, "TANSYO", [5], 100, post="10:06")  # 記録は 10:05
    a.add_plan(DAY, RID2, "TANSYO", [6], 100, post="19:00")
    fp = FakePlace()
    a.once(DAY, datetime(2026, 11, 7, 9, 0, tzinfo=m.JST), cfg(), place=fp, posts={RID: POST.isoformat()})
    assert fp.calls == [] and sorted(r["reason"] for r in ledger()) == ["post_conflict", "post_out_of_range"]


def test_drop_and_over_auto_cap(env):
    r1 = a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.drop_plan(DAY, r1["id"])
    p = a.plan_path(DAY)
    p.write_text(p.read_text(encoding="utf-8") + json.dumps({"id": "big", "at": "x", "race_id": RID2, "bet_type": "TANSYO",
                                                            "numbers": [6], "amount": 300}) + "\n", encoding="utf-8")
    fp = FakePlace()
    a.once(DAY, POST - timedelta(seconds=300), cfg(), place=fp, posts=posts())
    assert fp.calls == [] and [r["reason"] for r in ledger()] == ["over_auto_bet_cap"]


# ---- 印と計画の結びつき ----------------------------------------------------------------------------
def test_rows_added_after_arm_are_not_sent_and_changed_plan_stops_all(env):
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    obj = a.arm(DAY, 1000)
    assert obj["plan_lines"] == 1 and m.armed_cap(DAY, m.load_config()) == 1000
    a.add_plan(DAY, RID2, "TANSYO", [6], 100)  # 印の後
    fp = FakePlace()
    st = a.once(DAY, POST - timedelta(seconds=300), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert [r["reason"] for r in ledger() if r["kind"] == "refused"] == ["after_arm"]
    assert st["live"] and st["refused"] == 1 and st["sent"] == 1 and [b.race_id for b in fp.calls] == [RID]
    st = a.once(DAY, POST2 - timedelta(seconds=300), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert len(fp.calls) == 1 and st["done"]
    # 印より前の行を書き換えた → 全部止める
    a.add_plan(DAY, RID2, "TANSYO", [7], 100)
    p = a.plan_path(DAY)
    lines = p.read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace('"amount": 100', '"amount": 100 ')
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    fp2 = FakePlace()
    st = a.once(DAY, POST2 - timedelta(seconds=300), cfg(), place=fp2, posts=posts(), cred=lambda: CRED)
    assert fp2.calls == [] and "plan_changed" in [r["reason"] for r in ledger() if r["kind"] == "refused"]


def test_arm_without_hash_uses_time(env):
    a.add_plan(DAY, RID, "TANSYO", [5], 100, now=lambda: POST - timedelta(hours=3))
    m.DIR.mkdir(parents=True, exist_ok=True)
    m.arm_path(DAY).write_text(json.dumps({"date": DAY, "day_cap": 1000, "at": (POST - timedelta(hours=2)).isoformat()}),
                               encoding="utf-8")
    a.add_plan(DAY, RID2, "TANSYO", [6], 100, now=lambda: POST - timedelta(hours=1))
    fp = FakePlace()
    a.once(DAY, POST - timedelta(seconds=300), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    a.once(DAY, POST2 - timedelta(seconds=300), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert [b.race_id for b in fp.calls] == [RID]
    assert [r["reason"] for r in ledger() if r["kind"] == "refused"] == ["after_arm"]


# ---- 印の作り直し(v1.1、2026-11-14) ------------------------------------------------------------------
def test_rearm_revives_after_arm_row_for_sender_and_same_bets(env):
    """印の作り直しを _done_keys・same_bets が見ないと(11/08 の形)、作り直した後も after_arm の行が送られず落ちる。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.arm(DAY, 1000, now=lambda: POST - timedelta(hours=2))
    a.add_plan(DAY, RID2, "TANSYO", [6], 100)  # 印の後
    fp = FakePlace()
    a.once(DAY, POST - timedelta(seconds=400), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert fp.calls == [] and [r["reason"] for r in ledger() if r["kind"] == "refused"] == ["after_arm"]
    b2 = a.row_bet(DAY, a.read_plan(DAY)[0][1])
    assert a.same_bets(DAY, b2) == []
    a.arm(DAY, 1000, now=lambda: POST - timedelta(hours=1))  # 作り直す = 今の計画を受け入れる
    assert a.same_bets(DAY, b2) == ["計画にある(auto)"]
    a.once(DAY, POST2 - timedelta(seconds=300), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert [b.race_id for b in fp.calls] == [RID2]
    assert [r["kind"] for r in ledger() if r["key"] == b2.key()] == ["refused", "intent", "result"]


def test_without_rearm_after_arm_row_stays_done_and_ledger_does_not_grow(env):
    """断りの行の arm_at_seen と今の印を比べずに外すと、作り直していないのに送るか、毎回断り直して台帳が増えて落ちる。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.arm(DAY, 1000, now=lambda: POST - timedelta(hours=2))
    a.add_plan(DAY, RID2, "TANSYO", [6], 100)
    fp = FakePlace()
    for t in (POST2 - timedelta(seconds=400), POST2 - timedelta(seconds=300), POST2 - timedelta(seconds=250)):
        a.once(DAY, t, cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert fp.calls == []
    assert [r["reason"] for r in ledger() if r["kind"] == "refused" and r["race_id"] == RID2] == ["after_arm"]


def test_rearm_does_not_revive_too_late(env):
    """作り直しで外す理由を after_arm・plan_changed に絞らないと、窓を過ぎて断った行を作り直しの後にもう一度扱って落ちる。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.arm(DAY, 1000, now=lambda: POST - timedelta(hours=2))
    fp = FakePlace()
    a.once(DAY, POST - timedelta(seconds=170), cfg(), place=fp, posts=posts(), cred=lambda: CRED)  # 窓を過ぎた
    a.arm(DAY, 1000, now=lambda: POST - timedelta(seconds=160))
    a.once(DAY, POST - timedelta(seconds=150), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert fp.calls == [] and [r["reason"] for r in ledger() if r["kind"] == "refused"] == ["too_late_for_auto"]


def test_rearm_does_not_resend_key_with_intent(env):
    """intent のある鍵まで作り直しで外すと、送った買い目を 2 回送って落ちる。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.arm(DAY, 1000, now=lambda: POST - timedelta(hours=2))
    fp = FakePlace()
    a.once(DAY, POST - timedelta(seconds=300), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    a.arm(DAY, 1000, now=lambda: POST - timedelta(seconds=290))
    a.once(DAY, POST - timedelta(seconds=280), cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert [b.race_id for b in fp.calls] == [RID]


def test_old_or_broken_arm_at_seen_stays_done(env):
    """arm_at_seen の欠け・型違いを済みから外すと、v1.1 の前の断り(11/08 の 27 行の形)を作り直しの後に送るか、比べで落ちる。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.add_plan(DAY, RID2, "TANSYO", [6], 100)
    a.arm(DAY, 1000, now=lambda: POST - timedelta(hours=2))
    k1, k2 = (a.row_bet(DAY, r).key() for r in a.read_plan(DAY)[0])
    m.append(DAY, {"at": "x", "key": k1, "race_id": RID, "kind": "refused", "reason": "after_arm", "live": True})
    m.append(DAY, {"at": "x", "key": k2, "race_id": RID2, "kind": "refused", "reason": "plan_changed", "live": True,
                   "arm_at_seen": 123})
    fp = FakePlace()
    for t in (POST - timedelta(seconds=300), POST2 - timedelta(seconds=300)):
        a.once(DAY, t, cfg(), place=fp, posts=posts(), cred=lambda: CRED)
    assert fp.calls == []


# ---- 認証・STOP・lock -------------------------------------------------------------------------------
def test_cred_only_when_armed_and_never_in_files(env, tmp_path):
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    fp = FakePlace()
    asked = []

    def cred():
        asked.append(1)
        return CRED
    a.once(DAY, POST - timedelta(seconds=300), cfg(), place=fp, posts=posts(), cred=cred, env={"IPATGO_EXE": "x"})
    assert asked == [] and fp.envs == [{"IPATGO_EXE": "x"}]  # arm が無ければ cred を読まない
    a.arm(DAY, 1000)
    a.add_plan(DAY, RID2, "TANSYO", [6], 100) if False else None
    # 同じ行は dry で済んでいるので live ではもう一度扱う(live の鍵は別)
    st = a.once(DAY, POST - timedelta(seconds=290), cfg(), place=fp, posts=posts(), cred=cred, env={"IPATGO_EXE": "x"})
    assert asked == [1] and fp.envs[-1] == {"IPATGO_EXE": "x", **CRED} and st["sent"] == 1
    a._write_status(DAY, st)
    blob = "\n".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file() and p.suffix != ".bin")
    assert S not in blob and "IPAT_" not in blob


def test_stop_and_lock(env):
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    m.DIR.mkdir(parents=True, exist_ok=True)
    m.STOP.write_text("{}", encoding="utf-8")
    fp = FakePlace()
    st = a.once(DAY, POST - timedelta(seconds=300), cfg(), place=fp, posts=posts())
    assert fp.calls == [] and st["stopped"] and st["done"]
    m.STOP.unlink()
    h = a.acquire(m.DIR / "auto.lock")
    try:
        assert a.run(DAY, now=lambda: POST - timedelta(seconds=300), sleep=lambda s: None, place=fp, posts=posts(), max_loops=1) == 13
    finally:
        a.release(h)
    assert fp.calls == []


def test_run_loops_until_done_writes_status_and_quits_on_empty_day(env):
    assert a.run(DAY, now=lambda: POST, sleep=lambda s: None, posts={}) == 0 and not a.status_path(DAY).exists()
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    fp = FakePlace()
    slept = []
    t0 = POST - timedelta(seconds=330)  # 最初の now() は日付の決めに使われる
    rc = a.run(DAY, now=clock(t0, t0, POST - timedelta(seconds=300)), sleep=slept.append, place=fp,
               posts=posts(), cfg=cfg(poll_sec=20))
    assert rc == 0 and slept == [20.0] and [b.race_id for b in fp.calls] == [RID]
    st = json.loads(a.status_path(DAY).read_text(encoding="utf-8"))
    assert st["done"] and st["dry"] == 1 and set(st) == {"at", "day", "plan", "armed", "live", "sent", "dry", "unknown", "refused",
                                                          "pending", "no_post", "done", "stopped", "today"}
    assert st["today"] == {"ok": 0, "unknown": 0, "unknown_by": {}}
    assert not re.search(r"\d{12}", json.dumps(st))  # 状態に race_id・組番・額は無い


def test_place_refusal_lock_is_retried_others_are_final(env):
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    fp = FakePlace(refuse="lock")
    a.once(DAY, POST - timedelta(seconds=300), cfg(), place=fp, posts=posts())
    a.once(DAY, POST - timedelta(seconds=280), cfg(), place=fp, posts=posts())
    assert len(fp.calls) == 2
    fp.refuse = "over_day_cap"
    a.once(DAY, POST - timedelta(seconds=260), cfg(), place=fp, posts=posts())
    a.once(DAY, POST - timedelta(seconds=240), cfg(), place=fp, posts=posts())
    assert len(fp.calls) == 3


def test_real_place_dry_writes_intent_and_dry_result(env, monkeypatch):
    """本物の place を arm 無しで通す 1 本: 台帳に intent(live false)と result dry が並ぶ。ipatgo は呼ばれない。"""
    monkeypatch.setattr(m.jra_live, "post_times", lambda day: posts())
    a.add_plan(DAY, RID, "UMAREN", [3, 7], 100)
    called = []
    st = a.once(DAY, POST - timedelta(seconds=300), cfg(), env={"IPATGO_EXE": "x"},
                place=lambda bets, env=None: m.place(bets, now=lambda: POST - timedelta(seconds=300), run=lambda *x, **k: called.append(1),
                                                    env=env))
    rows = ledger()
    assert [(r["kind"], r.get("live"), r.get("status")) for r in rows] == [("intent", False, None), ("result", False, "dry")]
    assert rows[0]["line"] == "20261107,TOKYO,1,UMAREN,NORMAL,,03-07,100" and called == [] and st["dry"] == 1


def test_cli_add_list_drop_and_cred_status(env, capsys):
    assert a.main(["add", "--date", DAY, "--race", RID, "--type", "TANSYO", "--num", "5", "--amount", "100"]) == 0
    assert a.main(["add", "--date", DAY, "--race", RID, "--type", "TANSYO", "--num", "5", "--amount", "100"]) == 1
    a.main(["list", "--date", DAY])
    out = capsys.readouterr().out
    assert "1 件" in out and "断った" in out
    assert a.main(["cred", "status"]) == 0 and '"登録": false' in capsys.readouterr().out


# ---- 手の口(phase241) --------------------------------------------------------------------------------
class NS:
    """argparse の結果の代わり。"""

    def __init__(self, **k):
        self.__dict__.update(k)


def buy_args(**k):
    base = dict(cmd="buy", date=DAY, race=RID, type="TANSYO", num=[5], amount=100, post=None, again=False)
    return NS(**{**base, **k})


def no_cred():
    raise AssertionError("認証を読んではいけない")


def no_call(*x, **k):
    raise AssertionError("呼んではいけない")


def manual(args, **k):
    """端末あり・Claude の目印なし・認証も place も query も呼べない偽で cmd_manual を呼ぶ(上書きできる)。"""
    out = []
    kw = dict(is_console=lambda: True, ask=lambda _: "y", cred=no_cred, place=no_call, query=no_call, out=out.append, env={})
    kw.update(k)
    return a.cmd_manual(args, **kw), out


def test_manual_refused_without_console_or_in_claude_shell(env):
    for args in (buy_args(), NS(cmd="stat"), NS(cmd="history", latest=True)):
        rc, out = manual(args, is_console=lambda: False)
        assert rc == 1 and "画面の端末" in out[-1] and "何もしなかった" in out[-1]
        rc, out = manual(args, env={"CLAUDECODE": "1"})
        assert rc == 1 and "Claude Code" in out[-1]
    assert ledger() == []


def test_manual_buy_live_needs_y_and_flushes_first(env, monkeypatch):
    a.arm(DAY, 1000)
    fp = FakePlace()
    order = []
    monkeypatch.setattr(a, "_flush_input", lambda: order.append("flush"))

    def eof(_):
        raise EOFError
    for ask in (lambda _: "n", lambda _: "", eof):
        rc, out = manual(buy_args(), ask=ask, place=fp)
        assert rc == 1 and fp.calls == [] and "送らなかった" in out[-1]
    prompts = []
    rc, out = manual(buy_args(), ask=lambda p: order.append("ask") or prompts.append(p) or "y", cred=lambda: CRED, place=fp)
    assert rc == 0 and len(fp.calls) == 1 and fp.calls[0].strategy == "manual" and order[-2:] == ["flush", "ask"]
    assert {k: fp.envs[-1][k] for k in CRED} == CRED
    assert "20261107,TOKYO,1,TANSYO,NORMAL,,05,100" in prompts[0] and "1000 円" in prompts[0]
    assert S not in "\n".join(out + prompts) and a.fail_count() == 0


def test_manual_buy_without_arm_is_dry_and_reads_no_cred(env):
    fp = FakePlace()
    rc, out = manual(buy_args(), ask=no_call, place=fp)
    assert rc == 0 and len(fp.calls) == 1 and fp.envs == [{}] and "dry" in out[0]
    assert [r["status"] for r in ledger() if r["kind"] == "result"] == ["dry"]


def test_manual_bad_bet_refused_before_asking(env):
    a.arm(DAY, 1000)
    with pytest.raises(m.BetError):
        manual(buy_args(num=[5, 6]), ask=no_call)


def test_manual_buy_interrupt_marks_unknown_without_stop(env):
    # phase243: Ctrl+C などで抜けても止めの印は書かない。その鍵に result unknown を足し(送り直さない)、例外は上げる
    a.arm(DAY, 1000)

    def interrupted(bets, env=None, **k):
        b = bets[0]
        m.append(b.race_date, {"at": "x", "key": b.key(), "race_id": b.race_id, "strategy": b.strategy, "kind": "intent",
                               "live": True, "amount": b.amount, "line": "L"})
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        manual(buy_args(), cred=lambda: CRED, place=interrupted)
    assert not m.STOP.exists()
    assert [(r["kind"], r.get("status"), r.get("note")) for r in ledger() if r["race_id"] == RID] == [
        ("intent", None, None), ("result", "unknown", "orphan")]
    # 次の buy は止めずに尋ねるところまで進む
    rc, out = manual(buy_args(race=RID2), ask=lambda _: "n")
    assert rc == 1 and out[-1] == "送らなかった。" and not m.STOP.exists()
    # 窓を閉じた形(intent だけ)は、次の buy の前に unknown を足して知らせ、先へ進む。送っている最中(lock あり)は途中扱いにしない
    m.append(DAY, {"at": "x", "key": "k2", "race_id": RID2, "strategy": "auto", "kind": "intent", "live": True, "amount": 100})
    m.LOCK.write_text("x", encoding="utf-8")
    assert a.settle_orphans(DAY) == 0
    m.LOCK.unlink()
    rc, out = manual(buy_args(race=RID2, num=[7]), ask=lambda _: "n")
    assert rc == 1 and any("途中で終わった買い目が 1 件" in x for x in out) and out[-1] == "送らなかった。"
    assert not m.STOP.exists() and a.settle_orphans(DAY) == 0  # もう足してある
    # 手で置いた止めの印は今までどおり効く
    m.STOP.write_text("{}", encoding="utf-8")
    rc, out = manual(buy_args(race=RID2, num=[8]), ask=no_call)
    assert rc == 1 and "止めの印がある" in out[-1]


def test_once_with_real_place_keeps_sending_after_unknown_with_gap(env, tmp_path):
    # phase243 レビュー 3: 本物の place と偽の ipatgo(rc=1)で once を通す。止めずに 2 行目も送り、間は 1 秒、次の回で送り直さない
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.add_plan(DAY, RID, "TANSYO", [6], 100)
    a.arm(DAY, 1000)
    exe = tmp_path / "ipatgo.exe"
    exe.write_bytes(b"")
    calls, slept = [], []
    t = {"now": POST - timedelta(seconds=300)}

    def run(cmd, **kw):
        calls.append(cmd[0])
        if cmd[0] == "tasklist":
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    def sleep(x):
        slept.append(x)
        t["now"] += timedelta(seconds=x)

    def place(bets, env=None):
        return m.place(bets, now=lambda: t["now"], run=run, sleep=sleep, env=env, cfg=m.load_config())
    e = {"IPATGO_EXE": str(exe)}
    st = a.once(DAY, t["now"], cfg(), place=place, env=e, cred=lambda: CRED, posts=posts())
    assert len([c for c in calls if c != "tasklist"]) == 2 and slept == [1.0] and not m.STOP.exists()
    assert st["sent"] == 2 and st["unknown"] == 2 and st["today"] == {"ok": 0, "unknown": 2, "unknown_by": {"rc=1": 2}}
    st = a.once(DAY, t["now"] + timedelta(seconds=20), cfg(), place=place, env=e, cred=lambda: CRED, posts=posts())
    assert len([c for c in calls if c != "tasklist"]) == 2 and st["sent"] == 0  # 不明の鍵は送り直さない
    assert m.spent(ledger(), True) == 200  # 不明も上限に数える
    blob = "\n".join(p.read_text(encoding="utf-8") for p in m.DIR.rglob("*") if p.is_file() and p.suffix != ".bin")
    assert S not in blob


def test_manual_same_bet_refused_unless_again(env):
    a.add_plan(DAY, RID, "WIDE", [3, 7], 100, strategy="up_axis")
    a.arm(DAY, 1000)
    rc, out = manual(buy_args(type="WIDE", num=[7, 3]), ask=no_call)
    assert rc == 1 and "計画にある(up_axis)" in out[-1] and "--again" in out[-1]
    fp = FakePlace()
    rc, _ = manual(buy_args(type="WIDE", num=[7, 3], again=True), cred=lambda: CRED, place=fp)
    assert rc == 0 and len(fp.calls) == 1
    rc, out = manual(buy_args(type="WIDE", num=[3, 7]), ask=no_call)
    assert rc == 1 and "送った(manual)" in out[-1]


def test_manual_refused_plan_row_does_not_block(env):
    """断られて送られない計画の行(台帳で済み)は妨げない(11/08 の after_arm の形)。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.arm(DAY, 1000)
    a.add_plan(DAY, RID2, "WIDE", [1, 8], 100, strategy="up_axis")  # 印の後
    a.once(DAY, POST - timedelta(minutes=30), cfg(), place=FakePlace(), posts=posts(), cred=lambda: CRED)
    assert [r["reason"] for r in ledger() if r["kind"] == "refused"] == ["after_arm"]
    fp = FakePlace()
    rc, _ = manual(buy_args(race=RID2, type="WIDE", num=[8, 1]), cred=lambda: CRED, place=fp)
    assert rc == 0 and len(fp.calls) == 1


def test_manual_stat_history_and_failures(env, tmp_path):
    exe = tmp_path / "ipatgo" / "ipatgo.exe"
    exe.parent.mkdir()
    (exe.parent / "stat.ini").write_text("[stat]\nbalance=1000\n", encoding="utf-8")
    (exe.parent / "result.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    e = {"IPATGO_EXE": str(exe)}
    calls = []

    def q(rc):
        def f(mode, extra, env=None):
            calls.append((mode, list(extra), {k: env.get(k) for k in m.ENV_KEYS}))
            return rc, 0.1, ""
        return f
    rc, _ = manual(NS(cmd="stat"), ask=lambda _: "n", query=q(0), env=e)
    assert rc == 1 and calls == []
    rc, out = manual(NS(cmd="stat"), cred=lambda: CRED, query=q(0), env=e)
    assert rc == 0 and calls[-1] == ("stat", [], CRED) and json.loads(out[-1])["stat"] == {"balance": "1000"}
    rc, out = manual(NS(cmd="history", latest=True), cred=lambda: CRED, query=q(0), env=e)
    assert rc == 0 and calls[-1][:2] == ("history", ["--latest"]) and json.loads(out[-1])["result_rows"] == [["a", "b"], ["1", "2"]]
    assert S not in "\n".join(out)
    rc, _ = manual(NS(cmd="stat"), cred=lambda: None, query=no_call, env=e)  # 戻せない
    assert rc == 1
    # うまくいかない 1 回 → 次は注意だけ、続けて 2 回 → cred set まで断る
    manual(NS(cmd="stat"), cred=lambda: CRED, query=q(1), env=e)
    assert a.fail_count() == 1
    rc, out = manual(NS(cmd="stat"), cred=lambda: CRED, query=q(1), env=e)
    assert rc == 0 and "前回はうまくいかなかった" in out[0] and a.fail_count() == 2
    rc, out = manual(NS(cmd="stat"), cred=no_cred, query=no_call, env=e)
    assert rc == 1 and "cred set" in out[-1]
    blob = "\n".join(p.read_text(encoding="utf-8") for p in env.rglob("*") if p.is_file())
    assert S not in blob and "IPAT_" not in blob


def test_fail_count_cleared_by_success_and_cred_set(env, monkeypatch):
    a.note_result("stat", False)
    a.note_result("buy", False)
    assert a.fail_count() == 2
    monkeypatch.setattr(a, "save_cred", lambda d: None)
    assert a.cmd_cred(NS(sub="set"), ask=lambda p: "ABC123") == 0 and a.fail_count() == 0
    a.note_result("buy", False)
    a.note_result("buy", True)
    assert a.fail_count() == 0
    a._fail_path().write_text("{}", encoding="utf-8")
    assert a.fail_count() == a.FAIL_LIMIT  # 読めなければ断る側


def test_console_check_rejects_nul_pipe_and_strings():
    with open(os.devnull) as f:
        assert a._is_console(f) is False  # NUL は isatty() が True でも端末ではない
    r, w = os.pipe()
    with os.fdopen(r) as fr, os.fdopen(w, "w") as fw:
        assert a._is_console(fr) is False and a._is_console(fw) is False
    assert a._is_console(io.StringIO()) is False and a._is_console(None) is False
    assert a.console() is False  # pytest の下(標準入力・出力は差し替え)


def test_cli_manual_refused_here_and_no_dpapi(env, capsys):
    # env の fixture は DPAPI を呼ぶと落ちる。Claude のシェル・pytest の差し替えの入出力では断る
    assert a.main(["stat"]) == 1
    assert a.main(["history", "--latest"]) == 1
    assert a.main(["buy", "--date", DAY, "--race", RID, "--type", "TANSYO", "--num", "5", "--amount", "100"]) == 1
    assert "何もしなかった" in capsys.readouterr().out and ledger() == []


# ---- phase326 送る前の購入限度額の照会(偽の照会・偽の place・偽の ipatgo。本物の stat は呼ばない)--------------
MARK = 987600  # 目印の額(どの記録にも出てはいけない)


def four_points():
    for n in (5, 6, 7, 8):
        a.add_plan(DAY, RID, "TANSYO", [n], 100)


def lq_ok(v):
    return lambda day, env, cfg, icfg=None: ("ok", v)


def fake_ipatgo(tmp_path, ini: str | None):
    """偽の ipatgo.exe の置き場と run。ini があれば stat のたびに stat.ini を書く。戻り値は (env, sha, run)。"""
    exe = tmp_path / "ipatgo" / "ipatgo.exe"
    exe.parent.mkdir(exist_ok=True)
    exe.write_bytes(b"fake")

    def run(cmd, **k):
        if cmd[0] != "tasklist" and ini is not None:
            (exe.parent / "stat.ini").write_text(ini, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="")
    return {"IPATGO_EXE": str(exe), **CRED}, hashlib.sha256(b"fake").hexdigest()[:12], run


def ini_text(limit, daily, date="2026/11/07"):
    return f"[stat]\ndate={date}\nlimit_vote_amount={limit}\ndaily_vote_amount={daily}\n"


def test_limit_on_refuses_only_the_point_that_does_not_fit(env):
    """残りから lock の点を引く・以下と未満を取り違える・送った点を引き忘れると落ちる(on で断る点が変わる)。"""
    four_points()
    a.arm(DAY, 1000)
    fp, n = FakePlace(), []

    def place(bets, env=None, **k):
        n.append(1)
        return [{"kind": "refused", "race_id": bets[0].race_id, "reason": "lock"}] if len(n) == 1 else fp(bets, env=env)
    lim = a.limit_load(DAY, "on")
    st = a.once(DAY, POST - timedelta(seconds=300), cfg(limit_check="on"), place=place, posts=posts(), cred=lambda: CRED,
                lim=lim, lq=lq_ok(200))
    assert len(n) == 3 and [b.numbers for b in fp.calls] == [(6,), (7,)] and st["sent"] == 2
    refused = [r for r in ledger() if r["kind"] == "refused"]
    assert [r["reason"] for r in refused] == ["over_ipat_limit"] and "|08|" in refused[0]["key"]


def test_limit_shadow_sends_all_and_records_verdicts(env):
    """影で断る・判定を取り違える・先の知らせの計算が判定を書き換えると落ちる(影は数えるだけ)。"""
    four_points()
    a.add_plan(DAY, RID2, "TANSYO", [6], 100)  # 窓がまだ開いていない次のレース
    a.arm(DAY, 1000)
    fp = FakePlace()
    a.once(DAY, POST - timedelta(seconds=300), cfg(limit_check="shadow"), place=fp, posts=posts(), cred=lambda: CRED,
           lim=a.limit_load(DAY, "shadow"), lq=lq_ok(300))
    assert [b.numbers for b in fp.calls] == [(5,), (6,), (7,), (8,)] and not [r for r in ledger() if r["kind"] == "refused"]
    saved = json.loads(a.limit_path(DAY).read_text(encoding="utf-8"))
    keys = [b.key() for b in fp.calls]
    assert saved["verdicts"] == {keys[0]: "send", keys[1]: "send", keys[2]: "send", keys[3]: "refuse"}
    assert saved["ahead"] == RID2 and saved["refused"] == 0


def test_limit_amount_is_written_nowhere(env, tmp_path):
    """照会で読んだ額を台帳・状態・数えのどれかに書いたら落ちる(額はどこにも残さない決め)。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.arm(DAY, 1000)
    e, sha, run = fake_ipatgo(tmp_path, ini_text(MARK, 0))
    lq = functools.partial(a.limit_query, run=run, sleep=lambda s: None)
    st = a.once(DAY, POST - timedelta(seconds=300), cfg(limit_check="shadow", limit_exe_sha=sha), place=FakePlace(),
                posts=posts(), env=e, cred=lambda: {}, lim=a.limit_load(DAY, "shadow"), lq=lq)
    a._write_status(DAY, st)
    assert st["limit"]["usable"] == 1 and st["limit"]["send"] == 1  # 照会は使えた(空で通っていない)
    blob = "\n".join(p.read_text(encoding="utf-8") for p in env.rglob("*") if p.is_file())
    assert str(MARK) not in blob


def test_limit_stale_stat_ini_is_not_trusted(env, tmp_path):
    """照会の前からある stat.ini(限度額 0)を信じて断ったら落ちる(古い照会は使わずに送る)。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.arm(DAY, 1000)
    e, sha, run = fake_ipatgo(tmp_path, None)  # stat を呼んでも stat.ini は書き直されない
    (tmp_path / "ipatgo" / "stat.ini").write_text(ini_text(0, 0), encoding="utf-8")
    fp, lim = FakePlace(), a.limit_load(DAY, "on")
    a.once(DAY, POST - timedelta(seconds=300), cfg(limit_check="on", limit_exe_sha=sha), place=fp, posts=posts(), env=e,
           cred=lambda: {}, lim=lim, lq=functools.partial(a.limit_query, run=run, sleep=lambda s: None))
    assert len(fp.calls) == 1 and lim["off"] and lim["why"] == "stale"
    assert not [r for r in ledger() if r["kind"] == "refused"]


def test_limit_query_error_sends_and_never_asks_again(env):
    """照会の例外で送り手が止まる・次の回もまた照会すると落ちる(使えない日はもう照会しない)。"""
    a.add_plan(DAY, RID, "TANSYO", [5], 100)
    a.add_plan(DAY, RID2, "TANSYO", [6], 100)
    a.arm(DAY, 1000)
    asked = []

    def boom(day, env, cfg, icfg=None):
        asked.append(1)
        raise RuntimeError("x")
    fp, lim = FakePlace(), a.limit_load(DAY, "on")
    for post in (POST, POST2):
        a.once(DAY, post - timedelta(seconds=300), cfg(limit_check="on"), place=fp, posts=posts(), cred=lambda: CRED,
               lim=lim, lq=boom)
    assert [b.race_id for b in fp.calls] == [RID, RID2] and len(asked) == 1


def test_limit_daily_check_ignores_unknown_results(env, tmp_path):
    """買えたか分からない点を今日の受付の和に入れると落ちる(入れると正しい照会を使えない日にしてしまう)。"""
    for key, status in (("k1", "ok"), ("k2", "unknown")):
        m.append(DAY, {"key": key, "race_id": RID, "kind": "intent", "live": True, "amount": 100})
        m.append(DAY, {"key": key, "race_id": RID, "kind": "result", "live": True, "status": status})
    e, sha, run = fake_ipatgo(tmp_path, ini_text(500, 100))
    assert a.limit_query(DAY, e, cfg(limit_exe_sha=sha), run=run, sleep=lambda s: None) == ("ok", 500)
