"""phase81 経験則の探索の判定のテスト(合成データ、DB・ネットワークなし)。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase81_lore_explore as le  # noqa: E402


def test_weight_and_sire():
    assert le.j_weight("重", 480) is True and le.j_weight("不良", 481) is False
    assert le.j_weight("稍重", 450) is None and le.j_weight("重", None) is None
    assert le.j_weight("良", 470, want_heavy=False) is True and le.j_weight("重", 470, want_heavy=False) is None
    assert le.j_sire("重", "パイロ") is True and le.j_sire("不良", "キタサンブラック") is False
    assert le.j_sire("重", None) is None and le.j_sire("良", "コパノリッキー", want_heavy=False) is True


def test_nori_yamamoto_tatsushiro():
    assert le.j_nori("06", "横山典", 2) is True and le.j_nori("06", "横山典", 3) is False
    assert le.j_nori("05", "横山典", 1) is None and le.j_nori("06", "横山武", 1) is None
    assert le.j_nori_vs_others("06", "横山典", 1) is True and le.j_nori_vs_others("06", "ルメー", 2) is False
    assert le.j_nori_vs_others("06", "横山典", 3) is None
    assert le.j_yamamoto("35", "山本聡哉", 3) is True and le.j_yamamoto("36", "山本聡紀", 1) is False
    assert le.j_yamamoto("35", "山本聡哉", 4) is None and le.j_yamamoto("44", "山本聡哉", 1) is None
    assert le.j_yamamoto("35", "山本聡哉", 2, max_pop=1) is None
    assert le.j_tatsushiro("44", 1800, "達城龍次") is True and le.j_tatsushiro("44", 2000, "他") is False
    assert le.j_tatsushiro("44", 1600, "達城龍次") is None and le.j_tatsushiro("44", 1800, "達城龍次", 2000) is None


def test_make_rows_uses_period_and_popularity_from_odds():
    import horse_aptitude as ha
    run = lambda hid, n, odds, fin: ha.Runner(hid, n, fin, None, None, None, odds, exp3=0.3, expw=0.1)  # noqa: E731
    r_in = ha.RaceRec("r1", "2022-05-01", "06", "芝", 1600, "重", [run("a", 1, 2.0, 1), run("b", 2, 5.0, 4)])
    r_out = ha.RaceRec("r2", "2025-05-01", "06", "芝", 1600, "重", [run("c", 1, 2.0, 1)])
    ents = {("r1", "a"): {"jockey": "横山典", "pp": 1, "bw": 470}, ("r1", "b"): {"jockey": "他", "pp": 2, "bw": 500}}
    rows = le.make_rows([r_in, r_out], ("2021-01-01", "2024-12-31"), ents, None,
                        {"H038": lambda r, x, e, s, p: le.j_weight(r.condition, e.get("bw")),
                         "H040": lambda r, x, e, s, p: le.j_nori(r.track, e.get("jockey"), e.get("pp"))})
    assert [rw.horse_id for rw in rows] == ["a", "b"]  # 期間の外のレースは入らない
    assert [rw.flags["H038"] for rw in rows] == [True, False] and [rw.flags["pop"] for rw in rows] == [1, 2]
    assert [rw.flags["H040"] for rw in rows] == [True, None]


def test_flag_excess():
    rows = [SimpleNamespace(flags={"H": True}, top3=True, exp3=0.4, date="2022-01-01"),
            SimpleNamespace(flags={"H": True}, top3=False, exp3=0.2, date="2022-01-02"),
            SimpleNamespace(flags={"H": False}, top3=True, exp3=0.5, date="2022-01-02")]
    r = le.flag_excess(rows, "H", np.random.default_rng(0), 100)
    assert r["n"] == 2 and abs(r["mean"] - 0.2) < 1e-12
    assert le.flag_excess(rows, "X", np.random.default_rng(0), 100) == {"n": 0}
