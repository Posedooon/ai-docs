"""phase100 S1-6(scripts/phase100_s1_6.py)の部品。"""
import copy
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase100_s1_6 as s6  # noqa: E402
import train_nar_market as tm  # noqa: E402
from keiba_ai.model_v2 import RaceRow  # noqa: E402


def test_fold_windows_follow_spec_table():
    assert s6.months_before("2025-01-01", 3) == "2024-10-01"
    w1 = s6.fold_windows(0)
    assert w1 == {"train": ("2024-01-01", "2025-01-01"), "inner": ("2024-01-01", "2024-10-01"),
                  "valid": ("2024-10-01", "2025-01-01"), "eval": ("2025-01-01", "2025-04-01")}
    w6 = s6.fold_windows(5)
    assert w6["valid"] == ("2026-01-01", "2026-04-01") and w6["eval"] == ("2026-04-01", "2026-07-01")


def _m(d, **vals):
    return {"date": d, **{v: vals.get(v, (0.5, 0.5, 0)) for v in s6.POS_VERSIONS}}


def test_pick_version_rho4_then_ties_and_cutoff():
    ms = [_m("2024-05-01", B=(0.5, 0.6, 0)), _m("2025-02-01", A=(0.5, 0.9, 0))]
    assert s6.pick_version(ms, "2025-01-01")["chosen"] == "B"  # 評価の初日以降の指標は読まない
    assert s6.pick_version(ms, "2025-03-01")["chosen"] == "A"
    # 4角の差が ε 未満 → 3角で決める
    ms = [_m("2024-05-01", B=(0.6, 0.601, 0), A=(0.7, 0.600, 0))]
    assert s6.pick_version(ms, "2025-01-01")["chosen"] == "A"
    # 全部同じ → 固定の順の先
    assert s6.pick_version([_m("2024-05-01")], "2025-01-01")["chosen"] == "B_nojra"


def test_pos_feats_front_band_and_missing():
    f, chat = s6.pos_feats([0.1, 0.5, 0.9, 0.3], [0.1, 0.5, 0.9, 0.3], [True, True, True, False], list("abcd"))
    assert f.tolist() == [1.0, 0.0, 0.0, 0.0]  # 予想のある 3 頭の前 1/3 = 1 頭、予想の無い馬は 0
    assert chat[3] == 0.0 and chat[0] < 0 < chat[2]


def test_fb_values_lag_and_prev():
    rows = [{"race_id": f"r{i}", "date": "2024-01-05", "track": "t", "R": i, "y": y} for i, y in ((1, 0.4), (2, 0.8), (3, None))]
    rows.append({"race_id": "p1", "date": "2024-01-01", "track": "t", "R": 1, "y": 0.6})
    v = s6.fb_values(rows, 4.0, 0.5)
    bp = 0.6 / 3  # 前の開催日の b
    assert np.isclose(v["r1"], 4 * 0.5 * bp / 4)  # 前が無い = w·b_prev
    assert np.isclose(v["r3"], (0.4 + 2 * bp) / 5)  # R−2 以前だけ(R2 は入れない)
    assert "r3" in v  # y の無いレースにも出す


def test_days_needed():
    d = s6.days_needed(0.01, 0.001)
    assert d["片側0.05"]["50%"] == round((1.6448536 * 10) ** 2)
    assert "note" in s6.days_needed(0.01, -0.001)


def _item(i: int, d: str, rng) -> dict:
    n = 8
    keys = [f"h{i}_{k}" for k in range(n)]
    odds = rng.uniform(2, 30, n)
    fin = rng.permutation(n) + 1
    r = RaceRow(race_id=f"R{i}", date=d, keys=keys, X=np.zeros((n, 1)), finish=dict(zip(keys, map(int, fin))),
                horse_numbers={k: j + 1 for j, k in enumerate(keys)}, win_odds=dict(zip(keys, odds)), conditions=None,
                race_name=None, no_history_share=0.0, a1_scores=[])
    pos = {v: (rng.integers(0, 2, n).astype(float), rng.uniform(-0.5, 0.5, n)) for v in s6.POS_VERSIONS}
    return {"race_id": r.race_id, "date": d, "r": r, "lq": tm.logq_of(r), "b_io": float(rng.normal()) if i % 3 else None,
            "c_io": np.linspace(-0.5, 0.5, n), "pos": pos, "b_fb": {"E2_K4_w0.5": float(rng.normal())}}


def test_learn_does_not_read_eval_period_and_eval_uses_params():
    rng = np.random.default_rng(1)
    start = date(2024, 1, 1)
    items = [_item(i, (start + timedelta(days=i * 3)).isoformat(), rng) for i in range(170)]  # 2024-01〜2025-05
    metrics = [_m(it["date"]) for it in items]
    a = s6.learn_fold(items, metrics, 0, "E2_K4_w0.5")
    changed = copy.deepcopy(items)
    for it in changed:
        if it["date"] >= "2025-01-01":
            it["b_io"], it["lq"] = 9.0, it["lq"][::-1].copy()
    b = s6.learn_fold(changed, metrics + [_m("2025-02-01", A=(1, 1, 1))], 0, "E2_K4_w0.5")
    assert a["sha256"] == b["sha256"]  # 評価の期間の値・指標を変えても学習の段の出力は同じ
    per = s6.eval_fold(items, a)
    assert per and all("2025-01-01" <= p["date"] < "2025-04-01" for p in per)
    assert set(per[0]["ll"]) == set(s6.TERMS)
    bad = copy.deepcopy(a)
    bad["params"]["models"]["M0"]["coef"][0] += 1
    try:
        s6.eval_fold(items, bad)
        raise AssertionError("ハッシュの不一致で止まらない")
    except SystemExit:
        pass
    s = s6.summarize(per, n_boot=200)
    assert s["races"] == len(per) and "A-1" in s
