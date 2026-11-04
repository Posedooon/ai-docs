import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from nar_bet import cred, guard, spat4  # noqa: E402

JST = guard.JST
DAY = "20261105"
NOW = datetime(2026, 11, 5, 19, 0, tzinfo=JST)
OI11 = "202644110511"  # 2026 大井(44) 11/05 11R
OI10 = "202644110510"
SEC = cred.Secrets("80421357", "u5k3m9x2", "7z1y9")  # ダミー(記録の id の 16 進と重ならない形)
SECRET_STRS = ("80421357", "u5k3m9x2", "7z1y9")

SELS = {
    "provisional": False,
    "timeouts": {"screen_sec": 3, "action_ms": 1000},
    "login": {"url": "https://spat4.test/login", "frame": None, "marks": ["#login"], "subscriber": "#sub",
              "user_id": "#uid", "submit": "#login_btn"},
    "home": {"marks": ["#home"], "go": [{"do": "click", "sel": "#to_home"}]},
    "inquiry": {"go": [{"do": "click", "sel": "#to_inq"}], "marks": ["#inq"], "rows": ".inq_row",
                "match": ["{venue_label}", "{race_no}R"]},
    "entry": {"go": [{"do": "click", "sel": "#to_entry"}], "marks": ["#entry"], "steps": [
        {"do": "select", "sel": "#jyo", "value": "{venue_code}"},
        {"do": "select", "sel": "#race", "value": "{race_no}"},
        {"do": "select", "sel": "#type", "value": "{type_code}"},
        {"do": "each_number", "steps": [{"do": "check", "sel": "#u{pos}_{num}"}]},
        {"do": "fill", "sel": "#amount", "value": "{amount_100}"},
        {"do": "click", "sel": "#to_confirm"}]},
    "confirm": {"marks": ["#confirm"], "rows": ".cf_row", "items": {k: f"#cf_{k}" for k in spat4.ITEMS},
                "expect": {"date": "{m}月{d}日", "venue": "{venue_label}", "race": "{race_no}R", "type": "{type_name}",
                           "numbers": "{nums}", "amount": "{amount}", "total": "{total}"},
                "pin": "#pin", "submit": "#vote"},
    "done": {"marks": ["#done"], "receipt": "#receipt", "receipt_pattern": "^[0-9]{4,12}$"},
    "blockers": {"captcha": ["#captcha"], "two_factor": ["#otp"]},
    "names": {"type_code": {"UMAREN": "6", "UMATAN": "7"}, "num_sep": {"unordered": "-", "ordered": "→"}},
}
TYPE_BY_CODE = {"6": "馬連", "7": "馬単"}


class World:
    """偽の SPAT4(画面ごとの要素と、押したときの行き先)。通信しない。driver の工場と driver を兼ねる。"""

    def __init__(self, *, rows_before=(), rows_after=None, receipt="88001234", confirm=None, login_to="home",
                 blocker_at=None, raise_on=None, done_to="done", confirm_rows=1, on_confirm=None):
        self.rows_before, self.rows_after = list(rows_before), list(rows_before if rows_after is None else rows_after)
        self.receipt, self.confirm_over, self.login_to = receipt, dict(confirm or {}), login_to
        self.blocker_at, self.raise_on, self.done_to = blocker_at, raise_on, done_to
        self.confirm_rows, self.on_confirm = confirm_rows, on_confirm
        self.screen, self.ops, self.filled, self.checked = "blank", [], {}, []
        self.opened = self.closed = self.pressed = 0
        self.headless = None

    def __call__(self, headless=False, timeout_ms=0):
        self.opened += 1
        self.headless = headless
        self.screen = "blank"
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return False

    def confirm_texts(self) -> dict:
        amount = int(self.filled.get("#amount", "0")) * 100
        sep = "→" if self.filled.get("#type") == "7" else "-"
        base = {"date": "11月5日", "venue": guard.VENUES.get(self.filled.get("#jyo"), "?"),
                "race": f"{self.filled.get('#race')}R", "type": TYPE_BY_CODE.get(self.filled.get("#type"), "?"),
                "numbers": sep.join(str(n) for n in self.checked), "amount": f"{amount:,}円", "total": f"{amount:,}円"}
        return {**base, **self.confirm_over}

    def elements(self) -> dict:
        s = self.screen
        if s == "login":
            e = {"#login": "", "#sub": "", "#uid": "", "#login_btn": "ログイン"}
        elif s == "home":
            e = {"#home": "", "#to_inq": "照会", "#to_entry": "投票", "#to_home": "トップ"}
        elif s == "inquiry":
            e = {"#inq": "", ".inq_row": self.rows_after if self.pressed else self.rows_before, "#to_entry": "投票",
                 "#to_home": "トップ"}
        elif s == "entry":
            e = {"#entry": "", "#jyo": "", "#race": "", "#type": "", "#amount": "", "#to_confirm": "確認"}
            e.update({f"#u{p}_{n}": "" for p in (1, 2, 3) for n in range(1, 19)})
        elif s == "confirm":
            e = {"#confirm": "", ".cf_row": ["行"] * self.confirm_rows, "#pin": "", "#vote": "投票"}
            e.update({f"#cf_{k}": v for k, v in self.confirm_texts().items()})
        elif s == "done":
            e = {"#done": "", "#to_home": "トップ"}
            if self.receipt is not None:
                e["#receipt"] = self.receipt
        else:
            e = {}
        if self.blocker_at and self.blocker_at[0] == s:
            e["#captcha" if self.blocker_at[1] == "captcha" else "#otp"] = ""
        return e

    # driver
    def scope(self, frame):
        pass

    def count(self, sel):
        v = self.elements().get(sel)
        return 0 if v is None else (len(v) if isinstance(v, list) else 1)

    def text(self, sel):
        v = self.elements().get(sel)
        return v if isinstance(v, str) else None

    def texts(self, sel):
        v = self.elements().get(sel)
        return list(v) if isinstance(v, list) else ([v] if isinstance(v, str) else [])

    def _one(self, op, sel):
        self.ops.append((op, sel))
        if self.count(sel) != 1:
            raise spat4.Halt("not_one")

    def _maybe_raise(self, op, sel):
        if self.raise_on and self.raise_on[:2] == (op, sel):
            raise self.raise_on[2]

    def goto(self, url):
        self.ops.append(("goto", url))
        self.screen = "login" if url == SELS["login"]["url"] else "unknown"

    def fill(self, sel, value):
        self._one("fill", sel)
        self.filled[sel] = value
        self._maybe_raise("fill", sel)

    def select(self, sel, value):
        self._one("select", sel)
        self.filled[sel] = value

    def check(self, sel):
        self._one("check", sel)
        self.checked.append(int(sel.split("_")[1]))

    def click(self, sel):
        self._one("click", sel)
        s = self.screen
        if (s, sel) == ("confirm", "#vote"):
            self.pressed += 1
            self.screen = self.done_to
        else:
            nxt = {("login", "#login_btn"): self.login_to, ("home", "#to_inq"): "inquiry",
                   ("inquiry", "#to_entry"): "entry", ("home", "#to_entry"): "entry", ("entry", "#to_confirm"): "confirm",
                   ("done", "#to_home"): "home", ("inquiry", "#to_home"): "home", ("home", "#to_home"): "home"}
            self.screen = nxt.get((s, sel), s)
            if sel == "#to_entry":
                self.checked = []
            if self.screen == "confirm" and self.on_confirm:
                self.on_confirm()
        self._maybe_raise("click", sel)

    def n(self, op, sel) -> int:
        return self.ops.count((op, sel))


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Loader:
    def __init__(self, value=SEC):
        self.calls, self.value = 0, value

    def __call__(self, root):
        self.calls += 1
        return self.value


@pytest.fixture(autouse=True)
def _no_real_browser_or_dpapi(monkeypatch, request):
    """本物のブラウザを開かない。DPAPI は cred の tmp の往復のテストだけ。"""
    def no_browser(*a, **k):
        raise AssertionError("本物のブラウザを開こうとした")

    monkeypatch.setattr(spat4, "PlaywrightDriver", no_browser)
    if not request.node.name.startswith("test_cred_"):
        def no_dpapi(*a, **k):
            raise AssertionError("DPAPI を呼んだ")

        monkeypatch.setattr(cred, "dpapi", no_dpapi)


def mk(race=OI11, t="UMAREN", nums=(3, 5), amount=500, mode="spat4", post="20:15"):
    p = datetime(2026, 11, 5, int(post[:2]), int(post[3:]), tzinfo=JST)
    return guard.Bet(DAY, race, t, tuple(nums), amount, "spat4", mode, p)


def setup(root: Path, *, arm=True, cred_file=True, verified=True, sels=None, cap=3000, arm_date=DAY):
    (root / "config").mkdir(parents=True, exist_ok=True)
    p = root / "config" / "spat4_selectors.json"
    p.write_text(json.dumps(SELS if sels is None else sels, ensure_ascii=False), encoding="utf-8")
    d = root / "data" / "nar_bet"
    d.mkdir(parents=True, exist_ok=True)
    if arm:
        (d / f"armed_spat4_{DAY}.json").write_text(json.dumps({"date": arm_date, "day_cap": cap}), encoding="utf-8")
    if cred_file:
        (d / "cred.bin").write_bytes(b"dummy, not dpapi")
    if verified:
        (d / "spat4_verified.json").write_text(json.dumps({"sha256": hashlib.sha256(p.read_bytes()).hexdigest()}),
                                               encoding="utf-8")
    return p


def go(root, world, bets=None, loader=None, now=NOW):
    clock = Clock()
    loader = loader or Loader()
    res = spat4.place(bets or [mk()], root=root, now=now, driver_factory=world, load_secrets=loader, clock=clock,
                      sleep=clock.sleep)
    return res, loader


def ledger(root):
    return guard.read_rows(root, DAY)


def all_text(root: Path) -> str:
    out = []
    for p in root.rglob("*"):
        if p.is_file() and p.suffix != ".bin":
            out.append(p.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(out)


def stopped(root) -> bool:
    return guard.stop_reason(root) is not None


# ---- 本番の道筋 ----------------------------------------------------------------------------------
def test_live_happy_path(tmp_path):
    setup(tmp_path)
    w = World()
    res, loader = go(tmp_path, w)
    r = res[0]
    assert (r["status"], r["live"], r["stop"], r["reasons"]) == ("ok", True, False, [])
    assert w.pressed == 1 and w.opened == 1 and w.closed == 1 and loader.calls == 1
    assert w.headless is False  # 既定は窓を出す
    assert w.filled["#sub"] == SEC.subscriber and w.filled["#uid"] == SEC.user_id and w.filled["#pin"] == SEC.pin
    assert (w.filled["#jyo"], w.filled["#race"], w.filled["#type"], w.filled["#amount"]) == ("44", "11", "6", "5")
    assert ("check", "#u1_3") in w.ops and ("check", "#u2_5") in w.ops
    i_inq, i_entry = w.ops.index(("click", "#to_inq")), w.ops.index(("click", "#to_entry"))
    i_conf, i_pin, i_vote = w.ops.index(("click", "#to_confirm")), w.ops.index(("fill", "#pin")), w.ops.index(("click", "#vote"))
    assert i_inq < i_entry < i_conf < i_pin < i_vote  # 照会 → 入力 → 確認 → 暗証番号 → 押す
    rows = ledger(tmp_path)
    assert [x["kind"] for x in rows] == ["intent", "result"]
    assert rows[0]["live"] is True and rows[0]["mode"] == "spat4" and rows[1]["status"] == "ok"
    assert rows[1]["receipt"] == "88001234"  # 受付番号は記録にだけ
    assert "88001234" not in json.dumps(res) and not stopped(tmp_path)
    assert not guard.lock_path(tmp_path).exists()


def test_ordered_type_uses_arrow_and_order(tmp_path):
    setup(tmp_path)
    w = World()
    res, _ = go(tmp_path, w, [mk(t="UMATAN", nums=(5, 3))])
    assert res[0]["status"] == "ok"
    assert w.ops.index(("check", "#u1_5")) < w.ops.index(("check", "#u2_3"))


def test_fullwidth_confirm_text_still_matches(tmp_path):
    setup(tmp_path)
    w = World(confirm={"numbers": "３－５", "amount": "５００円", "race": "１１Ｒ", "date": "11月 5日"})
    assert go(tmp_path, w)[0][0]["status"] == "ok"


def test_two_bets_share_one_login(tmp_path):
    setup(tmp_path)
    w = World(rows_after=["大井 11R 馬連 3-5 500円"])
    res, loader = go(tmp_path, w, [mk(), mk(race=OI10, post="19:45")])
    assert [r["status"] for r in res] == ["ok", "ok"]
    assert w.opened == 1 and w.n("click", "#login_btn") == 1 and w.pressed == 2 and loader.calls == 1


# ---- 門が欠ければ dry(ブラウザを開かない・秘密を戻さない) -------------------------------------------
def _bad_sels():
    s = json.loads(json.dumps(SELS))
    del s["confirm"]["items"]["total"]
    return s


@pytest.mark.parametrize("kw,code", [
    ({"arm": False}, "no_arm"), ({"cred_file": False}, "no_cred"), ({"verified": False}, "not_verified"),
    ({"sels": {**SELS, "provisional": True}}, "selectors_provisional"), ({"sels": _bad_sels()}, "selectors_bad"),
    ({"arm_date": "20261106"}, "no_arm"), ({"cap": 30100}, "no_arm"), ({"cap": 50}, "no_arm"), ({"cap": 3050}, "no_arm")])
def test_missing_gate_item_is_dry_without_browser(tmp_path, kw, code):
    setup(tmp_path, **kw)
    w = World()
    res, loader = go(tmp_path, w)
    assert res[0]["status"] == "dry" and res[0]["live"] is False and code in res[0]["reasons"][0]
    assert w.opened == 0 and loader.calls == 0  # ブラウザを開かず、秘密も戻さない
    rows = ledger(tmp_path)
    assert rows[0]["kind"] == "intent" and rows[0]["live"] is False
    assert rows[1]["status"] == "dry" and code in rows[1]["reason"]
    assert not stopped(tmp_path)


def test_defaults_are_untouched_when_dry(tmp_path, monkeypatch):
    setup(tmp_path, arm=False)
    calls = []
    monkeypatch.setattr(cred, "load", lambda *a, **k: calls.append(1))
    res = spat4.place([mk()], root=tmp_path, now=NOW)  # 既定の driver(本物は fixture で禁止)と cred.load
    assert res[0]["status"] == "dry" and calls == []


def test_unreadable_secret_is_dry(tmp_path):
    setup(tmp_path)
    w = World()
    res, loader = go(tmp_path, w, loader=Loader(None))
    assert res[0]["status"] == "dry" and "cred_unreadable" in res[0]["reasons"][0]
    assert w.opened == 0 and loader.calls == 1


def test_central_arm_is_not_read(tmp_path):
    setup(tmp_path, arm=False)
    ipat = tmp_path / "data" / "ipat"
    ipat.mkdir(parents=True)
    (ipat / f"armed_{DAY}.json").write_text(json.dumps({"date": "2026-11-05", "day_cap": 3000}), encoding="utf-8")
    w = World()
    res, _ = go(tmp_path, w)
    assert res[0]["status"] == "dry" and "no_arm" in res[0]["reasons"][0] and w.opened == 0
    src = (ROOT / "scripts" / "nar_bet" / "spat4.py").read_text(encoding="utf-8")
    assert "data/ipat" not in src and '"ipat"' not in src and "armed_{" not in src.replace("armed_spat4_{", "")


def test_editing_selectors_after_verify_closes_gate(tmp_path):
    p = setup(tmp_path)
    s = json.loads(p.read_text(encoding="utf-8"))
    s["timeouts"]["screen_sec"] = 4
    p.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    w = World()
    res, loader = go(tmp_path, w)
    assert res[0]["status"] == "dry" and "not_verified" in res[0]["reasons"][0]
    assert w.opened == 0 and loader.calls == 0


def test_stop_refuses_without_browser_or_intent(tmp_path):
    setup(tmp_path)
    guard.make_stop(tmp_path, "前の不明")
    w = World()
    res, loader = go(tmp_path, w)
    assert res[0]["status"] == "refused" and res[0]["reasons"] == ["stop"]
    assert w.opened == 0 and loader.calls == 0 and ledger(tmp_path) == []


def test_lock_busy_refuses(tmp_path):
    setup(tmp_path)
    w = World()
    with guard.locked(tmp_path):
        res, _ = go(tmp_path, w)
    assert res[0]["reasons"] == ["lock"] and w.opened == 0


@pytest.mark.parametrize("bet,code", [(mk(mode="manual"), "bad_mode"), (mk(amount=1100), "over_bet_cap"),
                                      (mk(amount=550), "bad_amount")])
def test_guard_refusals_never_open_browser(tmp_path, bet, code):
    setup(tmp_path)
    w = World()
    res, loader = go(tmp_path, w, [bet])
    assert res[0]["status"] == "refused" and code in res[0]["reasons"]
    assert w.opened == 0 and loader.calls == 0 and ledger(tmp_path) == []


def test_arm_day_cap_is_used(tmp_path):
    setup(tmp_path, cap=400)
    w = World()
    res, _ = go(tmp_path, w)
    assert res[0]["status"] == "refused" and "over_day_cap" in res[0]["reasons"] and w.opened == 0


def test_same_key_from_manual_is_duplicate(tmp_path):
    setup(tmp_path)
    b = mk()
    guard.write_intent(tmp_path, guard.Bet(b.date, b.race_id, b.bet_type, (5, 3), 500, "jra_nar", "manual", b.post),
                       cfg=guard.load_cfg(tmp_path), now=NOW)
    w = World()
    res, _ = go(tmp_path, w, [b])
    assert res[0]["status"] == "refused" and "duplicate" in res[0]["reasons"] and w.opened == 0


def test_dry_does_not_block_a_later_live(tmp_path):
    setup(tmp_path, arm=False)
    assert go(tmp_path, World())[0][0]["status"] == "dry"
    setup(tmp_path)
    assert go(tmp_path, World())[0][0]["status"] == "ok"


# ---- 押さない・止まる ------------------------------------------------------------------------------
def test_existing_bet_in_inquiry_stops(tmp_path):
    setup(tmp_path)
    w = World(rows_before=["11/05 大井 11R 馬連 1-2 100円"])
    res, _ = go(tmp_path, w)
    r = res[0]
    assert (r["status"], r["reasons"], r["stop"]) == ("refused", ["existing_in_inquiry"], True)
    assert w.pressed == 0 and ("click", "#to_entry") not in w.ops and stopped(tmp_path)
    assert ledger(tmp_path)[-1]["status"] == "refused"


def test_other_races_in_inquiry_do_not_stop(tmp_path):
    setup(tmp_path)
    w = World(rows_before=["大井 1R 馬連 3-5 500円", "船橋 11R 馬連 3-5 500円"])
    assert go(tmp_path, w)[0][0]["status"] == "ok"


@pytest.mark.parametrize("over", [{"date": "11月6日"}, {"venue": "船橋"}, {"race": "1R"}, {"type": "ワイド"},
                                  {"numbers": "3-6"}, {"amount": "5,000円"}, {"total": "1,000円"}, {"amount": ""}])
def test_confirm_mismatch_never_presses(tmp_path, over):
    setup(tmp_path)
    w = World(confirm=over)
    res, _ = go(tmp_path, w)
    r = res[0]
    assert r["status"] == "refused" and r["reasons"][0].startswith("confirm_mismatch:") and r["stop"]
    assert list(over)[0] in r["reasons"][0]
    assert w.pressed == 0 and ("fill", "#pin") not in w.ops and stopped(tmp_path)


def test_confirm_with_two_rows_never_presses(tmp_path):
    setup(tmp_path)
    w = World(confirm_rows=2)
    res, _ = go(tmp_path, w)
    assert res[0]["reasons"] == ["confirm_mismatch:rows"] and w.pressed == 0 and stopped(tmp_path)


def test_missing_confirm_item_never_presses(tmp_path):
    setup(tmp_path)
    w = World()
    real = w.elements

    def without_total():
        e = real()
        e.pop("#cf_total", None)
        return e

    w.elements = without_total
    res, _ = go(tmp_path, w)
    assert res[0]["reasons"] == ["confirm_mismatch:total"] and w.pressed == 0


@pytest.mark.parametrize("receipt", [None, "受付", ""])
def test_no_receipt_and_not_in_inquiry_is_unknown_without_resend(tmp_path, receipt):
    setup(tmp_path)
    w = World(receipt=receipt, rows_after=[])
    res, _ = go(tmp_path, w, [mk(), mk(race=OI10, post="19:45")])
    r = res[0]
    assert (r["status"], r["reasons"], r["stop"]) == ("unknown", ["receipt_not_found"], True)
    assert w.pressed == 1 and w.n("click", "#vote") == 1 and stopped(tmp_path)
    assert w.n("click", "#to_inq") == 2  # 押した後に照会で探した
    assert res[1]["status"] == "refused" and res[1]["reasons"] == ["stop"]  # 次の買い目も止まる
    assert guard.spent(ledger(tmp_path)) == 500  # 不明も使った額に数える


def test_no_receipt_but_found_in_inquiry_is_ok_and_stops(tmp_path):
    setup(tmp_path)
    w = World(receipt=None, rows_after=["大井 11R 馬連 3-5 500円"])
    res, _ = go(tmp_path, w)
    assert (res[0]["status"], res[0]["reasons"], res[0]["stop"]) == ("ok", ["receipt_unread_found"], True)
    assert w.pressed == 1 and stopped(tmp_path)


def test_unknown_screen_after_press_is_unknown(tmp_path):
    setup(tmp_path)
    w = World(done_to="unknown")
    res, _ = go(tmp_path, w)
    assert res[0]["status"] == "unknown" and res[0]["stop"] and w.pressed == 1 and w.n("click", "#vote") == 1


def test_login_failure_screen_stops_without_retry(tmp_path):
    setup(tmp_path)
    w = World(login_to="unknown")
    res, _ = go(tmp_path, w)
    r = res[0]
    assert (r["status"], r["reasons"], r["stop"]) == ("refused", ["unknown_screen:home"], True)
    assert w.n("click", "#login_btn") == 1 and w.pressed == 0 and w.closed == 1


@pytest.mark.parametrize("at,status", [(("login", "captcha"), "refused"), (("home", "two_factor"), "refused"),
                                       (("confirm", "captcha"), "refused"), (("done", "two_factor"), "unknown")])
def test_captcha_and_two_factor_stop(tmp_path, at, status):
    setup(tmp_path)
    w = World(blocker_at=at)
    res, _ = go(tmp_path, w)
    assert res[0]["status"] == status and res[0]["reasons"] == [at[1]] and res[0]["stop"] and stopped(tmp_path)
    if at[0] == "login":
        assert "#sub" not in w.filled  # 何も入れずに止まる
    assert w.pressed == (1 if status == "unknown" else 0)


def test_unique_selector_missing_stops(tmp_path):
    s = json.loads(json.dumps(SELS))
    s["entry"]["steps"][0]["sel"] = "#no_such"
    setup(tmp_path, sels=s)
    w = World()
    res, _ = go(tmp_path, w)
    assert res[0]["status"] == "refused" and res[0]["reasons"] == ["not_one"] and w.pressed == 0 and stopped(tmp_path)


def test_late_at_the_last_moment_does_not_press(tmp_path):
    setup(tmp_path)
    w = World()
    late = datetime(2026, 11, 5, 20, 13, 59, tzinfo=JST)
    res, _ = go(tmp_path, w, now=lambda: late if w.screen == "confirm" else NOW)
    assert res[0]["status"] == "refused" and res[0]["reasons"] == ["after_deadline"] and not res[0]["stop"]
    assert w.pressed == 0 and not stopped(tmp_path) and w.closed == 1


def test_stop_made_during_the_flow_is_seen_before_pressing(tmp_path):
    setup(tmp_path)
    w = World(on_confirm=lambda: guard.make_stop(tmp_path, "ユーザーが止めた"))
    res, _ = go(tmp_path, w)
    assert res[0]["status"] == "refused" and res[0]["reasons"] == ["stop"] and w.pressed == 0


def _edit_selectors(root: Path):
    p = root / "config" / "spat4_selectors.json"
    s = json.loads(p.read_text(encoding="utf-8"))
    s["timeouts"]["screen_sec"] = 4
    p.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("change,code", [
    (lambda root: spat4.arm_path(root, DAY).unlink(), "gate_changed:no_arm"),  # 途中の disarm
    (lambda root: (root / "data" / "nar_bet" / "cred.bin").unlink(), "gate_changed:no_cred"),
    (_edit_selectors, "gate_changed:not_verified"),  # 途中で選び方を直した
    (lambda root: spat4.arm_path(root, DAY).write_text(json.dumps({"date": DAY, "day_cap": 300}), encoding="utf-8"),
     "over_day_cap")])  # 途中で arm の上限を下げた
def test_gate_closed_mid_flow_never_presses(tmp_path, change, code):
    setup(tmp_path)
    w = World(on_confirm=lambda: change(tmp_path))
    res, _ = go(tmp_path, w, [mk(), mk(race=OI10, post="19:45")])
    r = res[0]
    assert (r["status"], r["reasons"], r["stop"]) == ("refused", [code], False)
    assert w.pressed == 0 and ("fill", "#pin") not in w.ops and not stopped(tmp_path)
    assert ledger(tmp_path)[1]["status"] == "refused"
    assert res[1]["status"] in ("dry", "refused") and w.pressed == 0  # 2 件目も押さない


@pytest.mark.parametrize("sep", [",", " ", "、"])
def test_confirm_numbers_split_differently_never_presses(tmp_path, sep):
    """区切りが比べる前に外れる文字でも、馬単 1→12 と 11→2 を取り違えない。"""
    s = json.loads(json.dumps(SELS))
    s["names"]["num_sep"]["ordered"] = sep
    assert spat4.problems(s) == []
    bet = mk(t="UMATAN", nums=(1, 12))
    setup(tmp_path, sels=s)
    w = World(confirm={"numbers": f"11{sep}2"})
    res, _ = go(tmp_path, w, [bet])
    assert res[0]["status"] == "refused" and res[0]["reasons"] == ["confirm_mismatch:numbers"]
    assert w.pressed == 0 and stopped(tmp_path)
    other = tmp_path / "same"
    setup(other, sels=s)
    w2 = World(confirm={"numbers": f"１{sep}１２"})  # 同じ組番なら(全角でも)押す
    assert go(other, w2, [bet])[0][0]["status"] == "ok" and w2.pressed == 1


@pytest.mark.parametrize("sep", ["", "1"])
def test_num_sep_that_joins_numbers_is_a_shape_problem(sep):
    s = json.loads(json.dumps(SELS))
    s["names"]["num_sep"]["ordered"] = sep
    assert "names.num_sep" in spat4.problems(s)


def test_stop_write_failure_still_halts_the_rest_of_the_run(tmp_path, monkeypatch, capsys):
    setup(tmp_path)

    def no_stop(root, reason):
        raise OSError("disk full")

    monkeypatch.setattr(guard, "make_stop", no_stop)
    w = World(receipt=None, rows_after=[])
    res, _ = go(tmp_path, w, [mk(), mk(race=OI10, post="19:45")])
    assert (res[0]["status"], res[0]["stop"], res[0].get("stop_failed")) == ("unknown", True, True)
    assert res[1]["status"] == "refused" and res[1]["reasons"] == ["stop"]
    assert w.pressed == 1 and not stopped(tmp_path)  # 印は無いが、この起動の 2 件目は押さない
    text = spat4.describe(res[0])
    assert "作れなかった" in text and "止めの印を作った" not in text


def test_ledger_write_failure_with_stop_failure_still_halts(tmp_path, monkeypatch):
    setup(tmp_path)
    real = guard._append_line

    def fail_results(path, row):
        if row.get("kind") == "result":
            raise OSError("disk full")
        return real(path, row)

    monkeypatch.setattr(guard, "_append_line", fail_results)
    monkeypatch.setattr(guard, "make_stop", lambda root, reason: (_ for _ in ()).throw(OSError("disk full")))
    w = World(rows_after=["大井 11R 馬連 3-5 500円"])
    res, _ = go(tmp_path, w, [mk(), mk(race=OI10, post="19:45")])
    assert res[0]["ledger"] == "write_failed" and res[0]["stop_failed"] and res[1]["reasons"] == ["stop"]
    assert w.pressed == 1


def test_timeout_after_press_is_unknown_and_stops(tmp_path):
    setup(tmp_path)
    w = World(raise_on=("click", "#vote", TimeoutError("Timeout 1000ms exceeded")))
    res, _ = go(tmp_path, w)
    assert res[0]["status"] == "unknown" and res[0]["reasons"] == ["error:TimeoutError"] and res[0]["stop"]
    assert w.pressed == 1 and stopped(tmp_path) and ledger(tmp_path)[-1]["status"] == "unknown"


def test_result_write_failure_after_press_makes_stop(tmp_path, monkeypatch):
    setup(tmp_path)
    real = guard._append_line

    def fail_results(path, row):
        if row.get("kind") == "result":
            raise OSError("disk full")
        return real(path, row)

    monkeypatch.setattr(guard, "_append_line", fail_results)
    w = World()
    res, _ = go(tmp_path, w)
    assert res[0]["ledger"] == "write_failed" and res[0]["stop"] and w.pressed == 1 and stopped(tmp_path)
    monkeypatch.setattr(guard, "_append_line", real)
    w2 = World()
    res2, _ = go(tmp_path, w2, [mk(race=OI10, post="19:45")])
    assert res2[0]["reasons"] == ["stop"] and w2.opened == 0
    assert guard.spent(ledger(tmp_path)) == 500  # 結果の無い intent も使った額に数える


def test_intent_write_failure_never_opens_browser(tmp_path, monkeypatch):
    setup(tmp_path)

    def fail(path, row):
        raise OSError("disk full")

    monkeypatch.setattr(guard, "_append_line", fail)
    w = World()
    res, loader = go(tmp_path, w)
    assert res[0]["reasons"] == ["ledger_write_failed"] and w.opened == 0


def test_exception_text_never_leaks_secrets(tmp_path, capsys):
    setup(tmp_path)
    w = World(raise_on=("fill", "#sub", RuntimeError(f"fill failed value={SEC.subscriber} pin={SEC.pin} id={SEC.user_id}")))
    rc = spat4.main(["buy", "--date", "2026-11-05", "--race", OI11, "--type", "馬連", "--num", "3-5", "--amount", "500",
                     "--post", "20:15"], root=tmp_path, now=NOW, driver_factory=w, load_secrets=Loader())
    out = capsys.readouterr()
    assert rc == 1
    text = out.out + out.err + all_text(tmp_path)
    assert "RuntimeError" in text
    for s in SECRET_STRS:
        assert s not in text
    assert repr(SEC) == str(SEC) == "Secrets(<伏せた>)"
    assert stopped(tmp_path) and ledger(tmp_path)[-1]["status"] == "unknown"


def test_main_buy_dry_prints_plain_words(tmp_path, capsys):
    setup(tmp_path, arm=False)
    rc = spat4.main(["buy", "--date", "2026-11-05", "--race", OI11, "--type", "UMAREN", "--num", "3-5", "--amount", "500",
                     "--post", "20:15"], root=tmp_path, now=NOW, driver_factory=World(), load_secrets=Loader())
    out = capsys.readouterr().out
    assert rc == 0 and "試し(買わない)" in out and "arm が無い" in out


# ---- 選び方・verify --------------------------------------------------------------------------------
def test_test_selectors_have_no_problems():
    assert spat4.problems(SELS) == []


def test_shipped_selectors_are_provisional_but_well_formed(tmp_path):
    shipped = json.loads((ROOT / "config" / "spat4_selectors.json").read_text(encoding="utf-8"))
    assert "仮の値" in shipped["_comment"] and "Claude はログインして確かめられない" in shipped["_comment"]
    assert "verify" in shipped["_comment"] and shipped["provisional"] is True
    assert spat4.problems(shipped) == ["provisional", "login.url_placeholder"]
    filled = {**shipped, "provisional": False, "login": {**shipped["login"], "url": "https://spat4.test/login"}}
    assert spat4.problems(filled) == []  # 埋めれば形は通る
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "spat4_selectors.json").write_bytes((ROOT / "config" / "spat4_selectors.json").read_bytes())
    missing, _, sels = spat4.gate(tmp_path, DAY, guard.load_cfg(tmp_path))
    assert "selectors_provisional" in missing and "selectors_bad" in missing and sels is None


@pytest.mark.parametrize("change,code", [
    (lambda s: s["login"].update(url="http://spat4.test/login"), "login.url"),
    (lambda s: s["login"].update(url="https://u:p@spat4.test/login"), "login.url"),
    (lambda s: s["login"].update(url="https://spat4.test/login?id=1"), "login.url"),
    (lambda s: s["confirm"]["expect"].update(amount="{pin}"), "confirm.expect"),
    (lambda s: s["confirm"]["expect"].update(amount="{amount.__class__}"), "confirm.expect"),
    (lambda s: s["entry"]["steps"].append({"do": "eval", "sel": "x"}), "entry.steps"),
    (lambda s: s["entry"]["steps"].append({"do": "fill", "sel": "#x", "value": "{subscriber}"}), "entry.steps"),
    (lambda s: s["entry"]["steps"].append({"do": "each_number", "steps": [
        {"do": "each_number", "steps": [{"do": "click", "sel": "#a"}]}]}), "entry.steps"),
    (lambda s: s["done"].update(receipt_pattern="(["), "done.receipt_pattern"),
    (lambda s: s["blockers"].update(captcha=[]), "blockers.captcha"),
    (lambda s: s.pop("done"), "done")])
def test_selector_shape_problems(change, code):
    s = json.loads(json.dumps(SELS))
    change(s)
    assert code in spat4.problems(s)


def test_verify_records_hash_only_on_typed_verify(tmp_path, capsys):
    p = setup(tmp_path, verified=False)
    vp = spat4.verified_path(tmp_path)
    assert not spat4.verify(tmp_path, ask=lambda _: "VERIFY", isatty=lambda: False) and not vp.exists()
    assert not spat4.verify(tmp_path, ask=lambda _: "verify", isatty=lambda: True) and not vp.exists()

    def eof(_):
        raise EOFError

    assert not spat4.verify(tmp_path, ask=eof, isatty=lambda: True) and not vp.exists()
    assert spat4.verify(tmp_path, ask=lambda _: " VERIFY ", isatty=lambda: True, now=lambda: NOW)
    assert json.loads(vp.read_text(encoding="utf-8"))["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
    assert "not_verified" not in spat4.gate(tmp_path, DAY, guard.load_cfg(tmp_path))[0]


def test_verify_refuses_provisional(tmp_path):
    setup(tmp_path, verified=False, sels={**SELS, "provisional": True})
    assert not spat4.verify(tmp_path, ask=lambda _: "VERIFY", isatty=lambda: True)
    assert not spat4.verified_path(tmp_path).exists()


# ---- arm・disarm・check -----------------------------------------------------------------------------
def test_arm_and_disarm(tmp_path, capsys):
    assert spat4.main(["arm", "--date", "2026-11-05", "--day-cap", "3000"], root=tmp_path, now=NOW) == 0
    p = spat4.arm_path(tmp_path, DAY)
    assert json.loads(p.read_text(encoding="utf-8"))["day_cap"] == 3000
    assert spat4.armed_cap(tmp_path, DAY, guard.load_cfg(tmp_path)) == 3000
    assert "まだ dry" in capsys.readouterr().out
    assert spat4.main(["disarm", "--date", "2026-11-05"], root=tmp_path, now=NOW) == 0 and not p.exists()


@pytest.mark.parametrize("cap", ["30100", "50", "3050", "0"])
def test_arm_refuses_bad_cap(tmp_path, cap):
    assert spat4.main(["arm", "--date", "2026-11-05", "--day-cap", cap], root=tmp_path, now=NOW) == 1
    assert not spat4.arm_path(tmp_path, DAY).exists()


def test_check_shows_only_presence(tmp_path, capsys):
    setup(tmp_path)
    assert spat4.main(["check", "--date", "2026-11-05"], root=tmp_path, now=NOW) == 0  # DPAPI を呼ばない(fixture)
    out = json.loads(capsys.readouterr().out)
    assert out["本番になる"] is True and out["秘密の登録"] is True and out["arm の 1 日の上限"] == 3000
    assert out["選び方"]["verified"] is True and out["欠けている物"] == []


def test_check_lists_missing_in_plain_words(tmp_path, capsys):
    setup(tmp_path, arm=False, verified=False)
    spat4.main(["check"], root=tmp_path, now=NOW)
    out = json.loads(capsys.readouterr().out)
    assert out["本番になる"] is False and len(out["欠けている物"]) == 2


def test_explain():
    assert "一致しない" in spat4.explain("confirm_mismatch:amount") and "amount" in spat4.explain("confirm_mismatch:amount")
    assert "arm が無い" in spat4.explain("gate:no_arm,not_verified")
    assert spat4.explain("duplicate") == guard.explain("duplicate")


# ---- probe -------------------------------------------------------------------------------------------
RAW = {"pages_open": 1, "frames": [{
    "frame": "main", "path": "/keiba/pc/vote?session=1234567890&id=abc#frag", "title": "SPAT4 加入者 80421357 様",
    "fields": [{"tag": "input", "name": "MEMBERNUMR", "id": "sub", "type": "text", "value": "80421357", "innerText": "x"},
               {"tag": "input", "name": "PASS", "id": None, "type": "password", "value": "7319"}],
    "buttons": [{"tag": "button", "name": None, "id": "login", "type": "submit",
                 "text": "ログインする 残高 1,234,567 円 口座 12-3456-78 ここから先は長い本文なので切る"},
                {"tag": "a", "id": "acct_99887766", "text": "番号 123 456 789", "href": "/x?token=abc"},
                {"tag": "a", "id": "m_uid", "text": "利用者ID u5k3m9x2"},
                {"tag": "a", "id": "m_bal", "text": "残高 12,345円"},
                {"tag": "a", "id": "m_name", "text": "工藤 様"},
                {"tag": "a", "id": "to_inq", "text": "照会"},
                {"tag": "button", "id": "b2", "type": "button", "text": "受付 4321 残 500円 ab12cd"}],
    "ids": [{"tag": "div", "id": "acct_99887766", "class": "secret"}],
    "body": "本文の全部 u5k3m9x2", "innerText": "全体の本文", "html": "<html>u5k3m9x2</html>"}]}
RAW["frames"][0]["path"] = "/keiba/pc;jsessionid=AB12CD34EF56AB78CD90EF12AB34CD56"
RAW["frames"].append({"frame": "sub", "path": "/menu", "title": "u5k3m9x2 様のメニュー", "fields": [], "buttons": []})


class ProbeDriver:
    def __init__(self):
        self.visited, self.headless, self.shots = [], None, 0

    def __call__(self, headless=True, timeout_ms=0):
        self.headless = headless
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def goto(self, url):
        self.visited.append(url)

    def snapshot(self):
        self.shots += 1
        return json.loads(json.dumps(RAW))


def _files(root: Path) -> set[Path]:
    return {p for p in root.rglob("*") if p.is_file()}


def test_probe_keeps_only_allowed_attributes(tmp_path):
    before = _files(tmp_path)
    drv = ProbeDriver()
    answers = iter(["", "ログイン画面 80421357", "q"])
    path = spat4.probe(tmp_path, driver_factory=drv, ask=lambda _: next(answers), out=lambda *_: None,
                       now=lambda: NOW)
    assert drv.headless is False and drv.visited == [] and drv.shots == 2  # 仮の URL は開かない
    new = _files(tmp_path) - before
    assert new == {path}
    assert path.relative_to(tmp_path / "data" / "nar_bet" / "spat4_probe")
    text = path.read_text(encoding="utf-8")
    obj = json.loads(text)
    assert len(obj["pages"]) == 2
    for bad in ('"value"', "innerText", '"body"', '"html"', "本文の全部", "全体の本文", '"class"', '"href"', "token",
                "session", "?", "#frag", '"path"', '"title"', '"ids"', "/keiba", "AB12CD34", "メニュー", "12,345",
                "12345", "4321", "500", "ab12cd", "工藤", "利用者ID"):
        assert bad not in text, bad
    for s in SECRET_STRS:
        assert s not in text
    assert not re.search(r"\d{6,}", text)

    def strings(v):
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            for x in v.values():
                yield from strings(x)
        elif isinstance(v, list):
            for x in v:
                yield from strings(x)

    copied = [s for pg in obj["pages"] for s in strings({"label": pg["label"], "frames": pg["frames"]})]
    assert copied and not any(sum(c.isdigit() for c in m.group()) >= 6
                              for s in copied for m in re.finditer(r"\d(?:[\d\-\s.,/・]*\d)?", s))
    page = obj["pages"][0]["frames"][0]
    assert set(page) == {"frame", "error", "fields", "buttons"}  # 題・URL・ほかの要素の id は写さない
    assert page["fields"][0] == {"tag": "input", "name": "MEMBERNUMR", "id": "sub", "type": "text"}
    assert all(b["text"] is None or len(b["text"]) <= 20 for b in page["buttons"])
    assert page["buttons"][0]["text"].startswith("ログインする")
    by_id = {b["id"]: b["text"] for b in page["buttons"]}
    assert by_id["to_inq"] == "照会"  # リンクの短い言葉は残す(選び方を埋める手がかり)
    assert by_id["m_uid"] is None and by_id["m_bal"] is None and by_id["m_name"] is None
    assert by_id["b2"] == "受付 <数字> 残 <数字>円 <英数字>"[:20]
    assert obj["pages"][1]["label"] == "ログイン画面 <数字>"


def test_mask_text_and_plain_words():
    assert spat4.mask_text("利用者ID u5k3m9x2 残高 12,345円 受付 0042 残 500 円") == \
        "利用者ID <英数字> 残高 <数字>円 受付 <数字> 残 <数字> 円"
    assert spat4.mask_text("投票 確認 ABCDEF 11R 3-5") == "投票 確認 ABCDEF 11R 3-5"  # 英字だけ・短い番号は残す
    assert spat4.mask("btn01_sub") == "btn01_sub"  # 欄の属性は 6 桁からだけ(名前を壊さない)
    for ok in ("照会", "投票メニュー", "ログアウト"):
        assert spat4.plain_words(ok)
    for ng in ("u5k3m9x2", "利用者ID", "工藤 様", "工藤さん", "残高 500円", "3", "", None, "あ" * 21):
        assert not spat4.plain_words(ng)


def test_probe_opens_given_url_and_refuses_bad_url(tmp_path):
    drv = ProbeDriver()
    spat4.probe(tmp_path, url="https://spat4.test/login", driver_factory=drv, ask=lambda _: "q", out=lambda *_: None)
    assert drv.visited == ["https://spat4.test/login"]
    for bad in ("http://spat4.test/", "https://me:pw@spat4.test/"):
        with pytest.raises(spat4.Spat4Error):
            spat4.probe(tmp_path, url=bad, driver_factory=ProbeDriver(), ask=lambda _: "q", out=lambda *_: None)
    assert not (tmp_path / "data").exists() or not list((tmp_path / "data").rglob("*.json"))


def test_probe_dir_is_git_ignored():
    r = subprocess.run(["git", "check-ignore", "-q", "data/nar_bet/spat4_probe/x.json"], cwd=ROOT,
                       capture_output=True)
    if r.returncode != 0:
        pytest.xfail("要対応: .gitignore に data/nar_bet/ が無い(本体が足す)")


# ---- コードの検査 -----------------------------------------------------------------------------------
def test_code_has_no_recording_or_profile_words():
    for name in ("spat4.py", "cred.py"):
        src = (ROOT / "scripts" / "nar_bet" / name).read_text(encoding="utf-8")
        for pat in (r"trac(e|ing)", r"\bhar\b", r"record_", r"screenshot", r"video", r"persistent", r"storage_state",
                    r"user_data_dir"):
            assert not re.search(pat, src, re.IGNORECASE), (name, pat)
    src = (ROOT / "scripts" / "nar_bet" / "spat4.py").read_text(encoding="utf-8")
    assert "new_context(" in src and "deposit" not in src.lower() and "入金指示はしない" in src


def test_nar_bet_does_not_name_the_central_buyer():
    for p in (ROOT / "scripts" / "nar_bet").glob("*.py"):
        assert "ipat_buy" not in p.read_text(encoding="utf-8"), p.name


# ---- 秘密(tmp の DPAPI の往復だけ) --------------------------------------------------------------------
DUMMY = {"subscriber": "80421357", "user_id": "u5k3m9x2", "pin": "7319"}


def test_cred_roundtrip_is_encrypted(tmp_path):
    from notify import cred as notify_cred
    from paddock import credential

    cred.save(DUMMY, tmp_path)
    raw = cred.cred_path(tmp_path).read_bytes()
    for v in DUMMY.values():
        assert v.encode() not in raw
    s = cred.load(tmp_path)
    assert (s.subscriber, s.user_id, s.pin) == (DUMMY["subscriber"], DUMMY["user_id"], DUMMY["pin"])
    for ent in (None, notify_cred.ENTROPY, credential.ENTROPY):
        with pytest.raises(OSError):
            cred.dpapi(raw, protect=False, entropy=ent)


def test_cred_missing_broken_incomplete(tmp_path):
    assert cred.load(tmp_path) is None and cred.load_dict(tmp_path) == {}
    cred.cred_path(tmp_path).parent.mkdir(parents=True)
    cred.cred_path(tmp_path).write_bytes(b"not dpapi")
    assert cred.load(tmp_path) is None and cred.load_dict(tmp_path) is None
    with pytest.raises(ValueError):
        cred.save({"subscriber": "1", "user_id": "2"}, tmp_path)
    with pytest.raises(ValueError):
        cred.save({**DUMMY, "pin": "73 19"}, tmp_path)


def test_cred_set_status_clear(tmp_path, capsys):
    answers = iter([DUMMY["subscriber"], DUMMY["user_id"], DUMMY["pin"], DUMMY["pin"]])
    assert cred.main(["set"], tmp_path, ask=lambda _: next(answers)) == 0
    assert cred.load(tmp_path).pin == DUMMY["pin"]
    answers = iter(["", "", "1111", "2222"])  # Enter で今のまま、暗証番号の食い違いは登録しない
    assert cred.main(["set"], tmp_path, ask=lambda _: next(answers)) == 1
    assert cred.load(tmp_path).pin == DUMMY["pin"]
    answers = iter(["", "", "1111", "1111"])
    assert cred.main(["set"], tmp_path, ask=lambda _: next(answers)) == 0
    assert cred.load(tmp_path).pin == "1111" and cred.load(tmp_path).subscriber == DUMMY["subscriber"]
    cred.main(["status"], tmp_path)
    out = capsys.readouterr().out
    for v in (*DUMMY.values(), "1111"):
        assert v not in out
    assert json.loads(out.strip().splitlines()[-1]) == {"登録": True, "戻せる": True,
                                                         "鍵": {"subscriber": True, "user_id": True, "pin": True}}
    assert cred.main(["clear"], tmp_path) == 0 and not cred.cred_path(tmp_path).exists()


def test_cred_set_refuses_empty_or_bad_shape(tmp_path):
    answers = iter(["", "x"])
    assert cred.main(["set"], tmp_path, ask=lambda _: next(answers)) == 1
    answers = iter(["80 421357"])
    assert cred.main(["set"], tmp_path, ask=lambda _: next(answers)) == 1
    assert not cred.cred_path(tmp_path).exists()
