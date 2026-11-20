"""記録の無い札の数え直し 3 回目の道具(reports/phase49_logs/tag_peek_2026-12-27.py、設計 reports/drafts/p161_recount_exclusions.md 7 章)の、
外した馬の数え。作り物のデータだけ(DB・台帳・記録は読まない)。"""
from __future__ import annotations

import importlib.util
from collections import defaultdict
from pathlib import Path

_P = Path(__file__).resolve().parents[2] / "reports" / "phase49_logs" / "tag_peek_2026-12-27.py"
_spec = importlib.util.spec_from_file_location("tag_peek_2026_12_27", _P)
t = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(t)


def test_excluded_plus_rest_equals_all():
    """外した頭数 + 残りの頭数が全体の頭数と合わなくなったら落ちる(理由が重なる馬を 2 回数える・外した馬を群にも足す・結果なしの馬を落とす、のどれでも)。"""
    acc, book = defaultdict(t.Acc), t.Book()
    a, u = "地方 全馬", "地方 上がり好走"
    t.route(book, acc, [a, u], {"勘①", "◎"}, "R1", "2026-11-01")  # 丸ごと外すレースの ◎(最初の理由で 1 回だけ)
    t.route(book, acc, [a], {"勘①"}, "R1", "2026-11-01")
    t.route(book, acc, [a, u], {"◎"}, "R2", "2026-11-01", (1, 2.0, 0.6), 150)  # 一部を外すレース
    t.route(book, acc, [a, u], set(), "R2", "2026-11-01", (4, 9.0, 0.2), 0)
    t.route(book, acc, [a], set(), "R2", "2026-11-01")  # 結果なし(取消・未取り込み)
    assert t.balance(book, acc) == []
    assert (book.seen[a], book.gone[a], book.nores[a], acc[a].n) == (5, 3, 1, 1)
    assert dict(book.by[a]) == {"勘①": 2, "◎": 1}
    assert (book.seen[u], book.gone[u], book.nores[u], acc[u].n) == (3, 2, 0, 1)
    acc[a].n += 1  # 外した馬を群にも足したときの形
    assert t.balance(book, acc) == [a]
