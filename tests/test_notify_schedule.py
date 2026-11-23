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
# 数と数の間の / だけは許す(phase307 でユーザーが「数えた数/目安の数」の形を選んだ。11/17)
INTERNAL = re.compile(r"phase|\bH\d|\bK\d|\bA1\b|\bv\d|T3|0B\d|\.py|\.json|look|issue|#\d|(?<!\d)/|/(?!\d)|\\", re.I)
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
    assert items and set().union(*(set(it) for it in items)) <= {"date", "title", "text"}  # 日付・要約・文だけ
    for it in items:
        date.fromisoformat(it["date"])
        assert plain_ok(it["text"]), it["text"]
        if it["date"] >= "2026-11-23":  # 11/23 から要約が要る(朝のまとめの太字の行。長いと読めない)
            assert plain_ok(it["title"]) and len(it["title"]) <= 30, it.get("title")
        assert not any(w in it["text"] for w in ("回収率", "的中", "払戻")), it["text"]
    assert len(schedule.load_items(ROOT)) == len(items)
    assert [it["date"] for it in items] == sorted(it["date"] for it in items)


# ---- S1 朝のまとめ -------------------------------------------------------------------------------
def test_morning_digest_once_a_day_with_today_items_and_disk(root):
    mem = {}
    assert by(schedule.check(root, datetime(2026, 11, 7, 7, 29), {}, mem), "S1") == []
    ev = by(schedule.check(root, datetime(2026, 11, 7, 7, 30), {}, mem), "S1")
    assert len(ev) == 1 and ev[0].bad is None and ev[0].level == "info"
    assert "### 今日の期日" in ev[0].text and "直前のオッズの取り方の試し" in ev[0].text
    assert "あしたの期日" not in ev[0].text
    assert "ディスクの空き: C 123 GB・D は見えません" in ev[0].text
    assert plain_ok(ev[0].text)
    assert by(schedule.check(root, datetime(2026, 11, 7, 9, 0), {}, mem), "S1") == []
    assert len(by(schedule.check(root, datetime(2026, 11, 8, 7, 31), {}, mem), "S1")) == 1  # 次の日


def test_schedule_item_is_bold_title_then_one_sentence_per_line(tmp_path):
    """期日の出し方を 1 件 1 行の長い文に戻したら落ちる(11/23 ユーザー「読ませる気ないよね」)。かっこの中の「。」では切らない。"""
    write(tmp_path / "config" / "notify_schedule.json", {"items": [
        {"date": "2026-11-07", "title": "風の記録がそろったか", "text": "朝に見る(残り。今夜)。そろえば表を作る。"},
        {"date": "2026-11-07", "text": "要約の無い行。続きの文。"}]})
    t = schedule.morning_body(tmp_path, datetime(2026, 11, 7, 7, 30), {}, [])
    assert ("### 今日の期日 2 件\n・**風の記録がそろったか**\n-# 朝に見る(残り。今夜)。\n-# そろえば表を作る。\n"
            "・**要約の無い行**\n-# 続きの文。\n") in t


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
    """本物の 2 つの一覧(期間の取得・数えている記録)の言葉と長さ。数えの key を数えの道具の名前と書き違えて毎朝「確認できない」に
    なるか、内部の記号が入るか、朝のまとめが送り手の上限に近づいたら落ちる。"""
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
    counts = json.loads((ROOT / "config" / "notify_counts.json").read_text(encoding="utf-8"))
    nc = importlib.import_module("notify_counts")  # 数えの道具の名前だけ(記録の道具は関数の中で読むので、ここでは読まない)
    assert {it["key"] for it in counts["items"]} <= set(nc.COUNTERS)
    for it in counts["items"]:
        for text in (it["name"], it["group"], it["unit"], *(p[1] for p in it["parts"])):
            assert plain_ok(text) and not any(w in text for w in RESULT_WORDS), text
    write(tmp_path / "config" / "notify_running.json", raw)  # 本物の一覧を tmp の root で
    write(tmp_path / "config" / "notify_counts.json", counts)
    t = datetime(2026, 11, 15, 7, 30)
    write(tmp_path / "data" / "notify" / "counts_latest.json",
          {"made_at": "2026-11-15T06:00:00+09:00",
           "items": {it["key"]: {"parts": {p[0]: 1234 for p in it["parts"]}, "targets": [1500, 3000], "through": "2026-10"}
                     for it in counts["items"]}})
    lines = schedule.running_lines(tmp_path, t)
    assert sum(x.startswith("**") for x in lines) == len(items)  # 1 行目(太字の名前)が行ごとに 1 つ
    assert all(x.startswith(("**", "-# ")) for x in lines)
    body = schedule.morning_body(tmp_path, t, {}, [])
    assert "確認できない" not in body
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
        "**目安だけ**　12月中ごろまで", "-# 毎晩。4,000/45,796 本",
    ]  # 終わった行・名前の無い行・日付の書き違いの行は載せない。1 行目は太字の名前といつまで、2 行目は小さい字


def test_running_lines_last_day_start_day_and_after(tmp_path):
    write(tmp_path / "config" / "notify_running.json", SMALL_RUNNING)
    at = lambda d: schedule.running_lines(tmp_path, datetime(2026, 11, d, 7, 30))  # noqa: E731
    assert "**試行**　11月20日まで(今日が最後)" in at(20)
    assert not any(x.startswith("**試行**") for x in at(21))
    day14 = at(14)
    i = day14.index("**始まる前**")  # 始まった日からは「から」を付けない
    assert day14[i + 1] == "-# 中央の開催日。10 頭で表"
    assert "-# 毎晩。0/45,796 本" in at(21)  # 取得の記録が無ければ 0 本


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


# ---- 数えている記録(phase307)-----------------------------------------------------------------------
def test_fraction_denominator_is_next_unreached_target():
    """分母の選び(まだ届いていない一番小さい目安)の以上/未満を変えて、目安ちょうどで次の目安に替わらないか、
    全部に届いても「届いた」が出なくなったら落ちる。"""
    assert schedule.fraction(9, [20, 10], "頭") == "9/10 頭"
    assert schedule.fraction(10, [10, 20], "頭") == "10/20 頭"
    assert schedule.fraction(20, [10, 20], "頭") == "20/20 頭 届いた"


COUNTS_LIST = {"items": [
    {"key": "a", "group": "中央", "name": "札", "unit": "頭", "parts": [["n", ""]]},
    {"key": "b", "group": "中央", "name": "急落", "unit": "点", "parts": [["x", "馬単"], ["y", "単勝"]], "hide_zero": True},
    {"key": "c", "group": "地方", "name": "勘", "unit": "頭", "parts": [["n", ""]]},
    {"key": "d", "group": "地方", "name": "始まる前", "unit": "頭", "parts": [["n", ""]], "from": "2026-11-18"}]}


def test_counts_lines_missing_stale_and_one_error(root):
    """数えのファイルが無い・古い・1 項目が落ちたときの閉じ込めを外すか、古さの断りを消すと落ちる
    (ほかの行と朝のまとめは止まらず、落ちた行だけ「確認できない」)。"""
    write(root / "config" / "notify_counts.json", COUNTS_LIST)
    t = datetime(2026, 11, 17, 7, 30)
    assert schedule.counts_lines(root, t) == [
        "-# 数えのファイルが読めないので、数は確認できない", "**中央**", "・札　確認できない", "・急落　確認できない",
        "**地方**", "・勘　確認できない", "・始まる前　11月18日から"]
    latest = {"made_at": "2026-11-17T06:00:00+09:00", "items": {
        "a": {"parts": {"n": 22}, "targets": [100, 300]}, "b": {"parts": {"x": 10, "y": 0}, "targets": [20, 50]},
        "c": {"error": "SystemExit: 終わった月の記録の sha が違う"}}}
    write(root / "data" / "notify" / "counts_latest.json", latest)
    assert schedule.counts_lines(root, t)[:6] == [
        "**中央**", "・札　22/100 頭", "・急落　馬単 10/20 点", "**地方**", "・勘　確認できない", "・始まる前　11月18日から"]
    latest["made_at"] = "2026-11-16T01:00:00+09:00"  # 30 時間より古い
    write(root / "data" / "notify" / "counts_latest.json", latest)
    body = by(schedule.check(root, t, {}, {}), "S1")[0].text
    assert "### 数えている記録\n-# 数えは 11月16日 1時のまま\n**中央**\n・札　22/100 頭" in body
    assert "ディスクの空き" in body and plain_ok(body)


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
