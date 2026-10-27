"""phase135: 結果の読み方の共通の決まり(results_rules)と、変えない側のコピーが同じ答えになることの見張り。"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import results_rules as rr  # noqa: E402
from keiba_ai.model_v2 import split_runners  # noqa: E402

# (馬番, 着順, 単勝オッズ): 1〜3 着、競走中止(着順なし・オッズあり)、取消(両方なし)
ROWS = [(1, 1, 2.5), (2, 2, 4.0), (3, 3, 4.0), (4, None, 12.0), (5, None, None)]


def _db(path=":memory:", payouts=("単勝", "複勝"), rows=ROWS) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    c.execute("create table entries (race_id text, horse_id text, horse_name text, horse_number int, finish_position int, win_odds real,"
              " passing_order text, post_position int)")
    c.execute("create table payouts (race_id text, bet_type text, combination text, payout_yen int)")
    c.execute("create table races (race_id text, head_count int)")
    for n, f, o in rows:
        c.execute("insert into entries values ('R', ?, ?, ?, ?, ?, null, 1)", (f"h{n}", f"馬{n}", n, f, o))
    for b in payouts:
        c.execute("insert into payouts values ('R', ?, '1', 100)", (b,))
    c.commit()
    return c


def test_canonical_rules():
    c = _db()
    assert rr.is_confirmed(c, "R")
    assert not rr.is_confirmed(_db(payouts=("単勝",)), "R")
    assert not rr.is_confirmed(_db(rows=ROWS[:2] + ROWS[3:]), "R")  # 着順 2 頭
    assert rr.scratched_numbers(c, "R") == frozenset({5})  # 競走中止(4)は含めない
    assert rr.popularity({"a": 2.0, "b": 2.0, "c": 5.0}) == {"a": 1, "b": 1, "c": 3}


def test_frozen_and_t3_copies_agree_on_confirmed():
    import track_bias_live as tbl  # 凍結(display)
    from oddscap import snapshot  # T3
    for c in (_db(), _db(payouts=("単勝",)), _db(rows=ROWS[:2] + ROWS[3:])):
        want = rr.is_confirmed(c, "R")
        assert tbl._confirmed(c, "R") == want
        assert snapshot.is_confirmed(c, "R") == want


def test_frozen_and_t3_copies_agree_on_scratched(tmp_path):
    ents = [{"horse_number": n, "finish_position": f, "win_odds": o} for n, f, o in ROWS]
    _runners, scr = split_runners(ents)  # 凍結(本命の作り方)
    assert {e["horse_number"] for e in scr} == set(rr.scratched_numbers(_db(), "R"))
    from oddscap import evaluate  # T3
    p = tmp_path / "k.db"
    _db(str(p)).close()
    assert evaluate.results("R", src=p)["scratched"] == set(rr.scratched_numbers(_db(), "R"))


def test_moved_callers_use_shared_rules():
    import build_site
    import site_jockey_trial
    import site_signals
    import site_soon
    import weekend_batch
    from keiba_ai import pace
    assert build_site.popularity is rr.popularity and site_signals.popularity is rr.popularity
    assert site_jockey_trial._popularity is rr.popularity
    assert site_soon.FRONT_POS == pace.FRONT_THRESHOLD
    c = _db()
    assert weekend_batch.is_confirmed(c, "R") and weekend_batch.scratched_numbers(c, "R") == frozenset({5})
