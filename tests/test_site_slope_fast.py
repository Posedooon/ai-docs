"""phase248 坂路で11秒台の札(reports/phase248_slope_fast_tag_design.md)。"""

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import site_slope_fast as s

CFG = {"enabled": True, "start": "2026-11-09", "days": 7, "max_l1": 12.0, "label": "坂路で11秒台", "note": "説明", "_sha256": "x"}
JST = timezone(timedelta(hours=9))
D = date(2026, 11, 15)


def test_best_of_and_judge():
    recs = [("2026-11-06", "0700", 1, 49.0, 10.9), ("2026-11-07", "0700", 1, 52.0, 12.3), ("2026-11-08", "0800", 0, 54.0, 11.9),
            ("2026-11-12", "0900", 1, 51.5, 11.9), ("2026-11-14", "1000", 1, 60.0, None), ("2026-11-15", "0700", 1, 50.0, 11.0)]
    b = s.best_of(recs, D, 7)
    # 11/08(7 日前)〜11/14(前日)だけ。11/06・11/07 は 9・8 日前、11/15 は当日で使わない。同じ 11.9 なら早い日
    assert b == {"l1": 11.9, "l1_date": "2026-11-08", "l1_center": "美浦", "f4": 51.5, "n_slope": 3}
    assert s.judge(b, CFG) == {"show": True}
    assert not s.judge({"l1": 12.0}, CFG)["show"] and not s.judge({"l1": None}, CFG)["show"] and s.judge({"l1": 11.99}, CFG)["show"]
    assert s.best_of([], D, 7) == {"l1": None, "l1_date": None, "l1_center": None, "f4": None, "n_slope": 0}
    assert s.best_of([("2026-11-10", "0700", 0, None, None)], D, 7)["n_slope"] == 0  # 時計の無い行は数えない


def _hc(center, ymd, hhmm, hid, l1, lap=125):
    f2 = lap + l1
    f3 = f2 + lap
    f4 = f3 + 130
    return f"{center}{ymd}{hhmm}{hid}{f4:04d}{130:03d}{f3:04d}{lap:03d}{f2:04d}{lap:03d}{l1:03d}"


def _mk_train(path):
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE training_versions (kind TEXT, center INTEGER, date TEXT, time TEXT, horse_id TEXT, div TEXT, made TEXT, body TEXT, jv_file TEXT, first_fetched_at TEXT, raw_file TEXT);"
                    "CREATE TABLE training_slope (center INTEGER, date TEXT, time TEXT, horse_id TEXT, f4 REAL, lap1 REAL);")
    rows = [("HC", 1, "2026-11-12", "0700", "2024100001", "1", "20261112", _hc(1, "20261112", "0700", "2024100001", 118), "f1", "2026-11-12T18:00:00+09:00", "r1"),
            ("HC", 1, "2026-11-12", "0710", "2024100002", "1", "20261112", _hc(1, "20261112", "0710", "2024100002", 121), "f1", "2026-11-12T18:00:00+09:00", "r1"),
            # 同じ鍵の新しい版(馬 2 のラスト1F が 11.9 に変わった)
            ("HC", 1, "2026-11-12", "0710", "2024100002", "1", "20261113", _hc(1, "20261112", "0710", "2024100002", 119), "f2", "2026-11-13T08:00:00+09:00", "r2"),
            ("HC", 0, "2026-11-13", "0800", "2024100003", "1", "20261113", "こわれた行", "f3", "2026-11-13T18:00:00+09:00", "r3")]
    c.executemany("INSERT INTO training_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    # TARGET の表: 栗東 11/12 は毎日の取得の行があるので使わない、美浦 11/10 は無い日なので使う
    c.executemany("INSERT INTO training_slope VALUES (?,?,?,?,?,?)",
                  [(1, "2026-11-12", "0730", "2024100004", 50.0, 11.5), (0, "2026-11-10", "0900", "2024100004", 53.0, 11.8)])
    c.commit()
    c.close()


def test_load_slope(tmp_path):
    db = tmp_path / "train.db"
    _mk_train(db)
    by = s.load_slope("2026-11-08", "2026-11-14", db)
    assert [(r[0], r[2], r[4]) for r in by["2024100001"]] == [("2026-11-12", 1, 11.8)]
    assert [(r[1], r[4]) for r in by["2024100002"]] == [("0710", 11.9)]  # 同じ鍵は新しい版だけ
    assert by["2024100004"] == [("2026-11-10", "0900", 0, 53.0, 11.8)]  # 毎日の取得がある日の TARGET の行は使わない
    assert "2024100003" not in by  # 読めない行は使わない
    assert s.best_of(by["2024100004"], D, 7)["l1_center"] == "美浦"


def _row(date_="2026-11-15", surface="芝", post="2026-11-15T15:25:00+09:00"):
    info = {h: {"num": n, "pop": n} for h, n in (("2024100001", 1), ("2024100002", 2), ("2024100005", 3))}
    a1 = ({"probs_json": json.dumps({"2024100001": {"name": "エー"}}), "odds_json": json.dumps({"エー": 2.4}), "predicted_at": "x", "odds_as_of": "y"}, "pre")
    return {"rid": "202605050511", "date": date_, "surface": surface, "signals": {"info": info, "src": "pre"}, "a1": a1,
            "post_time": post, "post_hoc": False}


def test_central_tag_and_record(tmp_path):
    train = {"2024100001": [("2026-11-12", "0700", 1, 49.8, 11.8)], "2024100002": [("2026-11-12", "0710", 0, 52.0, 12.0)]}
    res = s.central(_row(), CFG, train)
    by = res["by_key"]
    a = by["2024100001"]
    assert a["show"] and a["label"] == "坂路で11秒台" and a["odds"] == 2.4 and a["l1_center"] == "栗東" and a["l1_date"] == "2026-11-12"
    assert not by["2024100002"]["show"] and "label" not in by["2024100002"]  # 12.0 ちょうどは出さない
    assert not by["2024100005"]["show"] and by["2024100005"]["n_slope"] == 0  # 坂路の記録が無い馬
    html = s.tag_html(a, lambda x: x, res["note"])
    assert "坂路で11秒台" in html and "title='説明'" in html and "tag blue" in html and s.tag_html(by["2024100002"], lambda x: x, "n") == ""
    assert s.central(_row(), {**CFG, "enabled": False}, train) is None  # 切ってあれば何もしない
    assert s.central(_row(date_="2026-11-08"), CFG, train) is None  # 始める日より前
    assert s.central(_row(surface="障害"), CFG, train) is None
    assert s.central({**_row(), "signals": None}, CFG, train) is None
    now = datetime(2026, 11, 15, 15, 0, tzinfo=JST)
    assert s.record(_row(), res, now, tmp_path / "log") and not s.record(_row(), res, now, tmp_path / "log")  # 同じ内容は 2 回書かない
    line = json.loads((tmp_path / "log" / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert line["horses"]["2024100001"]["show"] and line["horses"]["2024100001"]["l1"] == 11.8 and line["config_sha"] == "x"
    assert "finish" not in json.dumps(line) and "label" not in line["horses"]["2024100001"]
    assert not s.record(_row(), res, datetime(2026, 11, 15, 15, 30, tzinfo=JST), tmp_path / "log2")  # 発走の後は書かない
    assert not s.record({**_row(), "post_hoc": True}, res, now, tmp_path / "log3")


def test_config_file():
    cfg = s.load_config()
    assert cfg["enabled"] is True and cfg["label"] == "坂路で11秒台" and cfg["max_l1"] == 12.0 and cfg["days"] == 7
    assert cfg["start"] == "2026-11-09" and len(cfg["_sha256"]) == 64 and "12秒" in cfg["note"]
