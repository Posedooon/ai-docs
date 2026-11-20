"""phase312 の当てはめ・門の道具の守り(門の後に表示の部品を作るときのテストとは別)。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import phase312_v2_popfix as pf  # noqa: E402


def test_combine_identity_and_market():
    """係数 (1, 0) で予想2 の数字に、(0, 1) で市場の数字に戻らなければ、直しの式を取り違えている → 落ちる。"""
    p = np.array([0.5, 0.3, 0.2])
    q = np.array([0.2, 0.3, 0.5])
    assert np.allclose(pf.combine(p, q, 1.0, 0.0), p)
    assert np.allclose(pf.combine(p, q, 0.0, 1.0), q)


def test_gate_needs_review_and_windows_are_apart():
    """門は Fable の再レビューの後だけ。当てはめの窓・読み込みが門の窓に入ったら、門の窓を先に読むことになる → 落ちる。"""
    with pytest.raises(RuntimeError):
        pf.gate(after_review=False)
    pf.check_windows()
    assert pf.FIT_LOAD[1] < pf.GATE_WINDOW[0] and pf.GATE_WINDOW[1] < pf.V2_TRAIN_START


def test_gate_stops_when_fit_cells_are_out_of_line(tmp_path, monkeypatch):
    """当てはめた窓の 5 マスが線の外なら門に進まない決め(設計 1 章)。門がこの決めを素通りして門の窓を読んだら → 落ちる。"""
    import json
    monkeypatch.setattr(pf, "OUT_DIR", tmp_path)
    (tmp_path / "fit.json").write_text(json.dumps({"当てはめの後の決め(読む前に固定、設計 1 章)": {
        "全体の 5 マスが線の中(偽なら門に進まない)": False}, "係数": {}}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(pf, "load", lambda *a, **k: (_ for _ in ()).throw(AssertionError("門の窓を読んだ")))
    with pytest.raises(RuntimeError, match="線の外"):
        pf.gate(after_review=True)
