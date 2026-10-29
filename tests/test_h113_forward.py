"""phase160 H113(初出走馬の多い未勝利戦の既走の上位人気)の前向きの記録の部品のテスト。合成の入力だけ、本物の DB は読まない。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import h113_forward as h  # noqa: E402


def test_is_maiden_excludes_newcomer_and_jump():
    assert h.is_maiden("3歳未勝利", "3歳未勝利", "芝")
    assert not h.is_maiden("2歳新馬", "2歳新馬", "ダート")
    assert not h.is_maiden("3歳未勝利", "メイクデビュー新馬", "芝")
    assert not h.is_maiden("障害3歳以上未勝利", "障害3歳以上未勝利", "障害")
    assert not h.is_maiden("3歳1勝クラス", "x", "芝")


def test_parse_post_reads_only_first_time_and_counts_distinct():
    assert h.parse_post("… 9:50発走 …") == ("09:50", 1)
    assert h.parse_post("10:10発走 … 10:10発走") == ("10:10", 1)
    assert h.parse_post("10:10発走 … 10:15発走") == ("10:10", 2)
    assert h.parse_post(None) == (None, 0)


def test_ranks_ties_by_number_and_marks_exclude_first_starters():
    odds = {1: 2.5, 2: 2.5, 3: 4.0, 4: 10.0, 5: 30.0}
    assert h.ranks_of(odds) == {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}
    assert h.marks_of(odds, first=set()) == [1, 2, 3]
    assert h.marks_of(odds, first={2}) == [1, 3]  # 初出走の 2 番人気は印にならず、4 番人気は繰り上がらない
    assert h.marks_of(odds, first={1, 2, 3}) == []


def test_group_threshold():
    assert h.group_of(0.25) == "high"
    assert h.group_of(0.2499) == "low"
    assert h.SPEC["share_min"] == 0.25 and h.SPEC["share_strict"] == 1 / 3


def test_alive_odds_drops_scratched_and_zero():
    horses = {1: {"win": 3.0, "win_flag": "ok"}, 2: {"win": None, "win_flag": "----"}, 3: {"win": 0.0, "win_flag": "ok"}, 4: {"win": 9.9, "win_flag": "cap"}}
    assert h.alive_odds(horses) == {1: 3.0, 4: 9.9}


def test_month_periods_and_add_months():
    ps = h.month_periods("2026-10-30", "2027-01-15")
    assert [m for m, _ in ps] == ["2026-10", "2026-11", "2026-12", "2027-01"]
    assert ps[0][1] == ("2026-10-30", "2026-10-31") and ps[-1][1] == ("2027-01-01", "2027-01-15")
    assert h.add_months(h._date(2026, 10, 30), 18) == h._date(2028, 4, 30)


def test_roi_stats_keep_rule():
    mark = [("2027-03-06", 1, 100.0, 150.0), ("2027-03-07", 2, 100.0, 120.0), ("2027-03-13", 1, 100.0, 130.0), ("2027-03-14", 3, 100.0, 110.0)]
    ctrl = [(d, 1, 100.0, 80.0) for d in ("2027-03-06", "2027-03-07", "2027-03-13", "2027-03-14")]
    s = h.roi_stats(mark, ctrl, n_boot=500, seed=0)
    assert s["roi_mark"] == 1.275 and s["roi_ctrl"] == 0.8 and s["keep"] is True
    s2 = h.roi_stats([(d, k, s_, 70.0) for d, k, s_, _p in mark], ctrl, n_boot=500, seed=0)
    assert s2["keep"] is False
    assert h.roi_stats([], ctrl, 10, 0) == {"n_mark": 0, "n_ctrl": 4}


def test_missing_share_counts_only_post_and_t10():
    recs = [{"group": "low"}] * 18
    reasons = {"no_post": 1, "post_ambiguous": 0, "no_t10": 1, "few_alive": 5, "no_hid": 0}
    assert h.missing_share(recs, reasons) == 2 / 25
    assert h.missing_share([], {k: 0 for k in reasons}) == 0.0
    assert h.SPEC["max_missing_share"] == 0.05 and h.SPEC["max_no_payout_share"] == 0.01


def test_dumps_records_is_deterministic():
    recs = [{"b": 1, "a": [2, 1]}, {"rid": "x"}]
    assert h.dumps_records(recs) == h.dumps_records(list(recs))
    assert h.sha_bytes(h.dumps_records(recs)) == h.sha_bytes(h.dumps_records([dict(r) for r in recs]))
