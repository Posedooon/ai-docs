"""phase313 地方の「今日の馬場での実績」の足し引き(scripts/site_nar_going.py)。設計 reports/phase313_nar_going_record_shift_design.md 5 章の 5 本。

本物の config・予想・DB・天候の記録は読まない(tmp_path と sqlite3 の :memory: だけ)。
"""
from __future__ import annotations

import copy
import json
import math
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import site_nar_going as sg  # noqa: E402

MODEL_SHA = "a" * 64
DAY = "2026-11-19"
RID = "202650111901"


def _cfg(tmp_path, frm="2026-11-01", sha_ok=True, b_good=0.3, b_bad=-0.3):
    cfg = tmp_path / "going.json"
    cfg.write_text(json.dumps({"versions": [{"from": frm, "model_sha256": MODEL_SHA if sha_ok else "0" * 64,
                                             "thresholds": {"lo": -0.02, "hi": 0.02},
                                             "b": {"良い側": b_good, "悪い側": b_bad}}]}), encoding="utf-8")
    return cfg


def _weather(tmp_path, going="稍重", surface="ダ", rid=RID, day=DAY, result="重"):
    base = tmp_path / "wx"
    base.mkdir(exist_ok=True)
    bp = None if going is None else {"weather": {"value": "曇"}, "going": {"value": going}}
    (base / f"nar_{day}.json").write_text(json.dumps({"races": {rid: {"surface": surface, "before_post": bp,
                                                                      "result": {"going": result}}}}), encoding="utf-8")
    return base


def _row(n=6, day=DAY):
    horses = []
    for i in range(1, n + 1):
        t3 = 0.1 + 0.08 * i
        horses.append({"horse_number": i, "horse_id": f"h{i}", "scratched": False,
                       "win": t3 / 4, "top2": t3 / 2, "top3": t3})
    return {"race_id": RID, "race_date": day, "status": "ok", "model_sha256": MODEL_SHA,
            "race": {"track_code": "50", "track_condition": "重"}, "horses": horses}


def _db(races):
    """races: [(race_id, date, 馬場, [(horse_id, 着順), …])]。1 レース 10 頭にそろえる(足りない分は埋め草の馬)。"""
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT, track_code TEXT, track_condition TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL)")
    for rid, d, cond, runners in races:
        c.execute("INSERT INTO races VALUES (?,?,?,?)", (rid, d, rid[4:6], cond))
        used = {f for _, f in runners}
        fill = [f for f in range(1, 11) if f not in used]
        for k, (hid, fin) in enumerate(runners + [(f"x{rid}_{f}", f) for f in fill[:10 - len(runners)]]):
            c.execute("INSERT INTO entries VALUES (?,?,?,?,?)", (rid, hid, k + 1, fin, 5.0))
    return c


def _history():
    """h1 = 稍重で 1 着 × 2・良で 10 着 × 2(良い側)、h2 = その逆(悪い側)、h3 = 稍重の走なし。"""
    return _db([("202650100101", "2026-10-01", "稍重", [("h1", 1), ("h2", 10)]),
                ("202650100801", "2026-10-08", "稍重", [("h1", 1), ("h2", 10)]),
                ("202650101501", "2026-10-15", "良", [("h1", 10), ("h2", 1), ("h3", 3)]),
                ("202650102201", "2026-10-22", "良", [("h1", 10), ("h2", 1)])])


def test_attach_does_not_touch_horses_or_venue(tmp_path):
    """attach が r["horses"] か r["venue"] の dict を書き換えるようにすると、地方の ◎ の複勝の記録・判定・場の特徴の
    前向きの読み(phase305)が動いてしまうので落ちる。足し引きが付いたことも同時に確かめる(空振りを防ぐ)。"""
    row = _row()
    row["venue"] = {1: {"top3": 0.2, "win": 0.05, "top2": 0.1, "b": 0.2, "ids": ["N01"], "kinds": ["gate"]}}
    before_h, before_v = copy.deepcopy(row["horses"]), copy.deepcopy(row["venue"])
    cnt = sg.attach([row], _history(), _cfg(tmp_path), weather_base=_weather(tmp_path))
    assert row["horses"] == before_h and row["venue"] == before_v
    assert cnt["races"] == 1 and sorted(row["going"]) == [1, 2]


def test_no_shift_before_from_model_changed_or_without_pre_post_going(tmp_path):
    """from の比べ・行の予想の版の比べを外す、または発走前の馬場が無いレースで正式の結果の馬場・出馬表の馬場の欄に
    頼るようにすると、前の日のページが変わる・当て直した予想に二重に掛かる・発走の後の値で動くので落ちる。"""
    wx = _weather(tmp_path)
    early, on = _row(day="2026-11-18"), _row()
    _weather(tmp_path, day="2026-11-18")
    cnt = sg.attach([early, on], _history(), _cfg(tmp_path, frm=DAY), weather_base=wx)
    assert "going" not in early and "going" in on and cnt["skipped"]["no_version"] == 1
    row = _row()
    cnt2 = sg.attach([row], _history(), _cfg(tmp_path, sha_ok=False), weather_base=wx)
    assert "going" not in row and cnt2["skipped"]["model_changed"] == 1
    row3 = _row()
    cnt3 = sg.attach([row3], _history(), _cfg(tmp_path), weather_base=_weather(tmp_path, going=None, result="重"))
    assert "going" not in row3 and cnt3["skipped"]["no_going"] == 1
    row4 = _row()  # 芝(盛岡の芝)は発走前の馬場があっても動かさない
    cnt4 = sg.attach([row4], _history(), _cfg(tmp_path), weather_base=_weather(tmp_path, surface="芝"))
    assert "going" not in row4 and cnt4["skipped"]["turf"] == 1


def test_side_bounds_and_no_run_in_today_group():
    """群の境(境ちょうどは側に入る = ≤・≥)を < ・ > に替える、または今日の群で走ったことの無い馬(全体の平均だけで g = 0
    でも境の外に出うる)を動かすようにすると落ちる。"""
    v = {"thresholds": {"lo": -0.02, "hi": 0.02}}
    assert sg.side_of((-0.02, 1), v) == "良い側" and sg.side_of((0.02, 1), v) == "悪い側"
    assert sg.side_of((-0.0199, 3), v) is None and sg.side_of((0.0199, 3), v) is None
    assert sg.side_of((-0.5, 0), v) is None
    runs = sg.past_runs(_history(), ["h1", "h2", "h3"], "2025-11-19", DAY)
    res = sg.race_shift(_row(), {**v, "b": {"良い側": 0.3, "悪い側": -0.3}}, "稍重", runs, DAY)
    assert res[1]["side"] == "良い側" and res[2]["side"] == "悪い側" and 3 not in res


def test_g_own_reads_only_the_365_days_before_race_day():
    """g_own の窓(前日までの 365 日)を、当日の前のレース・後の日の走・366 日前の走まで読むように変えると落ちる。
    式は phase306 の GoingHistory と同じ((今日の群の和 + k × 全体の平均) ÷ (今日の群の走の数 + k) − 全体の平均)。"""
    conn = _db([("202650111801", "2025-11-18", "稍重", [("h", 10)]),   # 366 日前: 読まない
                ("202650111901", "2025-11-19", "稍重", [("h", 1)]),    # 365 日前: 読む
                ("202650110101", "2026-11-01", "良", [("h", 4)]),      # 読む(全体の平均にだけ入る)
                ("202650111902", DAY, "稍重", [("h", 10)]),           # 当日の前のレース: 読まない
                ("202650112001", "2026-11-20", "稍重", [("h", 10)])])  # 後の日: 読まない
    runs = sg.past_runs(conn, ["h"], "2025-01-01", "2027-01-01")
    g, n_in = sg.g_own(runs["h"], DAY, "稍重")
    fns = [0.0, 3 / 9]
    m_all = sum(fns) / 2
    assert n_in == 1 and abs(g - ((0.0 + sg.OWN_K * m_all) / (1 + sg.OWN_K) - m_all)) < 1e-12


def test_overlap_with_venue_sums_b_and_keeps_order(tmp_path):
    """場の特徴(phase305)と重なる馬で b を足さない(片方だけ・phase305 の数字を捨てる)か、勝率・連対率を同じ割合で
    動かさない(連対率が 3着内率を越える)と落ちる。"""
    row = _row()
    row["horses"][0].update(top2=row["horses"][0]["top3"])  # 連対率 = 3着内率 の馬(丸めで越えないこと)
    row["venue"] = {1: {"b": 0.5, "top3": 0.3, "win": 0.1, "top2": 0.2, "ids": ["N01"], "kinds": ["gate"]}}
    sg.attach([row], _history(), _cfg(tmp_path), weather_base=_weather(tmp_path))
    x = row["going"][1]
    p = row["horses"][0]["top3"]
    assert abs(x["top3"] / (1 - x["top3"]) - p / (1 - p) * math.exp(0.5 + 0.3)) < 1e-9  # オッズ比を e^(b305 + b313) 倍
    assert sg.shown(row, row["horses"][0], "top3") == x["top3"]
    for y in row["going"].values():
        assert y["win"] <= y["top2"] <= y["top3"]
