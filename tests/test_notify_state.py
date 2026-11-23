"""phase212 通知の状態と重さ(scripts/notify/state.py)。Message を作るところまで(送らない)。"""

import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import state  # noqa: E402
from notify.state import Event  # noqa: E402

NOON = datetime(2026, 11, 7, 12, 0)


def ap(events, st=None, now=NOON, cfg=None):
    return state.apply(events, st if st is not None else state.fresh(), now, cfg if cfg is not None else {})


def bad(cond="N1", target="x", level="urgent", text="自動運用が止まっています。", **k):
    return Event(cond, target, True, level, text, **k)


def ok(cond="N1", target="x", recover="自動運用が戻りました。"):
    return Event(cond, target, False, "urgent", "", recover_text=recover)


def morning(now):
    return Event("S1", now.date().isoformat(), None, "digest", "ディスクの空き: C 100 GB")


def evening(now, body=""):
    return Event("S2", now.date().isoformat(), None, "digest", body)


# ---- 状態の遷移 ---------------------------------------------------------------------------------
def test_transition_once_and_recover_once():
    m, st = ap([bad()])
    assert [(x.level, x.silent, x.text) for x in m] == [("critical", False, "自動運用が止まっています。")]
    m, st = ap([bad()], st, NOON + timedelta(minutes=5))
    assert m == []  # 続く間は送らない
    m, st = ap([ok()], st, NOON + timedelta(minutes=10))
    assert [(x.level, x.text) for x in m] == [("warning", "自動運用が戻りました。")]
    m, st = ap([ok()], st, NOON + timedelta(minutes=15))
    assert m == [] and st["conds"] == {}
    m, st = ap([bad()], st, NOON + timedelta(minutes=20))
    assert len(m) == 1  # また異常になれば 1 回


def test_recover_without_text_is_quiet_and_unknown_inputs_are_ignored():
    m, st = ap([bad(), "文字列", None])
    m, st = ap([ok(recover=None)], st, NOON + timedelta(minutes=1))
    assert m == [] and st["conds"] == {}
    m, st = ap([Event("N9", "y", True, "なぞ", "調教の取得が止まっています。")], st, NOON + timedelta(minutes=2))
    assert [x.level for x in m] == ["warning"]  # 知らない重さは warning(古い名前の読み替えと同じ)


def test_level_up_adds_once_and_going_down_does_not():
    m, st = ap([bad("N8", "C", "digest", "C の空きが 20 GB を切りました。")])
    assert m == [] and len(st["digest"]) == 1
    m, st = ap([bad("N8", "C", "urgent", "C の空きが 15 GB を切りました。")], st, NOON + timedelta(minutes=5))
    assert [x.level for x in m] == ["critical"]
    m, st = ap([bad("N8", "C", "digest", "C の空きが 20 GB を切りました。")], st, NOON + timedelta(minutes=10))
    m2, st = ap([bad("N8", "C", "urgent", "C の空きが 15 GB を切りました。")], st, NOON + timedelta(minutes=15))
    assert m == [] and m2 == []  # 同じ異常の間に上下しても足さない
    m, st = ap([ok("N8", "C", "C の空きが戻りました。")], st, NOON + timedelta(minutes=20))
    assert [(x.level, x.text) for x in m] == [("warning", "C の空きが戻りました。")]


def test_one_shot_by_key():
    e = Event("P4", "20261107|44|11", None, "normal", "受け付けました。")
    m, st = ap([e, e])
    assert len(m) == 1
    m, st = ap([e], st, NOON + timedelta(hours=1))
    assert m == []
    m, st = ap([Event("P4", "20261107|44|12", None, "normal", "受け付けました。")], st, NOON + timedelta(hours=2))
    assert len(m) == 1


# ---- 静かな時間 ---------------------------------------------------------------------------------
def test_quiet_purchase_urgent_sounds_now():
    m, st = ap([bad("P1", "20261107", night_sound=True, text="買えたか分かりません。")], now=datetime(2026, 11, 8, 2, 0))
    assert [(x.level, x.silent) for x in m] == [("critical", False)]
    assert st["remind"] == []


def test_quiet_other_urgent_silent_then_reminded_at_0630_once():
    night = datetime(2026, 11, 8, 2, 0)
    m, st = ap([bad()], now=night)
    assert [(x.level, x.silent) for x in m] == [("critical", True)]
    m, st = ap([bad()], st, datetime(2026, 11, 8, 6, 29))
    assert m == []
    m, st = ap([], st, datetime(2026, 11, 8, 6, 30))
    assert [(x.level, x.silent) for x in m] == [("critical", False)]
    assert "まだ続いています" in m[0].text and "自動運用が止まっています。" in m[0].text
    m, st = ap([], st, datetime(2026, 11, 8, 6, 31))
    assert m == []


def test_quiet_urgent_resolved_before_0630_is_not_reminded():
    m, st = ap([bad()], now=datetime(2026, 11, 8, 2, 0))
    m, st = ap([ok()], st, datetime(2026, 11, 8, 5, 0))
    assert m == []  # 夜の「直りました」はまとめへ
    m, st = ap([], st, datetime(2026, 11, 8, 6, 30))
    assert m == []
    m, st = ap([morning(datetime(2026, 11, 8, 7, 30))], st, datetime(2026, 11, 8, 7, 30))
    assert "自動運用が戻りました。" in m[0].text


def test_quiet_normal_goes_to_morning_digest():
    m, st = ap([bad("N9", "t", "normal", "調教の取得が止まっています。")], now=datetime(2026, 11, 8, 1, 0))
    assert m == [] and len(st["digest"]) == 1
    t = datetime(2026, 11, 8, 7, 30)
    m, st = ap([morning(t)], st, t)
    assert len(m) == 1
    d = m[0]
    assert (d.level, d.silent, d.to_line) == ("info", True, True)
    assert "調教の取得が止まっています。" in d.text and "ディスクの空き" in d.text
    assert st["digest"] == []


def test_on_then_off_before_digest_lists_neither_but_off_alone_is_kept():
    """まとめの前に点いて消えた知らせを両方消す所を外したら落ちる(11/23「止めの印があります・消えました」が並んだ)。
    点いた知らせが前のまとめで出ていれば、消えた知らせは残す(境目)。"""
    ev_on = bad("N10", "stop", "info", "止めの印があります。")
    ev_off = Event("N10", "stop", False, "info", "", recover_text="止めの印が消えました。")
    _, st = ap([ev_on], now=datetime(2026, 11, 8, 1, 0))
    _, st = ap([ev_off], st, datetime(2026, 11, 8, 2, 0))
    assert st["digest"] == []
    _, st = ap([ev_on], st, datetime(2026, 11, 8, 3, 0))
    t = datetime(2026, 11, 8, 7, 30)
    m, st = ap([morning(t)], st, t)
    assert "止めの印があります。" in m[0].text
    _, st = ap([ev_off], st, t + timedelta(hours=1))
    assert [x["text"] for x in st["digest"]] == ["止めの印が消えました。"]


def test_morning_digest_always_and_lists_unresolved_urgent():
    t = datetime(2026, 11, 8, 7, 30)
    m, st = ap([morning(t)], now=t)
    assert len(m) == 1 and "新しい知らせはありません" in m[0].text
    _, st = ap([bad()], now=datetime(2026, 11, 8, 7, 0))
    m, st = ap([morning(t)], st, t)
    assert "続いている CRITICAL 1 件" in m[0].text and "自動運用が止まっています。" in m[0].text
    m, st = ap([morning(t)], st, t + timedelta(minutes=1))
    assert m == []  # 同じ日の朝のまとめは 1 回


def test_morning_digest_line_follows_config():
    t = datetime(2026, 11, 8, 7, 30)
    m, _ = ap([morning(t)], now=t, cfg={"line": {"morning_digest": False}})
    assert m[0].to_line is False


def test_evening_digest_skipped_when_empty_and_never_to_line():
    t = datetime(2026, 11, 7, 22, 30)
    m, st = ap([evening(t)], now=t)
    assert m == []
    m, st = ap([evening(t + timedelta(days=1), "今日の購入: 中央 1 件 100 円")], st, t + timedelta(days=1))
    assert len(m) == 1 and m[0].to_line is False and m[0].silent is True


# ---- 音の上限・束ね・日のまたぎ ---------------------------------------------------------------------
def test_sound_cap_12_then_digest_and_urgent_not_counted():
    st, sent = state.fresh(), []
    t = datetime(2026, 11, 7, 8, 0)
    for i in range(13):  # 11 分おき(束ねに当たらない)
        m, st = ap([bad("N9", f"t{i}", "normal", f"普通の知らせ {i}")], st, t + timedelta(minutes=11 * i))
        sent += m
    assert len(sent) == 12 and st["sound"] == 12 and st["overflow"] == 1
    m, st = ap([bad("N2", "x", "urgent", "全体が止まっています。")], st, t + timedelta(minutes=11 * 13))
    assert [x.level for x in m] == ["critical"]
    e = datetime(2026, 11, 7, 22, 30)
    m, st = ap([evening(e)], st, e)
    assert "普通の知らせ 12" in m[0].text and "音の上限を超えてここに回した 1 件" in m[0].text


def test_day_rollover_resets_sound_count():
    st = state.fresh()
    st.update(day="2026-11-06", sound=12)
    m, st = ap([bad("N9", "t", "normal", "普通の知らせ")], st, datetime(2026, 11, 7, 9, 0))
    assert len(m) == 1 and st["day"] == "2026-11-07" and st["sound"] == 1


def test_bundle_over_5_in_10_minutes():
    m, st = ap([bad("N9", f"t{i}", "normal", f"知らせ {i}") for i in range(7)])
    assert len(m) == 1 and m[0].key == "bundle" and m[0].level == "warning"
    assert "7 件" in m[0].text and "知らせ 6" in m[0].text


def test_bundle_waits_after_bundle_but_urgent_does_not():
    st, t0 = state.fresh(), NOON
    for i in range(5):
        m, st = ap([bad("N9", f"a{i}", "normal", f"知らせ {i}")], st, t0 + timedelta(minutes=i))
        assert len(m) == 1
    m, st = ap([bad("N9", "b1", "normal", "知らせ 5"), bad("N9", "b2", "normal", "知らせ 6")], st, t0 + timedelta(minutes=5))
    assert len(m) == 1 and m[0].key == "bundle"
    m, st = ap([bad("N9", "c1", "normal", "知らせ 7")], st, t0 + timedelta(minutes=6))
    assert m == [] and len(st["bundle"]) == 1  # 束の後の同じ 10 分は待つ
    m, st = ap([bad("N2", "x", "urgent", "全体が止まっています。")], st, t0 + timedelta(minutes=7))
    assert len(m) == 1 and m[0].level == "critical" and "知らせ 7" in m[0].text  # 至急は待たない(待っていた分も載せる)
    m, st = ap([bad("N9", "d1", "normal", "知らせ 8")], st, t0 + timedelta(minutes=8))
    assert m == []
    m, st = ap([], st, t0 + timedelta(minutes=18))
    assert len(m) == 1 and "知らせ 8" in m[0].text


def test_m1_after_sound_cap_is_sent_now_not_in_evening_digest():
    """手買いの締切 10 分前(M1)は、音の上限を超えた日でもその場で送る(まとめに回すと締切に間に合わない)。"""
    st = state.fresh()
    st.update(day="2026-11-07", sound=12)
    t = datetime(2026, 11, 7, 15, 0)
    m1 = Event("M1", "nar:m1:20261107-abcdef12", None, "normal", "【手で買う・締切 10 分前】大井 11R 馬連 3-5 500円")
    p4 = Event("P4", "nar:ok:20261107:x", None, "normal", "受け付けました。")
    m, st = ap([m1, p4], st, t)
    assert [x.text for x in m] == [m1.text] and m[0].level == "warning" and not m[0].silent
    assert [d["text"] for d in st["digest"]] == ["受け付けました。"] and st["sound"] == 13


def test_m1_is_not_held_by_the_bundle_wait():
    st, t0 = state.fresh(), NOON
    for i in range(5):
        m, st = ap([bad("N9", f"a{i}", "normal", f"知らせ {i}")], st, t0 + timedelta(minutes=i))
    m, st = ap([bad("N9", "b1", "normal", "知らせ 5"), bad("N9", "b2", "normal", "知らせ 6")], st, t0 + timedelta(minutes=5))
    assert m[0].key == "bundle"
    m1 = Event("M1", "nar:m1:x", None, "normal", "【手で買う・締切 10 分前】大井 11R")
    m, st = ap([bad("N9", "c1", "normal", "知らせ 7"), m1], st, t0 + timedelta(minutes=6))
    assert len(m) == 1 and "手で買う" in m[0].text  # 束の後の同じ 10 分でも待たせない(待っていた分も載せる)


def test_night_sound_reaches_the_message():
    p1 = bad("P1", "nar:stop", "urgent", "止めの印があります。", night_sound=True)
    m, _ = ap([p1, bad("N2", "x", "urgent", "全体が止まっています。")], now=datetime(2026, 11, 8, 1, 0))
    got = {x.text: (x.silent, x.night_sound) for x in m}
    assert got == {"止めの印があります。": (False, True), "全体が止まっています。": (True, False)}


def test_bad_value_types_fall_back_to_defaults():
    cfg = state.complete({"sound_cap_per_day": None, "bundle": {"max": "5", "window_min": True},
                          "intervals_sec": {"bets": None, "disk": 1800}, "state": {"digest_items": -1},
                          "digest_times": "07:30", "quiet": [1, 2], "line": {"morning_digest": "yes"}})
    assert cfg["sound_cap_per_day"] == 12 and cfg["bundle"] == {"window_min": 10, "max": 5}
    assert cfg["intervals_sec"]["bets"] == 30 and cfg["intervals_sec"]["disk"] == 1800
    assert cfg["state"]["digest_items"] == 10 and cfg["digest_times"] == ["07:30", "22:30"]
    assert cfg["quiet"] == ["23:30", "06:30"] and cfg["line"]["morning_digest"] is True
    m, _ = ap([bad("N9", "t", "normal", "普通の知らせ")], cfg={"sound_cap_per_day": None, "bundle": {"max": "5"}})
    assert len(m) == 1  # 書き損じの 1 か所で毎回落ちない


def test_waiting_bundle_moves_to_digest_at_quiet():
    st = state.fresh()
    st.update(bundle=[{"level": "normal", "text": "待っていた知らせ", "key": "k", "night": False, "silent": False}])
    m, st = ap([], st, datetime(2026, 11, 7, 23, 31))
    assert m == [] and st["bundle"] == [] and st["digest"][0]["text"] == "待っていた知らせ"


# ---- 状態のファイル ------------------------------------------------------------------------------
def test_apply_does_not_change_given_state():
    st = state.fresh()
    before = json.dumps(st, sort_keys=True)
    ap([bad()], st)
    assert json.dumps(st, sort_keys=True) == before


def test_save_load_roundtrip_writes_only_state_file(tmp_path):
    _, st = ap([bad()])
    st["mem"]["ops"] = {"pos": 10}
    state.save_state(tmp_path, st)
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert files == ["logs/notify/state.json"]
    back = state.load_state(tmp_path)
    assert back["conds"] == st["conds"] and back["mem"] == {"ops": {"pos": 10}}
    (tmp_path / "logs" / "notify" / "state.json").write_text("{壊れた", encoding="utf-8")
    assert state.load_state(tmp_path) == state.fresh()
    assert state.load_state(tmp_path / "無い") == state.fresh()


def test_broken_shapes_are_normalized():
    st = {"conds": {"a": "x"}, "sound": True, "digest": ["x", {"text": "残る"}], "day": 3, "recent": "x",
          "bundle": [{"text": "形の欠けた待ち"}, {"level": "urgent"}], "last_bundle": 5}
    m, st2 = ap([], st)
    assert st2["conds"] == {} and st2["sound"] == 1 and st2["digest"] == [{"text": "残る"}]
    assert [x.text for x in m] == ["形の欠けた待ち"]  # 欠けた待ちも落ちずに送る


def test_stale_conditions_are_forgotten():
    _, st = ap([bad()])
    m, st = ap([], st, NOON + timedelta(days=8))
    assert st["conds"] == {} and m == []


def test_quiet_window_edges():
    cfg = state.complete({})
    q = [state.in_quiet(datetime(2026, 11, 7, h, mi), cfg) for h, mi in ((23, 29), (23, 30), (0, 0), (6, 29), (6, 30))]
    assert q == [False, True, True, True, False]


def test_texts_made_here_have_no_internal_words():
    t = datetime(2026, 11, 8, 7, 30)
    _, st = ap([bad()], now=datetime(2026, 11, 8, 2, 0))
    msgs, st = ap([], st, datetime(2026, 11, 8, 6, 30))
    msgs += ap([bad("N9", f"t{i}", "normal", f"知らせ {i}") for i in range(7)], now=NOON)[0]
    msgs += ap([Event("S1", "d", None, "digest", "")], now=t)[0]
    _, st = ap([bad("N9", "t", "normal", "知らせ")], now=datetime(2026, 11, 8, 1, 0))
    msgs += ap([Event("S1", "d", None, "digest", "")], st, t)[0]
    own = re.compile(r"[A-Za-z]{2,}|[/\\]")
    for m in msgs:
        for line in m.text.splitlines():
            if not line.startswith("・"):  # 見出しの行(条件の文はそれぞれの担当が確かめる)
                # 札と大文字の重さの名前(CRITICAL 等)はユーザーが決めた表示なので許す
                assert not own.search(re.sub(r"\b(CRITICAL|WARNING|INFO|DEBUG)\b", "", line)), line


# ---- 毎時の送り直し(phase280 B)-------------------------------------------------------------------------
def test_repeat_after_every_seconds_not_before_and_not_to_line():
    """_repeat の間隔の比べ方か送り先を変えて、1 時間より早く鳴る・鳴らない・LINE の通数を食うようになったら落ちる。"""
    ev = bad(level="critical", every=3600)
    _, st = ap([ev])
    m, st = ap([ev], st, NOON + timedelta(minutes=59))
    assert m == []
    m, st = ap([ev], st, NOON + timedelta(minutes=60))
    assert [(x.level, x.to_line) for x in m] == [("critical", False)] and "まだ続いています(12:00 から)" in m[0].text
    m, st = ap([ev], st, NOON + timedelta(minutes=119))
    assert m == []  # 次は送り直した時刻から 1 時間


def test_repeat_waits_in_quiet_hours_and_does_not_double_the_morning_remind():
    """静かな時間の扱いを変えて、夜中に鳴る・明けに同じ知らせが 2 通重なるようになったら落ちる。"""
    ev = bad(level="critical", every=3600)
    _, st = ap([ev], now=datetime(2026, 11, 8, 0, 10))  # 静かな時間: 音なしですぐ、明けにもう 1 回の予約
    m, st = ap([ev], st, datetime(2026, 11, 8, 2, 0))
    assert m == []
    m, st = ap([ev], st, datetime(2026, 11, 8, 6, 35))
    assert len(m) == 1 and "夜のあいだに" in m[0].text  # 明けの 1 回だけ(送り直しは重ねない)