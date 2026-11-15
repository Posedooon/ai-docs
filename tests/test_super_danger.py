"""phase293 ‼超危険馬(reports/phase293_super_danger_tag_design.md 4 章のテスト 5 本)。"""

import copy
import json
from datetime import datetime, timedelta, timezone

import site_race
import site_super_danger as sd

JST = timezone(timedelta(hours=9))
CFG = {"enabled": True, "start": "2026-11-21", "label": "‼超危険馬", "line": -5,
       "parts": {"handicap_up": -12, "fade_checked": -9, "weak_win": -4, "train_kind": -4, "danger": -2},
       "tip": "{parts}。札の説明の数字を足すと {total}。", "roi_line": 60, "roi_only": {"unwon": 50}, "_sha256": "x"}
BEFORE = datetime(2026, 11, 21, 15, 0, tzinfo=JST)


def _fade(pop, s, checked=False, hits=("R1", "R2"), up=None):
    return {"fade": True, "pop": pop, "sum": s, "checked": checked, "hits": list(hits), "up": up}


def _row(date="2026-11-21", post="2026-11-21T15:25:00+09:00", **kw):
    a1 = ({"predicted_at": "p", "odds_as_of": "o"}, "pre")
    return {"rid": "202605050511", "date": date, "post_time": post, "post_hoc": False, "a1": a1,
            "signals": {"info": {"a": {"num": 3, "pop": 1}, "b": {"num": 7, "pop": 2}}}, **kw}


def _line(path):
    return json.loads(path.read_text(encoding="utf-8").splitlines()[-1])


def test_line_includes_exactly_minus_five():
    """足して −5 ちょうどはまとめ、−4 はまとめない(「以下」を「未満」に変えたら落ちる)。"""
    cfg = {**CFG, "parts": {**CFG["parts"], "weak_win": -3}}
    rl = {"by_key": {"a": {"show": True, "tag": "weak_win", "label": "人気ほど来ない: 前走は弱い相手に勝っただけ"}}}
    five = sd.judge(_row(race_level=rl, danger={"a": 1}), "a", cfg)
    assert five["sum"] == -5 and five["star"]
    four = sd.judge(_row(race_level=rl), "a", CFG)
    assert four["sum"] == -4 and not four["star"]


def test_only_central_numbers_once_each():
    """1 番人気・形 3 つ以上でも checked でなければ足さず、checked は −9 を 1 回だけ
    (地方の数字の −6 を中央で足す・1 つの札に 2 つの数字を足すと落ちる)。"""
    assert sd.judge(_row(fade={"a": _fade(1, 3, hits=("R1", "R2", "R3"))}), "a", CFG) is None
    both = sd.judge(_row(fade={"a": _fade(1, 3, checked=True, hits=("R2", "R3", "R4"))}), "a", CFG)
    assert [p["id"] for p in both["parts"]] == ["fade_checked"] and both["sum"] == -9 and both["star"]


def test_fold_keeps_up_tag_and_leaves_row_untouched():
    """まとめた馬で消し候補だけを外すと上がり好走は残り、★ の説明に札の言葉と合計が入り、row の元の札の中身は変わらない
    (上がり好走まで消す・説明の中身を書き忘れる・元の札の記録や計画の材料を書き換えると落ちる)。"""
    fade = {"a": _fade(1, 3, checked=True, hits=("R2", "R3", "R4"), up=True)}
    row = _row(fade=fade, handicap_up={"by_key": {"a": {"show": True, "pop": 1, "w_now": 57.0, "label": "ハンデ増の人気馬(前走+2kg)"}}})
    before = copy.deepcopy(row)
    res = sd.central(row, CFG)
    star, drop = site_race.super_danger_fold(res, "a")
    assert drop == {"handicap_up", "fade_checked"}
    kept = site_race.fade_tags(row["fade"], "a", drop_fade=True)
    assert "上がり好走" in kept and "人気ほど来ない" not in kept
    assert sd.load_config()["label"] in star and "ハンデ増の人気馬(前走+2kg) −12" in star and "2014〜19年で来にくい) −9" in star and "足すと −21" in star
    assert row == before


def test_start_day_and_pre_race_only(tmp_path):
    """start の前の日は出さず記録もせず、start の日は出して記録する。発走の後は記録しない。当たる馬が 0 頭のレースも 1 行
    (日と時刻の境目を変える・0 頭のレースを書かないと落ちる)。"""
    hu = {"by_key": {"a": {"show": True, "pop": 1, "w_now": 57.0, "label": "ハンデ増の人気馬(前走+1kg)"}}}
    assert sd.central(_row(date="2026-11-20", post="2026-11-20T15:25:00+09:00", handicap_up=hu), CFG) is None
    row = _row(handicap_up=hu)
    res = sd.central(row, CFG)
    assert sd.record(row, res, BEFORE, tmp_path / "log") and not sd.record(row, res, BEFORE, tmp_path / "log")  # 同じ中身は 1 回
    line = _line(tmp_path / "log" / "2026-11.jsonl")
    assert line["horses"]["a"] == {"num": 3, "pop": 1, "sum": -12, "parts": ["handicap_up"], "star": True}
    assert line["src"] == "pre" and line["config_sha"] == "x" and "finish" not in json.dumps(line)
    assert not sd.record(row, res, datetime(2026, 11, 21, 15, 25, tzinfo=JST), tmp_path / "log2")  # 発走の時刻からは書かない
    empty = sd.central(_row(), CFG)
    assert empty["by_key"] == {} and sd.record(_row(), empty, BEFORE, tmp_path / "log3")


def test_missing_materials_are_recorded_not_zero(tmp_path):
    """ハンデ戦で 1〜3 番人気の今回の斤量が無い馬・守りが unknown の馬は materials に欠けとして残る
    (材料の欠けを「当たらない」と同じにして記録から見分けられなくすると落ちる)。"""
    row = _row(handicap_up={"by_key": {"a": {"show": False, "pop": 1, "w_now": None}, "b": {"show": False, "pop": 2, "w_now": 55.0}}},
               race_level={"by_key": {"a": {"show": False, "guard": "unknown"}, "b": {"show": False, "guard": "ok"}}})
    res = sd.central(row, CFG)
    assert res["by_key"] == {} and sd.record(row, res, BEFORE, tmp_path)
    m = _line(tmp_path / "2026-11.jsonl")["materials"]
    assert m["handicap_up"] == {"res": True, "no_weight": 1} and m["race_level"] == {"res": True, "unknown": 1}
    assert m["train_kind"] == {"res": False, "unknown": 0}
