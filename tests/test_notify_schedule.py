"""phase212 期日の知らせ(scripts/notify/schedule.py)と期日の表(config/notify_schedule.json)。tmp の root だけを読む。"""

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
RUNNING_KEYS = {"name", "when", "from", "until", "until_text", "goal", "progress", "total"}
SMALL_RUNNING = {"items": [
    {"name": "試行", "when": "毎日", "from": "2026-10-10", "until": "2026-11-20", "goal": "その後も続ける"},
    {"name": "始まる前", "when": "中央の開催日", "from": "2026-11-14", "goal": "10 頭で表"},
    {"name": "終わった", "when": "毎日", "until": "2026-11-09"},
    {"name": "来年まで", "when": "毎日", "until": "2027-03-31"},
    {"name": "目安だけ", "when": "毎晩", "until_text": "12月中ごろまで", "progress": "paddock_3b", "total": 45796},
    {"name": ""}, "壊れた", {"name": "日付が壊れた", "until": "あした"}]}


def test_real_running_list_is_plain_words_and_fits(tmp_path):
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
        assert it.get("progress") in (None, *schedule.PROGRESS_TARGETS)
    write(tmp_path / "config" / "notify_running.json", raw)  # 本物の一覧を tmp の root で(取得の記録は空)
    t = datetime(2026, 11, 10, 7, 30)
    lines = schedule.running_lines(tmp_path, t)
    assert sum(x.startswith("**") for x in lines) == len(items)  # 1 行目(太字の名前)が行ごとに 1 つ
    assert all(x.startswith(("**", "-# ")) for x in lines)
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


# ---- 読むだけ ------------------------------------------------------------------------------------
def test_check_writes_nothing_and_survives_missing_files(tmp_path):
    for t in (datetime(2026, 11, 7, 7, 30), datetime(2026, 12, 3, 22, 30)):
        schedule.check(tmp_path, t, {}, {})
    assert files(tmp_path) == {}


def test_source_has_no_db_or_secret_files():
    src = (ROOT / "scripts" / "notify" / "schedule.py").read_text(encoding="utf-8")
    for bad in ("sqlite3", "cred.bin", "session.bin", "unlink", "mkdir", "write_text", '"w"', '"a"'):
        assert bad not in src, bad
