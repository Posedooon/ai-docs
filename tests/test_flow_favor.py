"""phase176 段 4「誰に向く流れか」: 向きの計算・行の文・校正・表・サイトの行。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import flow_favor as ff  # noqa: E402

TAB = {"速め": {"前": -0.012, "中": 0.0, "後": 0.019}, "平均": {"前": 0.004, "中": 0.0, "後": -0.002},
       "遅め": {"前": 0.015, "中": -0.001, "後": -0.008}}


def test_favor_and_favored():
    v = ff.favor({1: (1.0, 0.0, 0.0), 2: (0.0, 0.0, 1.0), 3: (0.2, 0.6, 0.2)}, (0.5, 0.3, 0.2), TAB)
    assert abs(v[1] - (0.5 * -0.012 + 0.3 * 0.004 + 0.2 * 0.015)) < 1e-12
    assert abs(v[2] - (0.5 * 0.019 + 0.3 * -0.002 + 0.2 * -0.008)) < 1e-12
    assert ff.favored(v, 0.005) == [(2, v[2])]
    assert ff.favored({1: 0.01, 2: 0.01, 3: 0.02}, 0.005) == [(3, 0.02), (1, 0.01)]
    assert ff.favored({1: 0.0008, 2: -0.0001, 3: 0.0003}, None) == [(1, 0.0008), (3, 0.0003)]  # 閾値なし(11/01)
    assert ff.pt(0.0008, 2) == "+0.08pt"


def test_texts():
    assert ff.pt(0.019) == "+1.9pt" and ff.pt(-0.012) == "−1.2pt"
    assert ff.case_text(TAB) == "速めなら 前 −1.2pt・後ろ +1.9pt / 遅めなら 前 +1.5pt・後ろ −0.8pt"
    cfg = {"jra": {"table": {"芝": TAB}}}
    assert ff.surface_table(cfg, "芝") == TAB and ff.surface_table(cfg, "ダート") is None and ff.surface_table(None, "芝") is None


def test_calib_and_table():
    import phase176_flow_favor_fit as f176
    rng = np.random.default_rng(0)
    q = rng.uniform(0.05, 0.6, 20000)
    y = (rng.uniform(size=q.size) < 1 / (1 + np.exp(-(0.2 + 0.9 * f176.logit(q))))).astype(float)
    a, b = f176.calib_fit(q, y)
    assert abs(a - 0.2) < 0.08 and abs(b - 0.9) < 0.06
    g = np.array([[1.0, 0.0, 0.0], [0.5, 0.5, 0.0]])
    tab, n = f176.table_of([("芝", "速め", g, np.array([0.3, -0.1]))])
    assert abs(tab["芝"]["速め"]["前"] - (0.3 - 0.05) / 1.5) < 1e-12 and n["芝"]["速め"]["前"] == 1.5
    assert abs(tab["芝"]["速め"]["中"] - (-0.1)) < 1e-12


def test_site_lines(monkeypatch):
    import build_site
    monkeypatch.setattr(ff, "load_config", lambda path=ff.CONFIG: {"jra": {"table": {"芝": TAB}, "fit": ["2021-01-01", "2024-12-31"],
                                                                           "show_favored": True, "min_v": 0.005}})
    html = build_site.favor_lines((0.5, 0.3, 0.2), {"p4": {1: (1.0, 0.0, 0.0), 2: (0.0, 0.0, 1.0)}}, "芝", {})
    assert "<b>向く馬</b>" in html and "速めなら" not in html  # 過去の実際の差は「数字の見方」へ(phase180)
    ex = build_site.shape_notes(None, (0.5, 0.3, 0.2), None, "芝", {}, None)
    assert "速めなら 前 −1.2pt・後ろ +1.9pt" in ex and "中央の芝 2021〜2024" in ex and "数字の見方" in ex
    assert build_site.favor_lines(None, {}, "芝", {}) == "" and build_site.favor_lines((0.3, 0.4, 0.3), {}, "ダート", {}) == ""
    monkeypatch.setattr(ff, "load_config", lambda path=ff.CONFIG: {"jra": {"table": {"芝": TAB}, "fit": ["2021-01-01", "2024-12-31"],
                                                                           "show_favored": True, "min_v": None}})
    html = build_site.favor_lines((0.3, 0.4, 0.3), {"p4": {1: (0.4, 0.3, 0.3), 2: (0.3, 0.3, 0.4), 3: (0.2, 0.5, 0.3)}}, "芝", {})
    assert html.count("pt</span>") == 2 and "目立って向く馬はいない" not in html  # 閾値なしでいつも上位 2 頭
