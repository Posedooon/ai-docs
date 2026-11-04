import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import credential, fetch, guard, nightly  # noqa: E402

SECRET = "dummy-pass-7Qx"


def store(tmp_path):
    c, f = tmp_path / "cred.bin", tmp_path / "failed.json"
    return SimpleNamespace(cred=c, failed=f, blocked=lambda: credential.blocked(f), load=lambda: credential.load(c),
                           mark=lambda r: credential.mark(r, f), clear_mark=lambda: credential.clear_mark(f))


def test_credential_roundtrip_is_encrypted_and_clears_mark(tmp_path):
    s = store(tmp_path)
    credential.mark("前の失敗", s.failed)
    credential.save("dummy-id", SECRET, s.cred, s.failed)
    raw = s.cred.read_bytes()
    assert b"dummy-id" not in raw and SECRET.encode() not in raw
    assert s.load() == ("dummy-id", SECRET)
    assert not s.failed.exists()
    with pytest.raises(OSError):  # 追加の鍵の文字列なしでは戻せない
        credential.dpapi(raw, protect=False)


def test_broken_credential_is_none(tmp_path):
    s = store(tmp_path)
    s.cred.write_bytes(b"not dpapi")
    assert s.load() is None


def test_auto_login_writes_mark_before_submit_and_clears_on_success(tmp_path):
    s = store(tmp_path)
    credential.save("dummy-id", SECRET, s.cred, s.failed)
    seen = []

    def submit(ctx, lim, login_id, pw):
        seen.append(s.failed.exists())  # 送る前に印がある
        return None

    assert fetch._auto_login(None, None, store=s, submit=submit) is True
    assert seen == [True] and not s.failed.exists()


def test_auto_login_failure_keeps_mark_and_never_retries(tmp_path):
    s = store(tmp_path)
    credential.save("dummy-id", SECRET, s.cred, s.failed)
    calls = []

    def submit(ctx, lim, login_id, pw):
        calls.append(1)
        return "送った後も API が 200 にならない"

    assert fetch._auto_login(None, None, store=s, submit=submit) is False
    assert fetch._auto_login(None, None, store=s, submit=submit) is False
    assert len(calls) == 1
    assert "200" in credential.blocked(s.failed)


def test_auto_login_exception_hides_values(tmp_path, capsys):
    s = store(tmp_path)
    credential.save("dummy-id", SECRET, s.cred, s.failed)

    def submit(ctx, lim, login_id, pw):
        raise RuntimeError(f'fill("{pw}") timed out')

    assert fetch._auto_login(None, None, store=s, submit=submit) is False
    assert SECRET not in s.failed.read_text(encoding="utf-8")
    assert SECRET not in capsys.readouterr().out
    assert "RuntimeError" in credential.blocked(s.failed)


def test_auto_login_without_registration_does_nothing(tmp_path):
    s = store(tmp_path)
    assert fetch._auto_login(None, None, store=s, submit=lambda *a: pytest.fail("送らない")) is False
    assert not s.failed.exists()


class FakePage:
    def __init__(self, url=fetch.BASE + "/login/"):
        self.url = url

    def goto(self, *a, **k):
        pass

    def close(self):
        pass


class FakeCtx:
    def __init__(self):
        self.pages = []

    def new_page(self):
        return FakePage()

    def close(self):
        pass


@pytest.mark.parametrize("auto, auto_ok, want", [(False, None, "window"), (True, True, "auto"), (True, False, "window")])
def test_session_tries_auto_login_only_when_asked(monkeypatch, auto, auto_ok, want):
    called = {"auto": 0, "wait": []}
    monkeypatch.setattr(fetch, "_context", lambda p, headless: FakeCtx())
    monkeypatch.setattr(fetch, "_restore_cookies", lambda ctx: False)
    monkeypatch.setattr(fetch, "_logged_in", lambda ctx, lim: False)
    monkeypatch.setattr(fetch, "_save_cookies", lambda ctx: None)
    monkeypatch.setattr(fetch, "_auto_login", lambda ctx, lim: called.__setitem__("auto", called["auto"] + 1) or auto_ok)
    monkeypatch.setattr(fetch, "_wait_login", lambda ctx, lim, wait_min: called["wait"].append(wait_min))
    info = {}
    with fetch._session(None, None, auto_login=auto, wait_min=7, info=info):
        pass
    assert called["auto"] == (1 if auto else 0)
    assert called["wait"] == ([] if auto_ok else [7])
    assert info["login"] == want and "login_at" in info


def test_wait_login_polls_api_rarely_and_stops(monkeypatch):
    t = [0.0]
    api = []
    ctx = FakeCtx()
    ctx.pages = [FakePage()]
    monkeypatch.setattr(fetch, "_logged_in", lambda c, lim: api.append(t[0]) or False)
    with pytest.raises(fetch.StopFetch, match="120 分"):
        fetch._wait_login(ctx, None, 120, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
    assert len(api) == 24  # 5 分ごとだけ(12 秒ごとなら約 600 回)


def test_wait_login_checks_soon_after_return(monkeypatch):
    t = [0.0]
    ctx = FakeCtx()
    page = FakePage()
    ctx.pages = [page]

    def sleep(s):
        t[0] += s
        if t[0] >= 60:
            page.url = fetch.BASE + "/"  # 1 分でユーザーが入った

    monkeypatch.setattr(fetch, "_logged_in", lambda c, lim: page.url == fetch.BASE + "/")
    fetch._wait_login(ctx, None, 120, clock=lambda: t[0], sleep=sleep)
    assert t[0] <= 60 + 30


def test_nightly_passes_auto_login_only_with_task_argument():
    assert all("--auto-login" not in s for s in nightly.steps_for(False))
    on = nightly.steps_for(True)
    assert on[0][-1] == "--auto-login" and all("--auto-login" not in s for s in on[1:])
    assert all("--auto-login" not in s for s in nightly.STEPS)


def test_minutes_left_inside_window():
    w = ["21:30", "07:30"]
    assert guard.minutes_left(datetime(2026, 11, 5, 21, 30), w) == 600
    assert guard.minutes_left(datetime(2026, 11, 6, 7, 0), w) == 30
    assert guard.minutes_left(datetime(2026, 11, 6, 12, 0), w) == 0


def test_no_trace_har_or_request_listeners():
    src = (ROOT / "scripts" / "paddock" / "fetch.py").read_text(encoding="utf-8")
    for bad in ("tracing", "record_har", '.on("request', '.on("response', "post_data"):
        assert bad not in src


def test_credential_files_are_git_ignored():
    for p in ("data/paddock/cred.bin", "data/paddock/autologin_failed.json"):
        assert subprocess.run(["git", "check-ignore", "-q", p], cwd=ROOT).returncode == 0


def test_config_has_login_wait():
    assert json.loads((ROOT / "config" / "paddock.json").read_text(encoding="utf-8"))["login_wait_min"] == 120
