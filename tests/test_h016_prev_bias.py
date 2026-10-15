"""scripts/h016_prev_bias.py(H016・H018 の Stage 1)のテスト。合成のデータだけ。"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import h016_prev_bias as h  # noqa: E402


def test_first_and_last_corners():
    assert h.first_and_last("3-3-5-7") == (3, 7)   # 4 つ → 2 番目が前半
    assert h.first_and_last("2-4-6") == (2, 6)     # 3 つ → 1 番目
    assert h.first_and_last("5-5") is None          # 2 つ以下は作らない
    assert h.first_and_last(None) is None and h.first_and_last("a-b") is None
    assert h.last_corner("5-5") == 5 and h.last_corner("3-3-5-7") == 7 and h.last_corner(None) is None


def test_margin_z_direction_and_failures():
    z = h.margin_z([1, 2, 3, None], [None, "1", "2", None])  # 累積 0・1・3 馬身、中止は None
    assert z[3] is None and z[0] > z[1] > z[2]               # 差が小さいほど大きい
    assert abs(sum(v for v in z if v is not None)) < 1e-9
    assert h.margin_z([1, 2, 3], [None, "1", "??"]) is None  # 換算できない着差 → レース全体を欠け
    assert h.margin_z([1, 2], [None, "1"]) is None


def test_prev_of_strictly_before():
    runs = [("2023-01-05", "r1"), ("2023-02-01", "r2"), ("2023-03-01", "r3")]
    assert h.prev_of(runs, "2023-03-01") == "r2"   # 同じ日は含めない
    assert h.prev_of(runs, "2023-01-05") is None
    assert h.prev_of(runs, "2024-01-01") == "r3"


def test_b_of_excludes_prev_race_and_uses_base():
    rs = {"202305010101": {"date": "2023-05-01", "track": "05", "surface": "芝", "distance": 1600, "r": 0.4, "R": 1},
          "202305010102": {"date": "2023-05-01", "track": "05", "surface": "芝", "distance": 1600, "r": 0.2, "R": 2},
          "202305010103": {"date": "2023-05-01", "track": "05", "surface": "芝", "distance": 1600, "r": None, "R": 3},
          "202305010104": {"date": "2023-05-01", "track": "05", "surface": "芝", "distance": 2000, "r": -0.1, "R": 4}}
    by_day = {("2023-05-01", "05", "芝"): list(rs.items())}
    base = {("05", "芝", 1600): 0.1}
    b = h.b_of(rs, by_day, base, "202305010102", "2023-05-01", "05", "芝")
    assert b == pytest.approx(((0.4 - 0.1) + (-0.1 - 0.0)) / (2 + h.K))   # 前走(R2)と r なしを除く。base が無い組は 0
    b2 = h.b_of(rs, by_day, base, "202305010102", "2023-05-01", "05", "芝", only_before=True)
    assert b2 == pytest.approx((0.4 - 0.1) / (1 + h.K))                   # phase38 の定義(前のレースだけ)
    assert h.b_of(rs, by_day, base, "202305010101", "2023-05-01", "05", "芝", only_before=True) is None


def _race(date, n, A_miss, b, x, m, mmed):
    return {"date": date, "year": date[:4], "n": n,
            "_raw": {"b": np.array(b, float), "b2": np.zeros(n), "m": np.array(m, float), "x": np.array(x, float), "x2": np.zeros(n),
                     "c": np.zeros(n), "B": np.zeros(n), "D18raw": np.zeros(n), "gap": np.full(n, 30.0),
                     "m_ge_med": np.array(mmed, float)},
            "_miss": {"A": np.array(A_miss, float), "A2": np.ones(n), "B": np.ones(n), "D18": np.ones(n)}}


def test_kappa_threshold_and_finalize_sign():
    rng = np.random.default_rng(0)
    races = []
    for i in range(200):
        x = rng.normal(size=4)
        m = 0.5 * x + rng.normal(scale=0.1, size=4)
        races.append(_race("2021-06-01", 4, [0, 0, 0, 0], rng.normal(size=4), x, m, [1, 0, 1, 0]))
    k = h.fit_kappa(races)
    assert k["kappa"] == pytest.approx(0.5, abs=0.05) and k["n"] == 800
    fth = h.f_threshold(races)
    r = _race("2023-06-01", 3, [0, 0, 1], [2 * fth, 2 * fth, 2 * fth], [-1.0, 1.0, -1.0], [0.3, 0.3, 0.3], [1, 1, 1])
    h.finalize([r], 0.5, fth)
    assert r["ext"]["F"].tolist() == [1.0, 0.0, 0.0]          # 不利な側(b·c < 0)だけ。欠けの馬は 0
    assert r["ext"]["A"][0] == pytest.approx(0.3 - 0.5 * -1.0) and r["ext"]["A"][2] == 0.0


def test_design_appends_extras():
    import m003_group_compare as mg
    n = 3
    logq = np.log(np.array([0.5, 0.3, 0.2]))
    row = type("R", (), {"X": np.arange(n * 41, dtype=float).reshape(n, 41)})()
    race = {"logq": logq, "n": n, "dirt": 0, "row": row, "ext": {"A": np.array([1.0, 2.0, 3.0]), "A_miss": np.zeros(n)}}
    X = h.design(race, h.VERSIONS["h016"], np.quantile(logq, mg.KNOT_Q))
    assert X.shape == (3, 6 + 41 + 2) and X[:, -2].tolist() == [1.0, 2.0, 3.0]
    assert h.design(race, h.VERSIONS["base"], np.quantile(logq, mg.KNOT_Q)).shape == (3, 47)


def test_power_and_priority():
    p = h.power(delta_dev=0.4e-3, se_dev=0.1e-3, miss_dev=0.2, s=0.25, eval_days=200)
    assert p["miss_fwd"] == pytest.approx(0.2 + 0.8 * 0.25)
    assert p["effect_fwd"] == pytest.approx(0.2e-3 * 0.6 / 0.8)
    assert p["se_fwd"] == pytest.approx(0.1e-3 * np.sqrt(2))
    M = 0.08e-3
    assert h.priority({"2023": 1e-4, "2024": -1e-4}, 1e-4, [0, 2e-4], M, 0.9) == "P-不安定"
    assert h.priority({"2023": 1e-5, "2024": 1e-5}, 1e-5, [-1e-4, 2e-4], M, 0.9) == "P-低"
    assert h.priority({"2023": 2e-4, "2024": 2e-4}, 2e-4, [1e-4, 3e-4], M, 0.6) == "P-有望"
    assert h.priority({"2023": 2e-4, "2024": 2e-4}, 2e-4, [-1e-5, 3e-4], M, 0.3) == "P-待機"
    assert h.priority({"2023": 5e-5, "2024": 5e-5}, 5e-5, [1e-5, 7e-5], M, 0.1) == "P-終了"


def test_dev_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(h, "OUT_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="counts.json がありません"):
        h.run_dev()
    (tmp_path / "counts.json").write_text("{}")
    (tmp_path / "dev.json").write_text("{}")
    with pytest.raises(RuntimeError, match="1回だけ"):
        h.run_dev()
    with pytest.raises(RuntimeError, match="1回だけ"):
        h.run_counts()
