"""phase141 の判定の関数(結果の列は使わない)。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import phase141_buried_three as p  # noqa: E402

MIN = "2023-10-01"


def test_rest2_boundary_90():
    # 前々走 → 前走 がちょうど 90 日 = 当てはまる、89 日 = 対照
    assert p.j_rest2(["2024-01-01", "2024-03-31"], "2024-04-20", MIN) is True  # 2024 は閏年: 1/1 → 3/31 = 90 日
    assert p.j_rest2(["2024-01-01", "2024-03-30"], "2024-04-20", MIN) is False


def test_rest2_current_layoff_excluded():
    assert p.j_rest2(["2024-01-01", "2024-02-01"], "2024-05-10", MIN) is None  # g1 ≥ 90


def test_rest2_needs_two_prior_runs_and_ignores_future():
    assert p.j_rest2(["2024-01-01"], "2024-02-01", MIN) is None
    # 対象の日以降の走は使わない
    assert p.j_rest2(["2024-01-01", "2024-01-20", "2024-02-01", "2024-09-01"], "2024-02-01", MIN) is False


def test_rest2_prior2_before_coverage_excluded():
    assert p.j_rest2(["2023-05-01", "2023-11-01"], "2023-12-01", MIN) is None
    assert p.j_rest2(["2023-10-01", "2024-02-01"], "2024-02-20", MIN) is True


def test_model_top_horse():
    pw = {("r", "a"): 0.5, ("r", "b"): 0.3, ("r", "c"): 0.2}
    assert p.model_top_horse(pw, "r", ["a", "b", "c"]) == "a"
    assert p.model_top_horse(pw, "r", ["a", "b", "d"]) is None  # 値の無い馬がいる
    assert p.model_top_horse({("r", "a"): 0.4, ("r", "b"): 0.4}, "r", ["a", "b"]) is None  # 同じ最大


def test_x3_only_top2_pop():
    assert p.j_x3(1, "a", "a") is True
    assert p.j_x3(2, "a", "b") is False
    assert p.j_x3(3, "a", "a") is None
    assert p.j_x3(1, None, "a") is None


def test_to_model_rows_swaps_expectation():
    rw = ha.Row("r", "2024-01-01", "a", 0.3, 0.1, True, False, float("nan"), float("nan"),
                flags={"year": "2024", "pop": 1, "surface": "ダート", "track": "44", "C3": True})
    other = ha.Row("r", "2024-01-01", "b", 0.3, 0.1, False, False, float("nan"), float("nan"),
                   flags={"year": "2024", "pop": 2, "surface": "ダート", "track": "44", "C3": False})
    out = p.to_model_rows([rw, other], {("r", "a"): 0.25}, {("r", "a"): 0.6}, "C3", "X1")
    assert len(out) == 1 and out[0].exp3 == 0.6 and out[0].expw == 0.25 and out[0].flags["X1"] is True
    assert rw.exp3 == 0.3  # 元の行は変えない


def test_check_dates_stops_outside():
    with pytest.raises(SystemExit):
        p.check_dates({"nar": "2026-07-02"}, {"nar": "2026-06-30"})
    p.check_dates({"nar": "2026-06-30"}, {"nar": "2026-06-30"})


def test_run_once_guard(tmp_path, monkeypatch):
    out = tmp_path / "explore.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(p, "OUT", out)
    with pytest.raises(SystemExit):
        p.run(False)
