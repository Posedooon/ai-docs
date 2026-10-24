"""phase100 S1-1・S1-3(scripts/phase100_s1.py)の部品。"""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase100_s1 as s1  # noqa: E402


def test_kappa_and_rerank():
    assert s1.kappa_parts(np.array([-0.5, 0.0, 0.5]), np.array([-0.5, 0.5, 0.0])) == (0.25, 0.5)
    pb, ab = s1.rerank_known([0.1, None, 0.9, 0.5], [0.8, 0.0, 0.1, 0.2])
    assert pb.tolist() == [-0.5, 0.5, 0.0] and ab.tolist() == [0.5, -0.5, 0.0]
    assert s1.rerank_known([0.1, None], [0.2, 0.3]) is None  # 予想のある馬が 2 頭未満
    assert s1.rerank_known([0.1, 0.2], [None, 0.3]) is None  # 実際の欠け


def test_bands_and_head_bin():
    assert s1.bands([0.9, 0.1, 0.5, 0.5, 0.2, 0.7]) == ["後", "前", "中", "中", "前", "後"]
    assert [s1.head_bin(n) for n in (4, 5, 12, 13)] == [None, "5-8", "9-12", "13+"]


def test_boot_ratio_and_days_needed():
    r = s1.boot_ratio([("d1", 1.0, 2.0), ("d1", 1.0, 2.0), ("d2", 3.0, 4.0)], n_boot=200)
    assert r["value"] == 5.0 / 8.0 and r["days"] == 2 and r["ci95"][0] <= r["value"] <= r["ci95"][1]
    d = s1.days_needed(0.07, 0.07, 910)
    assert d["50%"] == round(910 * 1.6449 ** 2) and d["80%"] > d["50%"]
    assert s1.days_needed(0.07, 0.0, 910) == {"50%": None, "80%": None}


def test_mix_and_b_r2():
    assert s1.mix(np.array([0.5, -0.5]), np.array([-0.5, 0.5]), 0.25).tolist() == [0.25, -0.25]
    rs = [{"date": "d", "track": "t", "surface": "ダ", "R": r, "resid": v} for r, v in ((1, 0.4), (2, None), (3, 0.2), (4, 0.0))]
    s1.b_r2(rs)
    assert [x["b_r2"] for x in rs] == [None, None, 0.4 / 3, 0.4 / 3]  # R4 は R2 以前だけ(R3 は使わない、R2 は残りが無い)


def test_s1_3_same_sample_for_all_w():
    rs = []
    for i in range(6):
        ca = np.array([-0.5, 0.0, 0.5]) if i != 2 else None
        rs.append({"date": f"d{i % 3}", "ca": {"c4": ca}, "cp": {"c4": np.array([0.5, -0.5, 0.0])},
                   "e": np.array([0.3, -0.1, -0.2]), "base": 0.0, "b_fb": 0.1 if i else None})
    n = {w: len(s1.s1_3_rows(rs, "c4", "b_fb", w)) for w in s1.WS}
    assert set(n.values()) == {4}  # b の無い 1 件と実際の欠けの 1 件を除く
    assert len(s1.s1_3_rows(rs, "c4", "b_fb", 0.0, need_act=False)) == 5


def test_s1_does_not_open_forward_records():
    src = (ROOT / "scripts" / "phase100_s1.py").read_text(encoding="utf-8")
    for name in ("nar_bias_live", "nar_live_results", "nar_shutuba", "records.sqlite", "nar_predictions"):
        assert name not in src
