"""phase338 ばんえいの 60 分前のオッズの確かめ(テスト 2 本: 合計から抜く馬・動いたかの境)。"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase338_banei_sale_check as sc  # noqa: E402


def test_book_sum_skips_scratched_and_missing():
    """取消の印の馬・単勝の無い馬を合計に入れるように変えると落ちる(入れると C の割合が実際より低く出る)。"""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE snap_win (snap_id INTEGER, horse_number INTEGER, win_odds REAL, scratched INTEGER)")
    conn.executemany("INSERT INTO snap_win VALUES (1,?,?,?)", [(1, 2.0, 0), (2, 4.0, 0), (3, 4.0, 1), (4, None, 0)])
    odds = sc.odds_of(conn, 1)
    assert set(odds) == {1, 2}
    assert sc.book_sum(odds) == 0.75


def test_moved_needs_only_one_horse_and_ignores_missing():
    """「1 頭でも違えば動いた」を全頭や過半に変える、または片方にしか無い馬を違いに数えると落ちる。"""
    base = {1: 2.0, 2: 5.0, 3: 30.0}
    assert sc.moved(base, {1: 2.0, 2: 5.0, 3: 30.0}) is False
    assert sc.moved(base, {1: 2.0, 2: 5.0, 3: 29.9}) is True
    assert sc.moved(base, {1: 2.0, 2: 5.0}) is False  # 3 番は 30 分前に単勝が無い(取消など)= 違いに数えない
    assert sc.moved(base, {9: 1.5}) is None
