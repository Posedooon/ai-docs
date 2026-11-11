"""phase212 期日の知らせ(scripts/notify/schedule.py)と期日の表(config/notify_schedule.json)。tmp の root だけを読む。"""

import importlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import schedule, state  # noqa: E402

# 内部の記号(phase・H の番号・K1 など)と英字の語・パス。普通の言葉の文に入ってはいけない
INTERNAL = re.compile(r"phase|\bH\d|\bK\d|\bA1\b|\bv\d|T3|0B\d|\.py|\.json|look|issue|#\d|[/\\]", re.I)
ALLOWED_ASCII = {"JRA", "VAN", "GB", "C", "D"}  # サービスの名前とディスクの空き
RESULT_WORDS = ("的中", "払戻", "回収", "収支", "残高", "成績", "勝ち", "負け", "当た", "外れ", "買い", "見送り",
                "良さ", "悪さ", "上回", "下回", "プラス", "マイナス", "利益", "損")


def plain_ok(text: str) -> bool:
    words = set(re.findall(r"[A-Za-z]+", text))
    return not INTERNAL.search(text) and words <= ALLOWED_ASCII


def write(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def jsonl(p: Path, rows, tail: str = "") -> None:
    write(p, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + tail)


@pytest.fixture(autouse=True)
def fake_disk(monkeypatch):
    monkeypatch.setattr(schedule, "_free_gb", lambda d: {"C": 123.4}.get(d))


@pytest.fixture
def root(tmp_path):
    write(tmp_path / "config" / "notify_schedule.json",
          {"items": [{"date": "2026-11-07", "text": "直前のオッズの取り方の試し。"},
                     {"date": "2026-11-08", "text": "あしたの期日。"}, {"date": "壊れた", "text": "x"}]})
    return tmp_path


def files(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def by(events, cond):
    return [e for e in events if e.cond == cond]


# ---- S3 期日の表(本物の設定)----------------------------------------------------------------------
def test_real_schedule_texts_are_plain_words():
    raw = json.loads((ROOT / "config" / "notify_schedule.json").read_text(encoding="utf-8"))
    items = raw["items"]
    assert items and set().union(*(set(it) for it in items)) == {"date", "text"}  # 日付と文だけ
    for it in items:
        date.fromisoformat(it["date"])
        assert plain_ok(it["text"]), it["text"]
        assert not any(w in it["text"] for w in ("回収率", "的中", "払戻")), it["text"]
    assert len(schedule.load_items(ROOT)) == len(items)
    assert [it["date"] for it in items] == sorted(it["date"] for it in items)


# ---- S1 朝のまとめ -------------------------------------------------------------------------------
def test_morning_digest_once_a_day_with_today_items_and_disk(root):
    mem = {}
    assert by(schedule.check(root, datetime(2026, 11, 7, 7, 29), {}, mem), "S1") == []
    ev = by(schedule.check(root, datetime(2026, 11, 7, 7, 30), {}, mem), "S1")
    assert len(ev) == 1 and ev[0].bad is None and ev[0].level == "info"
    assert "### 今日の期日" in ev[0].text and "直前のオッズの取り方の試し。" in ev[0].text
    assert "あしたの期日" not in ev[0].text
    assert "ディスクの空き: C 123 GB・D は見えません" in ev[0].text
    assert plain_ok(ev[0].text)
    assert by(schedule.check(root, datetime(2026, 11, 7, 9, 0), {}, mem), "S1") == []
    assert len(by(schedule.check(root, datetime(2026, 11, 8, 7, 31), {}, mem), "S1")) == 1  # 次の日


def test_morning_digest_is_sent_even_with_nothing(tmp_path):
    t = datetime(2026, 11, 7, 7, 30)
    msgs, _ = state.apply(schedule.check(tmp_path, t, {}, {}), state.fresh(), t, {})
    assert len(msgs) == 1
    m = msgs[0]
    assert (m.level, m.silent, m.to_line) == ("info", True, True)
    assert m.text.startswith("朝のまとめ 11月7日(土)") and "新しい知らせはありません" in m.text


def test_morning_digest_late_start_and_evening_only_after_2230(root):
    mem = {}
    ev = schedule.check(root, datetime(2026, 11, 7, 21, 0), {}, mem)
    assert len(by(ev, "S1")) == 1 and by(ev, "S2") == []  # 見張りが遅れて起きても朝のまとめは出す
    ev = schedule.check(root, datetime(2026, 11, 7, 23, 0), {}, {})
    assert by(ev, "S1") == [] and len(by(ev, "S2")) == 1  # 夜の後に起きたら朝のまとめは翌朝


# ---- S2 夜のまとめ(件数と使った額だけ)-------------------------------------------------------------
def test_evening_counts_and_spent_only(root):
    jra = [{"kind": "intent", "live": True, "amount": 100, "key": "a", "payout": 9999},
           {"kind": "result", "live": True, "status": "ok", "payout": 9999},
           {"kind": "intent", "live": True, "amount": 200, "key": "b"},
           {"kind": "intent", "live": False, "amount": 5000, "key": "c"},
           {"kind": "refused", "reason": "over_day_cap"}]
    jsonl(root / "data" / "ipat" / "ledger_20261107.jsonl", jra, tail='{"kind": "intent", "live": true, "amo')
    nar = [{"kind": "intent", "id": "1", "amount": 500, "mode": "manual"},
           {"kind": "intent", "id": "2", "amount": 300, "mode": "spat4"},
           {"kind": "result", "id": "2", "status": "dry"},
           {"kind": "intent", "id": "3", "amount": 200, "mode": "manual"},
           {"kind": "result", "id": "3", "status": "skip"},
           {"kind": "intent", "id": "4", "amount": 1000, "mode": "spat4"},
           {"kind": "result", "id": "4", "status": "ok", "receipt": "123456"}]
    jsonl(root / "data" / "nar_bet" / "ledger_20261107.jsonl", nar)
    before = files(root)
    ev = by(schedule.check(root, datetime(2026, 11, 7, 22, 30), {}, {}), "S2")
    assert len(ev) == 1
    assert ev[0].text == "今日の購入: 中央 2 件 300 円・地方 2 件 1,500 円(地方は手で買う予定を含む)"
    assert not any(w in ev[0].text for w in RESULT_WORDS) and "9999" not in ev[0].text and "123456" not in ev[0].text
    assert files(root) == before  # 読むだけ


def test_evening_without_purchases_sends_nothing(root):
    t = datetime(2026, 11, 7, 22, 30)
    ev = schedule.check(root, t, {}, {})
    assert by(ev, "S2")[0].text == ""
    msgs, _ = state.apply(ev, state.fresh(), t, {})
    assert msgs == []


# ---- S4 月の件数を数える日 --------------------------------------------------------------------------
def manifests(root, months=("2026-10",), end=None):
    for _, rel, *_ in schedule.MONTHLY:
        write(root / rel, {"months": {m: {"sha": "x"} for m in months}, "end": end})


def test_monthly_counts_due_from_third_day(root):
    manifests(root)
    ev = by(schedule.check(root, datetime(2026, 12, 2, 12, 0), {}, {}), "S4")
    assert ev and all(e.bad is False for e in ev)
    ev = by(schedule.check(root, datetime(2026, 12, 3, 0, 0), {}, {}), "S4")
    due = [e for e in ev if e.bad]
    assert sorted(e.target for e in due) == ["h113:2026-11", "k1:2026-11"]
    for e in due:
        assert plain_ok(e.text) and "2026 年 11 月分を数える日です" in e.text and e.level == "info"
    s1 = by(schedule.check(root, datetime(2026, 12, 3, 7, 30), {}, {}), "S1")[0]
    assert s1.text.count("・まだ: ") == 2


def test_monthly_counts_once_then_resolves(root):
    manifests(root)
    t = datetime(2026, 12, 3, 9, 0)
    msgs, st = state.apply(schedule.check(root, t, {}, {}), state.fresh(), t, {})
    # 情報の重さは朝のまとめへ回すので、2 行とも 1 通のまとめに入る(件数は変えない)
    assert len(msgs) == 1 and msgs[0].text.count("月分を数える日") == 2
    msgs, st = state.apply(schedule.check(root, t.replace(hour=10), {}, {}), st, t.replace(hour=10), {})
    assert [m for m in msgs if "月分を数える日" in m.text] == []
    manifests(root, ("2026-10", "2026-11"))
    msgs, st = state.apply(schedule.check(root, t.replace(hour=11), {}, {}), st, t.replace(hour=11), {})
    assert msgs == [] and not [k for k in st["conds"] if k.startswith("S4|")]


def test_monthly_counts_respect_end_and_skip_broken(root):
    manifests(root, end="2026-11-15")
    ev = by(schedule.check(root, datetime(2027, 2, 10, 12, 0), {}, {}), "S4")
    assert sorted({e.target.split(":")[1] for e in ev if e.bad}) == ["2026-11"]
    manifests(root, end="おわり")
    assert by(schedule.check(root, datetime(2027, 2, 10, 12, 0), {}, {}), "S4") == []
    for _, rel, *_ in schedule.MONTHLY:
        write(root / rel, "{壊れた")
    assert by(schedule.check(root, datetime(2027, 2, 10, 12, 0), {}, {}), "S4") == []


def test_due_month_edges():
    assert [schedule.due_month(datetime(*d)) for d in ((2026, 11, 2), (2026, 11, 3), (2027, 1, 2), (2027, 1, 3))] \
        == ["2026-09", "2026-10", "2026-11", "2026-12"]


# ---- S5 地方の ◎ の複勝の記録(件数だけ)-------------------------------------------------------------
def counts_row(**over):
    r = {"made_at": "2026-11-04T20:46:45+09:00", "n_target": 2000, "target_races": 131, "reached_on": None,
         "eta": "2027-02-16", "records": {"lines": 316}, "coverage": {"predicted": 131, "rate": 1.0},
         "excluded": {"結果なし": 59}, "verdicts": {"買い": 75, "見送り": 56}, "changed_modules": []}
    r.update(over)
    return r


def test_place_trial_quiet_while_normal(root):
    jsonl(root / schedule.PLACE_COUNTS, [counts_row()])
    ev = by(schedule.check(root, datetime(2026, 11, 7, 12, 0), {}, {}), "S5")
    assert ev and all(e.bad is False for e in ev)


def test_place_trial_reached_coverage_changed_without_result_words(root):
    rows = [counts_row(), counts_row(target_races=2003, reached_on="2027-01-20",
                                     coverage={"predicted": 2003, "rate": 0.987}, changed_modules=["a", "b"])]
    jsonl(root / schedule.PLACE_COUNTS, rows, tail='{"made_at": "書きかけ')
    ev = {e.target: e for e in by(schedule.check(root, datetime(2027, 1, 21, 12, 0), {}, {}), "S5")}
    assert all(e.bad is True for e in ev.values())
    assert {k: e.level for k, e in ev.items()} == {"reached": "warning", "coverage": "info", "changed": "warning"}
    assert "2,000 レースに届きました(いま 2,003 レース)" in ev["reached"].text
    assert "98.7%" in ev["coverage"].text and "2 個" in ev["changed"].text
    for e in ev.values():
        assert plain_ok(e.text), e.text
        assert not any(w in e.text for w in RESULT_WORDS), e.text
        assert "75" not in e.text and "56" not in e.text and "2027-02-16" not in e.text


def test_place_trial_partial_last_line_uses_previous(root):
    jsonl(root / schedule.PLACE_COUNTS, [counts_row()], tail=json.dumps(counts_row(target_races=2500)))
    ev = {e.target: e for e in by(schedule.check(root, datetime(2027, 1, 21, 12, 0), {}, {}), "S5")}
    assert ev["reached"].bad is False  # 改行で終わらない行は次の回へ


# ---- S6 パドック映像の 400 本の晩の翌朝 ----------------------------------------------------------------
def paddock_runs(root, rows):
    jsonl(root / schedule.PADDOCK_RUNS, rows)
    for name in ("cred.bin", "session.bin"):
        write(root / "data" / "paddock" / name, "読んではいけない")


def test_paddock_400_night_next_morning_once(root, monkeypatch):
    paddock_runs(root, [
        {"date": "20261101", "started": "2026-11-06T22:00:00", "clips": 999},
        {"date": "targets", "started": "2026-11-05T21:30:00", "clips": 0, "stopped": "ログイン"},
        {"date": "targets", "started": "2026-11-06T21:30:05", "clips": 250, "stopped": "通信"},
        {"date": "targets", "started": "2026-11-07T01:10:00", "clips": 150, "stopped": "上限 24 時間で 400 本"}])
    opened = []
    real_lines, real_json = schedule._lines, schedule._json
    monkeypatch.setattr(schedule, "_lines", lambda p: opened.append(p.name) or real_lines(p))
    monkeypatch.setattr(schedule, "_json", lambda p: opened.append(p.name) or real_json(p))
    mem = {}
    assert by(schedule.check(root, datetime(2026, 11, 7, 7, 29), {}, mem), "S6") == []
    ev = by(schedule.check(root, datetime(2026, 11, 7, 7, 30), {}, mem), "S6")
    assert len(ev) == 1 and ev[0].bad is None and ev[0].target == "2026-11-06" and ev[0].level == "warning"
    assert "11 月 6 日の夜に 400 本" in ev[0].text and plain_ok(ev[0].text)
    assert mem["s6_done"] == "2026-11-06"
    assert by(schedule.check(root, datetime(2026, 11, 8, 7, 30), {}, mem), "S6") == []
    assert "cred.bin" not in opened and "session.bin" not in opened


def test_paddock_short_night_or_old_night_is_quiet(root):
    paddock_runs(root, [{"date": "targets", "started": "2026-11-06T21:30:00", "clips": 399}])
    assert by(schedule.check(root, datetime(2026, 11, 7, 8, 0), {}, {}), "S6") == []
    paddock_runs(root, [{"date": "targets", "started": "2026-10-20T21:30:00", "clips": 400}])
    assert by(schedule.check(root, datetime(2026, 11, 7, 8, 0), {}, {}), "S6") == []


# ---- 期間で動いている取得(phase257)---------------------------------------------------------------
RUNNING_KEYS = {"name", "when", "from", "until", "until_text", "goal", "progress", "total", "records"}
# 中央の記録 3 つの進捗の名前 → (記録の道具, 記録のファイルの道を作る関数)。道具を読むのはテストだけ(見張りは読まない)
RECORDERS = {"t10_t2": ("late_odds", "calls_path"), "valid": ("hour_move", "calls_path"), "decided": ("late_drop", "decisions_path")}
SMALL_RUNNING = {"items": [
    {"name": "試行", "when": "毎日", "from": "2026-10-10", "until": "2026-11-20", "goal": "その後も続ける"},
    {"name": "始まる前", "when": "中央の開催日", "from": "2026-11-14", "goal": "10 頭で表"},
    {"name": "終わった", "when": "毎日", "until": "2026-11-09"},
    {"name": "来年まで", "when": "毎日", "until": "2027-03-31"},
    {"name": "目安だけ", "when": "毎晩", "until_text": "12月中ごろまで", "progress": "paddock_3b", "total": 45796},
    {"name": ""}, "壊れた", {"name": "日付が壊れた", "until": "あした"}]}


def test_real_running_list_is_plain_words_and_fits(tmp_path):
    """本物の一覧の言葉と記録の置き場。置き場やファイル名の形を書き違えて、記録があるのに 0 レースに見えたら落ちる。"""
    raw = json.loads((ROOT / "config" / "notify_running.json").read_text(encoding="utf-8"))
    items = raw["items"]
    assert items and set().union(*(set(it) for it in items)) <= RUNNING_KEYS
    for it in items:
        for k in ("from", "until"):
            if k in it:
                date.fromisoformat(it[k])
        for k in ("name", "when", "until_text", "goal"):
            if k in it:
                assert plain_ok(it[k]) and not any(w in it[k] for w in RESULT_WORDS), it[k]
        kind = it.get("progress")
        assert kind in (None, *schedule.PROGRESS_TARGETS, *schedule.RACE_PROGRESS)
        if kind in schedule.RACE_PROGRESS:  # 記録の道具の置き場と、記録のファイル名の形が見張りの数えと同じ
            mod, fn = RECORDERS[kind]
            m = importlib.import_module(mod)
            assert m.BASE == ROOT / it["records"], it["name"]
            assert getattr(m, fn)("2026-11-14", m.BASE).name == f"{schedule.RACE_PROGRESS[kind][0]}_2026-11-14.jsonl"
    assert sorted(it["progress"] for it in items if it.get("progress") in schedule.RACE_PROGRESS) == sorted(RECORDERS)
    write(tmp_path / "config" / "notify_running.json", raw)  # 本物の一覧を tmp の root で。11/14 はレースの一覧だけ(記録は無い)
    late_odds_cfg(tmp_path)
    write(tmp_path / "logs" / "jra_live" / "races_2026-11-14.json", [f"2026050502{n:02d}" for n in range(1, 37)])
    t = datetime(2026, 11, 15, 7, 30)
    lines = schedule.running_lines(tmp_path, t)
    assert sum(x.startswith("**") for x in lines) == len(items)  # 1 行目(太字の名前)が行ごとに 1 つ
    assert all(x.startswith(("**", "-# ")) for x in lines)
    assert sum("36 レース中 0 レースを記録" in x for x in lines) == len(RECORDERS)
    body = schedule.morning_body(tmp_path, t, {}, [])
    assert plain_ok(body) and len(body) < 1500  # 送り手は 2,000 字で切る。前のまとめからの知らせの分を残す


def test_running_lines_period_rules(tmp_path):
    write(tmp_path / "config" / "notify_running.json", SMALL_RUNNING)
    jsonl(tmp_path / "data" / "paddock" / "runs.jsonl",
          [{"date": "targets", "targets": "targets_3b.json", "clips": 2000},
           {"date": "targets", "targets": "targets_3a.json", "clips": 999},
           {"date": "2026-11-01", "clips": 315},
           {"date": "targets", "targets": "targets_3b.json", "clips": 2000}],
          tail='{"date": "targets", "targets": "targets_3b.json", "clips": 7')  # 書きかけの最後の行は数えない
    assert schedule.running_lines(tmp_path, datetime(2026, 11, 10, 7, 30)) == [
        "**試行**　11月20日まで(あと 10 日)", "-# 毎日。その後も続ける",
        "**始まる前**　11月14日から", "-# 中央の開催日。10 頭で表",
        "**来年まで**　2027年3月31日まで(あと 141 日)", "-# 毎日",
        "**目安だけ**　12月中ごろまで", "-# 毎晩。45,796 本中 4,000 本を取得",
    ]  # 終わった行・名前の無い行・日付の書き違いの行は載せない。1 行目は太字の名前といつまで、2 行目は小さい字


def test_running_lines_last_day_start_day_and_after(tmp_path):
    write(tmp_path / "config" / "notify_running.json", SMALL_RUNNING)
    at = lambda d: schedule.running_lines(tmp_path, datetime(2026, 11, d, 7, 30))  # noqa: E731
    assert "**試行**　11月20日まで(今日が最後)" in at(20)
    assert not any(x.startswith("**試行**") for x in at(21))
    day14 = at(14)
    i = day14.index("**始まる前**")  # 始まった日からは「から」を付けない
    assert day14[i + 1] == "-# 中央の開催日。10 頭で表"
    assert "-# 毎晩。45,796 本中 0 本を取得" in at(21)  # 取得の記録が無ければ 0 本


def test_morning_digest_lists_running_before_disk(root):
    write(root / "config" / "notify_running.json", {"items": [{"name": "試行", "when": "毎日", "until": "2026-11-20"}]})
    t = by(schedule.check(root, datetime(2026, 11, 7, 7, 30), {}, {}), "S1")[0].text
    assert "### 今日の期日" in t
    assert "### 期間で動いている取得\n**試行**　11月20日まで(あと 13 日)\n-# 毎日\n-# ディスクの空き" in t
    assert plain_ok(t)


def test_morning_digest_without_or_with_broken_running_list(root, monkeypatch):
    t = by(schedule.check(root, datetime(2026, 11, 7, 7, 30), {}, {}), "S1")[0].text
    assert "期間で動いている取得" not in t  # 一覧が無ければ節も無い
    write(root / "config" / "notify_running.json", "{壊れた")
    t = by(schedule.check(root, datetime(2026, 11, 8, 7, 30), {}, {}), "S1")[0].text
    assert "期間で動いている取得" not in t and "ディスクの空き" in t

    def boom(*_a):
        raise RuntimeError

    monkeypatch.setattr(schedule, "running_lines", boom)
    t = by(schedule.check(root, datetime(2026, 11, 9, 7, 30), {}, {}), "S1")[0].text
    assert "一覧の設定が読めません" in t and "ディスクの空き" in t and plain_ok(t)  # 一覧の不具合で朝のまとめを止めない


# ---- 中央の記録 3 つの進捗(phase257 v1.2)----------------------------------------------------------
RIDS = [f"2026050502{n:02d}" for n in range(1, 13)]  # 1 日 12 レースの作り物
ODDS_ITEM = {"name": "締切前", "when": "中央の開催日", "from": "2026-11-14", "progress": "t10_t2", "records": "data/odds"}


def races_list(root: Path, day: str, rids) -> None:
    write(root / "logs" / "jra_live" / f"races_{day}.json", list(rids))


def late_odds_cfg(root: Path) -> None:
    """締切前の記録の有効の条件(本物の config/late_odds.json をそのまま tmp の root に)。"""
    write(root / "config" / "late_odds.json", (ROOT / "config" / "late_odds.json").read_text(encoding="utf-8"))


def odds_row(rid: str, slot: str, cls: str, day: str = "2026-11-14", latest_min: int | None = None) -> dict:
    """締切前の最後のオッズの記録の結果の行の作り物(発走は 12 時、発表は発走の latest_min 分前。オッズの値は入れない)。"""
    r = {"kind": "result", "race_id": rid, "slot": slot, "attempt": 1, "post": f"{day}T12:00:00+09:00", "class": cls}
    if latest_min is not None:
        r["latest"] = f"{day}T{11 if latest_min < 0 else 12}:{(60 + latest_min) % 60:02d}:00+09:00"
    return r


def odds_calls(day: str, both=(), t10_only=()) -> list[dict]:
    rows = []
    for rid in both:  # T10 は 10 分前、T2 は取り直しで 3 分前の発表
        rows += [{"kind": "start", "race_id": rid, "slot": "T10"}, odds_row(rid, "T10", "ok", day, -10),
                 odds_row(rid, "T2", "temp", day), odds_row(rid, "T2", "ok", day, -3)]
    for rid in t10_only:
        rows += [odds_row(rid, "T10", "ok", day, -10), odds_row(rid, "T2", "skipped", day)]
    return rows


def test_race_progress_counts_from_start_day_until_yesterday(tmp_path):
    """数える日の境(from の日から昨日まで)を変えて、始まる前の試しの記録や書きかけの今日を数えるようになったら落ちる。"""
    write(tmp_path / "config" / "notify_running.json", {"items": [ODDS_ITEM]})
    late_odds_cfg(tmp_path)
    for day, rows in (("2026-11-08", odds_calls("2026-11-08", RIDS)), ("2026-11-14", odds_calls("2026-11-14", RIDS[:9], RIDS[9:])),
                      ("2026-11-15", odds_calls("2026-11-15", RIDS))):
        races_list(tmp_path, day, RIDS)
        jsonl(tmp_path / "data" / "odds" / f"calls_{day}.jsonl", rows)
    at = lambda d: schedule.running_lines(tmp_path, datetime(2026, 11, d, 7, 30))  # noqa: E731
    assert at(13) == ["**締切前**　11月14日から", "-# 中央の開催日"]  # 始まる前(11/08 の試しは数えない)
    assert at(14) == ["**締切前**", "-# 中央の開催日"]  # 始まりの日の朝は数える日が無い
    assert at(15) == ["**締切前**", "-# 中央の開催日。12 レース中 9 レースを記録"]  # 今日(11/15)は数えない
    assert at(16)[1] == "-# 中央の開催日。24 レース中 21 レースを記録"


def test_race_progress_denominator_is_the_race_list(tmp_path):
    """分母を記録の行だけから数えるように変えて、取得が丸 1 日止まった日が見えなくなったら落ちる
    (一覧の無い日はその日だけ外して日数を添える。急落は why が空の券種がある決めの行だけを数える)。"""
    items = [{"name": "札", "when": "中央の開催日", "from": "2026-11-14", "progress": "valid", "records": "data/move"},
             {"name": "急落", "when": "中央の開催日", "from": "2026-11-14", "progress": "decided", "records": "data/drop"}]
    write(tmp_path / "config" / "notify_running.json", {"items": items})
    races_list(tmp_path, "2026-11-14", RIDS)
    races_list(tmp_path, "2026-11-15", RIDS)
    jsonl(tmp_path / "data" / "move" / "calls_2026-11-14.jsonl",  # 11/15 の記録は無い(取得が止まった日)
          [{"kind": "result", "race_id": r, "class": "ok", "valid": True} for r in RIDS[:10]]
          + [{"kind": "result", "race_id": RIDS[10], "class": "ok", "valid": False}])
    seen = {"TANSYO": {"why": None}, "UMAREN": {"why": "締切前の発表が古い"}, "UMATAN": {"why": None}}
    stale = {t: {"why": "取れていない"} for t in ("TANSYO", "UMAREN", "UMATAN")}
    drop = tmp_path / "data" / "drop"
    for day in ("2026-11-14", "2026-11-15"):
        jsonl(drop / f"decisions_{day}.jsonl",
              [{"kind": "decision", "race_id": r, "mode": "none", "why": "急落なし", "types": seen} for r in RIDS[:6]]
              + [{"kind": "decision", "race_id": r, "mode": "none", "why": "急落なし", "types": stale} for r in RIDS[6:9]]
              + [{"kind": "decision", "race_id": r, "mode": "none", "why": "締切前が取れなかった"} for r in RIDS[9:]])
    assert schedule.running_lines(tmp_path, datetime(2026, 11, 16, 7, 30)) == [
        "**札**", "-# 中央の開催日。24 レース中 10 レースを記録", "**急落**", "-# 中央の開催日。24 レース中 12 レースを記録"]
    jsonl(drop / "decisions_2026-11-16.jsonl", [{"kind": "decision", "race_id": RIDS[0], "types": seen}])  # 一覧の無い日の記録
    lines = schedule.running_lines(tmp_path, datetime(2026, 11, 17, 7, 30))
    assert lines[1] == "-# 中央の開催日。24 レース中 10 レースを記録"
    assert lines[3] == "-# 中央の開催日。24 レース中 12 レースを記録(1 日は確認できない)"


def test_one_items_trouble_stays_in_that_item(root, monkeypatch):
    """項目ごとの閉じ込めを外して、数えの中の思わぬ例外で節全体が「一覧の設定が読めません」になったら落ちる。"""
    items = [ODDS_ITEM, {"name": "映像", "when": "毎晩", "progress": "paddock_3b", "total": 100}]
    write(root / "config" / "notify_running.json", {"items": items})
    late_odds_cfg(root)
    races_list(root, "2026-11-14", RIDS)
    jsonl(root / schedule.PADDOCK_RUNS, [{"date": "targets", "targets": "targets_3b.json", "clips": 5}])

    def boom(*_a):
        raise RuntimeError

    monkeypatch.setattr(schedule, "race_progress", boom)
    t = by(schedule.check(root, datetime(2026, 11, 15, 7, 30), {}, {}), "S1")[0].text
    assert "**締切前**\n-# 中央の開催日。進捗は確認できない\n**映像**\n-# 毎晩。100 本中 5 本を取得" in t
    assert "一覧の設定が読めません" not in t and "ディスクの空き" in t and plain_ok(t)


def test_race_progress_counts_like_the_recorders(tmp_path):
    """締切前の有効の条件か 1時間の valid の数えを、記録の道具と見張りのどちらかだけ変えてずれたら落ちる(道具の counts と比べる)。"""
    lo = importlib.import_module("late_odds")
    hm = importlib.import_module("hour_move")
    r = RIDS
    odds = [odds_row(r[0], "T10", "ok", latest_min=-10), odds_row(r[0], "T2", "ok", latest_min=-3),  # 有効
            odds_row(r[1], "T10", "ok", latest_min=-13), odds_row(r[1], "T2", "ok", latest_min=-3),  # T10 の発表が古い
            odds_row(r[2], "T10", "ok", latest_min=-12), odds_row(r[2], "T2", "ok", latest_min=-4),  # 境目(どちらも含む)
            odds_row(r[3], "T10", "ok", latest_min=-10), odds_row(r[3], "T2", "ok", latest_min=-5),  # T2 の発表が古い
            odds_row(r[5], "T10", "ok", latest_min=-10), odds_row(r[5], "T2", "temp"),  # T2 が取れていない
            odds_row(r[6], "T10", "ok", latest_min=-14), odds_row(r[6], "T10", "ok", latest_min=-10),  # 同じ回の後の行
            odds_row(r[6], "T2", "ok", latest_min=-2)]
    base = tmp_path / "odds"
    jsonl(base / "calls_2026-11-14.jsonl", odds)
    valid = json.loads((ROOT / "config" / "late_odds.json").read_text(encoding="utf-8"))["valid"]
    assert schedule._t10_t2(odds, valid) == {r[0], r[2], r[6]}
    assert lo.counts(base=base)["valid_races"] == 3
    move = [{"kind": "result", "race_id": r[0], "class": "ok", "valid": True},
            {"kind": "result", "race_id": r[1], "class": "ok", "valid": False},
            {"kind": "result", "race_id": r[1], "class": "ok", "valid": True},  # 呼び直しで有効
            {"kind": "result", "race_id": r[2], "class": "ok", "valid": False},
            {"kind": "result", "race_id": r[3], "class": "skipped", "why": "呼ぶ時刻を過ぎた"}]
    base = tmp_path / "move"
    jsonl(base / "calls_2026-11-14.jsonl", move)
    assert schedule._valid(move) == {r[0], r[1]}
    assert hm.counts(base=base, db=tmp_path / "無い.db")["valid_races"] == 2


# ---- 読むだけ ------------------------------------------------------------------------------------
def test_check_writes_nothing_and_survives_missing_files(tmp_path):
    for t in (datetime(2026, 11, 7, 7, 30), datetime(2026, 12, 3, 22, 30)):
        schedule.check(tmp_path, t, {}, {})
    assert files(tmp_path) == {}


def test_source_has_no_db_or_secret_files():
    """見張りが DB・秘密のファイルを開くか書くように変えるか、記録の道具(DB・JV-Link・購入の部品が入る)を読み込んだら落ちる。"""
    src = (ROOT / "scripts" / "notify" / "schedule.py").read_text(encoding="utf-8")
    for bad in ("sqlite3", "cred.bin", "session.bin", "unlink", "mkdir", "write_text", '"w"', '"a"'):
        assert bad not in src, bad
    assert not re.search(r"^\s*(?:from|import)\s+(?:late_odds|hour_move|jvodds|ipat)", src, re.M)
