"""phase212 通知の見張り(scripts/notify/watch.py)。tmp の root・偽の HTTP・差し込みの check だけ(本物の送信はしない)。"""

import json
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import schedule, send, state, watch  # noqa: E402
from notify.state import Event  # noqa: E402

# ダミーの秘密(本物の形にしない。追跡しているファイルの検査に当たらないように分けて書く)
HOOK_U = "https://discord.com/api/web" + "hooks/111/dummyUrgentTok"
HOOK_D = "https://discord.com/api/web" + "hooks/222/dummyDigestTok"
LINE_TO = "U" + "ab" * 16
SECRETS = {"discord_urgent": HOOK_U, "discord_digest": HOOK_D, "line_token": "dummyLineTok+abc/xyz=", "line_to": LINE_TO}
NOON = datetime(2026, 11, 7, 12, 0)


class FakeHTTP:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(SimpleNamespace(url=url.split("?")[0], body=json.loads(body)))
        return 200, {}, b"{}"

    def urls(self):
        return [c.url for c in self.calls]


def fixed(*events):
    def f(root, now, cfg, mem):
        f.calls.append(now)
        return list(events)
    f.calls = []
    return f


def raising(exc):
    def f(root, now, cfg, mem):
        f.calls.append(now)
        raise exc
    f.calls = []
    return f


def checks(**over):
    c = {"ops": fixed(), "bets": fixed(), "schedule": fixed()}
    c.update(over)
    return c


def boom(name, called):
    def f(*a, **k):
        called.append(name)
        raise AssertionError(f"{name} を呼んではいけない")
    return f


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    """本物の DPAPI・cred.load・urllib・待ちを使わない(呼べば記録して落とし、終わりに確かめる)。"""
    called = []
    for obj, name in ((send.cred, "load"), (send.cred, "dpapi"), (send, "urllib_http")):
        monkeypatch.setattr(obj, name, boom(name, called))
    monkeypatch.setattr(send, "_sleep", lambda s: None)
    monkeypatch.setattr(schedule, "_free_gb", lambda d: 100.0)
    yield called
    assert called == []


def enable(root, on=True):
    p = root / "config" / "notify.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg["enabled"] = on
    p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def root(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config" / "notify.json", tmp_path / "config" / "notify.json")
    enable(tmp_path, False)  # 本物の enabled はユーザーが切り替えるので、写しは送らない状態から始める
    return tmp_path


def with_secrets(monkeypatch):
    monkeypatch.setattr(send.cred, "load", lambda root=None: dict(SECRETS))


def files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def urgent(text="自動運用が止まっています。"):
    return Event("N1", "launcher", True, "critical", text, recover_text="自動運用が戻りました。")


# ---- dry と送らない状態 -----------------------------------------------------------------------------
def test_once_dry_writes_nothing_and_never_touches_secrets(root, monkeypatch):
    enable(root)
    sends = []
    monkeypatch.setattr(send, "notify", lambda *a, **k: sends.append(a))
    monkeypatch.setattr(send, "flush_outbox", lambda *a, **k: sends.append(a))
    before = files(root)
    msgs = watch.once(root, NOON, dry=True, checks=checks(ops=fixed(urgent())))
    assert [(m.level, m.text) for m in msgs] == [("critical", "自動運用が止まっています。")]
    assert files(root) == before and sends == []  # 状態・待ち行列・送った記録を書かない
    msgs = watch.once(root, NOON, dry=True, checks=checks(ops=fixed(urgent())))
    assert len(msgs) == 1  # 状態を進めないので、もう一度見ても同じ文が出る


def test_once_while_disabled_is_the_same_as_dry(root):
    msgs = watch.once(root, NOON, checks=checks(ops=fixed(urgent())))
    assert len(msgs) == 1 and files(root) == ["config/notify.json"]


def test_dry_runs_every_module_without_gating(root):
    c = checks()
    for i in range(3):
        watch.once(root, NOON + timedelta(seconds=i), dry=True, checks=c)
    assert [len(c[n].calls) for n in ("ops", "bets", "schedule")] == [3, 3, 3]


# ---- 送る ---------------------------------------------------------------------------------------
def test_once_sends_once_and_saves_state(root, monkeypatch):
    enable(root)
    with_secrets(monkeypatch)
    http = FakeHTTP()
    c = checks(ops=fixed(urgent()))
    msgs = watch.once(root, NOON, http=http, checks=c)
    assert len(msgs) == 1 and http.urls() == [HOOK_U, send.LINE_URL]
    assert (root / "logs" / "notify" / "state.json").exists()
    watch.once(root, NOON + timedelta(minutes=5), http=http, checks=c)
    assert len(http.calls) == 2  # 続く間は送らない
    assert not (root / "data").exists()  # 購入の置き場に書かない
    raw = "".join(p.read_text(encoding="utf-8") for p in (root / "logs").rglob("*") if p.is_file())
    assert "dummyUrgentTok" not in raw and LINE_TO not in raw


def test_intervals_ops_5min_bets_30s_schedule_1min(root, monkeypatch):
    enable(root)
    with_secrets(monkeypatch)
    c = checks()
    for i in range(11):  # 0〜300 秒を 30 秒ごと
        watch.once(root, NOON + timedelta(seconds=30 * i), http=FakeHTTP(), checks=c)
    assert [len(c[n].calls) for n in ("ops", "bets", "schedule")] == [2, 11, 6]


def test_module_exception_is_counted_reported_and_recovered(root, monkeypatch):
    enable(root)
    with_secrets(monkeypatch)
    http = FakeHTTP()
    bad_ops = raising(RuntimeError("https://example.invalid/secret-in-message"))
    c = checks(ops=bad_ops, bets=fixed(Event("P4", "20261107|44|11", None, "info", "受け付けました。")))
    for i in range(3):
        watch.once(root, NOON + timedelta(minutes=5 * i), http=http, checks=c)
    texts = [c_.body["content"] for c_ in http.calls]
    assert texts == ["[WARNING] 見張りの一部(運用の見回り)が 3 回続けて失敗しています。"]
    st = state.load_state(root)
    assert "受け付けました。" in [d["text"] for d in st["digest"]]  # 情報の重さ(P4)は朝のまとめへ
    assert st["errors"]["ops"]["n"] == 3 and st["errors"]["ops"]["type"] == "RuntimeError"
    c["ops"] = fixed()
    watch.once(root, NOON + timedelta(minutes=15), http=http, checks=c)
    assert len(http.calls) == 1  # 直った知らせは情報の重さなので、すぐは送らず朝のまとめへ
    assert "見張りの一部(運用の見回り)が戻りました。" in [d["text"] for d in state.load_state(root)["digest"]]
    assert "ops" not in state.load_state(root)["errors"]
    raw = "".join(p.read_text(encoding="utf-8") for p in (root / "logs").rglob("*") if p.is_file())
    assert "secret-in-message" not in raw


def test_events_of_the_same_shape_are_accepted_and_others_dropped(root):
    look_alike = SimpleNamespace(cond="N2", target="blocked", bad=True, level="urgent", text="全体が止まっています。")
    msgs = watch.once(root, NOON, dry=True, checks=checks(ops=fixed(look_alike, "文字列", None)))
    assert [m.text for m in msgs] == ["全体が止まっています。"]


def test_missing_condition_module_does_not_stop_others(root, monkeypatch):
    enable(root)
    with_secrets(monkeypatch)
    http = FakeHTTP()

    def missing(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(watch, "_check_fn", missing)
    msgs = watch.once(root, NOON, http=http, checks={"bets": fixed(urgent())})
    assert len(msgs) == 1 and set(state.load_state(root)["errors"]) == {"ops", "schedule"}


def test_morning_digest_end_to_end(root, monkeypatch):
    enable(root)
    with_secrets(monkeypatch)
    http = FakeHTTP()
    msgs = watch.once(root, datetime(2026, 11, 7, 7, 30), http=http, checks=checks(schedule=schedule.check))
    assert len(msgs) == 1 and msgs[0].level == "info"
    assert http.urls() == [HOOK_D, send.LINE_URL]
    d, line = http.calls
    assert d.body["flags"] == 4096 and line.body["notificationDisabled"] is True
    assert d.body["content"].startswith("[INFO] 朝のまとめ 11月7日(土)")
    watch.once(root, datetime(2026, 11, 7, 7, 31), http=http, checks=checks(schedule=schedule.check))
    assert len(http.calls) == 2  # 朝のまとめは 1 日 1 回


# ---- 常駐 ---------------------------------------------------------------------------------------
def test_run_exits_at_once_when_disabled(root):
    called = []
    rc = watch.run(root, sleep=boom("sleep", called), checks=checks(ops=boom("ops", called)))
    assert rc == 0 and called == [] and files(root) == ["config/notify.json"]  # lock も作らない


def test_run_loops_until_disabled_and_releases_lock(root, monkeypatch):
    enable(root)
    with_secrets(monkeypatch)
    c = checks()
    sleeps = []

    def sleep(sec):
        sleeps.append(sec)
        enable(root, False)  # 動いている間に false にすれば次の回で終わる

    assert watch.run(root, sleep=sleep, clock=lambda: NOON, http=FakeHTTP(), checks=c) == 0
    assert sleeps == [30.0] and len(c["bets"].calls) == 1
    h = watch.acquire(root)
    assert h is not None
    watch.release(h)


def test_second_instance_is_refused(root):
    enable(root)
    h = watch.acquire(root)
    assert h is not None
    try:
        called = []
        assert watch.run(root, sleep=boom("sleep", called), checks=checks(ops=boom("ops", called))) == 13
        assert called == []
    finally:
        watch.release(h)
    h2 = watch.acquire(root)
    assert h2 is not None
    watch.release(h2)


def test_run_survives_errors_in_a_tick(root, monkeypatch):
    enable(root)

    def bad_once(*a, **k):
        raise ValueError("https://example.invalid/secret-in-message")

    monkeypatch.setattr(watch, "once", bad_once)
    assert watch.run(root, sleep=lambda s: None, max_loops=3) == 0
    log = (root / "logs" / "notify" / "watch.log").read_text(encoding="utf-8")
    assert log.count("ValueError") == 3 and "secret" not in log and "https" not in log


def _ticks(n, step=30):
    it = iter([NOON + timedelta(seconds=step * i) for i in range(n)])
    return lambda: next(it)


def test_state_save_failure_does_not_resend_every_loop(root, monkeypatch):
    """state.json が書けない(ディスクがいっぱい等)回も、送った分は手元の状態で進め、次の回に送り直さない。"""
    enable(root)
    with_secrets(monkeypatch)

    def no_save(r, st):
        raise OSError("disk full")

    monkeypatch.setattr(state, "save_state", no_save)
    http = FakeHTTP()
    assert watch.run(root, sleep=lambda s: None, clock=_ticks(4), max_loops=4, http=http,
                     checks=checks(bets=fixed(urgent()))) == 0
    assert http.urls() == [HOOK_U, send.LINE_URL]  # 4 回で 1 回だけ(Discord と LINE に 1 通ずつ)
    assert (root / "logs" / "notify" / "watch.log").read_text(encoding="utf-8").count("OSError") == 4


def test_broken_config_keeps_watching_and_tells_once(root, monkeypatch):
    """動いている間に config/notify.json を書き損じても黙って終わらない。前の設定で続け、3 回続いたら 1 回知らせる。"""
    enable(root)
    with_secrets(monkeypatch)
    p = root / "config" / "notify.json"
    good = p.read_text(encoding="utf-8")
    live = []

    def bets_check(r, now, cfg, mem):
        return list(live)

    loops = []

    def sleep(sec):
        loops.append(sec)
        if len(loops) == 1:
            p.write_text(good.rstrip().rstrip("}") + ",}", encoding="utf-8")  # 末尾のカンマ
            live.append(Event("P1", "nar:stop", True, "critical", "地方の投票を止めの印で止めています。", night_sound=True))
        if len(loops) == 5:
            p.write_text(good, encoding="utf-8")

    http = FakeHTTP()
    assert watch.run(root, sleep=sleep, clock=_ticks(6), max_loops=6, http=http, checks=checks(bets=bets_check)) == 0
    texts = [c.body.get("content") or c.body["messages"][0]["text"] for c in http.calls]
    # 至急は Discord と LINE に 1 通ずつ。設定の読めない知らせは警告。直った知らせは情報なので朝のまとめへ
    assert texts == ["🔴 **[CRITICAL] 地方の投票を止めの印で止めています。**", "🔴 [CRITICAL] 地方の投票を止めの印で止めています。",
                     "[WARNING] 通知の設定(config/notify.json)が読めません。前の設定のまま見張りを続けています。直してください。"]
    assert "通知の設定が読めるようになりました。" in [d["text"] for d in state.load_state(root)["digest"]]
    assert send.read_cfg(root) is not None


def test_bad_value_types_in_config_do_not_silence_everything(root, monkeypatch):
    p = root / "config" / "notify.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.update(enabled=True, sound_cap_per_day=None, bundle={"window_min": 10, "max": "5"},
               intervals_sec={"watch": 30, "ops": "300", "bets": None, "schedule": 60})
    p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    with_secrets(monkeypatch)
    http = FakeHTTP()
    for i in range(3):
        watch.once(root, NOON + timedelta(seconds=30 * i), http=http, checks=checks(ops=fixed(urgent())))
    assert http.urls() == [HOOK_U, send.LINE_URL]
    assert not (root / "logs" / "notify" / "watch.log").exists()


# ---- 命令と約束 ------------------------------------------------------------------------------------
def test_cli_once_prints_without_writing(root, monkeypatch, capsys):
    monkeypatch.setattr(watch, "_check_fn", lambda name: fixed(urgent()) if name == "ops" else fixed())
    assert watch.main(["once", "--dry"], root=root) == 0
    out = capsys.readouterr().out
    assert "--- CRITICAL" in out and "LINE にも" in out and "[CRITICAL] 自動運用が止まっています。" in out
    assert watch.main(["once"], root=root) == 0  # enabled=false の間は dry と同じ
    assert "dry と同じ" in capsys.readouterr().out
    assert files(root) == ["config/notify.json"]


def test_sources_keep_the_promises():
    for name in ("state", "watch", "schedule"):
        src = (ROOT / "scripts" / "notify" / f"{name}.py").read_text(encoding="utf-8")
        for bad in ("ipat" + "_buy", "sqlite3", "import live_launcher", "from live_launcher", "build_site"):
            assert bad not in src, (name, bad)
