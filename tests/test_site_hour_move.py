"""phase246 1 時間で急に売れた馬の札の表示(site_hour_move.py)。"""
import html
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_hour_move as sh  # noqa: E402

JST = timezone(timedelta(hours=9))
DAY = "2026-11-14"
RID = "202605050501"
CFG = sh.load_config()
AFTER = datetime(2026, 11, 14, 12, 0, tzinfo=JST)  # 発走 11:55 の後
BEFORE = datetime(2026, 11, 14, 11, 45, tzinfo=JST)  # 始められる最後(5 分 30 秒前)より前


def esc(s):
    return html.escape("" if s is None else str(s), quote=True)


def write(base: Path, rows: list[dict], day: str = DAY) -> None:
    base.mkdir(parents=True, exist_ok=True)
    with open(base / f"calls_{day}.jsonl", "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def result(valid=True, horses=None, at="2026-11-14T11:46:05+09:00", **kw):
    horses = horses if horses is not None else {"5": {"o60": 12.0, "o10": 6.1, "rank": 2, "show": True},
                                                 "7": {"o60": 30.0, "o10": 25.0, "rank": 6, "show": False},
                                                 "9": {"o60": 40.0, "o10": 20.0, "rank": 5, "show": True}}
    return {"kind": "result", "race_id": RID, "class": "ok", "valid": valid, "horses": horses, "at": at, "config_sha": "abc", **kw}


def row(surface="芝", rid=RID, day=DAY, post="2026-11-14 11:55"):
    return {"rid": rid, "date": day, "surface": surface, "post_time": post}


def test_tag_and_note_for_shown_horses(tmp_path):
    write(tmp_path, [{"kind": "start", "race_id": RID}, result()])
    res = sh.central(row(), CFG, base=tmp_path, now=AFTER)
    assert res["state"] == "valid" and sorted(res["by_num"]) == [5, 9]
    t = sh.tag_html(res, 5, esc)
    assert CFG["label"] in t and "12.0倍 → 10分前 6.1倍" in t and "class='tag warn'" in t
    assert sh.tag_html(res, 7, esc) == "" and sh.tag_html(None, 5, esc) == "" and sh.missing_html(res, esc) == ""


def test_danger_reason_only_top3(tmp_path):
    write(tmp_path, [result()])
    res = sh.central(row(), CFG, base=tmp_path, now=AFTER)
    assert sh.danger_reason(res, 5, CFG) == CFG["danger_reason"]
    assert sh.danger_reason(res, 9, CFG) is None  # 5 番人気は直前の画面の「危ない人気馬」には出さない


def test_no_tagged_horse_shows_nothing(tmp_path):
    write(tmp_path, [result(horses={"5": {"o60": 12.0, "o10": 11.0, "rank": 2, "show": False}})])
    assert sh.central(row(), CFG, base=tmp_path, now=AFTER) is None  # 急に売れた馬がいないレースには何も出さない


def test_missing_shown_only_after_window_and_from_start_day(tmp_path):
    write(tmp_path, [result(valid=False, invalid_why="10 分前の発表が無い")])
    assert sh.central(row(), CFG, base=tmp_path, now=BEFORE) is None  # まだ呼び直せる
    res = sh.central(row(), CFG, base=tmp_path, now=AFTER)
    assert res["state"] == "missing" and res["why"] == "10分前の発表が無かった"
    h = sh.missing_html(res, esc)
    assert CFG["missing_label"] in h and "10分前の発表が無かった" in h
    assert sh.missing_text(res, CFG)[0] == CFG["missing_label"]
    # 記録のファイルが無い日(取得が動いていない)も、始めた日以降なら「確認できない」
    r2 = sh.central(row(), CFG, base=tmp_path / "none", now=AFTER)
    assert r2["state"] == "missing" and "記録が無い" in r2["why"]
    # 始めた日より前のレースには出さない
    assert sh.central(row(day="2026-11-08", post="2026-11-08 11:55"), CFG, base=tmp_path / "none", now=AFTER) is None


def test_not_shown_when_disabled_jump_or_nar(tmp_path):
    write(tmp_path, [result()])
    assert sh.central(row(), {**CFG, "enabled": False}, base=tmp_path, now=AFTER) is None
    assert sh.central(row(surface="障害"), CFG, base=tmp_path, now=AFTER) is None
    assert sh.central(row(rid="202644110501"), CFG, base=tmp_path, now=AFTER) is None  # 地方の場コード


def test_latest_valid_row_wins_and_file_change_reloads(tmp_path):
    write(tmp_path, [result(horses={"5": {"o60": 12.0, "o10": 6.1, "rank": 2, "show": True}})])
    assert sorted(sh.central(row(), CFG, base=tmp_path, now=AFTER)["by_num"]) == [5]
    write(tmp_path, [result(valid=False), result(horses={"3": {"o60": 9.0, "o10": 5.0, "rank": 1, "show": True}})])
    assert sorted(sh.central(row(), CFG, base=tmp_path, now=AFTER)["by_num"]) == [3]  # 最後の有効な行(無効な行は飛ばす)
