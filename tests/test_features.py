from keiba_ai.features import DEFAULT_SCORE, FeatureHistory, distance_category


def test_unknown_horse_and_jockey_get_default_score():
    history = FeatureHistory()

    features = history.get_features("H1", "J1", "06")

    assert features == {
        "recent_form": DEFAULT_SCORE,
        "track_score": DEFAULT_SCORE,
        "jockey_score": DEFAULT_SCORE,
        "time_index": DEFAULT_SCORE,
        "track_bias": DEFAULT_SCORE,
        "course_aptitude": DEFAULT_SCORE,
        "track_condition_aptitude": DEFAULT_SCORE,
        "pace_style": DEFAULT_SCORE,
        "weight_burden": DEFAULT_SCORE,
    }


def test_recent_form_reflects_past_win():
    history = FeatureHistory()
    history.update("H1", "J1", "06", finish_position=1, head_count=4)

    features = history.get_features("H1", "J1", "06")

    assert features["recent_form"] == 1.0


def test_recent_form_only_considers_last_n_races():
    history = FeatureHistory(recent_form_window=2)
    history.update("H1", None, None, finish_position=4, head_count=4)  # 古い最下位走
    history.update("H1", None, None, finish_position=1, head_count=4)
    history.update("H1", None, None, finish_position=1, head_count=4)

    features = history.get_features("H1", None, None)

    assert features["recent_form"] == 1.0


def test_track_score_uses_track_specific_history_when_available():
    history = FeatureHistory()
    history.update("H1", None, "06", finish_position=1, head_count=4)  # 中山で好走
    history.update("H1", None, "09", finish_position=4, head_count=4)  # 阪神で凡走

    assert history.get_features("H1", None, "06")["track_score"] == 1.0
    assert history.get_features("H1", None, "09")["track_score"] == 0.0


def test_track_score_falls_back_to_recent_form_when_no_track_history():
    history = FeatureHistory()
    history.update("H1", None, "06", finish_position=1, head_count=4)

    features = history.get_features("H1", None, "09")  # 阪神実績なし

    assert features["track_score"] == features["recent_form"] == 1.0


def test_jockey_score_aggregates_across_different_horses():
    history = FeatureHistory()
    history.update("H1", "J1", None, finish_position=1, head_count=4)
    history.update("H2", "J1", None, finish_position=1, head_count=4)

    features = history.get_features("H3", "J1", None)  # 初騎乗の馬でも騎手score反映

    assert features["jockey_score"] == 1.0


def test_time_index_requires_baseline_sample_before_scoring():
    """同条件の蓄積が1件しか無い(分散が計算できない)うちはtime_indexがスコア化されず
    中立値のままであることを確認する。"""
    history = FeatureHistory()
    history.update(
        "H1", None, None, finish_position=1, head_count=2,
        time_seconds=72.0, surface="芝", distance_m=1200, track_condition="良",
    )

    features = history.get_features("H1", None, None)

    assert features["time_index"] == DEFAULT_SCORE


def test_time_index_rewards_faster_than_baseline_time():
    """同条件(芝1200m良)で基準(平均約72.5秒)を構築後、平均より速いタイムの馬の
    time_indexが、遅いタイムの馬より高くなることを確認する。"""
    history = FeatureHistory()
    history.update(
        "H0", None, None, finish_position=1, head_count=2,
        time_seconds=72.0, surface="芝", distance_m=1200, track_condition="良",
    )
    history.update(
        "H0", None, None, finish_position=1, head_count=2,
        time_seconds=73.0, surface="芝", distance_m=1200, track_condition="良",
    )
    history.update(
        "H1", None, None, finish_position=1, head_count=2,
        time_seconds=71.0, surface="芝", distance_m=1200, track_condition="良",
    )
    history.update(
        "H2", None, None, finish_position=2, head_count=2,
        time_seconds=74.0, surface="芝", distance_m=1200, track_condition="良",
    )

    assert history.get_features("H1", None, None)["time_index"] > history.get_features("H2", None, None)["time_index"]


def test_track_bias_requires_minimum_sample_in_group_before_scoring():
    """同日・同コースの同じ枠番群のサンプルが最低基準未満のうちはtrack_biasが
    中立値のままであることを確認する。"""
    history = FeatureHistory()
    history.update(
        "H1", None, "06", finish_position=1, head_count=4,
        surface="芝", date="2024-05-01", post_position=1,
    )

    features = history.get_features(
        "H2", None, "06", post_position=1, surface="芝", date="2024-05-01", head_count=4,
    )

    assert features["track_bias"] == DEFAULT_SCORE


def test_track_bias_reflects_same_day_post_position_group_win_rate():
    """同日の内枠(inner)が3レース中3回勝っていれば、その後の内枠馬の
    track_biasが高く(1.0)なることを確認する。"""
    history = FeatureHistory()
    for i in range(3):
        history.update(
            f"P{i}", None, "06", finish_position=1, head_count=8,
            surface="芝", date="2024-05-01", post_position=1,
        )

    features = history.get_features(
        "H_NEW", None, "06", post_position=1, surface="芝", date="2024-05-01", head_count=8,
    )

    assert features["track_bias"] == 1.0


def test_track_bias_is_scoped_to_single_day():
    """別の日付では前日の内枠の成績が引き継がれず中立値に戻ることを確認する。"""
    history = FeatureHistory()
    for i in range(3):
        history.update(
            f"P{i}", None, "06", finish_position=1, head_count=8,
            surface="芝", date="2024-05-01", post_position=1,
        )

    features = history.get_features(
        "H_NEW", None, "06", post_position=1, surface="芝", date="2024-05-02", head_count=8,
    )

    assert features["track_bias"] == DEFAULT_SCORE


def test_course_aptitude_falls_back_to_recent_form_when_no_course_history():
    """同じコース形態(surface×distance_bucket×direction)での実績が無い馬は、
    course_aptitudeがrecent_formと同値になることを確認する。"""
    history = FeatureHistory()
    history.update("H1", None, None, finish_position=1, head_count=4)

    features = history.get_features(
        "H1", None, None, surface="芝", distance_m=1600, direction="右",
    )

    assert features["course_aptitude"] == features["recent_form"] == 1.0


def test_course_aptitude_uses_course_specific_history_when_available():
    """同じコース形態での実績がある場合はそちらを優先し、異なる競馬場でも
    参照できる(track_codeに依存しない)ことを確認する。"""
    history = FeatureHistory()
    # 東京(05)芝マイル右回りで好走
    history.update(
        "H1", None, "05", finish_position=1, head_count=4,
        surface="芝", distance_m=1600, direction="右",
    )
    # 同じ馬が中山(06)芝マイル右回りで凡走(同じコース形態、別競馬場)
    history.update(
        "H1", None, "06", finish_position=4, head_count=4,
        surface="芝", distance_m=1600, direction="右",
    )
    # 同じ馬がダート短距離で好走(別コース形態、course_aptitude計算には使われない)
    history.update(
        "H1", None, "05", finish_position=1, head_count=4,
        surface="ダート", distance_m=1200, direction="右",
    )

    features = history.get_features(
        "H1", None, "09", surface="芝", distance_m=1600, direction="右",
    )

    # 芝マイル右回り2走(1着・4着)の平均 = (1.0 + 0.0) / 2 = 0.5
    assert features["course_aptitude"] == 0.5


def test_distance_category_classifies_short_mile_middle_long():
    """距離区分別モデル用の3分類(short_mile/middle/long)の境界値を確認する。"""
    assert distance_category(1200) == "short_mile"
    assert distance_category(1600) == "short_mile"
    assert distance_category(1601) == "middle"
    assert distance_category(2400) == "middle"
    assert distance_category(2401) == "long"
    assert distance_category(None) == "unknown"


def test_track_condition_aptitude_falls_back_to_recent_form_when_no_history():
    """同じ馬場状態での実績が無い馬は、track_condition_aptitudeがrecent_formと
    同値になることを確認する。"""
    history = FeatureHistory()
    history.update("H1", None, None, finish_position=1, head_count=4)

    features = history.get_features("H1", None, None, track_condition="良")

    assert features["track_condition_aptitude"] == features["recent_form"] == 1.0


def test_track_condition_aptitude_uses_condition_specific_history_when_available():
    """重馬場での実績が悪い馬は、重馬場指定時のtrack_condition_aptitudeが
    低くなることを確認する(良馬場の実績には影響されない)。"""
    history = FeatureHistory()
    history.update("H1", None, None, finish_position=1, head_count=4, track_condition="良")
    history.update("H1", None, None, finish_position=4, head_count=4, track_condition="重")

    features = history.get_features("H1", None, None, track_condition="重")

    assert features["track_condition_aptitude"] == 0.0


def test_pace_style_defaults_when_passing_order_unknown():
    """passing_orderが一度も記録されていない馬はpace_styleが中立値のままになる。"""
    history = FeatureHistory()
    history.update("H1", None, None, finish_position=1, head_count=4)

    features = history.get_features("H1", None, None)

    assert features["pace_style"] == DEFAULT_SCORE


def test_pace_style_rewards_closers_over_front_runners():
    """最初のコーナーから最終コーナーにかけて大きく順位を上げた馬(差し)は、
    常に先頭を維持した馬(逃げ)よりpace_styleが高くなることを確認する。"""
    history = FeatureHistory()
    # 8頭立て、最後方(8番手)から最終コーナーで1番手まで押し上げた(差し切り)
    history.update(
        "CLOSER", None, None, finish_position=1, head_count=8, passing_order="8-8-8-1",
    )
    # 8頭立て、ずっと1番手を維持(逃げ)
    history.update(
        "LEADER", None, None, finish_position=2, head_count=8, passing_order="1-1-1-1",
    )

    closer_features = history.get_features("CLOSER", None, None)
    leader_features = history.get_features("LEADER", None, None)

    assert closer_features["pace_style"] > leader_features["pace_style"]
    assert leader_features["pace_style"] == DEFAULT_SCORE  # 順位変動なし=中立値


def test_weight_burden_defaults_when_no_weight_history():
    """斤量の履歴が無い馬はweight_burdenが中立値のままになる。"""
    history = FeatureHistory()
    history.update("H1", None, None, finish_position=1, head_count=4)

    features = history.get_features("H1", None, None, weight_carried=56.0)

    assert features["weight_burden"] == DEFAULT_SCORE


def test_weight_burden_rewards_lighter_than_usual_load():
    """過去の平均斤量より今回軽い斤量を背負う馬は、weight_burdenが0.5より
    高くなることを確認する。"""
    history = FeatureHistory()
    history.update("H1", None, None, finish_position=1, head_count=4, weight_carried=58.0)
    history.update("H1", None, None, finish_position=1, head_count=4, weight_carried=58.0)

    features = history.get_features("H1", None, None, weight_carried=54.0)

    assert features["weight_burden"] > DEFAULT_SCORE
