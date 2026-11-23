"""phase212 通知の送り手(scripts/notify/send.py)と言葉の表(texts.py)。本物の送信はしない(偽の HTTP だけ)。"""

import io
import json
import logging
import sys
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import send, texts  # noqa: E402

# ダミーの秘密(本物の形にしない。追跡しているファイルの検査に当たらないように分けて書く)
HOOK_U = "https://discord.com/api/web" + "hooks/111/dummyUrgentTok"
HOOK_D = "https://discord.com/api/web" + "hooks/222/dummyDigestTok"
LINE_TOKEN = "dummyLineTok+abc/xyz="
LINE_TO = "U" + "ab" * 16
SECRETS = {"discord_urgent": HOOK_U, "discord_digest": HOOK_D, "line_token": LINE_TOKEN, "line_to": LINE_TO}
PIECES = ("dummyUrgentTok", "dummyDigestTok", "dummyLineTok", LINE_TO, "hooks/111", "hooks/222")
NOW = datetime(2026, 11, 7, 12, 0, 0)


class FakeHTTP:
    """応答を順に返す偽の HTTP(例外を入れればそれを投げる)。無くなったら 200。"""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(SimpleNamespace(method=method, url=url, headers=dict(headers), body=json.loads(body),
                                          timeout=timeout))
        r = self.responses.pop(0) if self.responses else (200, {}, b"{}")
        if isinstance(r, BaseException):
            raise r
        return r

    def urls(self):
        return [c.url.split("?")[0] for c in self.calls]


def cfg_on(**over):
    c = send.load_cfg(ROOT)
    c["enabled"] = True
    for k, v in over.items():
        c[k] = {**c[k], **v} if isinstance(v, dict) else v
    return c


def cfg_off():
    """送らない設定(本物の config/notify.json の enabled はユーザーが切り替えるので頼らない)。"""
    c = send.load_cfg(ROOT)
    c["enabled"] = False
    return c


def logs(root):
    return root / "logs" / "notify"


def sent_rows(root, day="20261107"):
    p = logs(root) / f"sent_{day}.jsonl"
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def outbox(root):
    p = logs(root) / "outbox.jsonl"
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


@pytest.fixture(autouse=True)
def no_sleep_no_secret(monkeypatch):
    """本物の待ち・DPAPI・cred.load・urllib を使わない(呼べば記録して落とし、終わりに確かめる)。"""
    sleeps, called = [], []

    def boom(name):
        def f(*a, **k):
            called.append(name)
            raise AssertionError(f"{name} を呼んではいけない")
        return f

    monkeypatch.setattr(send, "_sleep", sleeps.append)
    for obj, name in ((send.cred, "load"), (send.cred, "dpapi"), (send, "urllib_http")):
        monkeypatch.setattr(obj, name, boom(name))
    yield sleeps
    assert called == []  # 例外が中で飲まれても見逃さない


# ---- 既定は送らない ------------------------------------------------------------------------------
def test_tracked_config_has_no_url():
    raw = (ROOT / "config" / "notify.json").read_text(encoding="utf-8")
    assert "http" not in raw and "discord.com" not in raw and "api.line.me" not in raw


def test_disabled_does_not_send_or_load_secrets(tmp_path):
    http = FakeHTTP()
    rs = send.notify(send.Message("テスト", "urgent", "N1:launcher"), root=tmp_path, now=NOW, http=http,
                     cfg=cfg_off())
    assert http.calls == []
    assert [(r.sender, r.ok, r.dry, r.error) for r in rs] == [("discord_urgent", False, True, "disabled"),
                                                              ("line", False, True, "disabled")]
    assert {r["result"] for r in sent_rows(tmp_path)} == {"dry"}


def test_dry_does_not_load_secrets_even_if_enabled(tmp_path):
    http = FakeHTTP()
    rs = send.notify(send.Message("テスト", "digest", "S1"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), dry=True)
    assert http.calls == [] and [r.sender for r in rs] == ["discord_digest"] and all(r.dry for r in rs)


def test_no_secrets_is_dry(tmp_path, monkeypatch):
    http = FakeHTTP()
    rs = send.notify(send.Message("テスト", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets={})
    assert http.calls == [] and all(r.dry and r.error == "no_secret" for r in rs)
    monkeypatch.setattr(send.cred, "load", lambda root: {})  # 差し込みなしでも同じ(cred.load の結果が空)
    rs = send.notify(send.Message("テスト", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on())
    assert http.calls == [] and all(r.dry for r in rs)


def test_missing_line_secret_is_dry_for_line_only(tmp_path):
    http = FakeHTTP()
    rs = send.notify(send.Message("テスト", "urgent", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(),
                     secrets={"discord_urgent": HOOK_U})
    assert [(r.sender, r.ok, r.dry) for r in rs] == [("discord_urgent", True, False), ("line", False, True)]
    assert len(http.calls) == 1


# ---- Discord ----------------------------------------------------------------------------------
def test_long_digest_is_split_by_lines_and_retry_resumes_without_repeat(tmp_path):
    """2,000 字を越えるまとめを 1 通に切り詰めたら・送り直しで送れた通をもう一度送ったら落ちる(11/23 期日を改行で出すと越える)。"""
    text = "\n".join(f"・行 {i} " + "あ" * 90 for i in range(40))  # 約 3,900 字 → 2 通
    http = FakeHTTP((200, {}, b"{}"), (500, {}, b"{}"))
    rs = send.notify(send.Message(text, "info", "S1"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(),
                     secrets={"discord_digest": HOOK_D})
    assert not rs[0].ok and len(http.calls) == 2 and outbox(tmp_path)[0]["parts_done"] == 1
    first = http.calls[0].body["content"]
    assert len(first) <= 2000 and not first.endswith("…") and first.endswith("あ")
    send.flush_outbox(root=tmp_path, now=NOW + timedelta(hours=1), http=http, cfg=cfg_on(),
                      secrets={"discord_digest": HOOK_D})
    assert len(http.calls) == 3 and outbox(tmp_path) == []
    sent = http.calls[0].body["content"] + "\n" + http.calls[2].body["content"]
    assert sent == send.tagged("info", text)


def test_discord_body_mentions_off_silent_and_cut(tmp_path):
    http = FakeHTTP()
    text = "@everyone <@123> " + "あ" * 2500
    rs = send.notify(send.Message(text, "normal", "k", silent=True), root=tmp_path, now=NOW, http=http,
                     cfg=cfg_on(), secrets=SECRETS)
    assert [r.ok for r in rs] == [True]  # normal は LINE へ送らない
    c = http.calls[0]
    assert c.url == HOOK_U + "?wait=true" and c.method == "POST"
    assert c.body["allowed_mentions"] == {"parse": []} and c.body["flags"] == 4096
    assert len(c.body["content"]) == 2000 and c.body["content"].endswith("…")
    assert c.headers["User-Agent"].startswith("keiba-ai-notify")
    assert sent_rows(tmp_path)[0]["chars"] == len(send.TAGS["warning"] + text)  # 札を含んだ長さ

    send.notify(send.Message("音あり", "urgent", "k", to_line=False), root=tmp_path, now=NOW, http=http,
                cfg=cfg_on(), secrets=SECRETS)
    assert "flags" not in http.calls[1].body and len(http.calls) == 2


def test_digest_goes_to_digest_hook_or_falls_back(tmp_path):
    http = FakeHTTP()
    send.notify(send.Message("まとめ", "digest", "S1"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    send.notify(send.Message("まとめ", "digest", "S1"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(),
                secrets={"discord_urgent": HOOK_U})
    assert http.urls() == [HOOK_D, HOOK_U]


def test_429_waits_retry_after_then_resends(tmp_path, no_sleep_no_secret):
    http = FakeHTTP((429, {}, b'{"retry_after": 0.5}'), (429, {"Retry-After": "1"}, b""), (200, {}, b"{}"))
    rs = send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    assert rs[0].ok and len(http.calls) == 3 and no_sleep_no_secret == [0.5, 1.0]
    assert outbox(tmp_path) == []


def test_429_three_times_goes_to_outbox(tmp_path, no_sleep_no_secret):
    http = FakeHTTP(*[(429, {}, b'{"retry_after": 0.1}')] * 3)
    rs = send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    assert not rs[0].ok and len(http.calls) == 3 and len(no_sleep_no_secret) == 2
    assert len(outbox(tmp_path)) == 1 and sent_rows(tmp_path)[-1]["result"] == "outbox"


def test_429_long_wait_goes_to_outbox_without_waiting(tmp_path, no_sleep_no_secret):
    http = FakeHTTP((429, {}, b'{"retry_after": 45}'))
    send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    assert no_sleep_no_secret == [] and len(http.calls) == 1
    (row,) = outbox(tmp_path)
    assert datetime.fromisoformat(row["next"]) >= NOW + timedelta(seconds=45)


def test_404_marks_broken_and_stops_that_hook(tmp_path):
    http = FakeHTTP((404, {}, b"{}"))
    only_u = {"discord_urgent": HOOK_U}
    rs = send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=only_u)
    assert not rs[0].ok and rs[0].status == 404
    broken = json.loads((logs(tmp_path) / "broken.json").read_text(encoding="utf-8"))
    assert list(broken) == ["discord_urgent"] and outbox(tmp_path) == []
    rs = send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=only_u)
    assert len(http.calls) == 1 and rs[0].error == "broken"  # 以後は送らない
    send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    assert http.urls()[1:] == [HOOK_D]  # 届く方へ回す


def test_first_404_message_goes_to_the_other_hook(tmp_path):
    """急ぎの webhook が初めて 404 を返した 1 通も捨てず、まとめの webhook が使えればその場で送る。"""
    http = FakeHTTP((404, {}, b"{}"), (200, {}, b"{}"))
    rs = send.notify(send.Message("買えたか分からない券があります。", "urgent", "P1", to_line=False), root=tmp_path,
                     now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    assert http.urls() == [HOOK_U, HOOK_D] and [(r.sender, r.ok) for r in rs] == [("discord_digest", True)]
    assert [(r["sender"], r["result"]) for r in sent_rows(tmp_path)] == [("discord_urgent", "broken"),
                                                                        ("discord_digest", "ok")]
    assert outbox(tmp_path) == []


def test_all_discord_broken_falls_back_to_line(tmp_path):
    """登録した Discord が全部壊れたら、普通(N11 の「送り先が使えない」など)も LINE へ(月の上限は数える)。"""
    secrets = {"discord_urgent": HOOK_U, "line_token": LINE_TOKEN, "line_to": LINE_TO}
    http = FakeHTTP((404, {}, b"{}"))
    rs = send.notify(send.Message("手で買う券の締切が近い。", "normal", "M1"), root=tmp_path, now=NOW, http=http,
                     cfg=cfg_on(), secrets=secrets)
    assert http.urls() == [HOOK_U, send.LINE_URL] and [(r.sender, r.ok) for r in rs] == [("discord_urgent", False),
                                                                                         ("line", True)]
    rs = send.notify(send.Message("通知の送り先(Discord の急ぎ)が使えなくなりました。", "normal", "N11"), root=tmp_path,
                     now=NOW, http=http, cfg=cfg_on(), secrets=secrets)
    assert http.urls()[2:] == [send.LINE_URL] and rs[-1].ok  # Discord へは送らず、LINE へ
    assert json.loads((logs(tmp_path) / "line_count_202611.json").read_text(encoding="utf-8"))["n"] == 2
    http2 = FakeHTTP()  # Discord が生きていれば普通は LINE へ送らない
    send.notify(send.Message("x", "normal", "k"), root=tmp_path / "other", now=NOW, http=http2, cfg=cfg_on(),
                secrets=SECRETS)
    assert http2.urls() == [HOOK_U]


def test_outbox_resend_in_quiet_is_silent_except_purchase_urgent(tmp_path):
    late = datetime(2026, 11, 7, 23, 29)
    for msg in (send.Message("普通の知らせ", "normal", "N9"),
                send.Message("買えたか分からない券", "urgent", "P1", to_line=False, night_sound=True)):
        send.notify(msg, root=tmp_path, now=late, http=FakeHTTP((500, {}, b"")), cfg=cfg_on(), secrets=SECRETS)
    rows = outbox(tmp_path)
    assert [(r["level"], r["night"]) for r in rows] == [("warning", False), ("critical", True)]
    http = FakeHTTP()
    assert send.flush_outbox(root=tmp_path, now=datetime(2026, 11, 8, 1, 0), http=http, cfg=cfg_on(),
                             secrets=SECRETS) == 2
    flags = {c.body["content"]: c.body.get("flags") for c in http.calls}
    assert flags == {"[WARNING] 普通の知らせ": 4096, "🔴 **[CRITICAL] 買えたか分からない券**": None}
    other = tmp_path / "day"
    send.notify(send.Message("普通の知らせ", "normal", "N9"), root=other, now=late, http=FakeHTTP((500, {}, b"")),
                cfg=cfg_on(), secrets=SECRETS)
    http = FakeHTTP()
    send.flush_outbox(root=other, now=datetime(2026, 11, 8, 7, 0), http=http, cfg=cfg_on(), secrets=SECRETS)
    assert "flags" not in http.calls[0].body  # 明けた後は元のまま(音あり)


def test_line_is_not_sent_when_the_count_cannot_be_kept(tmp_path, monkeypatch):
    """月の通数が書けない・読めないときは LINE へ送らない(上限を守れないので fail closed)。"""
    real = send._write_json

    def no_count(p, obj):
        if p.name.startswith("line_count_"):
            raise OSError("disk full")
        return real(p, obj)

    monkeypatch.setattr(send, "_write_json", no_count)
    http = FakeHTTP()
    rs = send.notify(send.Message("至急", "urgent", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    assert http.urls() == [HOOK_U] and rs[1].sender == "line" and not rs[1].ok and rs[1].error == "count_unwritable"
    monkeypatch.setattr(send, "_write_json", real)
    (logs(tmp_path) / "line_count_202611.json").write_text("{broken", encoding="utf-8")
    rs = send.notify(send.Message("至急", "urgent", "k2"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    assert send.LINE_URL not in http.urls() and rs[1].error == "count_unreadable"


def test_bad_value_types_in_config_fall_back_to_defaults(tmp_path):
    cfg = send.complete({"enabled": True, "discord": {"max_chars": None, "retries_429": "2"},
                         "line": {"levels": "urgent", "monthly_cap": None}, "outbox": {"backoff_sec": []},
                         "timeouts": {"discord": "5"}})
    assert cfg["discord"]["max_chars"] == 2000 and cfg["discord"]["retries_429"] == 2
    assert cfg["line"]["levels"] == ["critical"] and cfg["line"]["monthly_cap"] == 150
    assert cfg["outbox"]["backoff_sec"] == [30, 120, 600, 1800] and cfg["timeouts"]["discord"] == 5
    http = FakeHTTP()
    rs = send.notify(send.Message("至急", "urgent", "k"), root=tmp_path, now=NOW, http=http,
                     cfg={"enabled": True, "discord": {"max_chars": None}}, secrets=SECRETS)
    assert [r.ok for r in rs] == [True, True]


def test_401_marks_broken(tmp_path):
    http = FakeHTTP((401, {}, b"{}"))
    send.notify(send.Message("x", "urgent", "k", to_line=False), root=tmp_path, now=NOW, http=http, cfg=cfg_on(),
                secrets=SECRETS)
    assert "discord_urgent" in json.loads((logs(tmp_path) / "broken.json").read_text(encoding="utf-8"))


# ---- 待ち行列 -----------------------------------------------------------------------------------
def test_5xx_goes_to_outbox_and_flush_resends(tmp_path):
    http = FakeHTTP((503, {}, b""))
    rs = send.notify(send.Message("至急の文", "normal", "N2"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(),
                     secrets=SECRETS)
    assert not rs[0].ok and rs[0].status == 503
    (row,) = outbox(tmp_path)
    assert row["text"] == "[WARNING] 至急の文" and row["sender"] == "discord_urgent" and row["tries"] == 1
    assert "url" not in row and HOOK_U not in json.dumps(row)

    http2 = FakeHTTP((200, {}, b"{}"))
    assert send.flush_outbox(root=tmp_path, now=NOW + timedelta(seconds=10), http=http2, cfg=cfg_on(),
                             secrets=SECRETS) == 0
    assert http2.calls == [] and len(outbox(tmp_path)) == 1  # 30 秒の前は送らない
    assert send.flush_outbox(root=tmp_path, now=NOW + timedelta(seconds=31), http=http2, cfg=cfg_on(),
                             secrets=SECRETS) == 1
    assert http2.urls() == [HOOK_U] and outbox(tmp_path) == []


def test_outbox_backoff_steps_and_drop_after_24h(tmp_path):
    http = FakeHTTP(urllib.error.URLError("x"))
    send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(), secrets=SECRETS)
    t = NOW
    for wait in (30, 120, 600, 1800, 1800):
        nxt = datetime.fromisoformat(outbox(tmp_path)[0]["next"])
        assert nxt == t + timedelta(seconds=wait)
        t = nxt
        send.flush_outbox(root=tmp_path, now=t, http=FakeHTTP((500, {}, b"")), cfg=cfg_on(), secrets=SECRETS)
    assert outbox(tmp_path)[0]["tries"] == 6
    http3 = FakeHTTP()
    assert send.flush_outbox(root=tmp_path, now=NOW + timedelta(hours=24), http=http3, cfg=cfg_on(),
                             secrets=SECRETS) == 0
    assert http3.calls == [] and outbox(tmp_path) == []
    assert json.loads((logs(tmp_path) / "outbox_dropped.json").read_text(encoding="utf-8"))["n"] == 1


def test_flush_when_disabled_does_not_load_secrets(tmp_path):
    send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=NOW, http=FakeHTTP((502, {}, b"")), cfg=cfg_on(),
                secrets=SECRETS)
    http = FakeHTTP()
    assert send.flush_outbox(root=tmp_path, now=NOW + timedelta(minutes=5), http=http, cfg=cfg_off()) == 0
    assert http.calls == [] and len(outbox(tmp_path)) == 1


def test_flush_keeps_rows_added_while_sending(tmp_path):
    send.notify(send.Message("一", "normal", "k1"), root=tmp_path, now=NOW, http=FakeHTTP((500, {}, b"")),
                cfg=cfg_on(), secrets=SECRETS)

    def http(method, url, headers, body, timeout):  # 送っている間に別の行が足される
        send.notify(send.Message("二", "normal", "k2"), root=tmp_path, now=NOW, http=FakeHTTP((500, {}, b"")),
                    cfg=cfg_on(), secrets=SECRETS)
        return 200, {}, b"{}"

    assert send.flush_outbox(root=tmp_path, now=NOW + timedelta(minutes=1), http=http, cfg=cfg_on(),
                             secrets=SECRETS) == 1
    assert [r["text"] for r in outbox(tmp_path)] == ["[WARNING] 二"]


# ---- LINE -------------------------------------------------------------------------------------
def test_line_push_body_and_retry_key_kept_in_outbox(tmp_path):
    http = FakeHTTP((200, {}, b"{}"), (500, {}, b""))
    rs = send.notify(send.Message("至急", "urgent", "P1", silent=True), root=tmp_path, now=NOW, http=http,
                     cfg=cfg_on(), secrets=SECRETS)
    assert [(r.sender, r.ok) for r in rs] == [("discord_urgent", True), ("line", False)]
    c = http.calls[1]
    assert c.url == send.LINE_URL and c.headers["Authorization"] == "Bearer " + LINE_TOKEN
    assert c.body == {"to": LINE_TO, "messages": [{"type": "text", "text": "🔴 [CRITICAL] 至急"}], "notificationDisabled": True}
    key = c.headers["X-Line-Retry-Key"]
    (row,) = outbox(tmp_path)
    assert row["sender"] == "line" and row["retry_key"] == key
    assert LINE_TOKEN not in json.dumps(row) and LINE_TO not in json.dumps(row)

    http2 = FakeHTTP((409, {}, b'{"message":"accepted"}'))  # 前の送信が受け付けられていた
    assert send.flush_outbox(root=tmp_path, now=NOW + timedelta(seconds=30), http=http2, cfg=cfg_on(),
                             secrets=SECRETS) == 1
    assert http2.calls[0].headers["X-Line-Retry-Key"] == key and outbox(tmp_path) == []
    assert json.loads((logs(tmp_path) / "line_count_202611.json").read_text(encoding="utf-8"))["n"] == 1


def test_plain_text_strips_only_line_head_marks_and_bold():
    assert send.plain_text("### 見出し\n-# 小さい字\n**太字**と # 途中の記号 -# も\n#5 は残す") == \
        "見出し\n小さい字\n太字と # 途中の記号 -# も\n#5 は残す"
    assert send.plain_text("") == "" and send.plain_text(None) == ""


def test_line_gets_digest_without_discord_marks_and_discord_keeps_them(tmp_path):
    """phase257 v1.1: まとめは Discord の書き方(見出し・太字・小さい字)で書き、LINE には記号を外して送る。"""
    text = "朝のまとめ 11月7日(土)\n### 期間で動いている取得\n**調教の取得の試行**　11月20日まで\n-# 毎日。21日にまとめ"
    http = FakeHTTP()
    rs = send.notify(send.Message(text, "info", "S1|2026-11-07", silent=True, to_line=True), root=tmp_path, now=NOW,
                     http=http, cfg=cfg_on(), secrets=SECRETS)
    assert [(r.sender, r.ok) for r in rs] == [("discord_digest", True), ("line", True)]
    assert http.calls[0].body["content"] == "[INFO] " + text  # Discord はそのまま
    assert http.calls[1].body["messages"][0]["text"] == \
        "[INFO] 朝のまとめ 11月7日(土)\n期間で動いている取得\n調教の取得の試行　11月20日まで\n毎日。21日にまとめ"


def test_line_monthly_cap_stops_line_and_tells_discord_once(tmp_path):
    http = FakeHTTP()
    cfg = cfg_on(line={"monthly_cap": 2})
    res = [send.notify(send.Message(f"至急{i}", "urgent", f"k{i}"), root=tmp_path, now=NOW, http=http, cfg=cfg,
                       secrets=SECRETS) for i in range(4)]
    line_calls = [c for c in http.calls if c.url == send.LINE_URL]
    assert len(line_calls) == 2
    assert [r[1].error for r in res] == [None, None, "cap", "cap"]
    notices = [c for c in http.calls if c.url.startswith(HOOK_U) and "上限" in c.body["content"]]
    assert len(notices) == 1  # 月に 1 回だけ
    send.notify(send.Message("至急", "urgent", "k"), root=tmp_path, now=datetime(2026, 12, 1, 9), http=http, cfg=cfg,
                secrets=SECRETS)
    assert http.calls[-1].url == send.LINE_URL  # 次の月は数え直し


def test_line_only_for_urgent_unless_asked(tmp_path):
    http = FakeHTTP()
    for lv, to_line, n in (("normal", None, 1), ("digest", None, 1), ("digest", True, 2), ("urgent", False, 1)):
        before = len(http.calls)
        send.notify(send.Message("x", lv, "k", to_line=to_line), root=tmp_path, now=NOW, http=http, cfg=cfg_on(),
                    secrets=SECRETS)
        assert len(http.calls) - before == n, (lv, to_line)


# ---- 秘密が出ない・落ちない -----------------------------------------------------------------------
def test_no_secret_in_logs_outbox_broken_or_errors(tmp_path):
    leak = urllib.error.URLError(f"failed {HOOK_U} {LINE_TOKEN} {LINE_TO}")
    http = FakeHTTP(leak, TimeoutError(HOOK_U), (404, {}, HOOK_D.encode()), (500, {}, LINE_TOKEN.encode()))
    results = []
    results += send.notify(send.Message("x", "urgent", "k"), root=tmp_path, now=NOW, http=http, cfg=cfg_on(),
                           secrets=SECRETS)
    results += send.notify(send.Message("x", "digest", "k", to_line=True), root=tmp_path, now=NOW, http=http,
                           cfg=cfg_on(), secrets=SECRETS)
    send.flush_outbox(root=tmp_path, now=NOW + timedelta(minutes=1), http=FakeHTTP(leak, leak), cfg=cfg_on(),
                      secrets=SECRETS)
    assert {r.error for r in results} >= {"URLError", "TimeoutError"}
    blob = " ".join(repr(r) for r in results)
    for p in sorted(logs(tmp_path).rglob("*")):
        if p.is_file():
            blob += p.read_text(encoding="utf-8")
    assert blob.strip()
    for piece in PIECES:
        assert piece not in blob, piece


def test_sent_log_has_only_allowed_fields(tmp_path):
    send.notify(send.Message("本文は残さない", "urgent", "N1:x"), root=tmp_path, now=NOW,
                http=FakeHTTP((200, {}, b"{}"), urllib.error.URLError("x")), cfg=cfg_on(), secrets=SECRETS)
    rows = sent_rows(tmp_path)
    assert len(rows) == 2
    for r in rows:
        assert set(r) <= {"at", "key", "sender", "result", "status", "chars", "error"}
        assert "本文" not in json.dumps(r, ensure_ascii=False)


def test_exception_inside_send_does_not_reach_caller(tmp_path, monkeypatch):
    def bad(ctx, item):
        raise ValueError("中に " + HOOK_U)

    monkeypatch.setattr(send, "_deliver", bad)
    rs = send.notify(send.Message("x", "urgent", "k"), root=tmp_path, now=NOW, http=FakeHTTP(), cfg=cfg_on(),
                     secrets=SECRETS)
    assert [(r.sender, r.ok, r.error) for r in rs] == [("notify", False, "ValueError")]
    (logs(tmp_path)).mkdir(parents=True, exist_ok=True)
    (logs(tmp_path) / "outbox.jsonl").write_text(json.dumps({"id": "a", "sender": "line", "text": "x", "key": "k",
                                                             "created": NOW.isoformat(), "next": NOW.isoformat()})
                                                 + "\n", encoding="utf-8")
    assert send.flush_outbox(root=tmp_path, now=NOW, http=FakeHTTP(), cfg=cfg_on(), secrets=SECRETS) == 0


def test_partial_cfg_and_bad_level_do_not_break(tmp_path):
    http = FakeHTTP()
    rs = send.notify(send.Message("x", "???", "k"), root=tmp_path, now=NOW, http=http, cfg={"enabled": True},
                     secrets=SECRETS)
    assert [r.ok for r in rs] == [True] and http.urls() == [HOOK_U]


def test_default_http_returns_http_errors_as_status(monkeypatch):
    monkeypatch.undo()  # 既定の urllib_http を戻す(urlopen は偽物にする)
    err = urllib.error.HTTPError("https://example.invalid/x", 429, "Too Many", {"Retry-After": "2"},
                                 io.BytesIO(b'{"retry_after": 2}'))

    def fake_urlopen(req, timeout):
        assert req.get_method() == "POST" and timeout == 5
        raise err

    monkeypatch.setattr(send.urllib.request, "urlopen", fake_urlopen)
    status, headers, body = send.urllib_http("POST", "https://example.invalid/x", {}, b"{}", 5)
    assert status == 429 and json.loads(body)["retry_after"] == 2


def test_quiet_loggers():
    assert logging.getLogger("urllib3").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("requests").getEffectiveLevel() >= logging.WARNING


def test_aware_now_is_ok(tmp_path):
    aware = datetime.fromisoformat("2026-11-07T03:00:00+00:00")  # JST 12:00
    send.notify(send.Message("x", "normal", "k"), root=tmp_path, now=aware, http=FakeHTTP((500, {}, b"")),
                cfg=cfg_on(), secrets=SECRETS)
    assert outbox(tmp_path)[0]["created"] == "2026-11-07T12:00:00"


# ---- 言葉の表 -----------------------------------------------------------------------------------
def test_texts_plain_jobs_and_warnings():
    assert texts.plain("jra_pre") == "中央の30分前の版"
    assert texts.plain("T3 odds_capture") == "中央のオッズの記録"
    assert texts.plain("12:05 jra_races をその日は止めた(3 回失敗した)") == "中央の開催の確認を今日は止めました(明日は自動で再開します)。"
    assert texts.plain("固定が合わない: a.py、b.json(記録・予想が黙って止まる。uv run python scripts/pin_guard.py check)") \
        == "固定のハッシュが合いません。記録と予想が黙って止まります。"
    assert texts.plain("全体を止めている(logs/live_launcher.blocked): 2026-11-07 nar_pre → 終了コード 22").startswith("自動運用の全体")
    assert texts.plain("ほかの処理: 0B41 の取得が止めの印で止まっている(空きが 10GB を切った等)(data/raw/jravan/odds_ts/STOP)")
    assert texts.plain("知らない警告の文") is None
    assert texts.plain("unknown_job をその日は止めた(x)") is None


def test_texts_have_no_paths_urls_or_symbols():
    vals = list(texts.JOBS.values()) + [v for _, v in texts.WARNINGS] + [t for _, t in texts.JOB_WARNINGS]
    for v in vals:
        for bad in ("/", "\\", "http", "logs", ".py", ".json", "T3", "0B4", "phase"):
            assert bad not in v, (bad, v)


def test_texts_head_ignores_time_and_numbers():
    a = texts.head("10:05 nar_pre は通信の不調で刻みを飛ばした(次の刻みで取り直す)")
    b = texts.head("21:45 nar_pre は通信の不調で刻みを飛ばした(次の刻みで取り直す)")
    assert a == b
    assert texts.head("知らない 3 件の警告(x)") == texts.head("知らない 12 件の警告(y)")
    assert texts.head("影の記録が 0 件: 地方の印") != texts.head("固定が合わない: a")
