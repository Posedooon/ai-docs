"""phase73 地方の3着内率の表示の補正。合成のデータはテスト専用。"""

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import nar_display as nd  # noqa: E402

ISO = {"x": [0.0, 0.2, 0.5, 1.0], "y": [0.0, 0.1, 0.5, 1.0], "sha256": "t"}  # 弱い側だけ下げる合成の g


def _cfg(tmp_path, frm="2026-10-16"):
    p = tmp_path / "top3.json"
    p.write_text(json.dumps({"versions": [{"from": frm, "iso": ISO}]}), encoding="utf-8")
    return p


def _horses(n=6):
    w = np.array([n - i for i in range(n)], dtype=float)
    w /= w.sum()
    return [{"horse_number": i + 1, "win": float(x), "top2": float(min(0.9, x * 1.9)), "top3": float(min(0.95, x * 2.7)),
             "scratched": False, "top3_max": i == 0} for i, x in enumerate(w)]


def test_apply_bounds_and_order():
    hs = _horses()
    win, t2, t3 = ([h[k] for h in hs] for k in ("win", "top2", "top3"))
    n2, n3 = nd.apply_top3_display(win, t2, t3, ISO)
    assert np.all(np.array(win) <= n2 + 1e-12) and np.all(n2 <= n3 + 1e-12) and np.all(n3 <= nd.TOP3_CAP)
    assert list(np.argsort(-n3)) == list(np.argsort(-np.array(t3)))  # 単調: 並びは変わらない
    assert n3[-1] < t3[-1]  # 弱い馬は下がる
    s2, s3 = nd.apply_top3_display(win[:3], t2[:3], t3[:3], ISO)
    assert list(s3) == t3[:3]  # 3 頭以下はそのまま


def test_display_horses_versions_and_raw_kept(tmp_path):
    p = _cfg(tmp_path)
    hs = _horses()
    assert nd.display_horses(hs, "2026-10-15", p) is hs  # 版の前の日は補正なし
    out = nd.display_horses(hs, "2026-10-16", p)
    assert out is not hs and hs[-1]["top3"] == out[-1]["top3_raw"] and out[-1]["top3"] < hs[-1]["top3"]
    assert sum(h["top3_max"] for h in out) == 1 and out[0]["top3_max"]
    assert nd.marks(out)[0][1]["horse_number"] == 1
    assert nd.load_top3_display("2026-10-16", tmp_path / "none.json") is None


def test_display_horses_skips_scratched(tmp_path):
    hs = _horses(6)
    hs[5].update(scratched=True, win=None, top2=None, top3=None)
    out = nd.display_horses(hs, "2026-10-16", _cfg(tmp_path))
    assert out[5]["top3"] is None and "top3_raw" not in out[5]


def test_rules_main_requires_iso(tmp_path, monkeypatch):
    import nar_rules
    monkeypatch.setattr(nd, "TOP3_DISPLAY_PATH", tmp_path / "none.json")
    try:
        nar_rules.main(["--from", "2026-10-16"])
    except SystemExit as e:
        assert "補正" in str(e)
    else:
        raise AssertionError("補正が無いのに版を作った")
