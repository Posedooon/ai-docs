"""phase143 の判定と集計の関数。"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase143_danger_add as p  # noqa: E402


def test_stratum_and_r_new():
    assert [p.stratum(k) for k in (0, 1, 2, 5)] == ["0", "1", "2+", "2+"]
    assert p.r_new(1, True) == 2 and p.r_new(1, False) == 1 and p.r_new(1, None) == 1


def test_x3_for_pop3_false_and_missing_none():
    assert p.x3_for(3, "a", "a") is False
    assert p.x3_for(1, "a", "a") is True and p.x3_for(2, "a", "b") is False
    assert p.x3_for(1, None, "a") is None


def _r(date, flag, top3, exp3, cell="0"):
    return {"date": date, "hid": "h", "exp3": exp3, "top3": top3, "flag": flag, "cell": cell}


def test_cell_matched_within_cells():
    dec = np.array([0.5])
    rows = [_r("d1", True, False, 0.3), _r("d1", False, True, 0.3),
            _r("d2", True, True, 0.7, "1"), _r("d2", False, True, 0.7, "1")]
    out = p.cell_matched(rows, dec, np.random.default_rng(0), n_boot=50)
    # 区画 0: (0 − 0.3) − (1 − 0.3) = −1、区画 1: 0。当てはまる馬 1 頭ずつで平均 −0.5
    assert out["diff"] == pytest.approx(-0.5) and out["n"] == 2


def test_cell_without_control_is_ignored():
    dec = np.array([0.5])
    rows = [_r("d1", True, False, 0.3, "x"), _r("d1", True, True, 0.3), _r("d1", False, True, 0.3)]
    out = p.cell_matched(rows, dec, np.random.default_rng(0), n_boot=20)
    assert out["diff"] == pytest.approx(0.0)  # 区画 x には対照が無いので重みに入らない(入れば負に引かれる)


def test_run_once_guard(tmp_path, monkeypatch):
    out = tmp_path / "explore.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(p, "OUT", out)
    with pytest.raises(SystemExit):
        p.run(False)
