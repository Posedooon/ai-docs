"""H036(phase77)の部品と、合成の DB での組み立てのテスト。実データは読まない。"""

import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h036_jockey_market_excess as h  # noqa: E402
from keiba_ai import storage  # noqa: E402


def test_tie_rules():
    raw = [1, 2, 2, 4, None]
    assert h.has_tie(raw) and not h.has_tie([1, 2, 3, None, None])  # 中止の None は同着に数えない
    assert h.tie_pessimistic(raw) == [1, 3, 3, 4, None]
    assert h.effective_finish(raw, "main") == [1, 2, 2, 4, 5]  # 中止は最下位 n 着
    assert h.effective_finish(raw, "tie1") == [1, 3, 3, 4, 5]


def test_metric_definitions():
    assert not h.in_target("A", 1) and h.in_target("A", 2)
    assert h.in_target("B1", 3) and not h.in_target("B2", 4)
    assert h.y_of("A", 2, 3) == 1 and h.y_of("A", 3, 3) == 0
    assert h.y_of("B1", 3, 3) == 1 and h.y_of("B1", 4, 3) == 0
    assert h.y_of("B2", 1, 2) == 1 and h.y_of("B2", 2, 2) == 0
    assert h.y_of("B1", 2, 2) == 1  # 同着で 2 着(主の規則)なら 2番人気は人気以内


def test_pl_ranks_and_event_probs():
    q = np.array([0.5, 0.3, 0.15, 0.05])
    r = h.pl_ranks(q, 0.8, 0.7, seed=123, n_draw=4000)
    assert (np.sort(r, axis=1) == np.arange(1, 5)).all()  # 抽選ごとに 1〜n の並べ替え
    assert np.array_equal(r, h.pl_ranks(q, 0.8, 0.7, seed=123, n_draw=4000))  # seed で決まる
    p = h.event_probs(r, [1, 2, 3, 4], n_draw=4000)
    assert abs(p["B2"].sum() - 1.0) < 0.01  # 勝つ確率の合計は 1(切りの分だけずれる)
    assert abs(p["B2"][0] - 0.5) < 0.03  # 1 着は q どおり
    assert p["A"][0] == 1 / 8000  # 1番人気は「人気より上」になれない(下限で切る)
    assert (p["B1"] >= p["A"]).all()


def test_calib_uses_only_previous_days():
    c = h.Calib(a=20)
    assert c.ratio("x") == 1.0
    c.add("x", 1, 0.2)
    assert c.ratio("x") == 1.0  # 同じ日のうちは足さない
    c.end_day()
    assert abs(c.ratio("x") - 21 / 20.2) < 1e-12
    assert h.expected(0.9, 2.0) == 0.999 and h.expected(0.0001, 1.0) == 0.001
    assert abs(h.excess(1, 0.25, "std") - 0.75 / np.sqrt(0.25 * 0.75)) < 1e-12 and h.excess(1, 0.25, "main") == 0.75


def test_helpers():
    assert h.field_band(11) == "<=11" and h.field_band(12) == "12-15" and h.field_band(16) == "16+"
    assert h.required_rides({"tau2": 0.001, "sigma2": 0.2}) == pytest.approx(100.0)
    assert h.required_rides({"tau2": -0.1, "sigma2": 0.2}) is None
    a, b = [1, 2, 3, 4], [2, 1, 4, 3]
    assert h.pearson(a, b) == pytest.approx(np.corrcoef(a, b)[0, 1])
    f = np.array([0.1, 0.0, 0.2, 9, 9, 9, 9, 9, 9, 0.4])
    assert h.comp_of(f) == pytest.approx(0.3)  # D1 と D8 だけ
    ind = h.pop_indicators(np.array([1, 2, 3, 4, 99]))
    assert ind.tolist() == [[1, 1], [0, 1], [0, 1], [0, 0], [0, 0]]
    with pytest.raises(h.StopError):
        h.check_end("2025-01-01")


def _synthetic_db(path: Path, flip_last_day: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    days = ["2020-12-05", "2020-12-12", "2021-01-09", "2021-01-16", "2021-01-23"]
    rng = np.random.default_rng(0)
    for di, d in enumerate(days):
        for rn in range(1, 4):
            rid = f"{d[:4]}0501{di:02d}{rn:02d}"
            storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": "05", "race_number": rn, "race_name": "3歳以上1勝クラス",
                                       "surface": "芝", "distance_m": 1600, "track_condition": "良", "head_count": 8,
                                       "conditions": "サラ系3歳以上 1勝クラス"})
            order = rng.permutation(8) + 1
            if flip_last_day and di == len(days) - 1:
                order = order[::-1]
            for num in range(1, 9):
                odds = 2.0 + num * 1.5
                storage.insert_entry(conn, {"race_id": rid, "horse_id": f"h{rn}{num}", "horse_number": num, "post_position": (num + 1) // 2,
                                            "horse_name": f"馬{rn}{num}", "jockey_id": f"j{num}", "jockey_name": f"騎手{num}",
                                            "finish_position": int(order[num - 1]), "win_odds": odds, "popularity": num})
    conn.commit()
    return conn


def test_build_uses_only_previous_days(tmp_path, monkeypatch):
    monkeypatch.setattr(h, "N_PL", 200)
    a = h.build(_synthetic_db(tmp_path / "a.db"), "h036")
    b = h.build(_synthetic_db(tmp_path / "b.db", flip_last_day=True), "h036")
    ra, rb = a["rows"][("main", "A")], b["rows"][("main", "A")]
    assert ra and len(ra) == len(rb)
    assert ra == rb  # 最後の日の着順を変えても、その日を含むどの行の騎手の列も変わらない(前の日までだけ)
    assert all(r[4] >= 2 for r in ra)  # A は 1番人気を除く
    assert all(r[4] <= 3 for r in a["rows"][("main", "B1")])
    assert a["info"]["races"] == 15
    assert set(a["k"]) == {(v, m) for v in h.VARIANTS for m in h.METRICS}


def test_build_h010_mode_runs(tmp_path):
    out = h.build(_synthetic_db(tmp_path / "c.db"), "h010")
    rows = out["rows"][("h010",)]
    assert rows and all(r["date"] >= "2021-01-01" for r in rows)
    assert rows[0]["jc"].shape == (8, 10) and rows[0]["jc_odd"].shape == (8, 2)
