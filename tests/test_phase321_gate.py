"""phase321 門の道具(scripts/phase321_gate.py)のテスト。1 回だけの判定の道具の、別々の壊れ方を 1 本ずつ(設計 6 章)。"""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase321_gate as g  # noqa: E402
import track_bias_live as tbl  # noqa: E402


def test_periods_never_read_holdout():
    """門の期間の終わりを 2026-07-01 以降に動かすと落ちる(地方の取り置き 2026-07〜09 を読まない守り)。"""
    g.check_periods(g.PERIODS)
    with pytest.raises(SystemExit):
        g.check_periods({"主": ("2026-01-01", "2026-07-01")})


def test_pass_line_boundaries():
    """合否の線(κ の区間の下限 > 0 かつ点推定 ≥ 0.5)を緩めるか締めると落ちる。"""
    assert g.passes(0.0001, 0.5)
    assert not g.passes(0.0, 0.9)
    assert not g.passes(0.1, 0.4999)
    assert not g.passes(None, 0.9)


def _race(rid: str, top3_nums: tuple, n: int = 8) -> NS:
    fin = {num: k + 1 for k, num in enumerate(top3_nums)}
    runners = [NS(number=i, finish=fin.get(i, 5), top3=1 if i in fin else 0, exp3=3 / n) for i in range(1, n + 1)]
    return NS(race_id=rid, date="2026-02-01", track="44", surface="ダート", distance=1200, runners=runners)


def test_bias_rows_match_live_prior_cut():
    """b の前のレースの切り方を表示(nar_bias_live.compute)からずらすと落ちる: 主は今回より前の全部、参考は R−2 以前だけ。"""
    r1, r2, r3 = _race("202644020101", (1, 2, 3)), _race("202644020102", (6, 7, 8)), _race("202644020103", (1, 4, 8))
    out = g.bias_rows([r3, r1, r2], "2026-02-01", "2026-02-01")
    rr1, rr2 = tbl.race_r(r1, False), tbl.race_r(r2, False)
    assert out[r3.race_id]["b_all"] == pytest.approx(tbl.b_day([(rr1, 0.0), (rr2, 0.0)]))
    assert out[r3.race_id]["b_r2"] == pytest.approx(tbl.b_day([(rr1, 0.0)]))
    assert out[r1.race_id]["b_all"] is None and out[r2.race_id]["b_r2"] is None
