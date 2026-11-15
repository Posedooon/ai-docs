"""phase285 勝った騎手の同じ日の後の騎乗(reports/phase285_jockey_same_day_design.md)。11/15 に run して閉じたので tests/oneshot/ に移した(全体テストでは集めない)。"""

import numpy as np

import phase285_jockey_same_day as g


def _ride(key, post, fin=None, ab=None):
    return {"key": key, "post": post, "ab": ab, "fin": fin}


def test_prev_ride_only_20_minutes_before():
    """前の騎乗を「今回の 20 分前かそれより前」にする境を変えたら落ちる。20 分前は入り、19 分前・同じ時刻は入らない。"""
    st = g.day_states([_ride("a", "10:00", 1), _ride("x", "10:00", 9), _ride("b", "10:20", 5), _ride("c", "10:39", 5)])
    assert st["b"]["n_before"] == 2 and st["b"]["wins_before"] == 1
    assert st["c"]["n_before"] == 2
    assert st["a"]["n_before"] == 0 and st["x"]["n_before"] == 0


def test_scratch_dnf_and_previous_ride_only():
    """取消を騎乗に数える・中止を勝ちにする・直前を 1 つ前でなく前の全部で見る、のどれかに変えたら落ちる。"""
    st = g.day_states([_ride("w", "10:00", 1), _ride("s", "10:30", None, "取消"), _ride("f", "11:00", 1, "競走中止"),
                       _ride("l", "11:30", 4), _ride("n", "12:00", 2)])
    assert "s" not in st
    assert st["f"]["n_before"] == 1
    assert st["l"]["wins_before"] == 1 and st["l"]["prev_won"] is False
    assert st["n"]["prev_won"] is False and st["n"]["since_win"] == 3
    assert (g.state_band(st["n"]), g.prev_band(st["n"]), g.since_band(st["n"])) == ("1 勝", "直前 1着でない", "3 以上")


def test_no_momentum_gives_main_near_zero():
    """騎手の平均にその日の行(前の勝ちを含む)を入れたら、勢いの無い作り物で主がマイナス(約 −3pt)に寄って落ちる。"""
    rng = np.random.default_rng(20261115)
    jk, day, won, v = [], [], [], []
    for j in range(2000):
        for d in range(3):
            wins = 0
            for _ in range(6):
                is_win = rng.random() < 0.1
                top3 = is_win or rng.random() < 0.2 / 0.9
                jk.append(j)
                day.append(d)
                won.append(wins > 0)
                v.append(float(top3) - 0.3)
                wins += is_win
    jk, day, won, v = np.array(jk), np.array(day), np.array(won), np.array(v)
    est = g.won_main(v, jk, day, won, np.ones(len(v), dtype=bool), min_other=1)
    assert abs(est) < 0.015
