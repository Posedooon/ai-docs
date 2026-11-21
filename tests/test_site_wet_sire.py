"""phase323d 「道悪ダートの父」の表示のテスト(設計 4 章の 4 本。作り物のデータだけで、本物の DB・記録は開かない)。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase323_display_table as gen  # noqa: E402
import site_wet_sire as w  # noqa: E402

CFG = {"start": "2026-12-01", "values": {"S1": {"name": "父 A", "pt": 2.9}, "S2": {"name": "父 B", "pt": -2.7},
                                        "S3": {"name": "父 C", "pt": 0.6}}}
SIRES = {"H1": "S1", "H2": "S2", "H3": "S3", "H4": None, "H5": "S9"}


def _row(date="2026-12-05", surface="ダート"):
    probs = {f"H{i}": {"name": f"馬{i}"} for i in range(1, 6)}
    return {"date": date, "rid": "202612050611", "surface": surface, "a1": [{"probs_json": json.dumps(probs)}], "v2": None}


def test_only_dirt_heavy_or_bad():
    """稍重・良・芝・馬場の記録が無いときに出たら落ちる(出すのはダートの重・不良だけ)。"""
    assert w.central(_row(), CFG, "重", SIRES) and w.central(_row(), CFG, "不良", SIRES)
    for g in ("稍重", "良", ""):
        assert w.central(_row(), CFG, g, SIRES) is None
    assert w.central(_row(surface="芝"), CFG, "重", SIRES) is None


def test_shrink_pulls_wide_sires_toward_zero():
    """0 に寄せる式をやめて元の値のまま出したら落ちる: 同じ値でも幅の広い父ほど小さく寄る。"""
    narrow, wide = gen.shrink(6.0, 3.0, 9.0), gen.shrink(6.0, -4.0, 16.0)
    assert 0 < wide < narrow < 6.0
    assert wide < 1.0 < narrow                     # 幅の広い父は 1pt の線の下に落ちて出なくなる


def test_not_before_start_or_bad_date():
    """start より前の日・日付の形でない行で出たら落ちる。"""
    assert w.central(_row(date="2026-11-30"), CFG, "重", SIRES) is None
    assert w.central(_row(date="日付不明"), CFG, "重", SIRES) is None
    assert w.central(_row(), {**CFG, "start": None}, "重", SIRES) is None


def test_unknown_sire_and_small_values_not_shown():
    """父が引けない馬・表に無い父・|値| < 1.0 の父で出たら落ちる(出る馬だけ、項目の字も確かめる)。"""
    res = w.central(_row(), CFG, "重", SIRES)
    assert res == {"by_key": {"H1": 2.9, "H2": -2.7}}
    esc = str
    assert "+2.9" in w.ext_html(res, "H1", esc) and "−2.7" in w.ext_html(res, "H2", esc)
    for k in ("H3", "H4", "H5", "H9"):
        assert w.ext_html(res, k, esc) == ""
    assert w.ext_html(None, "H1", esc) == ""
