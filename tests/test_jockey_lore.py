"""騎手の経験則の検証(phase24)の定義のテスト。データはテスト専用の合成値。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jockey_lore as jl  # noqa: E402


def row(**kw):
    base = dict(race_id="r", date="2025-01-05", jockey="01088", pop=1, odds=1.8, waku=1, surface="芝", track="05", distance=1600,
                light=False, style=None, tennori=None, form=None, debut=False, hiraba=False, win=0, top3=0, place_pay=0.0,
                q=0.3, h3=0.6)
    base.update(kw)
    return jl.Row(**base)


def test_popularity_definitions():
    assert row(pop=1, odds=2.0).nukete and not row(pop=1, odds=2.1).nukete and not row(pop=2, odds=1.9).nukete
    assert row(pop=6).ana and not row(pop=5).ana and row(pop=3).ninki and not row(pop=4).ninki
    assert row(pop=2).strong and not row(pop=3).strong


def test_style_of():
    assert jl.style_of("1-1", 16) == "nige"
    assert jl.style_of("5-5", 16) == "senko"  # 5 ≤ 16/3
    assert jl.style_of("7-7", 16) == "middle"
    assert jl.style_of("9-9", 16) == "sashi"  # 9 > 8
    assert jl.style_of("3", 16) is None  # 値が1つは判定しない
    assert row(style="nige").senko and row(style="senko").senko and not row(style="sashi").senko


def test_bh():
    assert jl.bh({"a": 0.001, "b": 0.02, "c": 0.5}, 0.10) == {"a": True, "b": True, "c": False}
    assert jl.bh({"a": 0.2, "b": 0.3}, 0.10) == {"a": False, "b": False}


def test_claim_ids_and_jockeys():
    cs = jl.claims()
    assert len({c["id"] for c in cs}) == len(cs) == 50  # C23 は単勝・複勝の2つ
    assert all(c["jockeys"] for c in cs)
    assert [c["id"] for c in cs if c["ref"]] == ["C29", "C30", "C31"]


def test_metric_winshare_uses_top3_rows():
    rows = [row(win=1, top3=1), row(win=0, top3=1), row(win=0, top3=0)]
    for r in rows:
        r.exp_win, r.exp_top3 = 0.2, 0.5
    use, actual, expected = jl.metric_arrays(rows, "winshare")
    assert list(use) == [True, True, False] and abs(expected[0] - 0.4) < 1e-9
