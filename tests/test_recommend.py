"""probabilities.py / recommend.py / payouts.py / backtest_bets.py のテスト(合成データ。テスト専用)。"""

import math
import sqlite3

import pytest

from keiba_ai import storage
from keiba_ai.betting import place_probability, show_probability, wide_probability
from keiba_ai.payouts import build_payouts_from_cache, combination_key, extract_conditions, parse_payouts
from keiba_ai.probabilities import (
    ProbabilityCheckError,
    check_finish_probabilities,
    compute_finish_probabilities,
    validate_finish_probabilities,
)
from keiba_ai.recommend import (
    Bet,
    BettingRules,
    bet_hits,
    build_plan_a,
    decide_skip,
    grade_for,
    is_young_race,
    load_rules,
    plan_hit_probability,
    save_rules,
)

# --- 確率 ---------------------------------------------------------------------


def _probs(values):
    return {chr(65 + i): v for i, v in enumerate(values)}


def test_finish_probabilities_match_betting_module_and_sum():
    wp = _probs([0.35, 0.25, 0.15, 0.1, 0.08, 0.07])
    fp = compute_finish_probabilities(wp)
    for k in wp:
        assert fp.top2[k] == pytest.approx(place_probability(wp, k))
        assert fp.top3[k] == pytest.approx(show_probability(wp, k))
    assert check_finish_probabilities(fp) == []


def test_two_horse_race_has_no_top3():
    fp = compute_finish_probabilities(_probs([0.6, 0.4]))
    assert fp.top3 is None
    assert sum(fp.top2.values()) == pytest.approx(2.0)
    assert check_finish_probabilities(fp) == []


def test_place_bet_probability_uses_top2_for_7_or_fewer():
    small = compute_finish_probabilities(_probs([0.3, 0.2, 0.15, 0.15, 0.1, 0.05, 0.05]))
    assert small.place_bet_probability("A") == small.top2["A"]
    big = compute_finish_probabilities(_probs([0.3, 0.2, 0.1, 0.1, 0.1, 0.1, 0.05, 0.05]))
    assert big.place_bet_probability("A") == big.top3["A"]


def test_check_detects_inconsistency():
    from keiba_ai.probabilities import FinishProbabilities

    bad = FinishProbabilities(win={"A": 0.7, "B": 0.7, "C": 0.1}, top2={"A": 0.5, "B": 0.9, "C": 0.6}, top3={"A": 1, "B": 1, "C": 1})
    errors = check_finish_probabilities(bad)
    assert errors
    with pytest.raises(ProbabilityCheckError):
        validate_finish_probabilities(bad)
    nan = FinishProbabilities(win={"A": math.nan, "B": 1.0}, top2={"A": 1.0, "B": 1.0}, top3=None)
    assert any("NaN" in e for e in check_finish_probabilities(nan))


# --- 的中判定と買い目 -------------------------------------------------------------


def test_bet_hits_rules():
    order = ("A", "B", "C")
    assert bet_hits(Bet("複勝", ("C",), 0), order, 8)
    assert not bet_hits(Bet("複勝", ("C",), 0), order, 7)  # 7頭以下は2着まで
    assert bet_hits(Bet("ワイド", ("A", "C"), 0), order, 8)
    assert bet_hits(Bet("馬連", ("B", "A"), 0), order, 8)
    assert not bet_hits(Bet("馬単", ("B", "A"), 0), order, 8)
    assert bet_hits(Bet("3連複", ("C", "A", "B"), 0), order, 8)


def test_plan_hit_probability_single_bet_matches_formula():
    wp = _probs([0.3, 0.2, 0.15, 0.12, 0.1, 0.08, 0.05])
    assert plan_hit_probability([Bet("ワイド", ("A", "B"), 0)], wp) == pytest.approx(wide_probability(wp, "A", "B"))


def test_plan_a_rules():
    strong = compute_finish_probabilities(_probs([0.7, 0.2, 0.04, 0.03, 0.02, 0.01]))
    plan = build_plan_a(strong)
    assert plan.bets[0].bet_type == "馬単"
    flat = compute_finish_probabilities(_probs([0.1] * 10))
    plan = build_plan_a(flat)
    assert [b.bet_type for b in plan.bets] == ["ワイド", "ワイド"]
    assert "既定" in plan.rule
    assert plan.best_bet in plan.bets
    assert 0 < plan.hit_probability <= 1


def test_plan_a_axis_place_rule():
    wp = _probs([0.3, 0.12, 0.11, 0.1, 0.1, 0.09, 0.09, 0.09])
    plan = build_plan_a(compute_finish_probabilities(wp))
    assert plan.bets[0].bet_type == "複勝" and plan.points == 3


def test_plan_a_none_for_two_horses():
    assert build_plan_a(compute_finish_probabilities(_probs([0.6, 0.4]))) is None


# --- 見送り -------------------------------------------------------------------


def _decide(fp, **kw):
    args = dict(conditions="サラ系３歳以上 オープン", race_name="X", race_date_known=True, missing_id_rows=0,
                no_history_share=0.0, rules=BettingRules(skip_cutoff=0.3, grade_cutoffs=[0.8, 0.6, 0.5, 0.4]))
    args.update(kw)
    return decide_skip(fp, **args)


def test_skip_rules():
    fp = compute_finish_probabilities(_probs([0.4, 0.2, 0.1, 0.1, 0.1, 0.1]))
    assert _decide(fp).verdict == "買い"
    assert _decide(fp, conditions="サラ系２歳 未勝利").verdict == "見送り"
    assert _decide(fp, race_date_known=False).verdict == "見送り"
    assert _decide(fp, no_history_share=0.6).verdict == "少額"
    flat = compute_finish_probabilities(_probs([0.1] * 10))
    d = _decide(flat, rules=BettingRules(skip_cutoff=0.5, grade_cutoffs=[0.8, 0.6, 0.5, 0.4]))
    assert d.verdict == "見送り" and "能力差が小さい" in d.reasons[0]
    assert d.grade == "D"
    assert any("確認できない" in u or "未" in u for u in d.unknowns)


def test_skip_without_rules_reports_unknown():
    fp = compute_finish_probabilities(_probs([0.4, 0.2, 0.1, 0.1, 0.1, 0.1]))
    d = _decide(fp, rules=None)
    assert d.grade is None
    assert any("betting_rules.json" in u for u in d.unknowns)


def test_young_race_detection_normalizes_fullwidth():
    assert is_young_race("サラ系２歳 新馬")
    assert not is_young_race("サラ系３歳以上")
    assert is_young_race(None) is None


def test_grade_and_rules_roundtrip(tmp_path):
    rules = BettingRules(skip_cutoff=0.4, grade_cutoffs=[0.8, 0.6, 0.5, 0.4], train_period=("2024-01-01", "2025-01-01"))
    assert grade_for(0.9, rules) == "S" and grade_for(0.55, rules) == "B" and grade_for(0.1, rules) == "D"
    save_rules(rules, tmp_path / "r.json")
    assert load_rules(tmp_path / "r.json") == rules
    assert load_rules(tmp_path / "missing.json") is None


# --- 払戻 ---------------------------------------------------------------------

PAYOUT_HTML = """
<div class="RaceData02"><span>4回</span><span>中山</span><span>サラ系３歳以上</span></div>
<table class="Payout_Detail_Table"><tbody>
<tr class="Tansho"><th>単勝</th><td class="Result"><div><span>16</span></div><div><span></span></div></td>
<td class="Payout"><span>2,450円</span></td><td class="Ninki"><span>9人気</span></td></tr>
<tr class="Fukusho"><th>複勝</th><td class="Result"><div><span>16</span></div><div><span></span></div><div><span>6</span></div><div><span>5</span></div></td>
<td class="Payout"><span>810円<br/>390円<br/>800円</span></td><td class="Ninki"><span>12人気</span><span>5人気</span><span>11人気</span></td></tr>
</tbody></table>
<table class="Payout_Detail_Table"><tbody>
<tr class="Wide"><th>ワイド</th><td class="Result"><ul><li><span>6</span></li><li><span>16</span></li><li></li></ul><ul><li><span>5</span></li><li><span>16</span></li><li></li></ul></td>
<td class="Payout"><span>4,850円<br/>8,440円</span></td><td class="Ninki"><span>59人気</span><span>84人気</span></td></tr>
<tr class="Tan3"><th>3連単</th><td class="Result"><ul><li><span>16</span></li><li><span>6</span></li><li><span>5</span></li></ul></td>
<td class="Payout"><span>462,120円</span></td><td class="Ninki"><span>1,404人気</span></td></tr>
<tr class="Umaren"><th>馬連</th><td class="Result"><ul><li><span>6</span></li><li><span>16</span></li></ul></td>
<td class="Payout"><span>13,560円<br/>999円</span></td><td class="Ninki"><span>51人気</span></td></tr>
</tbody></table>
"""


def test_parse_payouts_real_structure():
    rows = {(r["bet_type"], r["combination"]): r for r in parse_payouts(PAYOUT_HTML, "R")}
    assert rows[("単勝", "16")]["payout_yen"] == 2450
    assert rows[("複勝", "6")]["payout_yen"] == 390 and rows[("複勝", "6")]["popularity_rank"] == 5
    assert rows[("ワイド", "6-16")]["payout_yen"] == 4850
    assert rows[("ワイド", "5-16")]["payout_yen"] == 8440
    assert rows[("3連単", "16-6-5")]["payout_yen"] == 462120  # 順序を保持
    assert rows[("3連単", "16-6-5")]["popularity_rank"] == 1404
    assert ("馬連", "6-16") not in rows  # 組数と払戻数が不一致の券種は保存しない


def test_combination_key():
    assert combination_key([16, 6], "馬連") == "6-16"
    assert combination_key([16, 6], "馬単") == "16-6"


def test_extract_conditions():
    assert extract_conditions(PAYOUT_HTML) == "4回 中山 サラ系３歳以上"


def test_build_payouts_from_cache_is_idempotent():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    storage.insert_race(conn, {"race_id": "R1", "date": "2024-01-01"})
    conn.execute("CREATE TABLE IF NOT EXISTS page_cache (cache_key TEXT PRIMARY KEY, content TEXT, status TEXT, stored_at REAL)")
    conn.execute("INSERT INTO page_cache VALUES (?, ?, 'provisional', 0)", ("u/R1", PAYOUT_HTML))
    first = build_payouts_from_cache(conn, "u/{race_id}")
    second = build_payouts_from_cache(conn, "u/{race_id}")
    assert first["rows"] == second["rows"] == conn.execute("select count(*) from payouts").fetchone()[0]
    assert first["conditions_filled"] == 1 and second["conditions_filled"] == 0
    assert storage.get_race(conn, "R1")["conditions"] == "4回 中山 サラ系３歳以上"


def test_init_db_migration_is_idempotent():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT)")  # 旧スキーマ相当
    storage.init_db(conn)
    storage.init_db(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(races)")}
    assert "conditions" in cols


# --- バックテスト ----------------------------------------------------------------


def test_bet_backtest_runs_on_synthetic_db():
    """合成DB(テスト専用の架空レース)で、時系列分割・払戻による的中判定が動くこと。"""
    import random

    from keiba_ai.backtest_bets import run_bet_backtest
    from keiba_ai.model import HorseRaceAdvisor

    rng = random.Random(0)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    horses = [f"20200000{i:02d}" for i in range(30)]
    strength = {h: rng.random() for h in horses}
    for day in range(40):
        date = f"2024-{1 + day // 28:02d}-{1 + day % 28:02d}"
        for r in range(3):
            race_id = f"2024050{day:03d}{r:02d}"
            field = rng.sample(horses, 8)
            order = sorted(field, key=lambda h: strength[h] + rng.random() * 0.8, reverse=True)
            storage.insert_race(conn, {"race_id": race_id, "date": date, "track_code": "05", "surface": "芝",
                                       "distance_m": 1600, "conditions": "サラ系３歳以上"})
            for num, h in enumerate(field, start=1):
                storage.insert_entry(conn, {"race_id": race_id, "horse_id": h, "horse_name": h, "horse_number": num,
                                            "finish_position": order.index(h) + 1, "jockey_name": "j", "win_odds": 5.0})
            nums = {h: field.index(h) + 1 for h in field}
            payout_rows = [
                {"race_id": race_id, "bet_type": "複勝", "combination": str(nums[h]), "payout_yen": 150, "popularity_rank": 1}
                for h in order[:3]
            ] + [
                {"race_id": race_id, "bet_type": "ワイド", "combination": combination_key([nums[a], nums[b]], "ワイド"),
                 "payout_yen": 300, "popularity_rank": 1}
                for a, b in ((order[0], order[1]), (order[0], order[2]), (order[1], order[2]))
            ]
            from keiba_ai.payouts import replace_payouts_for_race

            replace_payouts_for_race(conn, race_id, payout_rows)

    report = run_bet_backtest(conn, HorseRaceAdvisor().score)
    assert report.train_period[1] < report.test_period[0]
    test = report.results["test"]
    assert test["A_all"]["races"] > 0
    assert 0.0 <= test["A_all"]["hit_rate"] <= 1.0
    assert set(test["verdicts"]) == {"買い", "少額", "見送り"}
    assert report.rules.skip_cutoff <= report.rules.grade_cutoffs[0]


# --- コードレビュー(フェーズ3b)の指摘に対する追加テスト ---------------------------


DEAD_HEAT_HTML = """
<table class="Payout_Detail_Table"><tbody>
<tr class="Tansho"><th>単勝</th><td class="Result"><div><span>3</span></div><div><span>7</span></div></td>
<td class="Payout"><span>420円<br/>510円</span></td><td class="Ninki"><span>2人気</span><span>3人気</span></td></tr>
<tr class="Umatan"><th>馬単</th><td class="Result"><ul><li><span>3</span></li><li><span>7</span></li></ul><ul><li><span>7</span></li><li><span>3</span></li></ul></td>
<td class="Payout"><span>1,200円<br/>1,500円</span></td><td class="Ninki"><span>4人気</span><span>6人気</span></td></tr>
</tbody></table>
"""


def _case(payout_rows, head_count=8):
    from keiba_ai.backtest_bets import RaceCase

    keys = [f"h{i}" for i in range(1, head_count + 1)]
    return RaceCase(
        race_id="R", date="2025-01-01", head_count=head_count, conditions=None, race_name=None,
        keys=keys, scores=[0.5] * head_count, horse_numbers={k: i + 1 for i, k in enumerate(keys)},
        finish={k: i + 1 for i, k in enumerate(keys)}, win_odds={k: 5.0 for k in keys}, no_history_share=0.0,
        payouts={(r["bet_type"], r["combination"]): r["payout_yen"] for r in payout_rows},
    )


def test_dead_heat_payouts_and_ordered_exacta_hits():
    from keiba_ai.backtest_bets import bet_payout_units

    rows = parse_payouts(DEAD_HEAT_HTML, "R")
    case = _case(rows)
    assert bet_payout_units(Bet("単勝", ("h3",), 0), case) == pytest.approx(4.2)
    assert bet_payout_units(Bet("単勝", ("h7",), 0), case) == pytest.approx(5.1)  # 同着は両方的中
    assert bet_payout_units(Bet("馬単", ("h3", "h7"), 0), case) == pytest.approx(12.0)
    assert bet_payout_units(Bet("馬単", ("h7", "h3"), 0), case) == pytest.approx(15.0)
    assert bet_payout_units(Bet("馬単", ("h3", "h5"), 0), case) == 0.0  # 順序つきで照合


def test_place_payout_small_field_third_place_is_miss():
    from keiba_ai.backtest_bets import bet_payout_units

    # 7頭立て: 複勝の払戻は1・2着のみ(実際の払戻表どおり)
    rows = [{"bet_type": "複勝", "combination": "1", "payout_yen": 110}, {"bet_type": "複勝", "combination": "2", "payout_yen": 150}]
    case = _case(rows, head_count=7)
    assert bet_payout_units(Bet("複勝", ("h3",), 0), case) == 0.0
    assert not bet_hits(Bet("複勝", ("h3",), 0), ("h1", "h2", "h3"), 7)


def test_build_payouts_clears_stale_rows_when_table_missing():
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    storage.insert_race(conn, {"race_id": "R1", "date": "2024-01-01"})
    conn.execute("CREATE TABLE IF NOT EXISTS page_cache (cache_key TEXT PRIMARY KEY, content TEXT, status TEXT, stored_at REAL)")
    conn.execute("INSERT INTO page_cache VALUES ('u/R1', '<html>no table</html>', 'provisional', 0)")
    storage.insert_payout(conn, {"race_id": "R1", "bet_type": "単勝", "combination": "1", "payout_yen": 100, "popularity_rank": 1})
    stats = build_payouts_from_cache(conn, "u/{race_id}")
    assert stats["no_table"] == 1
    assert conn.execute("select count(*) from payouts").fetchone()[0] == 0


def test_extract_conditions_unescapes_entities():
    assert extract_conditions('<div class="RaceData02"><span>4回&nbsp;中山</span></div>') == "4回 中山"


def _synthetic_db(seed=0, days=150):
    import random

    from keiba_ai.payouts import replace_payouts_for_race

    rng = random.Random(seed)
    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    horses = [f"20200000{i:02d}" for i in range(30)]
    strength = {h: rng.random() for h in horses}
    from datetime import date, timedelta

    start = date(2024, 1, 1)
    for day in range(days):
        d = (start + timedelta(days=day)).isoformat()
        for r in range(2):
            race_id = f"R{day:04d}{r}"
            field = rng.sample(horses, 8)
            order = sorted(field, key=lambda h: strength[h] + rng.random() * 0.8, reverse=True)
            storage.insert_race(conn, {"race_id": race_id, "date": d, "track_code": "05", "surface": "芝",
                                       "distance_m": 1600, "conditions": "サラ系３歳以上"})
            for num, h in enumerate(field, start=1):
                storage.insert_entry(conn, {"race_id": race_id, "horse_id": h, "horse_name": h, "horse_number": num,
                                            "finish_position": order.index(h) + 1, "jockey_name": "j", "win_odds": 5.0})
            nums = {h: field.index(h) + 1 for h in field}
            replace_payouts_for_race(conn, race_id, [
                {"race_id": race_id, "bet_type": "複勝", "combination": str(nums[h]), "payout_yen": 150, "popularity_rank": 1}
                for h in order[:3]
            ])
    return conn


def test_bet_backtest_has_no_leak_from_test_period():
    """検証期間の着順を書き換えても、訓練期間で決めるβ・分位点は変わらない。"""
    from keiba_ai.backtest_bets import run_bet_backtest
    from keiba_ai.model import HorseRaceAdvisor

    conn = _synthetic_db()
    base = run_bet_backtest(conn, HorseRaceAdvisor().score)
    test_start = base.test_period[0]
    rows = conn.execute(
        "select e.race_id, e.horse_number, e.finish_position from entries e join races r using(race_id) where r.date >= ?",
        (test_start,),
    ).fetchall()
    n_by_race = {}
    for race_id, _num, _pos in rows:
        n_by_race[race_id] = n_by_race.get(race_id, 0) + 1
    for race_id, num, pos in rows:  # 着順を逆転させる
        conn.execute("update entries set finish_position=? where race_id=? and horse_number=?",
                     (n_by_race[race_id] + 1 - pos, race_id, num))
    conn.commit()
    changed = run_bet_backtest(conn, HorseRaceAdvisor().score)
    assert changed.beta == pytest.approx(base.beta)
    assert changed.rules.skip_cutoff == pytest.approx(base.rules.skip_cutoff)
    assert changed.rules.grade_cutoffs == pytest.approx(base.rules.grade_cutoffs)


def test_rules_record_weights_profile():
    from keiba_ai.backtest_bets import run_bet_backtest
    from keiba_ai.model import HorseRaceAdvisor

    report = run_bet_backtest(_synthetic_db(days=40), HorseRaceAdvisor().score, weights="middle")
    assert report.rules.weights == "middle"
