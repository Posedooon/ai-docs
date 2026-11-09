"""phase256 上がりやすい馬の矢印の純粋な関数のテスト。"""

import horse_aptitude as ha
import phase256_up_arrows as p256


def _runner(hid, num, fin, corner, tdiff=None, f3_rank=None, exp3=0.3):
    x = ha.Runner(hid, num, fin, None, None, corner, 5.0)
    x.tdiff, x.f3_rank, x.exp3 = tdiff, f3_rank, exp3
    return x


def _race(rid, date, runners):
    return ha.RaceRec(rid, date, "05", "ダート", 1400, "良", runners)


def test_run_values():
    r = _race("r1", "2024-01-06", [_runner("a", 1, 1, 0.75, 0.0, 1), _runner("b", 2, 2, 0.25, 0.5, 2),
                                    _runner("c", 3, 3, 0.5, 1.0, 3), _runner("d", 4, None, 1.0)])
    v = p256.run_values(r, {1: 9.0, 2: 0.0, 3: 30.0, 4: 2.0})
    assert abs(v[1]["rank"] - (0.75 - 0.25)) < 1e-12  # 4角 3番手 → 1着 = 4 頭中 2 つ前へ
    assert v[1]["len"] == 9.0 and v[2]["len"] == -2.5  # 0.5 秒 = 2.5 馬身遅れ
    assert v[3]["len"] == 20.0 - 5.0  # 4角の馬身は 20 で頭打ち
    assert v[1]["f3"] == 1.0 and v[3]["f3"] == 0.0
    assert v[4] == {"rank": None, "len": None, "f3": None}  # 中止


def test_score_shrinks_and_keeps_last_five():
    assert p256.score([]) is None
    assert p256.score([0.4]) == 0.2
    assert abs(p256.score([9, 9, 1, 1, 1, 1, 1]) - 5 / 6) < 1e-12


def test_arrows():
    sc = {1: 0.5, 2: 0.4, 3: 0.3, 4: 0.2, 5: -0.1, 6: None, 7: 0.1, 8: 0.05, 9: 0.0, 10: 0.6, 11: 0.01, 12: 0.02}
    a = p256.arrows(sc, 12)  # k = 2
    assert [a[n] for n in (10, 1)] == ["3", "3"]
    assert [a[n] for n in (2, 3)] == ["2", "2"]
    assert [a[n] for n in (4, 7)] == ["1", "1"]
    assert a[8] == "0" and a[5] == "0" and a[9] == "0" and a[6] == "none"
    assert p256.arrows({1: 0.3, 2: -0.2, 3: None, 4: 0.0, 5: 0.1}, 5) == {1: "3", 2: "0", 3: "none", 4: "0", 5: "2"}


def test_evaluate_uses_only_earlier_days():
    # 1 日目: a は 4角 最後方 → 1着(+0.75)、b は 4角 1 番手 → 2着(−0.25)。同じ日の 2 つ目で a は 4角 2 番手 → 1着(+0.25)
    d1 = _race("r1", "2024-01-06", [_runner("a", 1, 1, 1.0), _runner("b", 2, 2, 0.25),
                                    _runner("c", 3, 3, 0.5), _runner("d", 4, 4, 0.75)])
    d1b = _race("r1b", "2024-01-06", [_runner("a", 1, 1, 0.5), _runner("e", 2, 2, 0.25), _runner("f", 3, 3, 1.0), _runner("g", 4, 4, 0.75)])
    d2 = _race("r2", "2024-01-07", [_runner("a", 1, 1, 0.5), _runner("b", 2, 2, 0.25), _runner("x", 3, 3, 1.0), _runner("y", 4, 4, 0.75)])
    rows, corr = p256.evaluate([d1, d1b, d2], {}, ("2024-01-06", "2024-01-07"), {})
    assert all(x["a_rank"] == "none" for x in rows if x["race_id"] == "r1b")  # 同じ日の前のレースの走は使わない
    r2 = {i + 1: x for i, x in enumerate(x for x in rows if x["race_id"] == "r2")}
    assert r2[1]["a_rank"] == "3"  # a: (0.75 + 0.25) / 3 > 0、4 頭なので k = 1
    assert r2[2]["a_rank"] == "0"  # b: −0.25 / 2
    assert r2[3]["a_rank"] == "none" and r2[4]["a_rank"] == "none"
    assert len(corr) == 3


def test_day_types():
    rs = [{"race_id": "a", "b": {"v": 0.2}}, {"race_id": "b", "b": {"v": -0.2}}, {"race_id": "c", "b": {"v": 0.05}},
          {"race_id": "d", "b": {"v": None}}]
    assert p256.day_types(rs, "v", 0.1) == {"a": "差し強め", "b": "前残り強め", "c": "それ以外", "d": "それ以外"}


def test_diff_ci():
    rows = [{"date": "d1", "top3": 1.0, "exp3": 0.5}, {"date": "d2", "top3": 0.0, "exp3": 0.5}]
    out = p256.diff_ci(rows)
    assert out["diff_pt"] == 0.0 and out["n"] == 2 and out["days"] == 2
    assert p256.diff_ci([]) == {"n": 0}
