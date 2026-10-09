import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import h009_escape_pressure as hp  # noqa: E402
import h013_field_style_pace as h13  # noqa: E402


def test_composition_counts_front_at_threshold():
    # 0.25 ちょうど(過去1走で毎回先頭の馬)は前に行きたい馬に数える
    c = h13.composition([0.25, 0.1, 0.3, 0.6, 0.9, 0.5], [0.5, 0.2, 0.1, 0.05, 0.05, 0.1])
    assert c["n_front"] == 2
    assert c["share_front"] == pytest.approx(2 / 6)
    assert c["p_max"] == pytest.approx(0.5)
    assert c["p_gap"] == pytest.approx(0.3)
    assert c["EP_race"] == pytest.approx(1.0 - 0.5)
    assert c["sd_front5"] == pytest.approx(np.std([0.1, 0.25, 0.3, 0.5, 0.6]))


def test_composition_ignores_order():
    a, p = [0.2, 0.7, 0.4, 0.1, 0.9], [0.1, 0.3, 0.2, 0.05, 0.4]
    c1 = h13.composition(a, p)
    c2 = h13.composition(a[::-1], p[::-1])
    assert c1 == pytest.approx(c2)


def test_ep_race_matches_h009_without_q():
    p = np.array([0.4, 0.3, 0.1, 0.05, 0.02])
    _m, _ep, ep_race = hp.race_pressure(p, np.zeros(5), use_q=False)
    assert h13.composition([0.5] * 5, p)["EP_race"] == pytest.approx(ep_race)


def test_same_day_result_not_used():
    # 判定の日 d と同じ日の走(他のレースの結果)は逃げる確率に入らない
    st = hp.EscapeState()
    st.update_day([("h1", "2024-05-01", 0.0, True, None, 0.2)])
    before = st.horse("h1", "2024-05-05", ks=(hp.K_SHRINK,))["p"]
    st.update_day([("h1", "2024-05-05", 0.0, True, None, 0.2)])
    after = st.horse("h1", "2024-05-05", ks=(hp.K_SHRINK,))["p"]
    assert before == pytest.approx(after)


def test_going_and_class_bands():
    assert [h13.going_band(t) for t in ("良", "稍重", "重", "不良", None)] == [0, 1, 2, 2, 0]
    assert h13.class_band("３歳未勝利", "") == 0
    assert h13.class_band("３歳以上２勝クラス", "なんとか特別") == 1
    assert h13.class_band("３歳以上オープン", "なんとかステークス") == 2


def test_build_refuses_2026():
    with pytest.raises(RuntimeError):
        h13.build(end="2026-01-31")


def test_judge_not_available(monkeypatch):
    with pytest.raises(SystemExit):
        h13.main(["--judge"])
