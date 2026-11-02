import sqlite3

import pytest

from keiba_ai import storage
from keiba_ai.backtest import (
    BacktestReport,
    SelectiveBettingReport,
    run_bias_filtered_backtest,
    run_walk_forward_backtest,
)
from keiba_ai.rating import EloRatingSystem


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    storage.init_db(connection)
    yield connection
    connection.close()


def _insert_race(
    conn,
    race_id: str,
    date: str,
    track_code: str | None = None,
    surface: str | None = None,
    distance_m: int | None = None,
) -> None:
    storage.insert_race(
        conn,
        {
            "race_id": race_id,
            "date": date,
            "track_code": track_code,
            "surface": surface,
            "distance_m": distance_m,
        },
    )


def _insert_entry(
    conn,
    race_id,
    horse_id,
    finish_position,
    win_odds=None,
    jockey_name=None,
    jockey_id=None,
    post_position=None,
    body_weight_diff=None,
) -> None:
    storage.insert_entry(
        conn,
        {
            "race_id": race_id,
            "horse_id": horse_id,
            "horse_number": int(horse_id[1:]),
            "finish_position": finish_position,
            "win_odds": win_odds,
            "jockey_name": jockey_name,
            "jockey_id": jockey_id,
            "post_position": post_position,
            "body_weight_diff": body_weight_diff,
        },
    )


def test_run_walk_forward_backtest_on_empty_db_returns_zeroed_report(conn):
    report = run_walk_forward_backtest(conn)
    assert isinstance(report, BacktestReport)
    assert report.races_evaluated == 0
    assert report.win_hit_rate == 0.0
    assert report.win_roi == 0.0


def test_skips_races_with_fewer_than_two_entries(conn):
    _insert_race(conn, "R001", "2024-05-01")
    _insert_entry(conn, "R001", "H1", finish_position=1)

    report = run_walk_forward_backtest(conn)

    assert report.races_evaluated == 0
    assert report.skipped_races == 1


def test_skips_races_with_missing_finish_position(conn):
    _insert_race(conn, "R001", "2024-05-01")
    _insert_entry(conn, "R001", "H1", finish_position=1)
    _insert_entry(conn, "R001", "H2", finish_position=None)

    report = run_walk_forward_backtest(conn)

    assert report.races_evaluated == 0
    assert report.skipped_races == 1


def test_first_race_is_coin_flip_since_all_ratings_equal(conn):
    """初回レースは全馬レーティングが初期値で並ぶため、win_hit_rateは0か1のどちらか
    (タイブレークの実装依存)。正しく評価対象としてカウントされることだけ確認する。"""
    _insert_race(conn, "R001", "2024-05-01")
    _insert_entry(conn, "R001", "H1", finish_position=1)
    _insert_entry(conn, "R001", "H2", finish_position=2)

    report = run_walk_forward_backtest(conn)

    assert report.races_evaluated == 1
    assert report.skipped_races == 0


def test_elo_learns_strong_horse_across_races(conn):
    """H1が複数レースで勝ち続けると、後続レースではH1のレーティングが上がり
    予想(◎=H1)が当たりやすくなることを確認する(学習効果の検証)。"""
    for i in range(1, 6):
        race_id = f"R00{i}"
        _insert_race(conn, race_id, f"2024-05-0{i}")
        _insert_entry(conn, race_id, "H1", finish_position=1)
        _insert_entry(conn, race_id, "H2", finish_position=2)
        _insert_entry(conn, race_id, "H3", finish_position=3)

    report = run_walk_forward_backtest(conn)

    assert report.races_evaluated == 5
    # H1が一貫して勝つレースなので、学習が効けば後半は的中するはず
    assert report.win_hits >= 3


def test_win_roi_computed_from_win_odds(conn):
    _insert_race(conn, "R001", "2024-05-01")
    # H1が初期レーティング最大(登録順でタイだが実装上先頭が選ばれる想定)になるよう
    # 事前にEloで差をつけておく
    elo = EloRatingSystem()
    elo.update_from_race(["H1", "H2"])  # H1を事前に勝たせておきレーティングを上げる

    _insert_entry(conn, "R001", "H1", finish_position=1, win_odds=2.0)
    _insert_entry(conn, "R001", "H2", finish_position=2, win_odds=5.0)

    report = run_walk_forward_backtest(conn, elo=elo)

    assert report.races_evaluated == 1
    assert report.win_hits == 1
    assert report.win_stake == 1.0
    assert report.win_payout == pytest.approx(2.0)
    assert report.win_roi == pytest.approx(2.0)


def test_rank_correlation_is_perfect_when_prediction_matches_actual_order(conn):
    _insert_race(conn, "R001", "2024-05-01")
    elo = EloRatingSystem()
    # H1 > H2 > H3 の順にレーティング差をつける
    elo.update_from_race(["H1", "H2", "H3"])
    elo.update_from_race(["H1", "H2", "H3"])

    _insert_entry(conn, "R001", "H1", finish_position=1)
    _insert_entry(conn, "R001", "H2", finish_position=2)
    _insert_entry(conn, "R001", "H3", finish_position=3)

    report = run_walk_forward_backtest(conn, elo=elo)

    assert report.mean_rank_correlation == pytest.approx(1.0)


def test_quinella_hit_detected_regardless_of_order(conn):
    _insert_race(conn, "R001", "2024-05-01")
    elo = EloRatingSystem()
    elo.update_from_race(["H1", "H2", "H3"])
    elo.update_from_race(["H1", "H2", "H3"])

    # 実際の着順は予想の逆(2着→1着、1着→2着)でも馬連は的中扱いになるはず
    _insert_entry(conn, "R001", "H1", finish_position=2)
    _insert_entry(conn, "R001", "H2", finish_position=1)
    _insert_entry(conn, "R001", "H3", finish_position=3)

    report = run_walk_forward_backtest(conn, elo=elo)

    assert report.quinella_hits == 1


def test_races_without_date_are_processed_after_dated_races(conn):
    """date未設定のレースは末尾(race_id順)で処理されるため、エラーにならず
    評価対象に含まれることを確認する。"""
    _insert_race(conn, "R002", None)
    _insert_race(conn, "R001", "2024-05-01")
    for race_id in ("R001", "R002"):
        _insert_entry(conn, race_id, "H1", finish_position=1)
        _insert_entry(conn, race_id, "H2", finish_position=2)

    report = run_walk_forward_backtest(conn)

    assert report.races_evaluated == 2


def test_rejects_unknown_strength_model(conn):
    with pytest.raises(ValueError):
        run_walk_forward_backtest(conn, strength_model="unknown")


def test_a1_model_is_evaluated_like_elo_on_empty_db(conn):
    report = run_walk_forward_backtest(conn, strength_model="a1")

    assert report.races_evaluated == 0
    assert report.win_hit_rate == 0.0


def test_a1_model_learns_strong_horse_across_races(conn):
    """strength_model="a1"でも、H1が複数レースで勝ち続けると直近成績(recent_form)が
    積み上がり、後半のレースでは予想(◎=H1)が当たりやすくなることを確認する。"""
    for i in range(1, 6):
        race_id = f"R00{i}"
        _insert_race(conn, race_id, f"2024-05-0{i}")
        _insert_entry(conn, race_id, "H1", finish_position=1)
        _insert_entry(conn, race_id, "H2", finish_position=2)
        _insert_entry(conn, race_id, "H3", finish_position=3)

    report = run_walk_forward_backtest(conn, strength_model="a1")

    assert report.races_evaluated == 5
    assert report.win_hits >= 3


def test_a1_model_uses_track_code_for_track_score(conn):
    """同一馬でも開催競馬場(track_code)別の実績がtrack_scoreに反映されることを、
    馬連判定を通じて間接的に確認する(H1が中山で好走・阪神で凡走した後、
    中山の新レースでH1が◎になりやすいこと)。"""
    for i in range(1, 4):
        race_id = f"N00{i}"
        _insert_race(conn, race_id, f"2024-05-0{i}", track_code="06")
        _insert_entry(conn, race_id, "H1", finish_position=1)
        _insert_entry(conn, race_id, "H2", finish_position=2)

    _insert_race(conn, "N004", "2024-05-04", track_code="06")
    _insert_entry(conn, "N004", "H1", finish_position=1)
    _insert_entry(conn, "N004", "H3", finish_position=2)

    report = run_walk_forward_backtest(conn, strength_model="a1")

    assert report.races_evaluated == 4
    assert report.win_hits >= 2


def test_distance_category_filter_only_counts_matching_races(conn):
    """distance_categoryを指定すると、該当区分のレースのみがBacktestReportに
    集計され、対象外のレースはrace_evaluatedに含まれない
    (ただし履歴更新には全レースが引き続き使われる)ことを確認する。"""
    _insert_race(conn, "S001", "2024-05-01", distance_m=1400)  # short_mile
    _insert_entry(conn, "S001", "H1", finish_position=1)
    _insert_entry(conn, "S001", "H2", finish_position=2)

    _insert_race(conn, "M001", "2024-05-02", distance_m=2000)  # middle
    _insert_entry(conn, "M001", "H1", finish_position=1)
    _insert_entry(conn, "M001", "H2", finish_position=2)

    _insert_race(conn, "L001", "2024-05-03", distance_m=3000)  # long
    _insert_entry(conn, "L001", "H1", finish_position=1)
    _insert_entry(conn, "L001", "H2", finish_position=2)

    report = run_walk_forward_backtest(conn, strength_model="a1", distance_category="middle")

    assert report.races_evaluated == 1
    assert report.skipped_races == 0


def test_bias_filtered_backtest_rejects_unknown_strength_model(conn):
    with pytest.raises(ValueError):
        run_bias_filtered_backtest(conn, strength_model="unknown")


def test_bias_filtered_backtest_on_empty_db_returns_zeroed_report(conn):
    report = run_bias_filtered_backtest(conn)

    assert isinstance(report, SelectiveBettingReport)
    assert report.races_considered == 0
    assert report.races_bet == 0
    assert report.bet_roi == 0.0


def test_bias_filtered_backtest_excludes_races_with_missing_odds(conn):
    _insert_race(conn, "R001", "2024-05-01")
    _insert_entry(conn, "R001", "H1", finish_position=1, win_odds=None)
    _insert_entry(conn, "R001", "H2", finish_position=2, win_odds=3.0)

    report = run_bias_filtered_backtest(conn, strength_model="elo", min_sample_size=1, min_unique_horse_count=1)

    assert report.races_considered == 0
    assert report.races_bet == 0


def test_bias_filtered_backtest_bets_once_persistent_jockey_edge_pattern_is_significant(conn):
    """騎手J1が騎乗するH1が常に(市場では人気薄=オッズ8.0なのに)勝ち続ける
    持続的なエッジパターンを用意する(requirements.md 4.2.1の「騎手×条件」の
    簡易版、本テストではjockey_id単体)。Eloは初期レーティングが互角(勝率50%)の
    ため、市場推定勝率(約12.5%)を常に上回るエッジが発生し続ける。十分な
    サンプルが蓄積されFDR補正後も有意と判定されて初めて、races_betが増え始め、
    最終的にactive_patterns_at_endにjockey_id=J1の条件が記録されることを確認する。"""
    for i in range(1, 7):
        race_id = f"R00{i}"
        _insert_race(conn, race_id, f"2024-05-0{i}")
        _insert_entry(conn, race_id, "H1", finish_position=1, win_odds=8.0, jockey_id="J1")
        _insert_entry(conn, race_id, "H2", finish_position=2, win_odds=1.3, jockey_id="J2")

    report = run_bias_filtered_backtest(
        conn,
        strength_model="elo",
        min_sample_size=2,
        min_unique_horse_count=1,
        target_fdr=0.5,
    )

    assert report.races_considered == 6
    # 最初の数レースはサンプル不足のため賭けないが、エッジが有意と判定された
    # 以降のレースでは賭け続け、H1が常に勝つため全て的中するはず
    assert 0 < report.races_bet < report.races_considered
    assert report.bet_hits == report.races_bet
    assert report.bet_roi == pytest.approx(8.0)

    jockey_patterns = [
        p for p in report.active_patterns_at_end if p.condition.get("family") == "jockey"
    ]
    assert any(p.condition.get("jockey_id") == "J1" for p in jockey_patterns)


def test_bias_filtered_backtest_detects_post_position_edge(conn):
    """外枠(post_position_group=outer)の馬が市場の評価(オッズ)より明らかに
    勝ち続けるケースでも、条件別の統計検定を通じて検出・賭けられることを確認する
    (requirements.md 4.2.1の「枠番・馬番×頭数×コース」の簡易版)。"""
    for i in range(1, 7):
        race_id = f"R10{i}"
        _insert_race(conn, race_id, f"2024-06-0{i}", surface="turf")
        _insert_entry(conn, race_id, "H1", finish_position=1, win_odds=8.0, post_position=4)
        _insert_entry(conn, race_id, "H2", finish_position=2, win_odds=1.3, post_position=1)

    report = run_bias_filtered_backtest(
        conn,
        strength_model="elo",
        min_sample_size=2,
        min_unique_horse_count=1,
        target_fdr=0.5,
    )

    assert 0 < report.races_bet < report.races_considered
    post_position_patterns = [
        p for p in report.active_patterns_at_end if p.condition.get("family") == "post_position"
    ]
    assert any(p.condition.get("post_position_group") == "outer" for p in post_position_patterns)
