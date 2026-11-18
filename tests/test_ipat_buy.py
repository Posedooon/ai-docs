"""phase186 自動購入。ipatgo.exe・tasklist・時計は差し替え(本物の IPAT には触らない)。"""
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
import ipat_buy as m  # noqa: E402

DAY = "2026-11-08"
POST = datetime(2026, 11, 8, 10, 5, tzinfo=m.JST)
RID = "202605050601"  # 東京 1R
SECRET = {"IPAT_INET_ID": "Zq7INETx", "IPAT_SUBSCRIBER": "51234987", "IPAT_PIN": "8642", "IPAT_PARS": "9753"}
CFG = dict(m.DEFAULTS)


@pytest.fixture
def env(tmp_path, monkeypatch):
    d = tmp_path / "ipat"
    monkeypatch.setattr(m, "DIR", d)
    monkeypatch.setattr(m, "STOP", d / "STOP")
    monkeypatch.setattr(m, "LOCK", d / "ipat.lock")
    monkeypatch.setattr(m.jra_live, "post_times", lambda day: {RID: POST.isoformat()})
    exe = tmp_path / "ipatgo" / "ipatgo.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    return {**SECRET, "IPATGO_EXE": str(exe)}


def bet(**kw):
    base = dict(race_date=DAY, race_id=RID, bet_type="TANSYO", numbers=(5,), amount=100)
    return m.Bet(**{**base, **kw})


def fake_run(rc=0, raise_=None):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[0] == "tasklist":
            return SimpleNamespace(returncode=0, stdout="")
        if raise_:
            raise raise_(cmd)
        return SimpleNamespace(returncode=rc, stdout="", stderr="")
    run.calls = calls
    return run


def at(sec_before_post):
    return lambda: POST - timedelta(seconds=sec_before_post)


def arm(cap=3000):
    m.DIR.mkdir(parents=True, exist_ok=True)
    m.arm_path(DAY).write_text(json.dumps({"date": DAY, "day_cap": cap}), encoding="utf-8")


def ledger_text():
    p = m.ledger_path(DAY)
    return p.read_text(encoding="utf-8") if p.exists() else ""


def assert_no_secret(*texts):
    for t in texts:
        for v in SECRET.values():
            assert v not in t


def test_lines_match_manual():
    # 説明書の例: 20230330,HANSHIN,1,TANSYO,NORMAL,,03,100(金額は円)
    assert m.to_line(m.Bet("2023-03-30", "202309010101", "TANSYO", (3,), 100)) == "20230330,HANSHIN,1,TANSYO,NORMAL,,03,100"
    assert m.to_line(bet(bet_type="UMATAN", numbers=(11, 6), amount=200)) == "20261108,TOKYO,1,UMATAN,NORMAL,,11-06,200"
    assert m.to_line(bet(bet_type="UMAREN", numbers=(6, 3))) == "20261108,TOKYO,1,UMAREN,NORMAL,,03-06,100"
    assert m.to_line(bet(bet_type="SANRENPUKU", numbers=(17, 2, 11))) == "20261108,TOKYO,1,SANRENPUKU,NORMAL,,02-11-17,100"
    assert m.to_line(bet(bet_type="SANRENTAN", numbers=(7, 1, 2))) == "20261108,TOKYO,1,SANRENTAN,NORMAL,,07-01-02,100"
    assert m.to_line(bet(bet_type="WAKUREN", numbers=(3, 3))) == "20261108,TOKYO,1,WAKUREN,NORMAL,,03-03,100"
    assert m.to_line(bet(race_id="202609050612", numbers=(18,), amount=1200)) == "20261108,HANSHIN,12,TANSYO,NORMAL,,18,1200"
    for bad in (dict(amount=150), dict(amount=0), dict(numbers=(19,)), dict(numbers=(1, 2)), dict(bet_type="WIN5"),
                dict(bet_type="UMAREN", numbers=(4, 4)), dict(bet_type="WAKUREN", numbers=(9, 1)), dict(race_id="202630050601"),
                dict(race_id="202505050601")):
        with pytest.raises(m.BetError):
            m.to_line(bet(**bad))


def test_dry_by_default_never_calls(env):
    run = fake_run()
    out = m.place([bet()], now=at(300), run=run, env=env, cfg=CFG)
    assert out[0]["status"] == "dry" and run.calls == []
    rows = m.read_ledger(DAY)
    assert [r["kind"] for r in rows] == ["intent", "result"] and rows[0]["live"] is False
    assert rows[0]["line"] == "20261108,TOKYO,1,TANSYO,NORMAL,,05,100" and rows[0]["sec_to_deadline"] == 240.0


def test_armed_sends_once_and_hides_secrets(env, capsys):
    arm()
    run = fake_run()
    out = m.place([bet()], now=at(300), run=run, env=env, cfg=CFG)
    assert out[0]["status"] == "ok"
    cmd = run.calls[0]
    assert cmd[1:6] == ["data", SECRET["IPAT_INET_ID"], SECRET["IPAT_SUBSCRIBER"], SECRET["IPAT_PIN"], SECRET["IPAT_PARS"]]
    assert cmd[6] == "20261108,TOKYO,1,TANSYO,NORMAL,,05,100"
    assert_no_secret(ledger_text(), json.dumps(out), capsys.readouterr().out, repr(m.Secrets(env)), str(m.Secrets(env)))
    assert not m.LOCK.exists()


def test_stop_and_lock_and_missing(env):
    arm()
    run = fake_run()
    m.DIR.mkdir(parents=True, exist_ok=True)
    m.STOP.write_text("x")
    assert m.place([bet()], now=at(300), run=run, env=env, cfg=CFG)[0]["reason"] == "stop"
    m.STOP.unlink()
    m.LOCK.write_text("x")
    assert m.place([bet()], now=at(300), run=run, env=env, cfg=CFG)[0]["reason"] == "lock"
    m.LOCK.unlink()
    no_pin = {k: v for k, v in env.items() if k != "IPAT_PIN"}
    assert m.place([bet()], now=at(300), run=run, env=no_pin, cfg=CFG)[0]["reason"] == "secrets_missing:IPAT_PIN"
    assert m.place([bet(numbers=(6,))], now=at(300), run=run, env={**env, "IPATGO_EXE": str(m.DIR / "none.exe")},
                   cfg=CFG)[0]["reason"] == "exe_missing"
    assert run.calls == []


def test_deadline_today_and_post(env, monkeypatch):
    run = fake_run()
    assert m.place([bet()], now=at(61), run=run, env=env, cfg=CFG)[0]["reason"] == "after_deadline"  # 締切 60 秒 + 余裕 2 秒
    assert m.place([bet()], now=at(62), run=run, env=env, cfg=CFG)[0]["status"] == "dry"
    assert m.place([bet(numbers=(6,))], now=lambda: POST - timedelta(days=1), run=run, env=env, cfg=CFG)[0]["reason"] == "not_today"
    monkeypatch.setattr(m.jra_live, "post_times", lambda day: {})
    assert m.place([bet(numbers=(7,))], now=at(300), run=run, env=env, cfg=CFG)[0]["reason"] == "no_post_time"
    assert m.place([bet(numbers=(7,), post="2026-11-08T10:05:00")], now=at(300), run=run, env=env, cfg=CFG)[0]["status"] == "dry"


def test_caps_count_unknown_as_spent(env):
    arm(cap=1000)
    cfg = {**CFG, "race_max": 600, "bet_max": 500}
    run = fake_run()
    assert m.place([bet(amount=600)], now=at(300), run=run, env=env, cfg=cfg)[0]["reason"] == "over_bet_cap"
    out = m.place([bet(numbers=(n,), amount=200) for n in (1, 2, 3, 4)], now=at(300), run=run, env=env, cfg=cfg, sleep=lambda s: None)
    assert [r.get("status") or r["reason"] for r in out] == ["ok", "ok", "ok", "over_race_cap"]
    # 結果の行が無い intent(落ちた等)も使ったとみなす
    m.append(DAY, {"kind": "intent", "live": True, "key": "x", "race_id": "202605050602", "amount": 400})
    out = m.place([bet(race_id="202605050602", numbers=(1,), amount=100, post=POST.isoformat())], now=at(300), run=run, env=env, cfg=cfg)
    assert out[0]["reason"] == "over_day_cap"  # 600 + 400 + 100 > 1000
    assert m.armed_cap(DAY, {**CFG, "day_max": 500}) is None  # 天井を超える arm は無効(買わない)


def test_unknown_does_not_stop_and_never_resends(env):
    # phase243: 買えたか分からなくても止めない。その鍵は送り直さず上限に数え、次の買い目は 1 秒あけて送る
    arm()
    run = fake_run(rc=3)
    slept = []
    out = m.place([bet(), bet(numbers=(6,))], now=at(300), run=run, env=env, cfg=CFG, sleep=slept.append)
    assert [r["status"] for r in out] == ["unknown", "unknown"] and out[0]["ipatgo_left"] is False
    assert not m.STOP.exists() and slept == [1.0]
    again = m.place([bet()], now=at(200), run=fake_run(), env=env, cfg=CFG)
    assert again[0]["reason"] == "duplicate"
    assert len([c for c in run.calls if c[0] != "tasklist"]) == 2
    rows = m.read_ledger(DAY)
    assert m.spent(rows, True) == 200 and m.live_results(rows) == {"ok": 0, "unknown": 2, "unknown_by": {"rc=3": 2}}


def test_gap_is_kept_across_calls_and_waits_for_left_ipatgo(env):
    # phase243 レビュー 1: 1 点ずつ別の place で送っても、前の ipatgo.exe が終わってから 1 秒あける。残っていれば重ねない
    arm()
    t = {"now": POST - timedelta(seconds=300)}
    slept = []

    def sleep(x):
        slept.append(x)
        t["now"] += timedelta(seconds=x)

    def now():
        return t["now"]
    run = fake_run()
    assert m.place([bet()], now=now, run=run, env=env, cfg=CFG, sleep=sleep)[0]["status"] == "ok" and slept == []
    t["now"] += timedelta(seconds=0.4)
    assert m.place([bet(numbers=(6,))], now=now, run=run, env=env, cfg=CFG, sleep=sleep)[0]["status"] == "ok"
    assert slept == [pytest.approx(0.6)]
    t["now"] += timedelta(seconds=5)
    assert m.place([bet(numbers=(7,))], now=now, run=run, env=env, cfg=CFG, sleep=sleep)[0]["status"] == "ok"
    assert len(slept) == 1  # 1 秒より前に終わっていれば待たない
    # 前の呼び出しで ipatgo.exe が残り、今も動いている → 台帳に書かず lock で返す(送り手は後でもう一度)
    m.note_last_call(t["now"] - timedelta(seconds=10), None, True)
    seen = []

    def run_busy(cmd, **kw):
        seen.append(cmd[0])
        if cmd[0] == "tasklist":
            return SimpleNamespace(returncode=0, stdout="ipatgo.exe   4242 Console")
        raise AssertionError("ipatgo を重ねて起こしてはいけない")
    n = len(m.read_ledger(DAY))
    r = m.place([bet(numbers=(8,))], now=now, run=run_busy, env=env, cfg=CFG, sleep=sleep)[0]
    assert (r["kind"], r["reason"]) == ("refused", "lock") and seen == ["tasklist"] and len(m.read_ledger(DAY)) == n
    assert m.place([bet(numbers=(8,))], now=now, run=run, env=env, cfg=CFG, sleep=sleep)[0]["status"] == "ok"  # 残りが消えれば送る
    assert set(json.loads(m.last_call_path().read_text(encoding="utf-8"))) == {"end", "rc", "left"}


def test_query_keeps_gap_and_notes_end(env):
    t = {"now": POST - timedelta(hours=1)}
    slept = []
    run = fake_run()
    assert m.query("stat", [], env=env, run=run, cfg=CFG, now=lambda: t["now"], sleep=slept.append)[0] == 0 and slept == []
    assert m.query("history", [], env=env, run=run, cfg=CFG, now=lambda: t["now"], sleep=slept.append)[0] == 0
    assert slept == [1.0] and json.loads(m.last_call_path().read_text(encoding="utf-8"))["rc"] == 0 and not m.LOCK.exists()


def test_timeout_and_errors_do_not_leak(env, capsys):
    arm()
    run = fake_run(raise_=lambda cmd: subprocess.TimeoutExpired(cmd, 30))
    out = m.place([bet()], now=at(300), run=run, env=env, cfg=CFG)
    assert out[0]["status"] == "unknown" and out[0]["note"] == "timeout" and not m.STOP.exists()
    run2 = fake_run(raise_=lambda cmd: OSError("failed: " + " ".join(cmd)))
    out2 = m.place([bet(numbers=(6,))], now=at(300), run=run2, env=env, cfg=CFG, sleep=lambda s: None)
    assert out2[0]["note"] == "error:OSError"
    assert m.live_results(m.read_ledger(DAY))["unknown_by"] == {"timeout": 1, "error:OSError": 1}
    assert_no_secret(ledger_text(), json.dumps(out + out2), m.last_call_path().read_text(encoding="utf-8"), capsys.readouterr().out)


def test_bad_ledger_refuses(env):
    arm()
    m.DIR.mkdir(parents=True, exist_ok=True)
    m.ledger_path(DAY).write_text("{broken\n", encoding="utf-8")
    run = fake_run()
    assert m.place([bet()], now=at(300), run=run, env=env, cfg=CFG)[0]["reason"] == "ledger_unreadable"
    assert run.calls == []


def test_ask_only_missing():
    asked = []
    got = m.ask_env({"IPAT_INET_ID": "a", "IPAT_PIN": "c"}, prompt=lambda p: asked.append(p) or "v")
    assert asked == ["IPAT_SUBSCRIBER: ", "IPAT_PARS: "] and m.Secrets(got).missing() == []


def test_not_reachable_from_web_or_launcher():
    # 設計 1.1: 閲覧のサーバー(Funnel → 8765)・launcher・予想の経路から ipat_buy を呼べる形にしない。
    # phase218 の送り手 ipat_auto.py だけが呼べる。ipat_auto(計画の読み書き)を呼べるのは phase239 の計画を書く係 plan_up_wide.py だけ。
    # phase242 の送り手 late_drop.py(タスク keiba-late-drop から起きる)は両方を呼ぶ。late_drop を呼べるファイルは無い
    # (phase242 の表の道具 late_drop_table.py は記録の場所の名前を書くだけで、送り手を import しない。下で確かめる)
    # phase244 の期間の印 ipat_period.py は両方を読む。ipat_period を呼べるのは送り手 ipat_auto.py だけ(封)
    # phase307 の朝のまとめの数え notify_counts.py は表の道具 late_drop_table を読むだけで、送り手を import しない(下で確かめる)
    files = list((ROOT / "scripts").rglob("*.py")) + list((ROOT / "src").rglob("*.py"))
    for word, allowed in (("ipat_buy", {"ipat_buy.py", "ipat_auto.py", "late_drop.py", "ipat_period.py"}),
                          ("ipat_auto", {"ipat_auto.py", "plan_up_wide.py", "late_drop.py", "ipat_period.py"}),
                          ("late_drop", {"late_drop.py", "late_drop_table.py", "notify_counts.py"}),
                          ("ipat_period", {"ipat_period.py", "ipat_auto.py"})):
        hits = [p for p in files if p.name not in allowed and word in p.read_text(encoding="utf-8", errors="ignore")]
        assert hits == [], word
    for name in ("late_drop_table.py", "notify_counts.py"):
        src = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert not [x for x in src.splitlines() if x.split()[:2] in (["import", "late_drop"], ["from", "late_drop"])], name
        assert "import_module" not in src and "__import__" not in src, name
