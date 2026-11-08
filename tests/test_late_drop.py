"""phase242 締切直前の急落に乗る自動投票(late_drop.py)。JV-Link・lock・TARGET・IPAT は差し替える(本物は呼ばない)。
テストは Claude Code のシェルで走ることがある(環境に CLAUDECODE が付く)ので、送りの判定には env を明示して渡す。"""
import contextlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import ipat_auto  # noqa: E402
import ipat_buy as ipat  # noqa: E402
import jvlink_lock  # noqa: E402
import late_drop as ld  # noqa: E402
from jvodds import o1, o2, o4  # noqa: E402

JST = timezone(timedelta(hours=9))
DAY = "2026-11-14"
RID = "202605050501"
OTHER = "202608050501"
POST = datetime(2026, 11, 14, 12, 0, tzinfo=JST)
CFG = ld.load_config()
SECRET = "SECRET-PIN-9999"
NOENV: dict = {}


def s(x):
    return timedelta(seconds=x)


# ---- 仕様どおりのレコード ----------------------------------------------------------------------------
def head(kind_id: str, announced: str, n: int) -> str:
    return kind_id + "1" + "20261114" + "2026" + "1114" + "05" + "05" + "05" + "01" + announced + f"{n:02d}{n:02d}"


def o1_line(announced: str, win: dict, n: int | None = None, sale: str = "7") -> str:
    n = n or len(win)
    h = head("O1", announced, n) + sale + "77" + " "
    assert len(h) == 43
    w = "".join(f"{k:02d}{v if isinstance(v, str) else f'{int(round(v * 10)):04d}'}{i + 1:02d}" for i, (k, v) in enumerate(sorted(win.items())))
    p = "".join(f"{k:02d}{11:04d}{15:04d}{i + 1:02d}" for i, k in enumerate(sorted(win)))
    rec = h + w.ljust(224) + p.ljust(336) + " " * 324 + f"{1000:011d}" * 2 + f"{0:011d}"
    assert len(rec) == o1.RECORD_LEN
    return rec


def pair_line(kind_id: str, announced: str, pairs: dict, n: int = 16, sale: str = "7") -> str:
    count, length = (153, o2.RECORD_LEN) if kind_id == "O2" else (306, o4.RECORD_LEN)
    h = head(kind_id, announced, n) + sale
    assert len(h) == 40
    body = "".join(f"{a:02d}{b:02d}{v if isinstance(v, str) else f'{int(round(v * 10)):06d}'}{i + 1:03d}"
                   for i, ((a, b), v) in enumerate(sorted(pairs.items())))
    rec = h + body.ljust(count * 13) + f"{5000:011d}"
    assert len(rec) == length
    return rec


def test_record_builders_parse():
    assert o1.parse_o1(o1_line("11141150", {1: 2.5})).win[0][1].value == 2.5
    assert o2.parse_o2(pair_line("O2", "11141150", {(1, 2): 8.8})).pairs[0][0] == "01-02"
    assert o4.parse_o4(pair_line("O4", "11141150", {(2, 1): 9.9})).pairs[0][0] == "02-01"


# ---- 差し替え ------------------------------------------------------------------------------------------
class FakeProc:
    def __init__(self, pid=4242, hang=False):
        self.pid, self.hang, self.killed = pid, hang, False

    def wait(self, timeout=None):
        if self.hang:
            import subprocess
            raise subprocess.TimeoutExpired("ps", timeout)
        return 0

    def kill(self):
        self.killed = True


def fake_popen(summary: dict, lines: dict, hang=False, seen=None):
    def popen(key, prefix, summ, specs):
        if seen is not None:
            seen.append((key, list(specs)))
        for spec, ls in lines.items():
            Path(f"{prefix}_{spec}.txt").write_text("\n".join(f"x\t{ln}" for ln in ls), encoding="cp932")
        summ.write_text(json.dumps(summary), encoding="utf-8")
        return FakeProc(hang=hang)
    return popen


class FakeHolder:
    def __init__(self):
        self.child = None

    def note_child(self, pid):
        self.child = pid


def fake_hold(holder=None, busy=False, seen=None):
    @contextlib.contextmanager
    def hold(who, until=None, blocked=None, sleep=None):
        if seen is not None:
            seen.append({"who": who, "until": until, "sleep": sleep, "blocked": blocked})
        if busy:
            raise jvlink_lock.LockBusy("JV-Link を取れない(時間割: 調教の取得の前後)")
        yield holder or FakeHolder()
    return hold


def ok_summary(rc34=0):
    return {"init_rc": 0, "specs": {"0B31": {"open_rc": 0, "read_rc": 0}, "0B32": {"open_rc": 0, "read_rc": 0},
                                    "0B34": {"open_rc": rc34, "read_rc": 0}}}


def three(ann: str, win: dict, uren: dict, utan: dict) -> dict:
    return {"0B31": [o1_line(ann, win, n=16)], "0B32": [pair_line("O2", ann, uren)], "0B34": [pair_line("O4", ann, utan)]}


def act(slot="T10", n=1, rid=RID, post=POST):
    c = CFG["t10"] if slot == "T10" else CFG["tl"]
    return {"race_id": rid, "slot": slot, "attempt": n, "post": post, "start": post + s(c["start_sec"]),
            "until": post + s(c["until_sec"]), "missed": False}


def lrow(rid, slot, at, cls="ok", attempt=1):
    return {"kind": "result", "race_id": rid, "slot": slot, "attempt": attempt, "at": at.isoformat(), "class": cls}


INACTIVE = ([], True)


# ---- 予定 -----------------------------------------------------------------------------------------------
def test_plan_actions_t10_follows_late_odds():
    posts = {RID: POST}
    todo, no, yl = ld.plan_actions(posts, [], INACTIVE, set(), CFG, POST - s(700))
    assert [(a["slot"], a["start"], a["until"]) for a in todo] == [("T10", POST - s(575), POST - s(450))] and no == [] and yl == []
    late = ([lrow(RID, "T10", POST - s(590))], False)
    assert ld.plan_actions(posts, [], late, set(), CFG, POST - s(589))[0][0]["start"] == POST - s(590)  # phase240 の後なら早めてよい
    bad = [{"kind": "result", "race_id": RID, "slot": "T10", "class": "temp"}] * 2
    assert ld.plan_actions(posts, bad, INACTIVE, set(), CFG, POST - s(500))[1] == [RID]  # 2 回とも取れない → 決められない
    assert ld.plan_actions(posts, bad, INACTIVE, {RID}, CFG, POST - s(500)) == ([], [], [])  # 決め終えたレースは無い


def test_plan_actions_tl_only_after_late_odds_t2_ok():
    posts = {RID: POST}
    rows = [{"kind": "result", "race_id": RID, "slot": "T10", "class": "ok"}]
    todo, _, _ = ld.plan_actions(posts, rows, INACTIVE, set(), CFG, POST - s(300))
    assert [(a["slot"], a["start"], a["until"]) for a in todo] == [("TL", POST - s(105), POST - s(100))]  # phase240 が動いていない日
    busy = ([lrow(RID, "T10", POST - s(595))], False)
    todo, _, _ = ld.plan_actions(posts, rows, busy, set(), CFG, POST - s(110))
    assert todo[0]["slot"] == "TL" and todo[0]["start"] is None  # phase240 の T2 の 1 回目の行を待つ
    ok = ([lrow(RID, "T10", POST - s(595)), lrow(RID, "T2", POST - s(112))], False)
    assert ld.plan_actions(posts, rows, ok, set(), CFG, POST - s(112))[0][0]["start"] == POST - s(112)
    early = ([lrow(RID, "T10", POST - s(595)), lrow(RID, "T2", POST - s(140))], False)
    assert ld.plan_actions(posts, rows, early, set(), CFG, POST - s(140))[0][0]["start"] == POST - s(125)  # −125 より前にはしない
    ng = ([lrow(RID, "T10", POST - s(595)), lrow(RID, "T2", POST - s(100), cls="temp")], False)
    assert ld.plan_actions(posts, rows, ng, set(), CFG, POST - s(99)) == ([], [], [RID])  # 取り直しに譲る(reviewer 3)
    assert ld.plan_actions(posts, rows, busy, set(), CFG, POST - s(99))[0][0]["missed"]


def test_windows_and_conflict():
    posts = {RID: POST, OTHER: POST + s(500)}
    active = ([lrow(RID, "T10", POST - s(595)), lrow(RID, "T2", POST - s(112))], False)
    # OTHER の phase240 T10 の 1 回目 [OTHER−602, OTHER−570] = POST−102〜−70。最長 35 秒で、POST−137 から先は取りに行かない
    w = ld.windows(posts, active, set(), CFG, RID, "TL")
    assert ld.conflict(POST - s(136), w, CFG) and "phase240 T10 の1 回目" in ld.conflict(POST - s(136), w, CFG)
    assert ld.conflict(POST - s(138), w, CFG) is None
    done = (active[0] + [lrow(OTHER, "T10", POST - s(100))], False)
    assert ld.conflict(POST - s(110), ld.windows(posts, done, set(), CFG, RID, "TL"), CFG) is None  # 行が出たら外す
    retry = (active[0] + [lrow(OTHER, "T10", POST - s(100), cls="temp")], False)
    # 1 回目が ok でない → 取り直し [OTHER−542, OTHER−520] = POST−42〜−20
    assert "取り直し" in ld.conflict(POST - s(76), ld.windows(posts, retry, set(), CFG, RID, "TL"), CFG)
    assert ld.windows(posts, INACTIVE, set(), CFG, RID, "TL") == []  # phase240 が動いていない日は守らない
    # T10 の呼び出しだけが、この仕組みの他のレースの TL と送り [OTHER−127, OTHER−70] を守る
    wt = ld.windows(posts, INACTIVE, set(), CFG, RID, "T10")
    assert "TL と送り" in ld.conflict(POST + s(339), wt, CFG) and ld.conflict(POST + s(337), wt, CFG) is None
    assert ld.windows(posts, INACTIVE, {OTHER}, CFG, RID, "T10") == []


def test_make_blocked_rechecks_every_poll():
    posts = {RID: POST, OTHER: POST + s(500)}
    state = {"rows": [lrow(RID, "T10", POST - s(595)), lrow(RID, "T2", POST - s(112))]}
    clock = {"t": POST - s(110)}
    blk = ld.make_blocked(DAY, act("TL"), posts, set(), CFG, lambda: clock["t"], late=lambda d: (state["rows"], False),
                          short=lambda t: None)
    assert "守る窓" in blk(None)  # OTHER の phase240 T10 の 1 回目にかかる
    state["rows"].append(lrow(OTHER, "T10", POST - s(101)))
    assert blk(None) is None  # 行が出たら次の見直しで通る
    assert ld.make_blocked(DAY, act("TL"), posts, set(), CFG, lambda: clock["t"], late=lambda d: INACTIVE,
                           short=lambda t: "調教の取得の前後")(None) == "調教の取得の前後"


def test_poll_sleep_is_one_second():
    got = []
    f = ld.poll_sleep(CFG, got.append)
    f(30)
    f(0.4)
    assert got == [1.0, 0.4]


# ---- 1 回の呼び出し -------------------------------------------------------------------------------------
def test_call_once_three_specs(tmp_path):
    holder, seen_hold, seen = FakeHolder(), [], []
    now = lambda: POST - s(105)  # noqa: E731
    blk = object()
    lines = three("11141157", {1: 4.0, 2: 2.1}, {(1, 2): 8.0}, {(1, 2): 15.0, (2, 1): 20.0})
    row = ld.call_once(DAY, act("TL"), CFG, base=tmp_path, now=now, popen=fake_popen(ok_summary(), lines, seen=seen),
                       hold=fake_hold(holder, seen=seen_hold), blocked=blk, target=lambda: False)
    assert row["class"] == "ok" and row["called"] and row["sec_to_close"] == 45
    sp = row["specs"]
    assert sp["0B31"]["odds"] == {"1": 4.0, "2": 2.1} and sp["0B31"]["latest_minus_post_min"] == -3.0 and sp["0B31"]["sale"] == "7"
    assert sp["0B32"]["odds"] == {"01-02": 8.0} and sp["0B34"]["odds"] == {"01-02": 15.0, "02-01": 20.0}
    assert seen == [(o1.rt_key(RID, DAY), ["0B31", "0B32", "0B34"])] and holder.child == 4242
    h = seen_hold[0]
    assert h["who"] == ld.WHO and h["until"].tzinfo is None and callable(h["sleep"]) and h["blocked"] is blk
    assert [r["kind"] for r in ld.read_jsonl(ld.calls_path(DAY, tmp_path))] == ["start", "result"]


def test_call_once_partial_perm_timeout_skips(tmp_path):
    now = lambda: POST - s(575)  # noqa: E731
    lines = three("11141149", {1: 6.0}, {(1, 2): 9.0}, {})
    lines.pop("0B34")
    r = ld.call_once(DAY, act(), CFG, base=tmp_path, now=now, popen=fake_popen(ok_summary(rc34=-1), lines), hold=fake_hold(),
                     target=lambda: False)
    assert r["class"] == "partial" and r["specs"]["0B34"]["class"] == "temp"
    r = ld.call_once(DAY, act(), CFG, base=tmp_path, now=now, popen=fake_popen({"init_rc": -201}, {}), hold=fake_hold(),
                     target=lambda: False)
    assert r["class"] == "perm"
    r = ld.call_once(DAY, act(), CFG, base=tmp_path, now=now, popen=fake_popen({}, {}, hang=True), hold=fake_hold(),
                     target=lambda: False)
    assert r["class"] == "timeout" and r["called"]
    assert ld.call_once(DAY, act(), CFG, base=tmp_path, now=now, popen=fake_popen({}, {}), hold=fake_hold(),
                        target=lambda: True)["why"] == "TARGET が動いている"
    r = ld.call_once(DAY, act(), CFG, base=tmp_path, now=now, popen=fake_popen({}, {}), hold=fake_hold(busy=True),
                     target=lambda: False)
    assert r["class"] == "skipped" and not r["called"]


# ---- 見つけ方 -------------------------------------------------------------------------------------------
def view(minus, odds, n=16, scratched=(), sale="7", cls="ok"):
    return {"class": cls, "latest_minus_post_min": minus, "n_runners": n, "scratched": list(scratched), "sale": sale, "odds": odds}


def test_detect_picks_big_drops():
    t10 = {"0B31": view(-11, {"1": 6.0, "2": 3.0, "3": 60.0, "4": 9.0}),
           "0B32": view(-11, {"01-02": 30.0, "01-03": 50.0, "02-03": 90.0, "03-04": 150.0}),
           "0B34": view(-11, {"01-02": 60.0, "02-01": 80.0})}
    tl = {"0B31": view(-3, {"1": 4.0, "2": 2.1, "3": 30.0, "4": 5.0}),
          "0B32": view(-3, {"01-02": 18.0, "01-03": 20.0, "02-03": 59.0, "03-04": 50.0}),
          "0B34": view(-3, {"01-02": 39.0, "02-01": 60.0})}
    d = ld.detect({"specs": t10}, {"specs": tl}, CFG)
    # 単勝: 1 は 6.0→4.0 でちょうど 2/3(入る)、4 は 9.0→5.0(0.556)、2 は 0.7 で外、3 は 10 分前 60 倍で上限の外。1 点は比の小さい 4
    assert [c["key"] for c in d["TANSYO"]["cands"]] == ["4", "1"] and [c["key"] for c in d["TANSYO"]["chosen"]] == ["4"]
    # 馬連: 01-03(0.4)・01-02(0.6)・02-03(0.656)。03-04 は 10 分前 150 倍で外。2 点
    assert [c["key"] for c in d["UMAREN"]["chosen"]] == ["01-03", "01-02"] and d["UMAREN"]["n"] == 3
    assert [c["key"] for c in d["UMATAN"]["chosen"]] == ["01-02"]  # 02-01 は 0.75
    bets = ld.to_bets(DAY, RID, POST, d, CFG)
    assert [(b.bet_type, b.numbers) for b in bets] == [("TANSYO", (4,)), ("UMAREN", (1, 3)), ("UMAREN", (1, 2)), ("UMATAN", (1, 2))]
    assert all(b.amount == 100 and b.strategy == "late_drop" and b.post == POST.isoformat() for b in bets)
    assert [(b.bet_type, b.numbers) for b in ld.live_bets(bets, CFG)] == [("TANSYO", (4,))]  # 本番の初期値は単勝 1 点
    only_pairs = [b for b in bets if b.bet_type != "TANSYO"]
    assert ld.live_bets(only_pairs, CFG) == []  # 馬連・馬単は記録だけ


@pytest.mark.parametrize("t10v,tlv,why", [
    (view(-14, {"1": 6.0}), view(-3, {"1": 3.0}), "10 分前の発表が範囲の外"),
    (view(-11, {"1": 6.0}), view(-6, {"1": 3.0}), "締切前の発表が古い"),
    (view(-11, {"1": 6.0}), view(-3, {"1": 3.0}, n=15), "出走頭数が変わった"),
    (view(-11, {"1": 6.0}), view(-3, {"1": 3.0}, scratched=["5"]), "取消の印が変わった"),
    (view(-11, {"1": 6.0}), view(-3, {"1": 3.0}, sale="3"), "発売の印が 7 でない"),
    (view(-11, {"1": 6.0}), view(-3, {"1": 3.0}, cls="temp"), "取れていない"),
])
def test_detect_refuses_unsafe(t10v, tlv, why):
    d = ld.detect({"specs": {"0B31": t10v}}, {"specs": {"0B31": tlv}}, CFG)
    assert d["TANSYO"]["why"] == why and d["TANSYO"]["chosen"] == [] and d["UMAREN"]["why"] == "取れていない"


# ---- 送り方 ---------------------------------------------------------------------------------------------
@pytest.fixture
def ipat_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(ipat, "STOP", tmp_path / "ipat_STOP")  # 本物の data/ipat/STOP は見ない
    state = {"cap": None}
    monkeypatch.setattr(ipat, "armed_cap", lambda day, cfg: state["cap"])
    return state


def drop_rows():
    t10 = {"0B31": view(-11, {"1": 6.0, "4": 9.0}), "0B32": view(-11, {"01-03": 50.0}), "0B34": view(-11, {"01-02": 60.0})}
    tl = {"0B31": view(-3, {"1": 4.0, "4": 5.0}), "0B32": view(-3, {"01-03": 20.0}), "0B34": view(-3, {"01-02": 39.0})}
    return {"specs": t10}, {"specs": tl, "sec_to_close": 40}


def never(*a, **k):
    raise AssertionError("place を呼んではいけない")


WIDE = {**CFG, "live": {"types": list(ld.TYPES), "max_points_per_race": 3}}


def test_decide_dry_unless_both_arms(tmp_path, ipat_paths):
    a, b = drop_rows()
    now = lambda: POST - s(95)  # noqa: E731
    r = ld.decide(DAY, RID, POST, a, b, CFG, base=tmp_path, now=now, place=never, cred=lambda: {"IPAT_PIN": SECRET}, env=NOENV)
    assert r["mode"] == "dry" and r["why"] == "IPAT の印が無い" and len(r["chosen"]) == 3 and len(r["send"]) == 1
    ipat_paths["cap"] = 1000
    r = ld.decide(DAY, "202605050502", POST, a, b, CFG, base=tmp_path, now=now, place=never, env=NOENV)
    assert r["mode"] == "dry" and r["why"] == "この戦い方の印が無い"
    ld.arm_path(DAY, tmp_path).write_text(json.dumps({"date": DAY, "cap": 1000, "config_sha256": "x"}), encoding="utf-8")
    r = ld.decide(DAY, "202605050503", POST, a, b, CFG, base=tmp_path, now=now, place=never, env=NOENV)
    assert r["mode"] == "dry" and r["why"] == "印の後に設定が変わった"
    ld.arm(DAY, 1000, base=tmp_path)
    r = ld.decide(DAY, "202605050504", POST, a, b, CFG, base=tmp_path, now=now, place=never, env={"CLAUDECODE": "1"})
    assert r["mode"] == "dry" and "Claude Code" in r["why"]  # 印が両方あっても Claude Code の環境では送らない(reviewer 5)
    (tmp_path / "STOP").write_text("", encoding="utf-8")
    r = ld.decide(DAY, "202605050505", POST, a, b, CFG, base=tmp_path, now=now, place=never, env=NOENV)
    assert r["mode"] == "dry" and r["why"] == "late_drop の STOP がある"


def test_decide_live_one_point_and_hides_secrets(tmp_path, ipat_paths):
    ipat_paths["cap"] = 3000
    ld.arm(DAY, 1000, base=tmp_path)
    a, b = drop_rows()
    seen = []

    def place(bets, env):
        seen.append(([(x.bet_type, x.numbers) for x in bets], env.get("IPAT_PIN")))
        return [{"key": x.key(), "kind": "result", "status": "ok", "rc": 0, "sec": 1.2} for x in bets]
    r = ld.decide(DAY, RID, POST, a, b, CFG, base=tmp_path, now=lambda: POST - s(95), place=place,
                  cred=lambda: {"IPAT_PIN": SECRET}, ledger=lambda d: [], env=NOENV)
    assert r["mode"] == "live" and seen == [([("TANSYO", (4,))], SECRET)]  # 初期値は単勝 1 点だけ(reviewer 1)
    text = ld.decisions_path(DAY, tmp_path).read_text(encoding="utf-8")
    assert SECRET not in text and '"kind": "sent"' in text


def test_decide_wide_sends_one_by_one_with_gap_cap_and_cutoff(tmp_path, ipat_paths):
    ipat_paths["cap"] = 3000
    ld.arm(DAY, 200, base=tmp_path)
    a, b = drop_rows()
    t = {"now": POST - s(95)}
    calls, sleeps = [], []

    def place(bets, env):
        calls.append([(x.bet_type, x.numbers) for x in bets])
        return [{"key": x.key(), "kind": "result", "status": "ok"} for x in bets]

    def sleep(x):
        sleeps.append(x)
        t["now"] += s(x)
    ld.decide(DAY, RID, POST, a, b, WIDE, base=tmp_path, now=lambda: t["now"], place=place, cred=lambda: {}, sleep=sleep,
              ledger=lambda d: [], env=NOENV)
    assert calls == [[("TANSYO", (4,))], [("UMAREN", (1, 3))]] and sleeps == [1.0]  # 1 点ずつ・間に 1 秒・上限 200 円で 2 点
    sent = [r for r in ld.read_jsonl(ld.decisions_path(DAY, tmp_path)) if r["kind"] == "sent"][-1]
    assert sent["over_cap"] == 1
    # 打ち切り: 2 点目の前に −75 を過ぎたら、残りは送らない
    t2 = {"now": POST - s(76)}
    calls.clear()

    def slow_sleep(x):
        t2["now"] += s(5)
    ld.arm(DAY, 1000, base=tmp_path)
    ld.decide(DAY, "202605050502", POST, a, b, WIDE, base=tmp_path, now=lambda: t2["now"], place=place, cred=lambda: {},
              sleep=slow_sleep, ledger=lambda d: [], env=NOENV)
    assert calls == [[("TANSYO", (4,))]]
    sent = [r for r in ld.read_jsonl(ld.decisions_path(DAY, tmp_path)) if r["kind"] == "sent"][-1]
    assert [x["reason"] for x in sent["results"][1:]] == ["送る時刻を過ぎた", "送る時刻を過ぎた"]


def test_decide_lock_retry_late_and_stop(tmp_path, ipat_paths):
    ipat_paths["cap"] = 3000
    ld.arm(DAY, 1000, base=tmp_path)
    a, b = drop_rows()
    t = {"now": POST - s(95)}
    calls, sleeps = [], []

    def place(bets, env):
        calls.append(len(bets))
        if len(calls) < 3:
            return [{"kind": "refused", "reason": "lock"} for _ in bets]
        return [{"key": x.key(), "kind": "result", "status": "ok"} for x in bets]

    def sleep(x):
        sleeps.append(x)
        t["now"] += s(x)
    ld.decide(DAY, RID, POST, a, b, CFG, base=tmp_path, now=lambda: t["now"], place=place, cred=lambda: {}, sleep=sleep,
              ledger=lambda d: [], env=NOENV)
    assert calls == [1, 1, 1] and sleeps == [1.0, 1.0]
    r = ld.decide(DAY, "202605050502", POST, a, b, CFG, base=tmp_path, now=lambda: POST - s(74), place=never, cred=lambda: {},
                  ledger=lambda d: [], env=NOENV)
    assert r["mode"] == "late"
    calls.clear()

    def unknown(bets, env):
        calls.append(1)
        return [{"key": bets[0].key(), "kind": "result", "status": "unknown", "rc": None}]  # phase243: 不明でも STOP は書かれない
    ld.decide(DAY, "202605050503", POST, a, b, WIDE, base=tmp_path, now=lambda: POST - s(95), place=unknown, cred=lambda: {},
              sleep=lambda x: None, ledger=lambda d: [], env=NOENV)
    assert calls == [1, 1, 1]  # 不明でも残りを送る
    calls.clear()

    def stop_by_hand(bets, env):
        calls.append(1)
        ipat.STOP.write_text("{}", encoding="utf-8")  # 送っている間にユーザーが止めの印を置いた
        return [{"key": bets[0].key(), "kind": "result", "status": "ok"}]
    ld.decide(DAY, "202605050504", POST, a, b, WIDE, base=tmp_path, now=lambda: POST - s(95), place=stop_by_hand, cred=lambda: {},
              sleep=lambda x: None, ledger=lambda d: [], env=NOENV)
    assert calls == [1]  # 手で置いた STOP の後は残りを送らない


def test_decide_with_real_place_keeps_sending_after_unknown(tmp_path, ipat_paths, monkeypatch):
    # phase243 レビュー 3: 本物の place と偽の ipatgo(rc=1)。不明でも 2・3 点目を送り、間は 1 秒、同じ鍵は送り直さない
    d = tmp_path / "ipat"
    monkeypatch.setattr(ipat, "DIR", d)
    monkeypatch.setattr(ipat, "LOCK", d / "ipat.lock")
    ipat_paths["cap"] = 3000
    ld.arm(DAY, 1000, base=tmp_path)
    a, b = drop_rows()
    exe = tmp_path / "ipatgo.exe"
    exe.write_bytes(b"")
    t = {"now": POST - s(95)}
    calls, slept = [], []

    def run(cmd, **kw):
        calls.append(cmd[0])
        if cmd[0] == "tasklist":
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    def sleep(x):
        slept.append(x)
        t["now"] += s(x)

    def place(bets, env=None):
        return ipat.place(bets, now=lambda: t["now"], run=run, sleep=sleep, env=env, cfg=dict(ipat.DEFAULTS))
    cred = {k: SECRET for k in ipat.ENV_KEYS}
    r = ld.decide(DAY, RID, POST, a, b, WIDE, base=tmp_path, now=lambda: t["now"], place=place, cred=lambda: cred,
                  sleep=sleep, env={"IPATGO_EXE": str(exe)})
    assert r["mode"] == "live" and len([c for c in calls if c != "tasklist"]) == 3 and not ipat.STOP.exists()
    assert slept == [1.0, 1.0]  # 点の間は 1 秒(late_drop が待ったので place は重ねて待たない)
    rows = ipat.read_ledger(DAY)
    assert ipat.live_results(rows)["unknown"] == 3 and ipat.spent(rows, True) == 300
    assert SECRET not in ipat.ledger_path(DAY).read_text(encoding="utf-8")
    again = place([ipat.Bet(DAY, RID, "TANSYO", (4,), 100, ld.STRATEGY, POST.isoformat())], env={"IPATGO_EXE": str(exe), **cred})
    assert again[0]["reason"] == "duplicate"  # 同じ鍵は 1 日 1 回


# ---- 常駐 -----------------------------------------------------------------------------------------------
class Clock:
    def __init__(self, t):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, x):
        self.t += s(x)


def fake_call(log):
    def call(day, a, cfg, base, now, blocked=None):
        log.append((a["slot"], now(), blocked))
        specs = ({"0B31": view(-11, {"4": 9.0}), "0B32": view(-11, {}), "0B34": view(-11, {})} if a["slot"] == "T10" else
                 {"0B31": view(-3, {"4": 5.0}), "0B32": view(-3, {}), "0B34": view(-3, {})})
        row = {"kind": "result", "race_id": a["race_id"], "slot": a["slot"], "attempt": a["attempt"], "post": a["post"].isoformat(),
               "at": now().isoformat(), "class": "ok", "called": True, "sec_to_close": 45, "specs": specs}
        ld.append_jsonl(ld.calls_path(day, base), {"kind": "start", "race_id": a["race_id"], "slot": a["slot"]})
        ld.append_jsonl(ld.calls_path(day, base), row)
        return row
    return call


def mark(log):
    def decide_fn(day, rid, post, t10, tl, cfg, base, now):
        log.append((rid, now()))
        ld.append_jsonl(ld.decisions_path(day, base), {"kind": "decision", "race_id": rid, "mode": "dry"})
    return decide_fn


def test_run_end_to_end_and_restart(tmp_path):
    clock, log, decided = Clock(POST - s(800)), [], []
    pt = lambda d: {RID: POST.isoformat()}  # noqa: E731
    out = ld.run(DAY, CFG, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=pt, call=fake_call(log),
                 decide_fn=mark(decided), late=lambda d: INACTIVE, max_loops=500)
    assert out["end"] == "その日のレースは全部済み" and [x[0] for x in log] == ["T10", "TL"]
    assert log[0][1] == POST - s(575) and log[1][1] == POST - s(105) and callable(log[1][2])
    assert decided == [(RID, log[1][1])]
    again = ld.run(DAY, CFG, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=pt, call=fake_call(log),
                   decide_fn=mark(decided), late=lambda d: INACTIVE, max_loops=5)
    assert again["end"] == "その日のレースは全部済み" and len(log) == 2  # 起こし直しても呼ばない


def test_run_tl_right_after_late_odds_t2_ok(tmp_path):
    clock, log, decided = Clock(POST - s(300)), [], []
    ld.append_jsonl(ld.calls_path(DAY, tmp_path), {"kind": "result", "race_id": RID, "slot": "T10", "class": "ok", "attempt": 1,
                                                  "post": POST.isoformat(), "specs": {"0B31": view(-11, {"4": 9.0})}})
    base_rows = [lrow(RID, "T10", POST - s(595))]
    late = lambda d: (base_rows + ([lrow(RID, "T2", POST - s(113))] if clock.now() >= POST - s(113) else []), False)  # noqa: E731
    ld.run(DAY, CFG, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {RID: POST.isoformat()},
           call=fake_call(log), decide_fn=mark(decided), late=late, max_loops=2000)
    assert log[0][0] == "TL" and log[0][1] == POST - s(113)  # phase240 の T2 の 1 回目が ok の行の後すぐ(−105 を待たない)
    assert decided and decided[0][0] == RID


def test_run_yields_to_late_odds_retry(tmp_path):
    clock, log, decided = Clock(POST - s(130)), [], []
    ld.append_jsonl(ld.calls_path(DAY, tmp_path), {"kind": "result", "race_id": RID, "slot": "T10", "class": "ok", "attempt": 1,
                                                  "post": POST.isoformat(), "specs": {"0B31": view(-11, {"4": 9.0})}})
    late = lambda d: ([lrow(RID, "T10", POST - s(595)), lrow(RID, "T2", POST - s(118), cls="skipped")], False)  # noqa: E731
    out = ld.run(DAY, CFG, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {RID: POST.isoformat()},
                 call=fake_call(log), decide_fn=mark(decided), late=late, max_loops=50)
    assert log == [] and out["end"] == "その日のレースは全部済み"
    dec = [r for r in ld.read_jsonl(ld.decisions_path(DAY, tmp_path)) if r["kind"] == "decision"]
    assert dec[-1]["mode"] == "none" and "譲った" in dec[-1]["why"]


def test_run_stop_and_no_posts(tmp_path):
    (tmp_path / "STOP").write_text("", encoding="utf-8")
    assert ld.run(DAY, CFG, base=tmp_path, post_times=lambda d: {}, max_loops=3)["end"] == "STOP"
    (tmp_path / "STOP").unlink()
    clock = Clock(datetime(2026, 11, 14, 10, 1, tzinfo=JST))
    assert "開催が無い" in ld.run(DAY, CFG, base=tmp_path, now=clock.now, sleep=clock.sleep, post_times=lambda d: {}, max_loops=3)["end"]


def test_run_main_refuses_claude_and_second_instance(tmp_path):
    ran, said = [], []
    runner = lambda d: ran.append(d) or {"end": "x"}  # noqa: E731
    assert ld.run_main(DAY, base=tmp_path, env={"CLAUDECODE": "1"}, runner=runner, out=said.append) == 1 and ran == []
    h = ipat_auto.acquire(tmp_path / "run.lock")
    try:
        assert ld.run_main(DAY, base=tmp_path, env=NOENV, runner=runner, out=said.append) == 0 and ran == []
        assert "もう 1 本" in said[-1]
    finally:
        ipat_auto.release(h)
    assert ld.run_main(DAY, base=tmp_path, env=NOENV, runner=runner, out=said.append) == 0 and ran == [DAY]


def test_main_arm_refuses_under_claude(capsys, monkeypatch):
    monkeypatch.setattr(ld, "arm", never)  # 印を書きに行ったら落ちる
    assert ld.main(["arm", "--date", DAY, "--cap", "1000"], env={"CLAUDECODE": "1"}) == 1
    assert "ユーザー" in capsys.readouterr().out


def test_arm_bounds_and_sha(tmp_path):
    with pytest.raises(ValueError):
        ld.arm(DAY, 50, base=tmp_path)
    with pytest.raises(ValueError):
        ld.arm(DAY, 150, base=tmp_path)
    obj = ld.arm(DAY, 1000, base=tmp_path)
    assert obj["config_sha256"] == ld.config_sha() and ld.read_arm(DAY, tmp_path)["cap"] == 1000
    assert ld.disarm(DAY, tmp_path) and ld.read_arm(DAY, tmp_path) is None


def test_counts(tmp_path):
    ld.append_jsonl(ld.calls_path(DAY, tmp_path), {"kind": "result", "race_id": RID, "slot": "TL", "class": "ok", "sec_to_close_end": 40,
                                                  "specs": {"0B31": {"class": "ok"}, "0B32": {"class": "ok"}, "0B34": {"class": "temp"}}})
    ld.append_jsonl(ld.decisions_path(DAY, tmp_path), {"kind": "decision", "race_id": RID, "mode": "dry",
                                                      "chosen": [{"type": "TANSYO"}, {"type": "UMAREN"}], "send": [{"type": "TANSYO"}]})
    c = ld.counts(tmp_path, DAY)[DAY]
    assert c["results"] == {"TL:ok": 1} and c["spec_ok"] == {"0B31": 1, "0B32": 1, "0B34": 0} and c["tl_sec_to_close_end_min"] == 40
    assert c["decisions"] == {"dry": 1} and c["points"] == {"chosen:TANSYO": 1, "chosen:UMAREN": 1, "send:TANSYO": 1}
