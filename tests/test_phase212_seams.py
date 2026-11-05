"""phase212 の担当をまたぐつなぎ目(設定の鍵・手買い → 通知・記録の書き手 → 見張りの読み手・見張りの失敗の数え方)。
tmp の root とダミーの値だけ。本物の送信・DPAPI・ブラウザ・ログインは使わない(呼べば落とす)。"""

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
from nar_bet import guard, manual, spat4  # noqa: E402
from notify import bets, ops, schedule, send, state, watch  # noqa: E402

JST = guard.JST
DAY = "20261105"
NOW = datetime(2026, 11, 5, 19, 0, tzinfo=JST)
OI11 = "202644110511"
HOOK = "https://discord.com/api/web" + "hooks/111/dummyTok"  # 本物の形にしない


def _boom(name, called):
    def f(*a, **k):
        called.append(name)
        raise AssertionError(f"{name} を呼んではいけない")
    return f


@pytest.fixture(autouse=True)
def no_real_io(monkeypatch):
    called = []
    for obj, name in ((send.cred, "load"), (send.cred, "dpapi"), (send, "urllib_http"), (spat4.cred, "dpapi"),
                      (spat4, "PlaywrightDriver")):
        monkeypatch.setattr(obj, name, _boom(name, called))
    monkeypatch.setattr(send, "_sleep", lambda s: None)
    monkeypatch.setattr(schedule, "_free_gb", lambda d: 100.0)
    monkeypatch.setattr(ops, "disk_free_gb", lambda d: 100.0)
    yield called
    assert called == []


@pytest.fixture
def root(tmp_path):
    (tmp_path / "config").mkdir()
    for name in ("notify.json", "nar_bet.json"):
        shutil.copy(ROOT / "config" / name, tmp_path / "config" / name)
    p = tmp_path / "config" / "notify.json"  # 本物の enabled はユーザーが切り替えるので、写しは送らない状態から始める
    p.write_text(json.dumps({**json.loads(p.read_text(encoding="utf-8")), "enabled": False}, ensure_ascii=False),
                 encoding="utf-8")
    return tmp_path


def _keys(d: dict, pre: str = "") -> set[str]:
    out = set()
    for k, v in d.items():
        out.add(pre + k)
        if isinstance(v, dict):
            out |= _keys(v, pre + k + ".")
    return out


def _run_bets(root, now, mem):
    return {(e.cond, e.target): e for e in bets.check(root, now, {}, mem)}


# ---- 設定の鍵 -------------------------------------------------------------------------------------
def test_config_has_every_key_the_modules_default_to():
    cfg = json.loads((ROOT / "config" / "notify.json").read_text(encoding="utf-8"))
    need = (_keys(send.DEFAULTS) | _keys(state.DEFAULTS) | {"disk_gb." + k for k in _keys(ops.DISK_DEFAULT)}
            | {"intervals_sec.disk", "extra_race_days"})
    assert need - _keys(cfg) == set()
    assert isinstance(cfg["enabled"], bool)  # 送り始め・止めはユーザーが切り替える
    assert set(watch.MODULES) <= set(cfg["intervals_sec"])
    assert state.digest_times(state.complete(cfg)) == (state.hm("07:30", ""), state.hm("22:30", ""))


# ---- 見張りの失敗の数え方 ----------------------------------------------------------------------------
def test_watch_reports_errors_swallowed_inside_a_module(root, monkeypatch):
    p = root / "config" / "notify.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg["enabled"] = True
    p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(send.cred, "load", lambda root=None: {"discord_urgent": HOOK})
    calls = []

    def http(method, url, headers, body, timeout):
        calls.append(json.loads(body)["content"])
        return 200, {}, b"{}"

    def ops_check(root_, now, cfg_, mem):  # 中で 1 つの条件が失敗し、mem["errors"] にだけ残す(ops・bets と同じ形)
        if ops_check.n < 3:
            mem["errors"] = {"n8": "OSError"}
        else:
            mem.pop("errors", None)
        ops_check.n += 1
        return []
    ops_check.n = 0
    checks = {"ops": ops_check, "bets": lambda *a: [], "schedule": lambda *a: []}
    noon = datetime(2026, 11, 7, 12, 0)
    for i in range(3):
        watch.once(root, noon + timedelta(minutes=5 * i), http=http, checks=checks)
    assert calls == ["[WARNING] 見張りの一部(運用の見回り)で、条件の一部が 3 回続けて失敗しています。"]
    assert state.load_state(root)["errors"]["ops"]["type"] == "n8:OSError"
    watch.once(root, noon + timedelta(minutes=15), http=http, checks=checks)
    assert len(calls) == 1  # 直った知らせは情報の重さなので、すぐは送らず朝のまとめへ
    assert "見張りの一部(運用の見回り)が戻りました。" in [d["text"] for d in state.load_state(root)["digest"]]
    assert "ops" not in state.load_state(root)["errors"]


# ---- 手買い → 通知(本物の send.notify。enabled=false の設定なので送らない)-----------------------------
def test_manual_default_notify_uses_real_send_in_the_same_root(root):
    real = ROOT / "logs" / "notify"
    before = sorted(x.name for x in real.iterdir()) if real.exists() else None
    res = manual.plan(root, day="2026-11-05", race_id=OI11, bet_type="馬連", numbers=(3, 5), amount=500, route="spat4",
                      post="20:15", now=NOW)
    assert res["ok"] and res["notified"] == "dry"
    sent = list((root / "logs" / "notify").glob("sent_*.jsonl"))
    rows = [json.loads(x) for x in sent[0].read_text(encoding="utf-8").splitlines()]
    assert [(r["key"], r["sender"], r["result"], r.get("error")) for r in rows] == [
        ("M0:20261105|44|11|UMAREN|03-05", "discord_urgent", "dry", "disabled")]
    assert (sorted(x.name for x in real.iterdir()) if real.exists() else None) == before  # 本物の logs/notify に書かない


# ---- 記録の書き手(guard・manual・spat4)→ 見張りの読み手(bets・schedule)------------------------------
def test_bets_and_schedule_read_what_guard_manual_and_spat4_write(root):
    mem = {}
    # 手買い: 締切 10 分前に M1(場・R・券種・馬番・金額・締切だけ)
    row = manual.plan(root, day="2026-11-05", race_id=OI11, bet_type="UMAREN", numbers=(5, 3), amount=500,
                      route="spat4", post="20:15", now=NOW, notify=lambda t, lv, k: [])["intent"]
    dl = datetime.fromisoformat(row["deadline"])
    got = _run_bets(root, dl - timedelta(minutes=5), mem)
    m1 = got[("M1", f"nar:m1:{row['id']}")]
    assert "大井 11R 馬連 3-5 500円" in m1.text and f"締切 {dl:%H:%M}(SPAT4)" in m1.text and m1.level == "warning"

    # SPAT4: arm はあるが門(秘密・選び方・確かめ)が閉じている → 試し(dry)。本番の日なので P5 の至急
    spat4.arm(root, DAY, 3000, lambda: NOW)
    bet = guard.Bet(DAY, OI11, "UMATAN", (5, 3), 300, "spat4", "spat4", datetime(2026, 11, 5, 20, 15, tzinfo=JST))
    out = spat4.place([bet], root=root, now=NOW)
    assert [o["status"] for o in out] == ["dry"] and out[0]["live"] is False
    got = _run_bets(root, datetime(2026, 11, 5, 20, 6, tzinfo=JST), mem)
    assert "本番の印ができました(1 日 3,000 円まで)" in got[("P3", f"nar:arm:{DAY}:1")].text
    p5 = got[("P5", f"nar:refused:{DAY}:gate")]
    assert p5.level == "critical" and p5.night_sound and "本番の門が閉じている" in p5.text and "馬単 5→3" in p5.text

    # 自動の本番で買えたか分からない(受付番号は記録にだけ)→ P1 の 1 通にまとめる。受付番号は出ない
    bet2 = guard.Bet(DAY, OI11, "WIDE", (7, 8), 200, "spat4", "spat4", datetime(2026, 11, 5, 20, 15, tzinfo=JST))
    it = guard.write_intent(root, bet2, now=NOW, live=True)
    guard.make_stop(root, "spat4 unknown receipt_not_found")
    guard.write_result(root, it["id"], "unknown", now=NOW, reason="receipt_not_found", receipt="987654321098")
    got = _run_bets(root, datetime(2026, 11, 5, 20, 7, tzinfo=JST), mem)
    p1 = got[("P1", "nar:stop")]
    assert p1.bad is True and p1.level == "critical" and p1.night_sound
    assert "大井 11R ワイド 7-8 200円" in p1.text and "987654321098" not in p1.text and "receipt" not in p1.text
    msgs, _ = state.apply(list(got.values()), state.fresh(), datetime(2026, 11, 5, 23, 50), {})
    assert any(m.level == "critical" and not m.silent and "止めの印" in m.text for m in msgs)  # 夜でも音あり

    # 夜のまとめの使った額は guard の数え方と同じ(試しは数えない。手買いの予定・不明は数える)
    rows = guard.read_rows(root, DAY)
    assert guard.spent(rows) == 700
    assert schedule.evening_body(root, datetime(2026, 11, 5, 22, 30)).startswith("今日の購入: 地方 2 件 700 円")
    assert not (root / "logs").exists()  # 見張りの読み手(と通知を差し込んだ手買い・試しの SPAT4)は logs に書かない


def test_dry_at_night_also_shows_what_goes_to_the_next_digest(root, capsys):
    """静かな時間の普通はまとめへ回るので、dry の表示に「次のまとめに載る物」も出す(書かない)。"""
    ev = state.Event("N9", "stopped", True, "info", "調教の取得が止まっています。", "戻りました。")
    checks = {"ops": lambda *a: [ev], "bets": lambda *a: [], "schedule": lambda *a: []}
    before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
    peek = {}
    msgs = watch.once(root, datetime(2026, 11, 5, 1, 58), dry=True, checks=checks, peek=peek)
    watch._show(msgs, root, peek.get("digest"))
    out = capsys.readouterr().out
    assert msgs == [] and "今すぐ送る物はありません。" in out
    assert "次のまとめ(朝 7:30・夜 22:30)に載る物 1 件" in out and "・調教の取得が止まっています。" in out
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before
    watch._show([], root, [])
    assert capsys.readouterr().out.strip() == "送る物はありません。"


def test_watch_dry_with_real_modules_on_tmp_root_writes_nothing(root):
    (root / "data" / "nar_bet").mkdir(parents=True)
    before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
    msgs = watch.once(root, datetime(2026, 11, 5, 7, 30), dry=True)
    assert [m.level for m in msgs] == ["info"] and msgs[0].text.startswith("朝のまとめ 11月5日(木)")
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before
