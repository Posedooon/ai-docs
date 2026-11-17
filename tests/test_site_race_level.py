"""phase255 前走の相手のその後の札のテスト: 日数の層とレベル、札の条件、DB の合わせ方(同じレースは jv・取消は数えない・中止は 1 走・
1 頭 1 日 1 走)、前走と相手の次の 1〜3 走(前走の翌日〜前日だけ・自分を除く)、守り、1 日 1 回の保存と計算の間隔、row を変えないこと、記録。"""

import copy
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_race_level as srl  # noqa: E402

JST = srl.JST


def _cfg(**kw):
    cfg = json.loads((ROOT / "config" / "race_level.json").read_text(encoding="utf-8"))
    cfg["_sha256"] = "test"
    cfg.update(kw)
    return cfg


@pytest.fixture(autouse=True)
def _clear():
    srl._LEVELS.clear()
    srl._LAST.clear()
    yield
    srl._LEVELS.clear()
    srl._LAST.clear()


def test_gap_level_judge():
    assert [srl.gap_of(d) for d in (1, 34, 35, 84, 85, 365)] == ["<35", "<35", "35-84", "35-84", "85+", "85+"]
    e = [-0.03, 0.02]
    assert [srl.level_of(s, e) for s in (-0.05, -0.03, 0.0, 0.02, 0.021)] == ["弱い", "弱い", "中", "中", "強い"]
    cfg = _cfg()
    weak1 = {"level": "弱い", "prev_fin": 1}
    assert srl.judge(1, weak1, cfg) == {"tag": "weak_win", "show": True}
    assert srl.judge(3, weak1, cfg)["tag"] == "weak_win" and srl.judge(4, weak1, cfg)["tag"] is None
    assert srl.judge(2, {"level": "弱い", "prev_fin": 2}, cfg)["tag"] is None
    assert srl.judge(2, {"level": "中", "prev_fin": 1}, cfg)["tag"] is None
    strong = {"level": "強い", "prev_fin": 9}
    assert [srl.judge(p, strong, cfg)["tag"] for p in (3, 4, 7, 8)] == [None, "strong_opp", "strong_opp", None]
    assert srl.judge(None, weak1, cfg)["show"] is False and srl.judge(1, None, cfg)["show"] is False
    assert srl.judge(5, {"level": srl.NA, "prev_fin": 1}, cfg)["show"] is False


def _rows():
    """jv: P(10/01)と相手の走。nk: jv に無い前日のレース・同じレースの重なり・今日の出馬表。"""
    jv = [
        # P: me 1 着・o1 2 着・o2 3 着・o3 取消
        ("P", "2026-10-01", "me", 1, 1, None), ("P", "2026-10-01", "o1", 2, 2, None), ("P", "2026-10-01", "o2", 3, 3, None),
        ("P", "2026-10-01", "o3", 4, None, "取消"),
        # o1 の次の走: a1 1 着(4 頭)・a2 中止(5 頭)・a3 5 着(6 頭)・a4(4 走目、数えない)
        ("a1", "2026-10-10", "o1", 1, 1, None), ("a1", "2026-10-10", "x1", 2, 2, None), ("a1", "2026-10-10", "x2", 3, 3, None),
        ("a1", "2026-10-10", "x3", 4, 4, None),
        ("a2", "2026-10-17", "o1", 1, None, "中止"), *[("a2", "2026-10-17", f"y{i}", i + 1, i, None) for i in range(1, 5)],
        ("a3", "2026-10-24", "o1", 1, 5, None), *[("a3", "2026-10-24", f"z{i}", i + 1, i, None) for i in range(1, 6)],
        ("a4", "2026-10-31", "o1", 1, 1, None), ("a4", "2026-10-31", "w1", 2, 2, None),
        # o2 の次の走: b1 3 着(10 頭)
        ("b1", "2026-10-11", "o2", 1, 3, None), *[("b1", "2026-10-11", f"v{i}", i + 1, i if i < 3 else i + 1, None) for i in range(1, 10)],
        # 自分のその後の走(相手としては数えない。前走より後なので me の前走はこちらになる → 別の馬 me2 を P の勝ち馬に使う)
    ]
    nk = [
        ("P", "2026-10-01", "me", 1, 1, 3.0),  # 同じレース(jv を使う)
        ("c1", "2026-11-07", "o2", 1, 2, 5.0), ("c1", "2026-11-07", "u1", 2, 1, 2.0), ("c1", "2026-11-07", "u2", 3, None, None),  # u2 取消
        ("T1", "2026-11-08", "me", 1, None, None), ("T1", "2026-11-08", "o1", 2, None, None),  # 今日の出馬表
    ]
    return {"jv": jv, "nk": nk, "open_sec": {}}


def test_build_merge_and_counts():
    b = srl.build(_rows(), "2026-11-08")
    assert b["cards"] == {"me", "o1"}
    assert [h for h, _n, _f in b["field"]["P"]] == ["me", "o1", "o2"]  # 取消を除く・nk の重なりは使わない
    assert b["heads"]["P"] == 3 and b["heads"]["a2"] == 5 and b["heads"]["c1"] == 2  # c1 の取消(着順もオッズも無い)は数えない
    assert ("o1", 1, None) in b["field"]["a2"]  # 中止は 3着外の 1 走
    assert "c1" in b["done"] and "T1" not in b["field"]
    assert [x[1] for x in b["starts"]["o1"]] == ["P", "a1", "a2", "a3", "a4"]
    assert len({(d, h) for h, lst in b["starts"].items() for d, _r, _f in lst}) == sum(len(v) for v in b["starts"].values())  # 1 頭 1 日 1 走


def test_horse_level_window_cut_self():
    cfg = _cfg(min_k=1)
    b = srl.build(_rows(), "2026-11-08")
    lv = srl.horse_level("me", "2026-11-08", b, cfg)
    # 前走は P(10/01、38 日)。o1: a1(1 着・4 頭)・a2(中止・5 頭)・a3(5 着・6 頭)で切る、o2: b1(3 着・10 頭)・c1(2 着・2 頭)は 3 走まで
    assert (lv["prev_rid"], lv["prev_fin"], lv["days"], lv["gap"]) == ("P", 1, 38, "35-84")
    assert (lv["K"], lv["T"]) == (5, 3)
    assert lv["E3"] == pytest.approx(3 / 4 + 3 / 5 + 3 / 6 + 3 / 10 + 1.0)
    assert lv["s"] == pytest.approx((3 - lv["E3"]) / (5 + 10), abs=1e-6) and lv["guard"] == "ok"
    # 今日を前の日にずらすと、その日と後の走は数えない
    b2 = srl.build(_rows(), "2026-10-24")
    lv2 = srl.horse_level("me", "2026-10-24", b2, cfg)
    assert (lv2["K"], lv2["T"]) == (3, 2)  # o1: a1・a2(a3 は今日)、o2: b1
    # 走が min_k 未満は測れない・前走が 365 日より前は前走なし
    assert srl.horse_level("me", "2026-11-08", b, _cfg(min_k=6))["level"] == srl.NA
    assert srl.horse_level("me", "2027-10-02", b, cfg)["prev_rid"] is None


def test_missing_results_and_day_guard():
    rows = _rows()
    rows["nk"].append(("c2", "2026-11-03", "o2", 1, None, 4.0))  # o2 の 11/03 の走に結果が無い(オッズだけ)
    rows["nk"].append(("c2", "2026-11-03", "u3", 2, None, 6.0))
    cfg = _cfg(min_k=1, next_runs=5)
    b = srl.build(rows, "2026-11-08")
    lv = srl.horse_level("me", "2026-11-08", b, cfg)
    assert lv["guard"] == "unknown" and "結果なし" in lv["why"]
    # 前の開催日(11/07)のレースの 9 割に結果が無ければ、その日は全部 unknown
    rows2 = _rows()
    rows2["nk"] += [(f"d{i}", "2026-11-07", f"q{i}", 1, None, 3.0) for i in range(5)]
    res = srl.compute("2026-11-08", rows2, cfg)
    assert res["day_guard"] and all(v["guard"] == "unknown" for v in res["horses"].values())
    assert srl.compute("2026-11-08", _rows(), cfg)["day_guard"] is None


def test_can_compute(tmp_path):
    cfg = _cfg()
    lock = tmp_path / "jvlink.lock"
    noon = datetime(2026, 11, 14, 12, 0, tzinfo=JST)
    assert srl.can_compute("2026-11-14", noon, cfg, tmp_path, lock) is None
    lock.write_text("x")
    assert "lock" in srl.can_compute("2026-11-14", noon, cfg, tmp_path, lock)
    lock.unlink()
    assert "時間" in srl.can_compute("2026-11-14", datetime(2026, 11, 14, 21, 0, tzinfo=JST), cfg, tmp_path, lock)
    (tmp_path / "levels_2026-11-14.try").write_text((noon - timedelta(minutes=10)).isoformat(), encoding="utf-8")
    assert "分" in srl.can_compute("2026-11-14", noon, cfg, tmp_path, lock)
    assert srl.can_compute("2026-11-14", noon + timedelta(minutes=25), cfg, tmp_path, lock) is None


def test_levels_for_saves_once(tmp_path, monkeypatch):
    cfg = _cfg(min_k=1)
    calls = []

    def fake_fetch(D, lo, sources=("jv", "nk"), jv=None, nk=None):
        calls.append(D)
        return _rows()

    monkeypatch.setattr(srl, "fetch_rows", fake_fetch)
    import site_today_card as stc  # phase282: 当日の出馬表は保存した card(ここでは今日の出馬表の 2 頭)

    card = {"saved": True, "_sha256": "c", "missing": [],
            "races": {"202605050101": {"surface": "ダート", "horses": {"1": {"hid": "me"}, "2": {"hid": "o1"}}}}}
    monkeypatch.setattr(stc, "saved", lambda D, now=None: card)
    now = datetime(2026, 11, 8, 9, 0, tzinfo=JST)
    lock = tmp_path / "none.lock"
    lv = srl.levels_for("2026-11-08", cfg, now=now, log_dir=tmp_path, lock=lock)
    assert lv["day_guard"] is None and (tmp_path / "levels_2026-11-08.json").exists() and lv["_sha256"]
    srl._LEVELS.clear()
    lv2 = srl.levels_for("2026-11-08", cfg, now=now, log_dir=tmp_path, lock=lock)  # 保存した物を読む(DB は読まない)
    assert calls == ["2026-11-08"] and lv2["horses"]["me"]["K"] == lv["horses"]["me"]["K"]
    srl._LEVELS.clear()
    assert srl.levels_for("2026-11-09", cfg, now=now, log_dir=tmp_path, lock=lock) is None  # 当日だけ
    assert srl.levels_for("2026-11-07", cfg, now=now, log_dir=tmp_path, lock=lock) is None  # 過ぎた日は保存が無ければ作らない
    # 前の開催日の結果がそろわなければ保存しない(.try を書いて 30 分は作らない)
    srl._LEVELS.clear()
    rows2 = _rows()
    rows2["nk"] += [(f"d{i}", "2026-11-07", f"q{i}", 1, None, 3.0) for i in range(5)]
    monkeypatch.setattr(srl, "fetch_rows", lambda *a, **k: rows2)
    d2 = tmp_path / "b"
    lv3 = srl.levels_for("2026-11-08", cfg, now=now, log_dir=d2, lock=lock)
    assert lv3["day_guard"] and not (d2 / "levels_2026-11-08.json").exists() and (d2 / "levels_2026-11-08.try").exists()


def _row(levels):
    info = {"me": {"pop": 1, "num": 1}, "o1": {"pop": 5, "num": 2}, "zz": {"pop": 2, "num": 3}}
    a1 = ({"probs_json": json.dumps({"me": {"name": "A"}, "o1": {"name": "B"}}), "odds_json": json.dumps({"A": 2.1, "B": 9.5}),
           "predicted_at": "2026-11-14T09:00:00+09:00", "odds_as_of": "2026-11-14T08:55:00+09:00"}, "pre")
    return {"rid": "202605050101", "date": "2026-11-14", "surface": "ダート", "signals": {"info": info, "src": "pre"}, "a1": a1,
            "post_time": "2026-11-14T10:05:00+09:00", "post_hoc": False, "fade": {}, "handicap_up": None}


def _levels():
    return {"date": "2026-11-14", "day_guard": None, "computed_at": "2026-11-14T06:00:00+09:00", "_sha256": "abc",
            "horses": {"me": {"prev_rid": "P", "prev_date": "2026-10-01", "prev_fin": 1, "days": 44, "gap": "35-84", "K": 9, "T": 1, "E3": 2.5,
                              "s": -0.08, "level": "弱い", "guard": "ok", "why": None},
                       "o1": {"prev_rid": "Q", "prev_date": "2026-10-20", "prev_fin": 6, "days": 25, "gap": "<35", "K": 8, "T": 5, "E3": 2.0,
                              "s": 0.16, "level": "強い", "guard": "ok", "why": None}}}


def test_central_tags_and_row_unchanged():
    cfg = _cfg(start="2026-11-10")
    row = _row(None)
    before = copy.deepcopy(row)
    res = srl.central(row, cfg, levels=_levels())
    assert row == before  # row を変えない(既存の札・記録・自動投票の入力に触れない)
    by = res["by_key"]
    assert by["me"]["tag"] == "weak_win" and by["me"]["label"] == cfg["labels"]["weak_win"] and by["me"]["odds"] == 2.1
    assert by["o1"]["tag"] == "strong_opp" and by["o1"]["show"]
    assert by["zz"]["guard"] == "unknown" and by["zz"]["why"] == "levels に無い馬" and not by["zz"]["show"]
    assert res["levels_sha"] == "abc"
    assert srl.central({**row, "date": "2026-11-09"}, cfg, levels=_levels()) is None  # start より前
    assert srl.central({**row, "surface": "障害"}, cfg, levels=_levels()) is None
    assert srl.central(row, {**cfg, "enabled": False}, levels=_levels()) is None
    g = srl.central(row, cfg, levels={"day_guard": "前の開催日の結果がそろっていない", "horses": {}})
    assert all(v["guard"] == "unknown" and not v["show"] for v in g["by_key"].values())
    esc = lambda s: str(s).replace("<", "&lt;").replace("'", "&#x27;")  # noqa: E731
    assert "tag warn" in srl.tag_html(by["me"], esc) and "tag blue" in srl.tag_html(by["o1"], esc) and srl.tag_html(by["zz"], esc) == ""


def test_record_pre_only_once(tmp_path):
    cfg = _cfg(start="2026-11-10")
    row = _row(None)
    res = srl.central(row, cfg, levels=_levels())
    t = datetime(2026, 11, 14, 9, 30, tzinfo=JST)
    assert srl.record(row, res, now=t, log_dir=tmp_path) is True
    assert srl.record(row, res, now=t + timedelta(minutes=5), log_dir=tmp_path) is False  # 同じ中身は書かない
    assert srl.record(row, res, now=datetime(2026, 11, 14, 10, 6, tzinfo=JST), log_dir=tmp_path) is False  # 発走の後
    assert srl.record({**row, "a1": (row["a1"][0], "batch")}, res, now=t, log_dir=tmp_path) is False
    lines = (tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[0])
    assert len(lines) == 1 and rec["horses"]["me"]["tag"] == "weak_win" and rec["levels_sha"] == "abc" and "finish" not in json.dumps(rec)
