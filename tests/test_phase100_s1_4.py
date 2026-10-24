"""phase100 S1-4(scripts/phase100_s1_4.py)の部品。"""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase100_s1_4 as s4  # noqa: E402


def test_predict_e1_e2():
    assert np.isclose(s4.predict([0.2, 0.4], 0.5, 2.0, 0.0), 0.6 / 4)  # E1
    assert s4.predict([], 0.5, 2.0, 0.0) == 0.0  # E1 で前が無い
    assert s4.predict([], 0.5, 4.0, 0.5) == 0.25  # E2 で前が無い = w·b_prev
    assert s4.predict([0.2], 0.5, 4.0, 1.0) == (0.2 + 2.0) / 5


def test_prev_b_within_14_days_and_before():
    bs = {"t": {"2024-01-01": 0.1, "2024-01-10": 0.2, "2024-01-20": 0.3}}
    assert s4.prev_b(bs, "t", "2024-01-20") == 0.2  # 同じ日は使わない
    assert s4.prev_b(bs, "t", "2024-02-05") == 0.0  # 16 日前は使わない
    assert s4.prev_b(bs, "u", "2024-01-20") == 0.0


def test_past_base_uses_only_earlier_days():
    rows = [{"date": "2024-01-01", "race_id": f"a{i}", "key": "k", "r": 1.0} for i in range(30)]
    rows += [{"date": "2024-01-02", "race_id": "b0", "key": "k", "r": 3.0}, {"date": "2024-01-02", "race_id": "b1", "key": "k", "r": None}]
    s4.past_base(rows)
    assert rows[0]["base"] == 0.0  # 前日までに 30 件無い
    assert rows[30]["base"] == 1.0 and rows[30]["y"] == 2.0  # 同じ日の r は入れない
    assert rows[31]["y"] is None


def test_build_preds_lag_and_period():
    rows = [{"date": "2024-01-05", "track": "t", "R": r, "y": y} for r, y in ((1, 0.3), (2, 0.6), (3, 0.9))]
    rows.append({"date": "2023-12-30", "track": "t", "R": 1, "y": 0.5})  # 期間の外(b_prev にだけ使う)
    p2 = {p["n_prior"]: p for p in s4.build_preds(rows, 2)}
    assert len(s4.build_preds(rows, 2)) == 3
    assert p2[1]["pred"][0] == 0.3 / 3  # R3 は R1 だけ
    assert p2[0]["has_prev"] and p2[0]["pred"][2] == 0.5 / 3  # E2_K2_w1、前が無ければ b_prev
    assert sorted(p["n_prior"] for p in s4.build_preds(rows, 1)) == [0, 1, 2]


def test_select_one_se_rule():
    rng = np.random.default_rng(1)
    preds = []
    for d in range(40):
        for _ in range(5):
            y = float(rng.normal())
            preds.append({"date": f"d{d:02d}", "y": y, "pred": [0.0] + [y * 0.5] * 5})  # E2 が明らかに良い
    assert s4.select(preds, n_boot=200)["chosen"] == "E2_K2_w0.5"  # 同点は並びの先
    noisy = [{**p, "pred": [0.0, 1e-6, 0.0, 0.0, 0.0, 0.0]} for p in preds]
    assert s4.select(noisy, n_boot=200)["chosen"] == "E1"


def test_s1_4_does_not_open_forward_records():
    src = (ROOT / "scripts" / "phase100_s1_4.py").read_text(encoding="utf-8")
    for name in ("nar_bias_live", "nar_live_results", "nar_shutuba", "records.sqlite", "nar_predictions", "formation", "win_odds"):
        assert name not in src
