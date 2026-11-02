"""phase38 当日の内外の偏りの部品のテスト(合成データ)。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import track_bias_check as tb  # noqa: E402


def test_rnum_and_positions():
    assert tb.rnum("202405020311") == 11
    c = tb.positions([1, 2, 4, 5])  # 3番が取消でも −0.5〜+0.5
    assert c.min() == pytest.approx(-0.5) and c.max() == pytest.approx(0.5) and len(c) == 4


def _runner(num, top3, exp3=0.3):
    return SimpleNamespace(number=num, top3=top3, exp3=exp3, finish=(1 if top3 else 9))


def _race(rid, date, runners, track="05", surface="芝", dist=1600):
    return SimpleNamespace(race_id=rid, date=date, track=track, surface=surface, distance=dist, runners=runners, condition="良")


def _field(inner_wins: bool):
    # 10頭、3頭が3着内。内の3頭か外の3頭
    win = {1, 2, 3} if inner_wins else {8, 9, 10}
    return [_runner(i, i in win) for i in range(1, 11)]


def test_b_day_uses_only_earlier_races_same_day_track_surface():
    races = [_race("202405020301", "2024-05-01", _field(True)),
             _race("202405020302", "2024-05-01", _field(True)),
             _race("202405020303", "2024-05-01", _field(False)),
             _race("202405020304", "2024-05-01", _field(True), surface="ダート"),
             _race("202409020305", "2024-05-01", _field(False), track="09")]
    rs = {x["race_id"]: x for x in tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]}
    assert rs["202405020301"]["b_day"] is None  # 前のレースなし
    b3 = rs["202405020303"]["b_day"]
    assert b3 is not None and b3 < 0  # 前の2レースは内が来た(r < 0)
    # 今回(3R)の結果を変えても 3R の b_day は変わらない
    races[2] = _race("202405020303", "2024-05-01", _field(True))
    rs2 = {x["race_id"]: x for x in tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]}
    assert rs2["202405020303"]["b_day"] == pytest.approx(b3)
    assert rs["202405020304"]["b_day"] is None and rs["202409020305"]["b_day"] is None  # 別の芝ダ・別の場は混ぜない


def test_straight_course_excluded_and_shrinkage():
    races = [_race("202404020101", "2024-05-01", _field(True)), _race("202404020102", "2024-05-01", _field(True))]
    rs = tb.build(races, ("2024-01-01", "2024-12-31"), {"202404020101": "直"}, {})["races"]
    assert [x["race_id"] for x in rs] == ["202404020102"] and rs[0]["b_day"] is None


def test_b_prev_same_kai_within_14_days():
    races = [_race("202405020101", "2024-05-04", _field(True)), _race("202405020201", "2024-05-05", _field(False)),
             _race("202405030101", "2024-05-11", _field(False))]  # 3つ目は別の回
    rs = {x["race_id"]: x for x in tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]}
    assert rs["202405020101"]["b_prev"] is None and rs["202405020201"]["b_prev"] < 0
    assert rs["202405030101"]["b_prev"] is None


def test_placebo_uses_other_days_only():
    # 日ごとに偏りの向きがランダムで、日の中では続く → 本物の γ > 0、別の日の b を当てる偽の γ は 0 前後
    rng = np.random.default_rng(2)
    races = []
    for d in range(1, 29):
        inner = rng.random() < 0.5
        for R in range(1, 9):
            races.append(_race(f"20240502{d:02d}{R:02d}", f"2024-05-{d:02d}", _field(inner if rng.random() < 0.9 else not inner)))
    rs = tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]
    g = tb.carry(rs, "b_day", np.random.default_rng(0), 300)["gamma"]
    p = tb.placebo(rs, "b_day", g, n=100)
    assert g > p["q975"] and abs(p["mean"]) < g / 2


def test_carry_detects_persistence():
    rng = np.random.default_rng(1)
    races = []
    for d in range(60):
        date = f"2024-{1 + d // 28:02d}-{1 + d % 28:02d}"
        inner = rng.random() < 0.5
        for R in range(1, 9):
            races.append(_race(f"2024050201{R:02d}"[:10] + f"{R:02d}", date, _field(inner if rng.random() < 0.85 else not inner)))
    rs = tb.build(races, ("2024-01-01", "2024-12-31"), {}, {})["races"]
    r = tb.carry(rs, "b_day", np.random.default_rng(0), 500)
    assert r["gamma"] > 0 and r["ci95"][0] > 0


# ---- phase39 9章: 前向きの判定の規則(合成の値だけ。2026-10-10 以降の実データは使わない) ----
def _res(gamma, lo, se, n=600, days=26, a="0.01", up=None):
    up = gamma + 3 * se if up is None else up
    return {"n_races": n, "n_days": days, "gamma": gamma, "lower_boot": {a: lo}, "upper_boot": {a: up}, "se_boot": se}


def test_forward_verdict_order_and_boundaries():
    v = tb.forward_verdict
    assert v(_res(0.3, 0.05, 0.08), 1, 0.0).startswith("合格")
    assert v(_res(0.3, 0.05, 0.2), 1, 0.0).startswith("判定できない")  # 正規近似の下限が 0 以下なら合格にしない
    assert v(_res(0.3, -0.01, 0.05), 1, 0.0).startswith("判定できない")  # ブートストラップの下限が 0 以下
    # 逆向き: 推定 < 0 かつ 2つの上限(ブートストラップ・正規近似)がどちらも開発期間の γ = 0.104 より下(phase39 9.8)
    assert v(_res(-0.2, -0.4, 0.03, up=0.0), 1, 0.0).startswith("逆向き")  # 正規近似の上限 −0.2 + 2.49·0.03 < 0.104
    assert v(_res(-0.1, -0.3, 0.1, up=0.0), 1, 0.0).startswith("判定できない")  # 正規近似の上限 −0.1 + 2.49·0.1 ≥ 0.104
    assert v(_res(-0.2, -0.4, 0.03, up=0.11), 1, 0.0).startswith("判定できない")  # ブートストラップの上限が 0.104 以上
    assert v(_res(-0.05, -0.15, 0.02, up=0.0, n=900, days=40, a="0.04"), 2, 0.0).startswith("逆向き")
    assert v(_res(0.0, -0.2, 0.1), 1, 0.0).startswith("判定できない")  # γ = 0 ちょうどは逆向きにしない
    # 件数不足は逆向きにしない
    assert v(_res(-0.5, -0.9, 0.1, n=299), 1, 0.0) == "判定不能(件数不足)"
    assert v(_res(-0.5, -0.9, 0.1, days=14), 1, 0.0) == "判定不能(件数不足)"
    assert v(_res(0.3, 0.1, 0.05, n=899, days=60, a="0.04"), 2, 0.0) == "判定不能(件数不足)"
    assert v(_res(0.3, 0.1, 0.05, n=900, days=40, a="0.04"), 2, 0.0).startswith("合格")
    assert v(_res(0.3, 0.1, 0.05), 1, 0.021) == "判定不能(データの欠け)"
    assert tb.ALPHA[1] + tb.ALPHA[2] <= 0.05  # 全体の第一種の過誤率の上限(ボンフェローニ)


def test_forward_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(tb, "OUT_DIR", tmp_path)
    with pytest.raises(RuntimeError):
        tb.forward_guard(1, "2026-12-28")  # 期間中は計算しない
    tb.forward_guard(1, "2026-12-29")
    with pytest.raises(RuntimeError):
        tb.forward_guard(2, "2027-06-27")
    with pytest.raises(RuntimeError):
        tb.forward_guard(2, "2027-06-28")  # 1回目が無い
    f1 = tmp_path / "forward.json"
    for v, ok in (("合格(確認できた)", False), ("逆向き(表示を外す)", False), ("判定できない(向きは同じか 0、区間が 0 を含む)", True),
                  ("判定不能(件数不足)", True)):
        f1.write_text('{"verdict": "%s"}' % v, encoding="utf-8")
        if ok:
            tb.forward_guard(2, "2027-06-28")
        else:
            with pytest.raises(RuntimeError):
                tb.forward_guard(2, "2027-06-28")
    (tmp_path / "forward2.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError):
        tb.forward_guard(2, "2027-06-28")  # 2回目も1回だけ
    f1.unlink()
    (tmp_path / "forward.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError):
        tb.forward_guard(1, "2027-01-05")  # 1回目も1回だけ


def test_missing_rate_and_carry_alphas():
    import sqlite3
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id, date, track_code)")
    c.executemany("INSERT INTO races VALUES (?,?,?)", [(f"a{i}", "2026-10-10", "05") for i in range(12)] +
                  [(f"b{i}", "2026-10-10", "08") for i in range(11)])
    m = tb.missing_rate(c, ("2026-10-10", "2026-10-11"))
    assert m["missing_races"] == 1 and m["rate"] == pytest.approx(1 / 24)
    rng = np.random.default_rng(0)
    rs = []
    for d in range(30):
        for _ in range(10):
            cc = tb.positions(list(range(1, 11)))
            b = rng.normal(0, 0.1)
            rs.append({"date": f"d{d:02d}", "b_day": b, "c": cc, "e": 0.5 * b * cc + rng.normal(0, 0.3, 10), "base": 0.0})
    r = tb.carry(rs, "b_day", np.random.default_rng(0), n_boot=500, alphas=(0.01,))
    assert "0.01" in r["lower_boot"] and r["se_boot"] > 0 and r["lower_boot"]["0.01"] < r["gamma"]


def test_forward_bounds_and_negative_undecided_goes_to_second_look(tmp_path, monkeypatch):
    from scipy.stats import t
    r = _res(0.05, -0.1, 0.1, up=0.3)
    b = tb.forward_bounds(r, 1)
    assert b["alpha"] == 0.01 and b["t"] == pytest.approx(t.ppf(0.99, 25))
    assert b["lower_norm"] == pytest.approx(0.05 - b["t"] * 0.1) and b["upper_norm"] == pytest.approx(0.05 + b["t"] * 0.1)
    assert tb.forward_bounds(_res(0.05, -0.1, 0.1, days=40, a="0.04", up=0.3), 2)["t"] == pytest.approx(t.ppf(0.96, 39))
    assert tb.GAMMA_DEV == 0.104
    # 推定がマイナスでも逆向きの条件を満たさなければ「判定できない」→ 2回目の対象
    v = tb.forward_verdict(_res(-0.1, -0.3, 0.1, up=0.0), 1, 0.0)
    assert v.startswith("判定できない")
    monkeypatch.setattr(tb, "OUT_DIR", tmp_path)
    (tmp_path / "forward.json").write_text('{"verdict": "%s"}' % v, encoding="utf-8")
    tb.forward_guard(2, "2027-06-28")
    (tmp_path / "forward.json").write_text('{"verdict": "%s"}' % tb.forward_verdict(_res(-0.2, -0.4, 0.03, up=0.0), 1, 0.0),
                                           encoding="utf-8")
    with pytest.raises(RuntimeError):
        tb.forward_guard(2, "2027-06-28")  # 1回目が逆向きなら2回目はしない
