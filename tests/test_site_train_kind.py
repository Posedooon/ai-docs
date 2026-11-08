"""phase252 調教が坂路だけ・ウッドだけの札(reports/phase252_train_kind_tag_design.md)。"""

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import site_train_kind as s

JST = timezone(timedelta(hours=9))
D = date(2026, 11, 15)
CFG = {"enabled": True, "start": "2026-11-10", "days": 14, "dist": [1401, 2200], "pop": [1, 3], "open_hc": 100, "min_open_days": 12,
       "min_wc": 10, "fetch_after": "18:00", "labels": {"坂路だけ": "人気ほど来ない: 調教が坂路だけ", "ウッドだけ": "人気ほど来ない: 調教がウッドだけ"},
       "note": "説明", "_sha256": "x"}


def _full_days(center=1, skip=(), wc=50, hc=500):
    """14 日のうち 2 日(11/03・11/10 の月曜)を休みにした、ふつうの 12 日の窓。"""
    out = {}
    for d in s.window(D, 14):
        if d in ("2026-11-02", "2026-11-09") or d in skip:
            continue
        out[(d, center)] = {"HC": hc, "WC": wc}
    return out


def _ends(t="2026-11-14T18:00:30+09:00", cls="ok"):
    return [{"spec": "SLOP", "class": cls, "ended": t}, {"spec": "WOOD", "class": "no_data", "ended": t}]


def test_kind_and_window():
    assert [s.kind_of(*x) for x in ((2, 1), (3, 0), (0, 2), (0, 0))] == ["両方", "坂路だけ", "ウッドだけ", "記録なし"]
    w = s.window(D, 14)
    assert w[0] == "2026-11-01" and w[-1] == "2026-11-14" and len(w) == 14


def test_center_reason():
    assert s.center_reason(_full_days(), 1, D, CFG) is None
    assert "開いた日 11" in s.center_reason(_full_days(skip=("2026-11-05",)), 1, D, CFG)  # 1 日まるごと抜けた
    rows = _full_days()
    rows[("2026-11-12", 1)]["WC"] = 3  # ウッドだけ抜けた日
    assert "2026-11-12 のウッドの行が少ない" in s.center_reason(rows, 1, D, CFG)
    assert "開いた日 0" in s.center_reason(_full_days(), 0, D, CFG)  # 美浦の行が無い


def test_fetch_reason():
    assert s.fetch_reason(D, {"state": "running"}, _ends(), CFG) is None
    assert s.fetch_reason(D, {"state": "stopped"}, _ends(), CFG) == "毎日の取得が止まっている"
    assert s.fetch_reason(D, None, _ends("2026-11-14T14:00:10+09:00"), CFG) == "SLOP の前日の取得がまだ"
    assert s.fetch_reason(D, None, _ends(cls="temp"), CFG) == "SLOP の最後の取得が temp"
    # D の 0 時より後の取得(当日の失敗)は見ない
    later = _ends() + [{"spec": "SLOP", "class": "perm", "ended": "2026-11-15T08:00:10+09:00"}]
    assert s.fetch_reason(D, None, later, CFG) is None
    # 成功の後に失敗があれば止める
    bad = _ends() + [{"spec": "WOOD", "class": "temp", "ended": "2026-11-14T23:30:10+09:00"}]
    assert s.fetch_reason(D, None, bad, CFG) == "WOOD の最後の取得が temp"
    assert s.fetch_reason(D, None, [], CFG) == "SLOP の取得の記録が無い"


def test_judge_horse():
    rows = _full_days()
    recs = [("2026-11-05", 1, "HC", True), ("2026-11-12", 1, "HC", True), ("2026-11-12", 1, "WC", False),  # 4F の無いウッドは数えない
            ("2026-10-31", 1, "WC", True), ("2026-11-15", 1, "WC", True)]  # 15 日前・当日は窓の外
    j = s.judge_horse(recs, D, rows, None, 2, CFG)
    assert j == {"n_slope": 2, "n_wood": 0, "centers": [1], "guard": "ok", "why": None, "kind": "坂路だけ", "show": True}
    assert not s.judge_horse(recs, D, rows, None, 4, CFG)["show"]  # 4 番人気
    assert not s.judge_horse(recs, D, rows, None, None, CFG)["show"]  # 人気が無い
    u = s.judge_horse(recs, D, rows, "毎日の取得が止まっている", 1, CFG)
    assert u["guard"] == "unknown" and not u["show"] and u["kind"] == "坂路だけ"
    both = recs + [("2026-11-13", 1, "WC", True)]
    assert s.judge_horse(both, D, rows, None, 1, CFG)["kind"] == "両方"
    assert s.judge_horse([], D, rows, None, 1, CFG)["kind"] == "記録なし"


def _hc(center, ymd, hhmm, hid, f4=520):
    return f"{center}{ymd}{hhmm}{hid}{f4:04d}130{f4 - 130:04d}130{f4 - 260:04d}130130"


def _wc(center, ymd, hhmm, hid, f4=520):
    body = f"{center}{ymd}{hhmm}{hid}300" + "0000000" * 6
    body += f"{f4:04d}130{f4 - 130:04d}130{f4 - 260:04d}130130" if f4 else "0000000" * 3 + "130"
    return body


def _mk_train(path):
    c = sqlite3.connect(path)
    c.executescript(
        "CREATE TABLE training_versions (kind TEXT, center INTEGER, date TEXT, time TEXT, horse_id TEXT, div TEXT, made TEXT, body TEXT, jv_file TEXT, first_fetched_at TEXT, raw_file TEXT);"
        "CREATE TABLE training_slope (center INTEGER, date TEXT, time TEXT, horse_id TEXT, f4 REAL, lap1 REAL);"
        "CREATE TABLE training_wood (center INTEGER, date TEXT, time TEXT, horse_id TEXT, f4 REAL, lap1 REAL);")
    v = [("HC", 1, "2026-11-12", "0700", "2024100001", "1", "20261112", _hc(1, "20261112", "0700", "2024100001"), "f1", "2026-11-12T18:00:00+09:00", "r1"),
         ("WC", 1, "2026-11-12", "0710", "2024100002", "1", "20261112", _wc(1, "20261112", "0710", "2024100002", 0), "f1", "2026-11-12T18:00:00+09:00", "r1"),
         # 同じ鍵の新しい版で 4F が付いた
         ("WC", 1, "2026-11-12", "0710", "2024100002", "1", "20261113", _wc(1, "20261112", "0710", "2024100002"), "f2", "2026-11-13T08:00:00+09:00", "r2"),
         ("HC", 0, "2026-11-13", "0800", "2024100003", "1", "20261113", "こわれた行", "f3", "2026-11-13T18:00:00+09:00", "r3")]
    c.executemany("INSERT INTO training_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)", v)
    # TARGET: 栗東 11/12 の坂路は版があるので使わない。栗東 11/12 のウッドも版があるので使わない。美浦 11/10 のウッドは版が無い日なので使う
    c.executemany("INSERT INTO training_slope VALUES (?,?,?,?,?,?)", [(1, "2026-11-12", "0730", "2024100004", 50.0, 11.5)])
    c.executemany("INSERT INTO training_wood VALUES (?,?,?,?,?,?)",
                  [(1, "2026-11-12", "0740", "2024100004", 51.0, 11.9), (0, "2026-11-10", "0900", "2024100004", 53.0, 11.8),
                   (0, "2026-11-10", "0910", "2024100005", None, 12.0)])
    c.commit()
    c.close()


def test_load_and_lock_released(tmp_path):
    db = tmp_path / "train.db"
    _mk_train(db)
    by, day_rows = s.build_training(*s.fetch_rows("2026-11-01", "2026-11-14", db))
    assert by["2024100001"] == [("2026-11-12", 1, "HC", True)]
    assert by["2024100002"] == [("2026-11-12", 1, "WC", True)]  # 同じ鍵は新しい版だけ
    assert by["2024100004"] == [("2026-11-10", 0, "WC", True)]  # 版がある日・種類の TARGET の行は使わない
    assert by["2024100005"] == [("2026-11-10", 0, "WC", False)]
    assert "2024100003" not in by
    assert day_rows[("2026-11-12", 1)] == {"HC": 1, "WC": 1} and day_rows[("2026-11-10", 0)] == {"WC": 2}
    # 読み終わったら鍵を持っていない(取り込みの書き込みがすぐ鍵を取れる)
    w = sqlite3.connect(db, timeout=0)
    w.execute("BEGIN EXCLUSIVE")
    w.rollback()
    w.close()


def _row(date_="2026-11-15", surface="芝", dist=1800, post="2026-11-15T15:25:00+09:00"):
    info = {h: {"num": n, "pop": p} for h, n, p in (("2024100001", 1, 1), ("2024100002", 2, 2), ("2024100005", 3, 3), ("2024100006", 4, 4))}
    a1 = ({"probs_json": json.dumps({"2024100001": {"name": "エー"}}), "odds_json": json.dumps({"エー": 2.4}), "predicted_at": "x", "odds_as_of": "y"}, "pre")
    return {"rid": "202605050511", "date": date_, "surface": surface, "distance": dist, "signals": {"info": info, "src": "pre"}, "a1": a1,
            "post_time": post, "post_hoc": False, "fade": {"2024100001": {"fade": True}}, "handicap_up": None}


def _train():
    by = {"2024100001": [("2026-11-12", 1, "HC", True)],
          "2024100002": [("2026-11-12", 1, "HC", True), ("2026-11-13", 1, "WC", True)],
          "2024100006": [("2026-11-12", 1, "WC", True)]}
    return by, _full_days()


def test_central_tag_and_record(tmp_path):
    fetch = ({"state": "running"}, _ends())
    res = s.central(_row(), CFG, _train(), fetch)
    by = res["by_key"]
    a = by["2024100001"]
    assert a["show"] and a["label"] == "人気ほど来ない: 調教が坂路だけ" and a["odds"] == 2.4 and a["fade"] and not a["handicap"]
    assert not by["2024100002"]["show"] and by["2024100002"]["kind"] == "両方" and "label" not in by["2024100002"]
    assert not by["2024100005"]["show"] and by["2024100005"]["kind"] == "記録なし"
    assert not by["2024100006"]["show"] and by["2024100006"]["kind"] == "ウッドだけ"  # 4 番人気
    html = s.tag_html(a, lambda x: x, res["note"])
    assert "調教が坂路だけ" in html and "title='説明'" in html and "tag warn" in html and s.tag_html(by["2024100002"], lambda x: x, "n") == ""
    stopped = s.central(_row(), CFG, _train(), ({"state": "stopped"}, _ends()))
    assert not stopped["by_key"]["2024100001"]["show"] and stopped["by_key"]["2024100001"]["guard"] == "unknown"
    assert stopped["why_fetch"] == "毎日の取得が止まっている"
    for r in (_row(dist=2400), _row(dist=1400), _row(surface="ダート"), _row(date_="2026-11-09"), {**_row(), "signals": None}):
        assert s.central(r, CFG, _train(), fetch) is None
    assert s.central(_row(dist=1500), CFG, _train(), fetch) is not None and s.central(_row(dist=2200), CFG, _train(), fetch) is not None
    assert s.central(_row(), {**CFG, "enabled": False}, _train(), fetch) is None
    now = datetime(2026, 11, 15, 15, 0, tzinfo=JST)
    log = tmp_path / "log"
    assert s.record(_row(), res, now, log) and not s.record(_row(), res, now, log)  # 同じ内容は 2 回書かない
    line = json.loads((log / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()[0])
    h = line["horses"]["2024100001"]
    assert h["show"] and h["kind"] == "坂路だけ" and h["n_slope"] == 1 and h["guard"] == "ok" and line["distance"] == 1800
    assert "finish" not in json.dumps(line) and "label" not in h and len(line["horses"]) == 4  # 札の無い馬も全部残す
    assert not s.record(_row(), res, datetime(2026, 11, 15, 15, 30, tzinfo=JST), tmp_path / "log2")  # 発走の後は書かない
    assert not s.record({**_row(), "post_hoc": True}, res, now, tmp_path / "log3")


def test_config_file():
    cfg = s.load_config()
    assert cfg["enabled"] is True and cfg["days"] == 14 and cfg["dist"] == [1401, 2200] and cfg["pop"] == [1, 3]
    assert cfg["min_open_days"] == 12 and cfg["open_hc"] == 100 and cfg["min_wc"] == 10 and cfg["fetch_after"] == "18:00"
    assert cfg["start"] == "2026-11-10" and cfg["count_from"] == "2026-11-14" and cfg["n_interim"] == 300 and cfg["n_final"] == 600
    assert cfg["deadline"] == "2028-03-31" and cfg["wait_days"] == 7 and "n_report" not in cfg
    assert set(cfg["labels"]) == {"坂路だけ", "ウッドだけ"} and all(v.startswith("人気ほど来ない: ") for v in cfg["labels"].values())
    assert "約4ポイント" in cfg["note"] and len(cfg["_sha256"]) == 64
