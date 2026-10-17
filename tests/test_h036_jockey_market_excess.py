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


def test_collect_a_uses_only_previous_days(tmp_path):
    a = h.build(_synthetic_db(tmp_path / "d.db"), "h036", collect_a=True)["jc_a"]
    b = h.build(_synthetic_db(tmp_path / "e.db", flip_last_day=True), "h036", collect_a=True)["jc_a"]
    assert len(a["main"]) == 15 * 8  # 全レース・全出走馬
    assert a == b  # 最後の日の着順を変えても、どの日の値も変わらない
    first_day = [v for (rid, _k), v in a["main"].items() if rid.startswith("2020050100")]
    assert first_day and all(v == 0.0 for v in first_day)  # 最初の日は過去の騎乗が無い


def test_priority_rule1_order():
    M = 0.08
    assert h.priority_rule1({"2023": 0.2, "2024": -0.1}, 0.5, [0.1, 0.9], M, 0.9)[0] == "P-不安定"  # 最初に当たる
    assert h.priority_rule1({"2023": 0.02, "2024": 0.03}, 0.03, [-0.1, 0.2], M, 0.9)[0] == "P-低"
    assert h.priority_rule1({"2023": 0.2, "2024": 0.1}, 0.15, [0.05, 0.25], M, 0.6)[0] == "P-有望"
    assert h.priority_rule1({"2023": 0.2, "2024": 0.1}, 0.15, [0.05, 0.25], M, 0.3)[0] == "P-待機"
    lv, note = h.priority_rule1({"2023": 0.2, "2024": 0.1}, 0.15, [0.09, 0.25], M, 0.3)
    assert lv == "P-終了" and note  # 区間の全体が M より上で検出力が足りない(注記)


def test_apply_rules():
    M = 0.08
    r = h.apply_rules("P-有望", 0.2, {"2023": 0.1, "2024": -0.05}, 0.1, M, {"tie1": 0.2, "tie2": 0.2, "cal": 0.2}, False, [0.0, 0.3])
    assert r["final"] == "P-不安定"  # 規則 2(E2 の年の符号)
    r = h.apply_rules("P-有望", 0.2, {"2023": 0.1, "2024": 0.05}, 0.03, M, {"tie1": 0.2, "tie2": 0.2, "cal": 0.2}, False, [0.0, 0.3])
    assert r["final"] == "P-低"  # 規則 2(E2 のまとめ < M/2)
    r = h.apply_rules("P-有望", 0.2, {"2023": 0.1, "2024": 0.1}, 0.1, M, {"tie1": 0.05, "tie2": -0.1, "cal": 0.2}, False, [0.0, 0.3])
    assert r["final"] == "P-待機"  # 規則 3: 2 つ当たっても 1 段だけ
    r = h.apply_rules("P-有望", 0.2, {"2023": 0.1, "2024": 0.1}, 0.1, M, {"tie1": 0.2, "tie2": 0.2, "cal": 0.2}, False, [-0.3, -0.01])
    assert r["final"] == "P-待機"  # 規則 4
    r = h.apply_rules("P-低", 0.2, {"2023": 0.1, "2024": 0.1}, 0.1, M, {"tie1": 0.2, "tie2": 0.2, "cal": 0.2}, True, [0.0, 0.3])
    assert r["final"] == "P-終了"  # 足切りが変わった → 1 段(上げない)
    assert h.move_right("P-低", "P-不安定") == "P-低"  # 上げない


def test_forward_power_and_boot():
    pw = h.forward_power(0.2, 0.05, 40000, 40000)
    from statistics import NormalDist
    assert pw["power"] == pytest.approx(NormalDist().cdf(0.1 / 0.05 - 1.96))
    assert h.forward_power(0.2, 0.05, 80000, 20000)["se_fwd"] == pytest.approx(0.1)
    x = np.array([1.0, 2.0, 3.0, 4.0])
    b = h.boot_mean(x, np.array([0, 0, 1, 1]), 2, n_boot=500)
    assert b["est"] == pytest.approx(2.5) and b["ci95"][0] <= 2.5 <= b["ci95"][1] and b["se_boot"] > 0
    assert b == h.boot_mean(x, np.array([0, 0, 1, 1]), 2, n_boot=500)  # seed 0 で決まる


def _synthetic_screen_races(seed=1):
    import m003_group_compare as mg
    from keiba_ai import model_v2 as m2
    rng = np.random.default_rng(seed)
    races = []
    for y in mg.YEARS:
        for i in range(40):
            n = 8
            odds = np.round(np.sort(rng.uniform(1.5, 40, n)), 1)
            q = (1 / odds) / (1 / odds).sum()
            order = rng.permutation(n) + 1
            keys = [f"{y}{i}h{k}" for k in range(n)]
            d = f"{y}-0{1 + i % 9}-{10 + i % 18:02d}"
            row = m2.RaceRow(race_id=f"{y}05{i:04d}01", date=d, keys=keys, X=rng.normal(size=(n, len(mg.FEATS))),
                             finish=dict(zip(keys, order.tolist())), horse_numbers={k: j + 1 for j, k in enumerate(keys)},
                             win_odds=dict(zip(keys, odds.tolist())), conditions="3歳以上1勝クラス", race_name="1勝クラス",
                             no_history_share=0.0, a1_scores=[0.0] * n)
            pop = np.argsort(np.argsort(odds)) + 1
            jc = rng.normal(0, 0.01, n) * (pop >= 2)
            races.append({"row": row, "year": y, "date": d, "odds": odds, "logq": np.log(q), "n": n, "dirt": i % 2,
                          "y": (order <= 3).astype(float), "y_win": (order == 1).astype(float), "pop": pop, "tie": i % 10 == 0,
                          "jcA": {v: jc for v in h.SCREEN_VARIANTS}})
    return races


def test_run_screen_end_to_end_on_synthetic(tmp_path, monkeypatch):
    import json
    import m003_group_compare as mg
    monkeypatch.setattr(h, "OUT_DIR", tmp_path)
    monkeypatch.setattr(h, "N_BOOT", 200)
    monkeypatch.setattr(mg, "freeze_mismatches", lambda: [])
    monkeypatch.setattr(mg, "git_head", lambda: "test")
    monkeypatch.setattr(h, "screen_races", lambda: (_synthetic_screen_races(), {"missing": {}}))
    gates = {f"{v}|A": {"gate": "通過(jc_all)"} for v in ("main", "tie1", "tie2", "cal", "std")}
    (tmp_path / "counts.json").write_text(json.dumps({"repro_1": {"ok": True}, "repro_2": {"ok": True}, "metrics": gates,
                                                      "M": {"M_A": {"M": 8.0e-5}}}), encoding="utf-8")
    out = h.run_screen()
    assert set(out["summary"]) == set(h.SCREEN_VARIANTS)
    s = out["summary"]["main"]
    assert s["E1"]["n"] == sum(int((r["pop"] >= 2).sum()) for r in _synthetic_screen_races() if r["year"] in ("2023", "2024"))
    assert out["summary"]["tie2"]["eval_races"]["E1_2023"] == 36  # 同着のレースを除いた
    assert out["priority"]["final"] in h.LADDER and (tmp_path / "screen.json").exists()
    with pytest.raises(h.StopError):
        h.run_screen()  # 1 回だけ


def test_build_h010_mode_runs(tmp_path):
    out = h.build(_synthetic_db(tmp_path / "c.db"), "h010")
    rows = out["rows"][("h010",)]
    assert rows and all(r["date"] >= "2021-01-01" for r in rows)
    assert rows[0]["jc"].shape == (8, 10) and rows[0]["jc_odd"].shape == (8, 2)
