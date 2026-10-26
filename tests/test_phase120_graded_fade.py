"""phase120 消し条件の表示(scripts/graded_fade.py)の選び方と判定のテスト。DB は読まない。"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_fade as gf  # noqa: E402


def _rows(spec):
    """spec: [(条件の集合, 3着内, 頭数)]"""
    out = []
    for c, top3, n in spec:
        out += [(set(c), top3)] * n
    return out


def test_select_zero_and_min_n():
    rows = _rows([({"A:6歳以上", "E:美浦"}, False, 30), ({"A:6歳以上", "E:栗東"}, True, 5), ({"A:6歳以上", "E:栗東"}, False, 20),
                  ({"W:1〜3枠"}, False, 24)])
    got = gf.select(rows, min_n=25, top=10)
    labels = {r["label"]: r["n"] for r in got}
    # 6歳以上 単独は 3着内あり、1〜3枠 は 24 頭で足りない。美浦 単独が 30 頭 0 なので単独が出て、組「6歳以上 × 美浦」は出さない
    assert labels == {"美浦": 30}


def test_select_prefers_single_and_drops_pairs():
    rows = _rows([({"A:6歳以上", "E:美浦"}, False, 30), ({"A:4歳", "E:美浦"}, False, 10)])
    got = gf.select(rows, min_n=25, top=10)
    assert [r["label"] for r in got] == ["美浦", "6歳以上"]  # 美浦 40 頭 0、6歳以上 30 頭 0。組「6歳以上 × 美浦」は出さない


def test_select_top_and_order():
    rows = _rows([({f"X:{i}"}, False, 25 + i) for i in range(15)])
    got = gf.select(rows, min_n=25, top=10)
    assert len(got) == 10 and got[0]["n"] == 39 and got[-1]["n"] == 30


def test_build_does_not_take_popularity():
    assert not any(p in inspect.signature(gf.build).parameters for p in ("pop", "odds", "fin"))
    src = inspect.getsource(gf.horses_from_row)
    assert "popularity" not in src and "odds" not in src and "body_weight" not in src


def test_horses_from_row_reads_meta_sex_age():
    from types import SimpleNamespace
    row = {"rid": "R", "meta": {"horses": [{"num": 3, "sex_age": "牝6"}, {"num": 5, "sex_age": "セ4"}]}}
    hs = [SimpleNamespace(key="h3", name="A", num=3, waku=2, jockey_id="j", weight=55.0),
          SimpleNamespace(key="h5", name="B", num=5, waku=3, jockey_id="k", weight=57.0),
          SimpleNamespace(key="h9", name="C", num=9, waku=5, jockey_id=None, weight=None)]
    got = gf.horses_from_row(row, hs)
    assert (got[0]["sex"], got[0]["age"], got[0]["wc"]) == ("牝", 6, 55.0)
    assert (got[1]["sex"], got[1]["age"]) == ("セ", 4) and got[2]["sex"] is None and got[2]["age"] is None


def test_html_lists_rules_and_hits():
    fade = {"runs": 20, "years": ("2006", "2025"), "n_horses": 320,
            "rules": [{"key": "A:6歳以上|E:美浦", "label": "6歳以上 × 美浦", "n": 44}],
            "hits": [{"name": "テスト", "num": 7, "labels": ["6歳以上 × 美浦"]},
                     {"name": "フタツ", "num": 2, "labels": ["6歳以上 × 美浦", "前走10番人気以下"]}]}
    h = gf.html(fade, lambda s: s)
    assert "0-0-0-44" in h and "<span>7 テスト</span>" in h and "<b>2 フタツ</b>" in h and "2 本以上 1 頭" in h and "過去 20 回" in h
    assert gf.html({"rules": []}, lambda s: s) == "" and gf.html(None, lambda s: s) == ""
