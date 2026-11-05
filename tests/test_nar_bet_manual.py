import json
import re
import sys
import types
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from nar_bet import guard, manual  # noqa: E402

JST = guard.JST
DAY = "20261105"
NOW = datetime(2026, 11, 5, 19, 0, tzinfo=JST)
OI11 = "202644110511"
# ダミー。userId はソースの上で本物の形(U と 16 進 32 字)にならないよう、この場で組み立てる
SECRETS = ("https://discord.com/api/webhooks/123456789012345678/dummy-SECRET-token", "dummy-line-token-Zx9",
           "U" + "0123456789abcdef" * 2, "dummy-spat4-pin-4321")


class FakeNotify:
    def __init__(self, result=None, exc=None):
        self.calls = []
        self.result = [SimpleNamespace(ok=True, dry=True)] if result is None else result
        self.exc = exc

    def __call__(self, text, level, key):
        self.calls.append((text, level, key))
        if self.exc:
            raise self.exc
        return self.result


def plan(root, fake, **kw):
    args = dict(day="2026-11-05", race_id=OI11, bet_type="UMAREN", numbers=(3, 5), amount=500, route="spat4",
                post="20:15", now=NOW, notify=fake)
    args.update(kw)
    return manual.plan(root, **args)


def test_plan_records_and_notifies_once(tmp_path):
    fake = FakeNotify()
    res = plan(tmp_path, fake, numbers=(5, 3))
    assert res["ok"] and res["reasons"] == [] and res["notified"] == "dry"
    row = res["intent"]
    assert (row["mode"], row["live"], row["route"], row["key"]) == ("manual", False, "spat4", "20261105|44|11|UMAREN|03-05")
    rows = guard.read_rows(tmp_path, DAY)
    assert rows == [row] and guard.status_of(row, guard.last_status(rows)) == "planned"  # 結果は書かない
    assert fake.calls == [("【手で買う】大井 11R 馬連 3-5 500円 締切 20:14(SPAT4)", "warning",
                           "M0:20261105|44|11|UMAREN|03-05")]


def test_plan_text_jra_nar_and_ordered(tmp_path):
    fake = FakeNotify()
    res = plan(tmp_path, fake, bet_type="馬単", numbers=(5, 3), amount=1000, route="jra_nar")
    assert res["ok"]
    assert fake.calls[0][0] == "【手で買う】大井 11R 馬単 5→3 1,000円 締切 20:13(即PAT)"


def test_plan_text_has_no_secret_or_receipt(tmp_path, monkeypatch):
    for k, v in zip(("KEIBA_NOTIFY_DISCORD_URGENT", "KEIBA_NOTIFY_LINE_TOKEN", "KEIBA_NOTIFY_LINE_TO", "SPAT4_PIN"), SECRETS):
        monkeypatch.setenv(k, v)
    c = guard.write_intent(tmp_path, guard.Bet(DAY, OI11, "WIDE", (1, 2), 300, "spat4", "spat4",
                                               datetime(2026, 11, 5, 20, 15, tzinfo=JST)), now=NOW, live=True)
    guard.write_result(tmp_path, c["id"], "ok", now=NOW, receipt="987654321098")
    fake = FakeNotify()
    res = plan(tmp_path, fake)
    text = fake.calls[0][0]
    assert len(fake.calls) == 1 and text == res["text"]
    for s in SECRETS + ("987654321098", OI11, c["id"], res["intent"]["id"]):
        assert s not in text
    assert re.search(r"\d{6,}", text) is None and len(text.splitlines()) <= 4
    assert "http" not in text and "data/" not in text


def test_default_notify_uses_notify_send_message(tmp_path, monkeypatch):
    got = []

    @dataclass
    class Message:
        text: str
        level: str
        key: str
        silent: bool = False
        to_line: bool | None = None

    send = types.ModuleType("notify.send")
    send.Message = Message
    send.notify = lambda msg, **kw: got.append(msg) or [SimpleNamespace(sender="discord_urgent", ok=True, dry=False)]
    pkg = types.ModuleType("notify")
    pkg.send = send
    monkeypatch.setitem(sys.modules, "notify", pkg)
    monkeypatch.setitem(sys.modules, "notify.send", send)
    res = plan(tmp_path, None)
    assert res["notified"] == "sent"
    assert got == [Message(text="【手で買う】大井 11R 馬連 3-5 500円 締切 20:14(SPAT4)", level="warning",
                           key="M0:20261105|44|11|UMAREN|03-05")]
    assert got[0].to_line is None and got[0].silent is False


def test_notify_failure_keeps_record(tmp_path):
    fake = FakeNotify(exc=RuntimeError("https://discord.com/api/webhooks/secret"))
    res = plan(tmp_path, fake)
    assert res["ok"] and res["notified"] == "failed" and len(guard.read_rows(tmp_path, DAY)) == 1


def test_refuses_after_manual_margin_without_record_or_notify(tmp_path):
    fake = FakeNotify()
    ok = plan(tmp_path, FakeNotify(), numbers=(1, 2), now=datetime(2026, 11, 5, 20, 9, 0, tzinfo=JST))
    assert ok["ok"]
    res = plan(tmp_path, fake, now=datetime(2026, 11, 5, 20, 9, 1, tzinfo=JST))
    assert res == {"ok": False, "reasons": ["after_deadline"], "intent": None, "text": None, "notified": None}
    assert fake.calls == [] and len(guard.read_rows(tmp_path, DAY)) == 1


def test_refuses_on_stop(tmp_path):
    guard.make_stop(tmp_path, "unknown")
    fake = FakeNotify()
    assert plan(tmp_path, fake)["reasons"] == ["stop"]
    assert fake.calls == [] and not guard.ledger_path(tmp_path, DAY).exists()


def test_refuses_on_lock(tmp_path):
    fake = FakeNotify()
    with guard.locked(tmp_path):
        assert plan(tmp_path, fake)["reasons"] == ["lock"]
    assert fake.calls == []


def test_refuses_on_broken_ledger(tmp_path):
    p = guard.ledger_path(tmp_path, DAY)
    p.parent.mkdir(parents=True)
    p.write_text('{"kind": "intent", "id": "x"', encoding="utf-8")
    fake = FakeNotify()
    assert plan(tmp_path, fake)["reasons"] == ["ledger_broken"]
    assert fake.calls == []


def test_refuses_on_bad_config(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "nar_bet.json").write_text('{"bet_max": 1050}', encoding="utf-8")
    fake = FakeNotify()
    assert plan(tmp_path, fake)["reasons"] == ["bad_config"] and fake.calls == []


def test_intent_write_failure_does_not_notify(tmp_path, monkeypatch):
    def boom(path, row):
        raise OSError("disk full")

    monkeypatch.setattr(guard, "_append_line", boom)
    fake = FakeNotify()
    res = plan(tmp_path, fake)
    assert res["reasons"] == ["ledger_write_failed"] and fake.calls == []
    assert not guard.lock_path(tmp_path).exists()


def test_fsync_failure_does_not_notify(tmp_path, monkeypatch):
    def boom(fd):
        raise OSError("io")

    monkeypatch.setattr(guard.os, "fsync", boom)
    fake = FakeNotify()
    assert plan(tmp_path, fake)["reasons"] == ["ledger_write_failed"] and fake.calls == []


def test_duplicate_with_auto_intent_on_other_route(tmp_path):
    c = guard.write_intent(tmp_path, guard.Bet(DAY, OI11, "UMAREN", (5, 3), 500, "spat4", "spat4",
                                               datetime(2026, 11, 5, 20, 15, tzinfo=JST)), now=NOW, live=True)
    guard.write_result(tmp_path, c["id"], "unknown", now=NOW)
    fake = FakeNotify()
    assert "duplicate" in plan(tmp_path, fake, route="jra_nar")["reasons"]
    assert fake.calls == []


def test_caps_count_planned(tmp_path):
    for nums in ((1, 2), (1, 3), (1, 4)):
        assert plan(tmp_path, FakeNotify(), numbers=nums, amount=1000)["ok"]  # 未記録の 3,000 円
    assert plan(tmp_path, FakeNotify(), numbers=(1, 5), amount=100)["reasons"] == ["over_race_cap"]
    assert plan(tmp_path, FakeNotify(), numbers=(1, 6), amount=1100)["reasons"] == ["over_bet_cap", "over_race_cap"]
    assert plan(tmp_path, FakeNotify(), numbers=(1, 6), amount=150)["reasons"] == ["bad_amount"]


def test_no_post_without_files(tmp_path):
    fake = FakeNotify()
    res = plan(tmp_path, fake, post=None)
    assert res["reasons"] == ["no_post"] and "--post" in guard.explain("no_post")
    assert plan(tmp_path, fake, post="25:00")["reasons"] == ["bad_post"]
    assert fake.calls == []


def test_post_from_banei_plan(tmp_path):
    d = tmp_path / "logs" / "banei_odds"
    d.mkdir(parents=True)
    (d / "plan_2026-11-05.json").write_text(json.dumps({"date": "2026-11-05", "races": {
        "202665110503": {"post": "16:40", "targets": []}, "202665110504": {"post": None}}}), encoding="utf-8")
    fake = FakeNotify()
    t = datetime(2026, 11, 5, 15, 0, tzinfo=JST)
    res = plan(tmp_path, fake, race_id="202665110503", bet_type="TANSYO", numbers=(4,), post=None, now=t)
    assert res["ok"] and res["intent"]["post"] == "16:40" and res["intent"]["deadline"].startswith("2026-11-05T16:38:00")
    assert fake.calls[0][0] == "【手で買う】帯広 3R 単勝 4 500円 締切 16:38(SPAT4)"
    assert plan(tmp_path, fake, race_id="202665110504", bet_type="TANSYO", numbers=(4,), post=None,
                now=t)["reasons"] == ["no_post"]
    # ばんえいを即PAT の地方では受けない(既定)
    assert plan(tmp_path, fake, race_id="202665110503", bet_type="TANSYO", numbers=(5,), post=None,
                route="jra_nar", now=t)["reasons"] == ["banei_jra_nar"]
    # 手元の JSON より --post が先
    assert plan(tmp_path, fake, race_id="202665110503", bet_type="TANSYO", numbers=(6,), post="16:50",
                now=t)["intent"]["post"] == "16:50"


def test_done_and_skip(tmp_path):
    a = plan(tmp_path, FakeNotify(), numbers=(1, 2), amount=1000)["intent"]
    b = plan(tmp_path, FakeNotify(), numbers=(1, 3), amount=1000)["intent"]
    r = manual.mark(tmp_path, a["id"], "done", now=NOW)
    assert r["status"] == "done" and r["id"] == a["id"]
    manual.mark(tmp_path, b["id"].split("-", 1)[1][:6], "skip", now=NOW)  # id の頭だけでも
    rows = guard.read_rows(tmp_path, DAY)
    last = guard.last_status(rows)
    assert (last[a["id"]], last[b["id"]]) == ("done", "skip") and guard.spent(rows) == 1000
    with pytest.raises(manual.ManualError):
        manual.mark(tmp_path, a["id"], "skip", now=NOW)  # もう記録がある
    with pytest.raises(manual.ManualError):
        manual.mark(tmp_path, f"{DAY}-zzzzzzzz", "done", now=NOW)
    with pytest.raises(manual.ManualError):
        manual.mark(tmp_path, "abc", "done", now=NOW)  # 短すぎる
    c = plan(tmp_path, FakeNotify(), numbers=(1, 4), amount=500)["intent"]
    assert manual.mark(tmp_path, c["id"][:13], "done", now=NOW)["id"] == c["id"]  # 日付つきの頭


def test_done_refuses_auto_intent(tmp_path):
    c = guard.write_intent(tmp_path, guard.Bet(DAY, OI11, "UMAREN", (5, 3), 500, "spat4", "spat4",
                                               datetime(2026, 11, 5, 20, 15, tzinfo=JST)), now=NOW)
    with pytest.raises(manual.ManualError):
        manual.mark(tmp_path, c["id"], "done", now=NOW)


def test_list_summary(tmp_path):
    a = plan(tmp_path, FakeNotify(), numbers=(1, 2), amount=1000)["intent"]
    plan(tmp_path, FakeNotify(), numbers=(1, 3), amount=500)
    c = guard.write_intent(tmp_path, guard.Bet(DAY, OI11, "WIDE", (7, 8), 300, "spat4", "spat4",
                                               datetime(2026, 11, 5, 20, 15, tzinfo=JST)), now=NOW, live=True)
    guard.write_result(tmp_path, c["id"], "ok", now=NOW, receipt="987654321098")
    manual.mark(tmp_path, a["id"], "done", now=NOW)
    lines = manual.summary(tmp_path, DAY)
    text = "\n".join(lines)
    assert lines[0] == "2026-11-05 の記録 3 件、使った額 1,800 円(1 日の天井 30,000 円)"
    assert a["id"] in text and "買った" in text and "未記録" in text and "受け付けた" in text and "自動・本番" in text
    assert "987654321098" not in text


def test_cli(tmp_path, capsys):
    fake = FakeNotify()
    rc = manual.main(["plan", "--date", "2026-11-05", "--race", OI11, "--type", "馬連", "--num", "5-3", "--amount", "500",
                      "--route", "spat4", "--post", "20:15"], root=tmp_path, now=NOW, notify=fake)
    out = capsys.readouterr().out
    assert rc == 0 and "【手で買う】大井 11R 馬連 3-5 500円 締切 20:14(SPAT4)" in out and len(fake.calls) == 1
    rid = guard.read_rows(tmp_path, DAY)[0]["id"]
    assert manual.main(["done", "--id", rid], root=tmp_path, now=NOW) == 0
    assert manual.main(["list"], root=tmp_path, now=NOW) == 0
    assert "買った" in capsys.readouterr().out
    rc = manual.main(["plan", "--date", "2026-11-05", "--race", OI11, "--type", "UMAREN", "--num", "3-5", "--amount", "500",
                      "--route", "spat4", "--post", "20:15"], root=tmp_path, now=NOW, notify=fake)
    assert rc == 1 and "同じ買い目" in capsys.readouterr().out and len(fake.calls) == 1
    assert manual.main(["plan", "--date", "2026-11-05", "--race", OI11, "--type", "UMAREN", "--num", "3-x", "--amount", "500",
                        "--route", "spat4"], root=tmp_path, now=NOW, notify=fake) == 1


def test_writes_only_under_tmp_root(tmp_path):
    real = guard.bet_dir(ROOT)
    before = sorted(x.name for x in real.iterdir()) if real.exists() else None
    a = plan(tmp_path, FakeNotify())["intent"]
    manual.mark(tmp_path, a["id"], "skip", now=NOW)
    manual.summary(tmp_path, DAY)
    files = sorted(str(x.relative_to(tmp_path)).replace("\\", "/") for x in tmp_path.rglob("*") if x.is_file())
    assert files == [f"data/nar_bet/ledger_{DAY}.jsonl"]
    assert (sorted(x.name for x in real.iterdir()) if real.exists() else None) == before


def test_manual_does_not_import_central_buy_or_network():
    src = (ROOT / "scripts" / "nar_bet" / "manual.py").read_text(encoding="utf-8")
    for word in ("ipat" + "_buy", "urllib", "playwright", "sqlite3"):
        assert word not in src
    assert "\nfrom notify" not in src and "\nimport notify" not in src  # import するのは通知の時だけ(遅い import)
