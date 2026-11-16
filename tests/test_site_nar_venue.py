"""phase305 地方の場の特徴の足し引き(scripts/site_nar_venue.py)。設計 reports/phase305_nar_venue_shift_design.md 6 章の 5 本。

本物の config・予想・DB は読まない(tmp_path と sqlite3 の :memory: だけ)。
"""
from __future__ import annotations

import copy
import json
import math
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import site_nar_venue as sv  # noqa: E402


def _files(tmp_path, frm="2026-11-01", sha_ok=True, b_out=0.4, b_in=-0.4, b_first=-0.3):
    model = tmp_path / "model.json"
    model.write_text('{"m": 1}', encoding="utf-8")
    sha = sv.model_sha(model) if sha_ok else "0" * 64
    cfg = tmp_path / "shift.json"
    cfg.write_text(json.dumps({"versions": [{"from": frm, "model_sha256": sha, "rules": [
        {"id": "N01", "kind": "gate", "code": "50", "dist": 820, "b": {"外": b_out, "内": b_in}},
        {"id": "N08", "kind": "first", "code": "50", "b": b_first}]}]}), encoding="utf-8")
    return cfg, model


def _row(n=9, date="2026-11-10", code="50", dist=820, scratched=(), ids=None):
    horses = []
    for i in range(1, n + 1):
        t3 = 0.1 + 0.05 * i
        horses.append({"horse_number": i, "horse_id": (ids or {}).get(i, f"h{i}"), "scratched": i in scratched,
                       "win": t3 / 4, "top2": t3 / 2, "top3": t3, "top3_max": i == n})
    return {"race_id": f"2026{code}111001", "race_date": date, "status": "ok",
            "race": {"track_code": code, "distance_m": dist, "race_name": "C2",
                     "conditions": f"1回 園田 3日目 サラ系一般 C2 {n}頭 本賞金:10万円"},
            "horses": horses}


def _db(runs):
    """runs: [(race_id, horse_id, date, track_code, surface, finish, odds)]"""
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT, track_code TEXT, surface TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL)")
    for i, (rid, hid, d, tc, surf, fin, odds) in enumerate(runs):
        c.execute("INSERT OR IGNORE INTO races VALUES (?,?,?,?)", (rid, d, tc, surf))
        c.execute("INSERT INTO entries VALUES (?,?,?,?,?)", (rid, hid, i + 1, fin, odds))
    return c


def test_attach_does_not_touch_horses(tmp_path):
    """attach が r["horses"] の dict を書き換える(キーを足す・数字を変える)ようにすると、
    地方の ◎ の複勝の記録と判定が動いてしまうので落ちる。足し引きが付いたことも同時に確かめる(空振りを防ぐ)。"""
    cfg, model = _files(tmp_path)
    conn = _db([("r1", "h1", "2026-10-01", "48", "ダート", 3, 5.0), ("r2", "h1", "2026-10-08", "48", "ダート", 5, 9.0)])
    row = _row()
    before = copy.deepcopy(row["horses"])
    cnt = sv.attach([row], conn, cfg, model)
    assert row["horses"] == before
    assert cnt["races"] == 1 and row["venue"]


def test_no_shift_before_from_or_model_changed(tmp_path):
    """from の比べ(開催日 < from)か予想の sha の比べを外すと、前の日のページが変わる・当て直した予想に二重に掛かるので落ちる。"""
    cfg, model = _files(tmp_path, frm="2026-11-11")
    early = _row(date="2026-11-10")
    on = _row(date="2026-11-11")
    cnt = sv.attach([early, on], _db([]), cfg, model)
    assert "venue" not in early and "venue" in on
    assert cnt["skipped"]["no_version"] == 1
    cfg2, model2 = _files(tmp_path, sha_ok=False)
    row = _row()
    cnt2 = sv.attach([row], _db([]), cfg2, model2)
    assert "venue" not in row and cnt2["skipped"]["model_changed"] == 1
    # 表示の補正(phase73)に新しい版が足された日は、量を決めたときの数字の作りと違うので掛けない
    cfg3, model3 = _files(tmp_path)
    data = json.loads(cfg3.read_text(encoding="utf-8"))
    data["versions"][0]["display_from"] = "2026-10-16"
    cfg3.write_text(json.dumps(data), encoding="utf-8")
    disp = tmp_path / "display.json"
    disp.write_text(json.dumps({"versions": [{"from": "2026-10-16"}, {"from": "2026-11-12"}]}), encoding="utf-8")
    old, new = _row(date="2026-11-10"), _row(date="2026-11-12")
    cnt3 = sv.attach([old, new], _db([]), cfg3, model3, disp)
    assert "venue" in old and "venue" not in new and cnt3["skipped"]["display_changed"] == 1


def test_gate_bounds_exclude_scratched_and_min_heads(tmp_path):
    """枠の境(n/3 は内・2n/3 は中)、取消を数えに入れる、5 頭未満でも掛ける、のどれかに変えると落ちる。"""
    s = sv.gate_sides([1, 2, 3, 4, 5, 6])
    assert (s[2], s[3], s[4], s[5]) == ("内", "中", "中", "外")
    cfg, model = _files(tmp_path, b_first=0.0)
    v = sv.load_version("2026-11-10", cfg)
    # 7 頭のうち 1 番が取消 → 残り 6 頭(2〜7)で 内 = 2・3、外 = 6・7
    res = sv.race_shift(_row(n=7, scratched={1}), v, set())
    assert sorted(res) == [2, 3, 6, 7]
    assert sv.race_shift(_row(n=5, scratched={1}), v, set()) == {}


def test_first_timers_rules():
    """「初めて」の決め(走 2 以上・この場のダートの走 0・開催日より前の日だけ)のどれかを崩すと落ちる。"""
    d = "2026-11-10"
    conn = _db([
        ("a1", "one", "2026-10-01", "48", "ダート", 2, 3.0),                                   # 1 走だけ
        ("b1", "here", "2026-09-01", "48", "ダート", 2, 3.0), ("b2", "here", "2026-10-01", "50", "ダート", 9, 30.0),
        ("c1", "same", "2026-10-01", "48", "ダート", 2, 3.0), ("c2", "same", d, "48", "ダート", 1, 2.0),  # 同じ日は数えない
        ("d1", "new", "2026-09-01", "48", "ダート", 2, 3.0), ("d2", "new", "2026-10-01", "51", "ダート", None, 4.0),
    ])
    ids = ["one", "here", "same", "new"]
    runs = sv.past_runs(conn, ids, d)
    assert sv.first_timers(runs, ids, "50") == {"new"}


def test_overlap_sums_b_and_keeps_order(tmp_path):
    """枠と初めてが重なった馬で b を足さない(片方だけ)か、勝率・連対率を同じ割合で動かさないと落ちる。"""
    cfg, model = _files(tmp_path, b_out=0.5, b_first=0.3)
    v = sv.load_version("2026-11-10", cfg)
    row = _row(n=9)
    row["horses"][8].update(top2=row["horses"][8]["top3"])  # 連対率 = 3着内率 の馬(丸めで越えないこと)
    res = sv.race_shift(row, v, {"h9"})
    x = res[9]
    assert sorted(x["ids"]) == ["N01", "N08"] and abs(x["b"] - 0.8) < 1e-12
    assert abs(x["top3"] / (1 - x["top3"]) - 0.55 / 0.45 * math.exp(0.8)) < 1e-9  # オッズ比を e^b 倍
    for y in res.values():
        assert y["win"] <= y["top2"] <= y["top3"]
