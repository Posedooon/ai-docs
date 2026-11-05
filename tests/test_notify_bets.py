"""phase212 購入の条件 P1〜P7・M1・M2(scripts/notify/bets.py)。tmp の root に合成した data/ipat・data/nar_bet だけで試す。
中央の記録は phase186 の行の形を手で書き、地方の記録は nar_bet/guard.py の書き手で書く。プロセスは差し込み。"""
import builtins
import hashlib
import io
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from nar_bet import guard  # noqa: E402
from notify import bets, ops, state  # noqa: E402

DAY, YMD = "2026-11-07", "20261107"
T = datetime(2026, 11, 7, 10, 0)
RID, RID2 = "202605050611", "202605050612"  # 東京 11R・12R
NRID = "202644110711"  # 大井 11R
POST = datetime(2026, 11, 7, 20, 15, tzinfo=guard.JST)  # 締切は 20:14(南関東の SPAT4 は 60 秒前)
S = "SENTINEL"


@pytest.fixture(autouse=True)
def procs(monkeypatch):
    alive = set()
    monkeypatch.setattr(bets, "proc_info", lambda pid: (int(pid) in alive, None))
    return alive


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    (r / "data" / "ipat").mkdir(parents=True)
    return r


def mk(root, rel, text=""):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def at(t):
    return t.replace(tzinfo=guard.JST).isoformat(timespec="seconds")


def ikey(rid=RID, typ="TANSYO", nums="05"):
    return f"{DAY}|{rid}|{typ}|{nums}|{S}_STRAT"


def intent(t, key, live=True, amount=100):
    return {"at": at(t), "key": key, "race_id": key.split("|")[1], "strategy": f"{S}_STRAT", "kind": "intent", "live": live,
            "line": f"20261107,TOKYO,11,TANSYO,NORMAL,,05,100 {S}_LINE", "amount": amount, "sec_to_deadline": 240.0}


def result(t, key, status, live=True):
    return {"at": at(t), "key": key, "race_id": key.split("|")[1], "strategy": f"{S}_STRAT", "kind": "result", "live": live,
            "status": status, "rc": 987654, "sec": 1.5, "note": f"{S}_NOTE", "sec_to_deadline": 240.0, "ipatgo_left": False}


def refused(t, key, reason, live=True):
    return {"at": at(t), "key": key, "race_id": key.split("|")[1], "strategy": f"{S}_STRAT", "kind": "refused",
            "reason": reason, "live": live}


def ipat(root, *rows, partial=""):
    with open(root / "data" / "ipat" / f"ledger_{YMD}.jsonl", "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.write(partial)


def arm(root, day=DAY, cap=3000):
    mk(root, f"data/ipat/armed_{day.replace('-', '')}.json", json.dumps({"date": day, "day_cap": cap, "at": f"{S}_AT"}))


def nbet(mode="manual", nums=(3, 5), amount=500, typ="UMAREN", rid=NRID, post=POST, route="spat4"):
    return guard.Bet(YMD, rid, typ, nums, amount, route, mode, post)


def nintent(root, bet, t, live=False):
    return guard.write_intent(root, bet, now=t, live=live, receipt=f"{S}_RCPT", balance=876543, note=f"{S}_NOTE")


def nresult(root, row, status, t, **kw):
    return guard.write_result(root, row["id"], status, now=t, receipt=f"{S}_RCPT2", payout=765432, **kw)


def run(root, now, mem):
    return {(e.cond, e.target): e for e in bets.check(root, now, {}, mem)}


def once_events(got):
    return {k: e for k, e in got.items() if e.bad is None}


def utime(p, t):
    os.utime(p, (ops.epoch(t), ops.epoch(t)))


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


# ---- 中央 -----------------------------------------------------------------------------------------
def test_p1_unknown_and_stop_are_one_message(root):
    k = ikey()
    ipat(root, intent(T, k), result(T, k, "unknown"))
    mk(root, "data/ipat/STOP", json.dumps({"at": "x", "reason": f"unknown {k} rc=1 {S}_STOPREASON"}))
    mem = {}
    got = run(root, T + timedelta(seconds=5), mem)
    e = got[("P1", "ipat:stop")]
    assert e.bad is True and e.level == "critical" and e.night_sound is True
    assert "東京 11R 単勝 5 100円" in e.text and S not in e.text and "rc" not in e.text
    assert not [x for x in got if x[1].startswith("ipat:unknown")]  # 2 つは 1 通に
    got = run(root, T + timedelta(seconds=35), mem)
    assert got[("P1", "ipat:stop")].bad is True and not once_events(got)
    (root / "data" / "ipat" / "STOP").unlink()
    e = run(root, T + timedelta(seconds=65), mem)[("P1", "ipat:stop")]
    assert e.bad is False and "消えました" in e.recover_text


def test_p1_unknown_without_stop_is_separate_once(root):
    k = ikey(nums="07")
    ipat(root, intent(T, k, amount=300), result(T, k, "unknown"))
    mem = {}
    got = run(root, T, mem)
    e = got[("P1", f"ipat:unknown:{bets._hid(k, True)}")]
    assert e.level == "critical" and e.night_sound and "東京 11R 単勝 7 300円" in e.text
    assert not once_events(run(root, T + timedelta(seconds=30), mem))


def test_p1_hourly_reminder_only_on_live_day(root):
    mk(root, "data/ipat/STOP", "{}")
    mem = {}
    run(root, datetime(2026, 11, 7, 8, 0), mem)
    assert ("P1", "ipat:remind:2026110709") not in run(root, datetime(2026, 11, 7, 9, 5), mem)  # arm が無い
    arm(root)
    got = run(root, datetime(2026, 11, 7, 9, 6), mem)
    assert got[("P1", "ipat:remind:2026110709")].night_sound is True
    assert not once_events(run(root, datetime(2026, 11, 7, 9, 40), mem))
    assert ("P1", "ipat:remind:2026110710") in run(root, datetime(2026, 11, 7, 10, 1), mem)
    assert not once_events(run(root, datetime(2026, 11, 7, 21, 0), mem))  # 20 時台まで
    mem2 = {}
    run(root, datetime(2026, 11, 7, 9, 0), mem2)  # 初めて見てから 50 分は足さない
    assert not once_events(run(root, datetime(2026, 11, 7, 9, 30), mem2))
    assert ("P1", "ipat:remind:2026110709") in run(root, datetime(2026, 11, 7, 9, 55), mem2)


def test_p2_no_result_after_120s_unless_lock_is_busy(root, procs):
    k = ikey()
    ipat(root, intent(T, k), intent(T, ikey(nums="09"), live=False))  # 試し(dry)の行は数えない
    mem = {}
    assert not once_events(run(root, T + timedelta(seconds=60), mem))
    lock = mk(root, "data/ipat/ipat.lock", f"ipat 4321 {at(T)}")
    utime(lock, T + timedelta(seconds=150))
    assert not once_events(run(root, T + timedelta(seconds=180), mem))  # lock が新しい = 送っている途中
    utime(lock, T - timedelta(minutes=30))
    procs.add(4321)
    assert not once_events(run(root, T + timedelta(seconds=200), mem))  # 古いが PID が動いている
    procs.clear()
    got = once_events(run(root, T + timedelta(seconds=230), mem))
    e = got[("P2", f"ipat:noresult:{bets._hid(k, True)}")]
    assert e.level == "critical" and e.night_sound and "東京 11R 単勝 5 100円" in e.text and len(got) == 1
    lock.unlink()
    assert not once_events(run(root, T + timedelta(seconds=260), mem))  # 1 回だけ


def test_p3_arm_made_changed_invalid_removed_and_eve(root):
    mem = {}
    assert not once_events(run(root, T, mem))
    arm(root, cap=3000)
    (e,) = once_events(run(root, T + timedelta(minutes=1), mem)).values()
    assert e.cond == "P3" and e.level == "info" and "できました" in e.text and "3,000 円" in e.text and S not in e.text
    arm(root, cap=5000)
    (e,) = once_events(run(root, T + timedelta(minutes=2), mem)).values()
    assert "変わりました" in e.text and "5,000 円" in e.text
    arm(root, cap=30001)
    (e,) = once_events(run(root, T + timedelta(minutes=3), mem)).values()
    assert "無効" in e.text
    arm(root, cap=5000)
    run(root, T + timedelta(minutes=4), mem)
    (root / "data" / "ipat" / f"armed_{YMD}.json").unlink()
    (e,) = once_events(run(root, T + timedelta(minutes=5), mem)).values()
    assert "消えました" in e.text
    assert not once_events(run(root, T + timedelta(minutes=6), mem))
    arm(root, day="2026-11-08", cap=2000)
    (e,) = once_events(run(root, datetime(2026, 11, 7, 21, 5), mem)).values()
    assert e.target == "ipat:eve:20261108" and "明日" in e.text and "2,000 円" in e.text
    assert not once_events(run(root, datetime(2026, 11, 7, 21, 30), mem))
    (e,) = once_events(run(root, datetime(2026, 11, 8, 0, 1), mem)).values()  # 日が替わって最初の回
    assert "今日は" in e.text and e.target.startswith("ipat:arm:20261108:")


def test_p4_ok_one_message_per_race_with_spent_and_cap(root):
    arm(root, cap=3000)
    k1, k2, k3 = ikey(nums="01"), ikey(nums="02"), ikey(rid=RID2, typ="UMATAN", nums="11-06")
    ipat(root, intent(T, k1, amount=100), result(T, k1, "ok"), intent(T, k2, amount=200), result(T, k2, "ok"),
         intent(T, k3, amount=300), result(T, k3, "ok"))
    mem = {}
    got = {k: e for k, e in once_events(run(root, T, mem)).items() if k[0] == "P4"}
    assert len(got) == 2
    a = got[("P4", f"ipat:ok:{YMD}:{RID}")]
    assert "東京 11R 単勝 1 100円 ほか 1 点" in a.text and "今日の使用 600 円 / 上限 3,000 円" in a.text
    assert "東京 12R 馬単 11→6 300円" in got[("P4", f"ipat:ok:{YMD}:{RID2}")].text
    assert not [k for k in once_events(run(root, T + timedelta(seconds=30), mem)) if k[0] == "P4"]  # 同じ分は 1 通
    k4 = ikey(nums="03")
    ipat(root, intent(T, k4), result(T, k4, "ok"))  # 同じレースの分が後の回に来た(SPAT4 は 1 点ずつ数十秒かかる)
    (e,) = [e for k, e in once_events(run(root, T + timedelta(seconds=60), mem)).items() if k[0] == "P4"]
    assert "同じレースでもう 1 点" in e.text and "東京 11R 単勝 3 100円" in e.text and "今日の使用 700 円" in e.text
    assert not [k for k in once_events(run(root, T + timedelta(seconds=90), mem)) if k[0] == "P4"]  # 新しい分が無ければ足さない


def test_lock_pid_reused_by_a_later_process_is_stale(root, monkeypatch):
    """押した後に落ちて lock が残り、再起動の後に同じ PID を別のプロセスが使っても、P2・P7 を隠さない。"""
    k = ikey()
    ipat(root, intent(T, k))  # 本番の intent に結果が無い
    lock = mk(root, "data/ipat/ipat.lock", f"ipat 4321 {at(T)}")
    utime(lock, T - timedelta(minutes=30))
    later = ops.epoch(T - timedelta(minutes=5))  # lock より後に起動した同じ番号のプロセス
    monkeypatch.setattr(bets, "proc_info", lambda pid: (True, later))
    got = run(root, T + timedelta(minutes=3), {})
    assert got[("P7", "ipat:lock")].bad is True and ("P2", f"ipat:noresult:{bets._hid(k, True)}") in got
    earlier = ops.epoch(T - timedelta(minutes=40))  # lock を書いた本人(lock より前に起動)はまだ動いている
    monkeypatch.setattr(bets, "proc_info", lambda pid: (True, earlier))
    got = run(root, T + timedelta(minutes=3), {})
    assert got[("P7", "ipat:lock")].bad is False and not [k for k in got if k[0] == "P2"]
    monkeypatch.setattr(bets, "proc_info", lambda pid: (True, None))  # 起動の時刻が分からなければ今のまま busy
    assert run(root, T + timedelta(minutes=3), {})[("P7", "ipat:lock")].bad is False


def test_p5_levels_by_reason_and_no_details(root):
    arm(root)
    ipat(root, refused(T, ikey(nums="01"), "after_deadline"), refused(T, ikey(nums="02"), "after_deadline"),
         refused(T, ikey(nums="03"), "duplicate"), refused(T, ikey(nums="04"), "duplicate"),
         refused(T, ikey(nums="05"), "secrets_missing:IPAT_PIN,IPAT_PARS"),
         refused(T, ikey(nums="06"), f"bad_bet:{S}_DETAIL"), refused(T, ikey(nums="07"), f"weird_new_reason:{S}"))
    got = {k[1].split(":")[-1]: e for k, e in once_events(run(root, T, {})).items() if k[0] == "P5"}
    assert got["after_deadline"].level == "warning" and "締切に間に合わない" in got["after_deadline"].text
    assert got["duplicate"].level == "info" and "2 件" in got["duplicate"].text
    sm = got["secrets_missing"]
    assert sm.level == "critical" and sm.night_sound is True and "IPAT" not in sm.text
    assert got["bad_bet"].level == "info" and got["weird_new_reason"].level == "warning"
    assert "そのほかの理由" in got["weird_new_reason"].text
    for e in got.values():
        assert S not in e.text
    root2 = root.parent / "root2"
    (root2 / "data" / "ipat").mkdir(parents=True)
    ipat(root2, refused(T, ikey(), "after_deadline", live=False))
    (e,) = [e for k, e in once_events(run(root2, T, {})).items() if k[0] == "P5"]
    assert e.level == "info"  # 本番でない日の断りは件数だけ


def test_p6_eighty_percent_once(root):
    arm(root, cap=1000)
    ipat(root, intent(T, ikey(nums="01"), amount=500), result(T, ikey(nums="01"), "ok"),
         intent(T, ikey(nums="02"), amount=200), result(T, ikey(nums="02"), "unknown"),
         intent(T, ikey(nums="03"), amount=900, live=False))
    mem = {}
    assert not [k for k in run(root, T, mem) if k[0] == "P6"]  # 700 円(試しの行は数えない)
    ipat(root, intent(T, ikey(nums="04"), amount=100))
    (e,) = [e for k, e in run(root, T, mem).items() if k[0] == "P6"]
    assert "800 円 / 1,000 円" in e.text
    assert not [k for k in run(root, T, mem) if k[0] == "P6"]


def test_p7_stale_lock(root, procs):
    lock = mk(root, "data/ipat/ipat.lock", "ipat 5555 x")
    utime(lock, T - timedelta(minutes=11))
    e = run(root, T, {})[("P7", "ipat:lock")]
    assert e.bad is True and e.level == "info" and "lock" in e.text
    arm(root)
    assert run(root, T, {})[("P7", "ipat:lock")].level == "warning"  # 本番の日
    procs.add(5555)
    assert run(root, T, {})[("P7", "ipat:lock")].bad is False
    procs.clear()
    utime(lock, T - timedelta(minutes=5))
    assert run(root, T, {})[("P7", "ipat:lock")].bad is False


def test_partial_last_line_waits(root):
    k = ikey()
    ipat(root, intent(T, k), partial=json.dumps(result(T, k, "unknown"))[:40])
    mem = {}
    assert not once_events(run(root, T, mem))
    rest = json.dumps(result(T, k, "unknown"))[40:] + "\n"
    with open(root / "data" / "ipat" / f"ledger_{YMD}.jsonl", "a", encoding="utf-8") as f:
        f.write(rest)
    assert [k for k in once_events(run(root, T, mem)) if k[0] == "P1"]


# ---- 地方 -----------------------------------------------------------------------------------------
def test_m1_m2_manual_deadline(root):
    a = nintent(root, nbet(), datetime(2026, 11, 7, 19, 0))
    b = nintent(root, nbet(nums=(1, 2)), datetime(2026, 11, 7, 20, 8))  # 締切 10 分前を過ぎてから入れた
    c = nintent(root, nbet(nums=(7, 8)), datetime(2026, 11, 7, 19, 0))
    nresult(root, c, "done", datetime(2026, 11, 7, 19, 30))
    mem = {}
    assert not once_events(run(root, datetime(2026, 11, 7, 20, 3), mem))
    got = once_events(run(root, datetime(2026, 11, 7, 20, 5), mem))
    assert list(got) == [("M1", f"nar:m1:{a['id']}")]
    e = got[("M1", f"nar:m1:{a['id']}")]
    assert e.level == "warning" and "大井 11R 馬連 3-5 500円 締切 20:14(SPAT4)" in e.text and a["id"] not in e.text
    assert not once_events(run(root, datetime(2026, 11, 7, 20, 9), mem))
    got = once_events(run(root, datetime(2026, 11, 7, 20, 14), mem))
    assert set(got) == {("M2", f"nar:m2:{a['id']}"), ("M2", f"nar:m2:{b['id']}")}
    assert all(e.level == "info" for e in got.values())
    assert not once_events(run(root, datetime(2026, 11, 7, 20, 30), mem))


def test_nar_spat4_stop_unknown_ok_refused(root):
    mk(root, f"data/nar_bet/armed_spat4_{YMD}.json", json.dumps({"date": YMD, "day_cap": 3000}))
    t = datetime(2026, 11, 7, 19, 0)
    u = nintent(root, nbet(mode="spat4"), t, live=True)
    nresult(root, u, "unknown", t)
    guard.make_stop(root, f"{S}_STOP")
    ok = nintent(root, nbet(mode="spat4", nums=(1, 2), typ="WIDE", amount=1000), t, live=True)
    nresult(root, ok, "ok", t)
    rf = nintent(root, nbet(mode="spat4", nums=(4,), typ="TANSYO", amount=100), t, live=True)
    nresult(root, rf, "refused", t, reason=f"over_day_cap:{S}")
    mem = {}
    got = run(root, t + timedelta(seconds=10), mem)
    st = got[("P1", "nar:stop")]
    assert st.bad and st.night_sound and "大井 11R 馬連 3-5 500円" in st.text
    p4 = got[("P4", f"nar:ok:{YMD}:{NRID}")]
    assert "地方の自動投票(SPAT4)を受け付けました: 大井 11R ワイド 1-2 1,000円" in p4.text
    assert "今日の使用 1,600 円 / 上限 3,000 円" in p4.text  # 不明・断った分も intent の額は数える(地方の守りと同じ)
    p5 = got[("P5", f"nar:refused:{YMD}:over_day_cap")]
    assert p5.level == "warning" and "1 日の上限を超える" in p5.text and "大井 11R 単勝 4 100円" in p5.text
    assert not [k for k in got if k[0] == "P2"]
    for e in got.values():
        assert S not in e.text and "876543" not in e.text and "765432" not in e.text


def test_spat4_closed_gate_on_live_day_is_urgent(root):
    t = datetime(2026, 11, 7, 19, 0)
    d = nintent(root, nbet(mode="spat4"), t)
    nresult(root, d, "dry", t, reason=f"gate:cred,verified,{S}")
    assert not [k for k in run(root, t, {}) if k[0] == "P5"]  # arm の無い日の試しは知らせない
    mk(root, f"data/nar_bet/armed_spat4_{YMD}.json", json.dumps({"date": YMD, "day_cap": 3000}))
    (e,) = [e for k, e in run(root, t, {}).items() if k[0] == "P5"]
    assert e.level == "critical" and e.night_sound and "本番の門が閉じている" in e.text and "大井 11R 馬連 3-5 500円" in e.text
    assert S not in e.text and "verified" not in e.text


def test_nar_spent_counts_planned_not_skip(root):
    mk(root, f"data/nar_bet/armed_spat4_{YMD}.json", json.dumps({"date": YMD, "day_cap": 1000}))
    t = datetime(2026, 11, 7, 12, 0)
    nintent(root, nbet(nums=(1, 2)), t)  # 手買いの未記録(数える)
    nresult(root, nintent(root, nbet(nums=(1, 3), amount=300), t), "skip", t, stop_on_fail=False)
    nresult(root, nintent(root, nbet(nums=(1, 4), amount=200), t), "done", t, stop_on_fail=False)
    mem = {}
    assert not [k for k in run(root, t, mem) if k[0] == "P6"]  # 700 円
    nintent(root, nbet(nums=(1, 5), amount=100), t)
    (e,) = [e for k, e in run(root, t, mem).items() if k[0] == "P6"]
    assert "地方の投票" in e.text and "800 円 / 1,000 円" in e.text


def test_spat4_arm_and_central_arm_are_separate(root):
    arm(root)  # 中央だけ
    got = once_events(run(root, T, {}))
    assert [k for k in got if k[1].startswith("ipat:arm")] and not [k for k in got if k[1].startswith("nar:arm")]
    root2 = root.parent / "r2"
    mk(root2, f"data/nar_bet/armed_spat4_{YMD}.json", json.dumps({"date": YMD, "day_cap": 2000}))
    got = once_events(run(root2, T, {}))
    (e,) = [e for k, e in got.items() if k[1].startswith("nar:arm")]
    assert "今日は地方の自動投票(SPAT4)の本番の日です(1 日 2,000 円まで)" in e.text
    assert not [k for k in got if k[1].startswith("ipat:arm")]
    for date_, cap in (("20261108", 2000), ("2026-11-07", 2000), (YMD, 30001), (YMD, 99), (YMD, 3050), (YMD, "3000")):
        mk(root2, f"data/nar_bet/armed_spat4_{YMD}.json", json.dumps({"date": date_, "day_cap": cap}))
        assert bets.spat4_armed_cap(root2, YMD, 30000) is None
    mk(root2, f"data/nar_bet/armed_spat4_{YMD}.json", "{broken")
    assert bets.spat4_armed_cap(root2, YMD, 30000) is None


# ---- 全体 -----------------------------------------------------------------------------------------
def rich(root):
    arm(root, cap=1000)
    k1, k2, k3 = ikey(nums="01"), ikey(nums="02"), ikey(rid=RID2)
    ipat(root, intent(T, k1, amount=500), result(T, k1, "ok"), intent(T, k2, amount=400), result(T, k2, "unknown"),
         intent(T, k3, amount=100), refused(T, ikey(nums="08"), f"secrets_missing:{S}_ENV"),
         refused(T, ikey(nums="09"), "after_deadline"))
    mk(root, "data/ipat/STOP", json.dumps({"reason": f"{S}_STOPREASON"}))
    lock = mk(root, "data/ipat/ipat.lock", f"ipat 7777 {S}")
    utime(lock, T - timedelta(hours=1))
    mk(root, f"data/nar_bet/armed_spat4_{YMD}.json", json.dumps({"date": YMD, "day_cap": 1000, "note": f"{S}_ARM"}))
    t = datetime(2026, 11, 7, 9, 0)
    nintent(root, nbet(), t)
    s4 = nintent(root, nbet(mode="spat4", nums=(9, 10), amount=300), t, live=True)
    nresult(root, s4, "unknown", t)
    nintent(root, nbet(mode="spat4", nums=(11, 12), amount=200), t, live=True)  # 結果なし
    guard.make_stop(root, f"{S}_NARSTOP")
    nlock = mk(root, "data/nar_bet/nar_bet.lock", f"nar_bet 8888 {S}")
    utime(nlock, T - timedelta(hours=1))


def test_allowlist_no_outside_fields_in_texts_or_mem(root):
    rich(root)
    mem, texts_, conds = {}, [], set()
    for now in (T, T + timedelta(minutes=5), datetime(2026, 11, 7, 20, 10), datetime(2026, 11, 7, 21, 10),
                datetime(2026, 11, 7, 21, 40)):
        for e in bets.check(root, now, {}, mem):
            assert isinstance(e, state.Event) and e.level in ("critical", "warning", "info", "debug")
            texts_ += [e.text, e.recover_text or ""]
            if e.bad is not False:
                conds.add(e.cond)
    blob = "\n".join(texts_)
    dump = json.dumps(mem, ensure_ascii=False)
    for bad in (S, "987654", "876543", "765432", "TOKYO", "NORMAL", "IPAT_", "line", "note", "receipt", "http", "\\",
                ".json", "data", "STOP"):
        assert bad not in blob, bad
    assert not re.search(r"\S/\S", blob)  # パスの形が無い(「600 円 / 上限」の区切りは可)
    assert {"P1", "P2", "P3", "P4", "P5", "P6", "P7", "M1", "M2"} <= {t for t in conds}
    assert S not in dump and "987654" not in dump
    for side in ("ipat", "nar"):
        for r in mem[side]["rows"]:
            assert set(r) <= set(bets.ALLOWED)
    for t in texts_:
        assert t.count("\n") <= 3
    assert "errors" not in mem


def test_never_writes_and_only_reads(root, monkeypatch):
    rich(root)
    before = snapshot(root)
    modes = []
    real_open, real_io = builtins.open, io.open

    def bopen(file, mode="r", *a, **k):
        modes.append(mode)
        return real_open(file, mode, *a, **k)

    def iopen(file, mode="r", *a, **k):
        modes.append(mode)
        return real_io(file, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", bopen)
    monkeypatch.setattr(io, "open", iopen)
    mem = {}
    for i in range(6):
        bets.check(root, T + timedelta(minutes=7 * i), {}, mem)
    monkeypatch.undo()
    assert snapshot(root) == before  # data/ipat・data/nar_bet に 1 バイトも書かない(作らない・消さない)
    assert all(m in ("r", "rb") for m in modes)


@pytest.mark.skipif(os.name != "nt", reason="Windows の共有の形")
def test_writers_do_not_fail_while_watch_reads(root):
    with guard.locked(root) as lk:
        f = ops.open_shared(lk)  # 見張りが lock を読んでいる間に
    assert not lk.exists()  # 書き手の片づけ(削除)は落ちない
    f.close()
    arm(root)
    p = root / "data" / "ipat" / f"armed_{YMD}.json"
    with ops.open_shared(p):
        p.unlink()  # disarm
    assert not p.exists()


def test_one_side_failing_does_not_stop_the_other(root, monkeypatch):
    def boom(*a):
        raise ValueError(f"{S} C:\\x")

    monkeypatch.setattr(bets, "_ipat", boom)
    guard.make_stop(root, "x")
    mem = {}
    got = run(root, T, mem)
    assert got[("P1", "nar:stop")].bad is True and mem["errors"] == {"ipat": "ValueError"}


def test_purchase_urgent_sounds_at_night_with_state(root):
    k = ikey()
    ipat(root, intent(T, k), result(T, k, "unknown"))
    night = datetime(2026, 11, 7, 2, 0)
    out, _ = state.apply(bets.check(root, night, {}, {}), state.fresh(), night, {"quiet": ["23:30", "06:30"]})
    (m,) = [m for m in out if "買えたか分からない" in m.text]
    assert m.level == "critical" and m.silent is False  # 購入の至急は夜も音あり


# ---- P8 phase218 の送り手の見守り(計画・状態は件数だけ読む)--------------------------------------------
def test_p8_plan_without_arm_no_post_and_stale_runner(root):
    mem = {}
    plan = [json.dumps({"id": "a1", "at": at(T), "race_id": RID, "bet_type": "TANSYO", "numbers": [5], "amount": 100}),
            json.dumps({"id": "a2", "at": at(T), "race_id": RID2, "bet_type": "TANSYO", "numbers": [6], "amount": 100}),
            json.dumps({"kind": "drop", "id": "a2"}), "{broken"]
    mk(root, f"data/ipat/plan_{YMD}.jsonl", "\n".join(plan) + "\n")

    def run(t):
        return {(e.cond, e.target): e for e in bets.check(root, t, {}, mem)}

    assert ("P8", f"ipat:p8:noarm:{YMD}") not in run(datetime(2026, 11, 7, 9, 0))  # 09:30 の前
    e = run(datetime(2026, 11, 7, 9, 30))[("P8", f"ipat:p8:noarm:{YMD}")]
    assert e.level == "warning" and "計画が 1 件" in e.text and "印が無い" in e.text  # drop と壊れた行は数えない
    assert ("P8", f"ipat:p8:noarm:{YMD}") not in run(datetime(2026, 11, 7, 9, 35))  # 1 日 1 回
    st = {"at": at(datetime(2026, 11, 7, 9, 30)), "day": "2026-11-07", "plan": 1, "pending": 1, "no_post": 1, "done": False,
          "note": f"{S}_STATUS"}
    mk(root, f"data/ipat/auto_{YMD}.json", json.dumps(st))
    got = run(datetime(2026, 11, 7, 10, 0))
    assert "1 件は発走時刻が分からず" in got[("P8", f"ipat:p8:nopost:{YMD}")].text
    stale = got[("P8", "ipat:p8:stale")]
    assert stale.bad is True and stale.level == "warning" and "5 分以上" in stale.text and S not in stale.text
    mk(root, f"data/ipat/auto_{YMD}.json", json.dumps({**st, "at": at(datetime(2026, 11, 7, 10, 0))}))
    assert run(datetime(2026, 11, 7, 10, 2))[("P8", "ipat:p8:stale")].bad is False
    mk(root, f"data/ipat/auto_{YMD}.json", json.dumps({**st, "done": True}))
    assert run(datetime(2026, 11, 7, 11, 0))[("P8", "ipat:p8:stale")].bad is False  # 終わった日は見ない
    arm(root, cap=1000)
    mem2 = {}
    assert ("P8", f"ipat:p8:noarm:{YMD}") not in {(e.cond, e.target) for e in bets.check(root, datetime(2026, 11, 7, 9, 30), {}, mem2)}
