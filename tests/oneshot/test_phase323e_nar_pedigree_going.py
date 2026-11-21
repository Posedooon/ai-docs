"""phase323e 地方の血統 × 馬場のテスト(設計 6 章の 5 本。作り物のデータだけで、本物の DB は開かない)。11/22 の counts で閉じたので tests/oneshot/ に移した(ユーザー 11/22「うつす」。全体テストでは集めない)。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import phase323_pedigree_going as g323  # noqa: E402
import phase323e_nar_pedigree_going as t  # noqa: E402


def _cols(rows):
    """rows: (馬, 父, 場, 馬場, 距離帯, 値)。"""
    a = list(zip(*rows))
    return {"hid": np.array(a[0]), "sire": np.array(a[1]), "track": np.array(a[2]),
            "grp": np.array([t.group_of(x, "ダート") for x in a[2]]), "g4": np.array(a[3]), "band": np.array(a[4]),
            "jra": np.zeros(len(rows), dtype=bool), "vals": np.array(a[5], dtype=float)[:, None],
            "birth": {"H1": "2020", "H2": "2020", "H3": "2021", "H4": "2020"}}


def test_groups_and_main_going():
    """帯広・芝を入れる、稍重を主の道悪に混ぜる、場の群を取り違えると落ちる。"""
    assert t.group_of("65", "ダート") is None and t.group_of("35", "芝") is None
    assert t.group_of("43", "ダート") == "遅くなる群" and t.group_of("50", "ダート") == "遅くなる群"
    assert t.group_of("44", "ダート") == "速くなる群" and t.group_of("54", "ダート") == "速くなる群"
    wet, good = t.arm(np.array(["稍重", "重", "不良", "良"]))
    assert wet.tolist() == [False, True, True, False] and good.tolist() == [False, False, False, True]


def test_only_main_venue_runs():
    """馬の主な場の外の走を馬の中の差に混ぜると落ちる(場をまたいで良と道悪を比べない)。"""
    rows = [("H1", "S1", "44", "良", "〜1200", 0), ("H1", "S1", "44", "良", "〜1200", 0), ("H1", "S1", "44", "重", "〜1200", 1),
            ("H1", "S1", "42", "重", "〜1200", -5),
            ("H2", "S2", "44", "良", "〜1200", 0), ("H2", "S2", "44", "良", "〜1200", 0), ("H2", "S2", "44", "重", "〜1200", 0)]
    c = t.cell(_cols(rows), "速くなる群")
    i = list(c["hid"]).index("H1")
    assert c["venue"][i] == "44"
    assert c["d"][i, 0] == pytest.approx(0.5)      # 44 の走だけなら 1 − 0、場の平均 0.5 を引いて 0.5(42 を混ぜると −1)


def test_permutation_stays_in_strata():
    """付け替えが「主な場 × 生まれ年 × 主な距離帯」の層をまたぐと落ちる。"""
    rows = []
    for h, s, tr, b in (("H1", "S1", "44", "〜1200"), ("H2", "S2", "44", "〜1200"), ("H3", "S3", "44", "〜1200"),
                        ("H4", "S4", "44", "1501〜1800")):
        rows += [(h, s, tr, "良", b, 0), (h, s, tr, "不良", b, 0)]
    c = t.cell(_cols(rows), "速くなる群")
    st = dict(zip(c["hid"], c["strata"]))
    assert st["H1"] == st["H2"] != st["H3"] and st["H1"] != st["H4"]   # H3 は生まれ年、H4 は距離帯が違う
    rng = np.random.default_rng(0)
    for _ in range(50):
        pi = g323.permute_labels(c["pi"], rng, c["strata"])
        for k in np.unique(c["strata"]):
            m = c["strata"] == k
            assert sorted(pi[m]) == sorted(c["pi"][m])


def test_carry_drops_central_table_horses():
    """向きの一致の比べに中央の表に入った馬が残ると落ちる。"""
    rows = [(h, "S1", "44", g, "〜1200", 0) for h in ("H1", "H2") for g in ("良", "重")]
    c = t.cell(_cols(rows), "速くなる群", horses={"H1"})
    assert list(c["hid"]) == ["H2"]


def test_guards(tmp_path):
    """開始の行がちょうど 1 つでない、窓が 2026-06-30 を越える、地方の DB を書いている最中、門 1 の本数を越えるのに動くと落ちる。"""
    ch6 = "## 6. 表示が登録\n"
    t.ledger_guard(ch6 + t.LEDGER_MARK)
    for text in (ch6, ch6 + t.LEDGER_MARK * 2, t.LEDGER_MARK + ch6):
        with pytest.raises(SystemExit):
            t.ledger_guard(text)
    with pytest.raises(t.WindowError):
        t.window_guard("2026-07-01", None)
    with pytest.raises(t.WindowError):
        t.window_guard("2026-06-30", "2026-07-02")
    db = tmp_path / "nar.db"
    db.write_bytes(b"")
    old = time.time() - 3600
    os.utime(db, (old, old))
    t.nar_idle_guard(db)
    (tmp_path / "nar.db-journal").write_bytes(b"")
    with pytest.raises(SystemExit):
        t.nar_idle_guard(db)
    ok = {k: {"速くなる群": 10, "遅くなる群": 10, "carry": 20} for k in ("none", "kappa")}
    assert t.gate1_passed(ok)
    assert not t.gate1_passed({**ok, "day": {"速くなる群": 11, "遅くなる群": 0, "carry": 0}})
