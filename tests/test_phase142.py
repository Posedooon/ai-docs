"""phase142 の計算の関数。"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase142_v4_value_bands as p  # noqa: E402


def test_market_win_normalized():
    q = p.market_win([2.0, 4.0, 4.0])
    assert q.sum() == pytest.approx(1.0) and q[0] == pytest.approx(0.5)


def test_band_edges():
    assert p.band_of(0.69) == "<0.7" and p.band_of(0.7) == "0.7-0.9"
    assert p.band_of(1.3) == "1.3-1.6" and p.band_of(1.6) == ">=1.6"


def test_is_value_rule():
    assert p.is_value(1.3, 0.05) and not p.is_value(1.29, 0.2) and not p.is_value(2.0, 0.049)


def test_boot_roi_point():
    r = p.boot_roi({"d1": [3.0, 2], "d2": [0.0, 2]}, np.random.default_rng(0), n_boot=200)
    assert r["roi"] == pytest.approx(0.75) and r["n"] == 4


def _rec(date, band, value, ret):
    return {"date": date, "pop_band": band, "value": value, "win_ret": ret}


def test_pop_matched_weights_by_flag_bands():
    recs = [_rec("d1", "1", True, 2.0), _rec("d1", "1", False, 0.0), _rec("d1", "1", False, 1.0),
            _rec("d2", "8-10", False, 10.0), _rec("d2", "8-10", False, 0.0)]
    out = p.pop_matched(recs, "win_ret", np.random.default_rng(0), n_boot=100)
    # 当てはまるのは 1 番人気の帯だけ → 比べる相手は 1 番人気の帯の全馬(3 頭で 3.0 → 1.0)
    assert out["roi_value"] == pytest.approx(2.0) and out["roi_same_pop"] == pytest.approx(1.0)


def test_pop_matched_skips_missing_payout():
    recs = [_rec("d1", "1", True, None), _rec("d1", "1", True, 1.0)]
    out = p.pop_matched(recs, "win_ret", np.random.default_rng(0), n_boot=50)
    assert out["n"] == 1


def test_run_once_guard(tmp_path, monkeypatch):
    out = tmp_path / "explore.json"
    out.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(p, "OUT", out)
    with pytest.raises(SystemExit):
        p.run()


def test_window_guard():
    import db_window_nar as dwn

    with pytest.raises(dwn.WindowError):
        p.window_ids("2026-06-01", "2026-07-01")  # 取り置きにかかる end は止まる
    with pytest.raises(SystemExit):
        p.check_in_window(["a", "b"], {"a"})
    p.check_in_window(["a"], {"a", "b"})


def test_p122_settings_reads_chosen():
    st = p.p122_settings()
    assert st["chosen"] == ("G4", "G7") and st["l2_v4"] > 0 and st["l2_m0"] > 0
