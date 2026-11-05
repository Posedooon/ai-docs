"""phase218 送り手(scripts/ipat_auto.py)。偽の place・偽の時計・tmp の置き場だけ。本物の IPATGO・DPAPI は呼ばない。"""

import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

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
    assert st["done"] and st["dry"] == 1 and set(st) == {"at", "day", "plan", "armed", "live", "sent", "dry", "refused",
                                                          "pending", "no_post", "done", "stopped"}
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
