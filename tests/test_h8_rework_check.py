"""phase40 H8 の作り直しの部品のテスト(合成データ)。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import h8_rework_check as h8  # noqa: E402
import horse_aptitude as ha  # noqa: E402


def run(d, po, surf="芝"):
    return (d, "rid", 1, po, 450, 1600, surf)


def test_escape_status_rules():
    runs = [run("2024-01-01", "1-1-1-1"), run("2024-02-01", "5-5"), run("2024-03-01", "3-3"), run("2024-04-01", "4-4")]
    assert h8.escape_status(runs, "2024-05-01") == (False, 3)  # 直近3つ(2〜4月)に逃げなし
    assert h8.escape_status(runs, "2024-03-15") == (True, 3)
    # 障害・直線(値が1つ)・365 日超は数えない。判定できる走が2未満なら None
    r2 = [run("2023-01-01", "1-1"), run("2024-01-01", "1-1", surf="障害"), run("2024-02-01", "1"), run("2024-03-01", "2-2")]
    assert h8.escape_status(r2, "2024-04-01") == (None, 1)
    # 同じ日の走は使わない。365 日ちょうどは含む
    r3 = [run("2023-04-01", "1-1"), run("2024-01-01", "3-3"), run("2024-04-01", "1-1")]
    assert h8.escape_status(r3, "2024-03-31") == (True, 2)  # 2023-04-01 はちょうど 365 日前で含む
    assert h8.escape_status(r3, "2024-04-01") == (None, 1)  # 同じ日の走は使わず、2023-04-01 は 366 日前で含まない
    # 1・2角だけの定義(値が3つ以上): 2角しかない走の「1」は数えない
    r4 = [run("2024-01-01", "1-1"), run("2024-02-01", "3-3-3"), run("2024-03-01", "4-4-4-4")]
    assert h8.escape_status(r4, "2024-04-01", min_values=3) == (False, 2)


def test_tercile_and_straight():
    assert h8.tercile(-0.5) == "内" and h8.tercile(0.5) == "外" and h8.tercile(0.0) == "中"
    r = SimpleNamespace(track="04", surface="芝", distance=1000)
    assert h8.straight_race(None, r) and h8.straight_race("直", SimpleNamespace(track="05", surface="芝", distance=1600))


def _row(date, flag, g, e, exp3=0.3, hid="h"):
    rw = ha.Row("r", date, hid, exp3, 0.1, e + exp3 >= 0.5, False, float("nan"), float("nan"))
    rw.flags = {"H8": flag, "k": g, "head": 12, "tercile": "内"}
    return rw


def test_did_recovers_group_difference():
    rng = np.random.default_rng(0)
    rows = []
    for d in range(200):
        date = f"2024-{1 + d % 12:02d}-{1 + d % 28:02d}"
        for g in (0, 1):
            for flag in (True, False):
                for _ in range(3):
                    p = 0.3
                    eff = (-0.10 if (flag and g == 1) else 0.0)
                    hit = rng.random() < p + eff
                    rw = ha.Row("r", date, f"h{d}{g}", p, 0.1, hit, False, float("nan"), float("nan"))
                    rw.flags = {"H8": flag, "k": g}
                    rows.append(rw)
    r = h8.did(rows, lambda rw: rw.flags["k"], np.linspace(0.1, 0.9, 9), np.random.default_rng(0), 500)
    assert r["did"] == pytest.approx(-0.10, abs=0.05) and r["ci95"][1] < 0


def test_split_rule():
    mk = lambda ks: [SimpleNamespace(flags={"k": k}) for k in ks]  # noqa: E731
    assert h8.split_rule(mk([0, 0, 1, 2]))["cut"] == 1  # k=0 が 50%
    assert h8.split_rule(mk([0, 1, 1, 2, 2, 3, 3, 1]))["cut"] == 2  # k=0 が 12.5% < 25%


def test_build_rows_counts_competitors_excluding_self_and_scratched():
    def runner(hid, num):
        return SimpleNamespace(horse_id=hid, number=num, exp3=0.3, expw=0.1, top3=False, win=False, finish=5, odds=5.0)

    r = SimpleNamespace(race_id="202405020101", date="2024-05-01", track="05", surface="ダート", distance=1400,
                        runners=[runner("a", 1), runner("b", 2), runner("c", 3)], win_pay={}, place_pay={},
                        has_win_pay=False, has_place_pay=False)
    esc_win = [("2024-04-01", "x", 1, "1-1", 450, 1400, "ダート"), ("2024-03-01", "y", 3, "2-2", 450, 1400, "ダート")]
    esc_win.sort()
    runs = {"a": esc_win, "b": esc_win, "c": [("2024-03-01", "y", 3, "5-5", 450, 1400, "ダート"), ("2024-04-01", "x", 1, "4-4", 450, 1400, "ダート")]}
    rows = {rw.horse_id: rw for rw in h8.build_rows([r], ("2024-01-01", "2024-12-31"), runs, {}, {})}
    assert rows["a"].flags["H8"] is True and rows["a"].flags["k"] == 1  # b だけが競合(自分は数えない)
    assert rows["a"].flags["multi_flag"] is True  # a と b の2頭が前走逃げ勝ち
    assert rows["c"].flags["H8"] is False  # 前走 逃げずに1着 = 対照
