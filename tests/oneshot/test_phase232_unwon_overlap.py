"""phase232 のテスト: 3 段の割り当てと数、表 1 の差が手計算と一致、層をそろえた差が手計算と一致(層をそろえない差と違う例)、
counts が着順を読まないこと、HTML。"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase232_unwon_overlap as q2  # noqa: E402


def test_levels_and_counts():
    assert [q2.level("sale", v) for v in ("low", "mid", "none", "foreign", "high", "n/a", None)] == ["来ない", "来ない", "中立", "中立", "来る", "中立", "中立"]
    assert [q2.level("career", v) for v in ("初出走", "2-3", "4-6", "7+")] == ["来ない", "中立", "中立", "来る"]
    assert [q2.level("t1", v) for v in ("遅い", "中", "なし", "速い")] == ["来ない", "中立", "中立", "来る"]
    lv = q2.tri({"sale": "low", "career": "初出走", "train_t1": "遅い"})
    assert q2.n_side(lv, "来ない") == 3 and q2.n_side(lv, "来る") == 0 and q2.grid_key(lv) == "来ない|来ない|来ない"
    lv2 = q2.tri({"sale": "high", "career": "2-3", "train_t1": "速い"})
    assert q2.n_side(lv2, "来る") == 2 and q2.n_side(lv2, "来ない") == 0 and q2.grid_key(lv2) == "来る|中立|来る"


LV = {"sale": {"来ない": "low", "中立": "none", "来る": "high"}, "career": {"来ない": "初出走", "中立": "2-3", "来る": "7+"},
      "t1": {"来ない": "遅い", "中立": "中", "来る": "速い"}}


def _row(date, i, sale, career, t1, top3, popg="8+", cls="未勝利"):
    return {"date": date, "year": date[:4], "race": i, "cls": cls, "popg": popg, "top3": top3, "exp3": 0.4, "win_ret": 0.0,
            "place_ret": 1.5 if top3 else 0.0, "sale": LV["sale"][sale], "career": LV["career"][career], "train_t1": LV["t1"][t1]}


def _rows_count():
    """2 日 × 8+ × (来ない 0 個 4 頭: 3着内 2/4、来ない 1 個(セリ)4 頭: 1/4)。1勝の行と 2020 の行は評価に入らない。"""
    rows, i = [], 0
    for date in ("2021-01-05", "2021-01-06"):
        for t in (True, True, False, False):
            rows.append(_row(date, i, "中立", "中立", "中立", t))
        for t in (True, False, False, False):
            rows.append(_row(date, i, "来ない", "中立", "中立", t))
        i += 1
    rows.append(_row("2021-01-05", 9, "来ない", "来ない", "来ない", True, cls="1勝"))
    rows.append(_row("2020-01-05", 8, "来ない", "来ない", "来ない", True))
    return rows


def test_count_table_matches_hand():
    sel = q2.select_rows(_rows_count())
    assert len(sel) == 16 and all(x["cls"] == "未勝利" and x["year"] == "2021" for x in sel)
    t = q2.Table(sel, p.Boot2([x["date"] for x in sel], n_boot=20))
    rep = t.report()
    bad = rep["bad"]["8+"]
    assert "vs_base" not in bad["0"] and bad["0"]["n"] == 8  # 基準
    assert bad["1"]["n"] == 8 and bad["1"]["n_base"] == 8 and bad["1"]["vs_base"]["top3_pt"]["v"] == pytest.approx(-25.0)  # 2/8 − 4/8
    assert bad["1"]["vs_base"]["place_roi"]["v"] == pytest.approx((2 * 1.5 / 8 - 4 * 1.5 / 8) * 100)
    assert bad["1"]["halves"]["top3_pt"] == [pytest.approx(-25.0), None]  # 後半の行は無い
    assert bad["2"]["n"] == 0 and bad["2+"]["n"] == 0 and bad["3"]["n"] == 0
    assert rep["good"]["8+"]["0"]["n"] == 16 and rep["good"]["8+"]["1"]["n"] == 0
    assert rep["grid"]["来ない|中立|中立"]["n"] == 8 and rep["grid"]["来る|来る|来る"]["n"] == 0
    assert rep["candidates"]["list"] == [] and rep["candidates"]["n_cells"] >= 1  # 後半が無いので候補にならない
    assert rep["pop"]["8+"]["n"] == 16 and rep["pop"]["1-3"]["n"] == 0


def _rows_mh():
    """層 A(キャリア 中立・坂路 中立): セリ 来ない 4 頭 2/4、中立 4 頭 2/4(差 0、重み 2)。
    層 B(キャリア 来る・坂路 中立): セリ 来ない 2 頭 0/2、中立 1 頭 1/1(差 −100pt、重み 2/3)。
    層をそろえた差 = (2·0 + (2/3)·(−1)) / (2 + 2/3) = −25pt。そろえない差 = 2/6 − 3/5 = −26.7pt。"""
    rows = []
    for t in (True, True, False, False):
        rows.append(_row("2021-01-05", 0, "来ない", "中立", "中立", t))
        rows.append(_row("2021-01-05", 0, "中立", "中立", "中立", t))
    rows.append(_row("2021-01-05", 1, "来ない", "来る", "中立", False))
    rows.append(_row("2021-01-05", 1, "来ない", "来る", "中立", False))
    rows.append(_row("2021-01-05", 1, "中立", "来る", "中立", True))
    return rows


def test_stratified_diff_matches_hand():
    sel = q2.select_rows(_rows_mh())
    t = q2.Table(sel, p.Boot2([x["date"] for x in sel], n_boot=20))
    r = t.residual("sale", "来ない", "8+")
    st = r["stratified"]
    assert st["n"] == 6 and st["n_base"] == 5 and st["vs_base"]["top3_pt"]["strata"] == 2
    assert st["vs_base"]["top3_pt"]["v"] == pytest.approx(-25.0)
    assert st["halves"]["top3_pt"] == [pytest.approx(-25.0), None]
    a = r["neutral_others"]
    assert a["n"] == 4 and a["n_base"] == 4 and a["vs_base"]["top3_pt"]["v"] == pytest.approx(0.0)  # 層 A だけ
    assert r["group"]["n"] == 6
    plain = t.boot.diff(t.day, t.lv["sale"] == "来ない", t.lv["sale"] == "中立", t.ex3, t.ones, 100.0)
    assert plain["v"] == pytest.approx((2 / 6 - 3 / 5) * 100, abs=1e-3)  # 層をそろえない差は別の値(diff は 4 桁に丸める)
    assert t.residual("sale", "来る", "8+")["stratified"].get("vs_base") is None  # 来る側の行は無い


def test_counts_body_ignores_results():
    rows = _rows_count()
    body = q2.counts_body(q2.select_rows(rows))
    flipped = q2.counts_body(q2.select_rows([{**x, "top3": not x["top3"], "place_ret": 0.0} for x in rows]))
    assert body == flipped
    assert body["n"] == 16 and body["pop"] == {"8+": 16, "4-7": 0, "1-3": 0}
    assert body["levels"]["sale"] == {"来ない": 8, "中立": 8, "来る": 0} and body["n_bad"] == {"0": 8, "1": 8, "2": 0, "3": 0}
    assert body["raw"]["sale"] == {"none": 8, "low": 8} and body["grid_main"] == {"中立|中立|中立": 8, "来ない|中立|中立": 8}


def test_html():
    sel = q2.select_rows(_rows_count())
    rep = q2.Table(sel, p.Boot2([x["date"] for x in sel], n_boot=20)).report()
    html = q2.build_html({"report": rep, "made_at": "x", "head": "y"})
    assert "条件を満たす組なし" in html and "表 3" in html and "層をそろえた" in html
