# scripts/archive

閉じた phase の研究スクリプトと、そのテスト。動かす物ではない(記録として残す)。
- 台帳・設計書は元のパス(scripts/xxx.py・tests/xxx.py)で書いてあるので、下の表で読み替える。
- テストは scripts/archive/tests/ に置き、pytest の対象(tests/)から外した。動かすときは `uv run pytest scripts/archive/tests/xxx.py` の前に、そのテストの sys.path を scripts/archive に向け直す(11/05 に移したテストは、phase213 で差し込みの行を外した後の版なので、scripts/archive と tests を sys.path に足す)。
- 移す前に、残るファイルからの import・子プロセスの起動・文書の手順に名前が無いことを確かめた(2026-11-03 の点検)。

## 2026-11-03 に移した物

| 旧パス | 新パス |
|---|---|
| scripts/ana_stage.py | scripts/archive/ana_stage.py |
| scripts/backtest_plan_b.py | scripts/archive/backtest_plan_b.py |
| scripts/head_fixed_check.py | scripts/archive/head_fixed_check.py |
| scripts/h8_rework_check.py | scripts/archive/h8_rework_check.py |
| scripts/h009c_escape_rework.py | scripts/archive/h009c_escape_rework.py |
| scripts/h013_field_style_pace.py | scripts/archive/h013_field_style_pace.py |
| scripts/nar_conditions.py | scripts/archive/nar_conditions.py |
| scripts/jockey_popularity_table.py | scripts/archive/jockey_popularity_table.py |
| scripts/chain_nar_after_hist.py | scripts/archive/chain_nar_after_hist.py |
| scripts/chain_ped_after_nar.py | scripts/archive/chain_ped_after_nar.py |
| scripts/passing_refill_once.py | scripts/archive/passing_refill_once.py |
| scripts/nar_shutuba_check.py | scripts/archive/nar_shutuba_check.py |
| scripts/h016_prev_bias.py | scripts/archive/h016_prev_bias.py |
| scripts/m004_segment_weights.py | scripts/archive/m004_segment_weights.py |
| scripts/m005_manual_weights.py | scripts/archive/m005_manual_weights.py |
| scripts/h101_training_open_explore.py | scripts/archive/h101_training_open_explore.py |
| scripts/phase82_walkforward.py | scripts/archive/phase82_walkforward.py |
| scripts/phase84_weight_ss.py | scripts/archive/phase84_weight_ss.py |
| scripts/phase90_lore_misc.py | scripts/archive/phase90_lore_misc.py |
| scripts/phase94_nar_pair_check.py | scripts/archive/phase94_nar_pair_check.py |
| scripts/phase94_trial_review.py | scripts/archive/phase94_trial_review.py |
| scripts/phase100_s1.py | scripts/archive/phase100_s1.py |
| scripts/phase100_s1_4.py | scripts/archive/phase100_s1_4.py |
| scripts/phase100_s1_6.py | scripts/archive/phase100_s1_6.py |
| scripts/phase85_nar_formation_eval.py | scripts/archive/phase85_nar_formation_eval.py |
| scripts/phase108_long_jockey.py | scripts/archive/phase108_long_jockey.py |
| scripts/phase114_overlap.py | scripts/archive/phase114_overlap.py |
| scripts/phase123_front_jockey.py | scripts/archive/phase123_front_jockey.py |
| scripts/phase124_front_count_upset.py | scripts/archive/phase124_front_count_upset.py |
| scripts/phase146_c5_gate.py | scripts/archive/phase146_c5_gate.py |
| scripts/phase152_drz_place.py | scripts/archive/phase152_drz_place.py |
| scripts/phase165_drz_fav.py | scripts/archive/phase165_drz_fav.py |
| scripts/phase156_bankroll.py | scripts/archive/phase156_bankroll.py |
| scripts/phase174_info_need.py | scripts/archive/phase174_info_need.py |
| scripts/phase175_sim_gap_diag.py | scripts/archive/phase175_sim_gap_diag.py |
| scripts/phase177_subtract_roi.py | scripts/archive/phase177_subtract_roi.py |
| scripts/phase181_ceiling.py | scripts/archive/phase181_ceiling.py |
| scripts/phase181_date_check.py | scripts/archive/phase181_date_check.py |
| scripts/phase182_nar_bettype.py | scripts/archive/phase182_nar_bettype.py |
| scripts/phase182_consolidate.py | scripts/archive/phase182_consolidate.py |
| scripts/phase182_consolidate_jra.py | scripts/archive/phase182_consolidate_jra.py |
| scripts/phase184_late_move.py | scripts/archive/phase184_late_move.py |
| scripts/umaren_band_roi.py | scripts/archive/umaren_band_roi.py |
| scripts/nar_odds_probe.py | scripts/archive/nar_odds_probe.py |
| tests/test_chain_nar.py | scripts/archive/tests/test_chain_nar.py |
| tests/test_h009c_escape_rework.py | scripts/archive/tests/test_h009c_escape_rework.py |
| tests/test_h013_field_style_pace.py | scripts/archive/tests/test_h013_field_style_pace.py |
| tests/test_h016_prev_bias.py | scripts/archive/tests/test_h016_prev_bias.py |
| tests/test_h101.py | scripts/archive/tests/test_h101.py |
| tests/test_h8_rework_check.py | scripts/archive/tests/test_h8_rework_check.py |
| tests/test_head_fixed_check.py | scripts/archive/tests/test_head_fixed_check.py |
| tests/test_m004_segment_weights.py | scripts/archive/tests/test_m004_segment_weights.py |
| tests/test_m005_manual_weights.py | scripts/archive/tests/test_m005_manual_weights.py |
| tests/test_nar_conditions.py | scripts/archive/tests/test_nar_conditions.py |
| tests/test_nar_odds_probe.py | scripts/archive/tests/test_nar_odds_probe.py |
| tests/test_phase100_s1.py | scripts/archive/tests/test_phase100_s1.py |
| tests/test_phase100_s1_4.py | scripts/archive/tests/test_phase100_s1_4.py |
| tests/test_phase100_s1_6.py | scripts/archive/tests/test_phase100_s1_6.py |
| tests/test_phase108_long_jockey.py | scripts/archive/tests/test_phase108_long_jockey.py |
| tests/test_phase114_overlap.py | scripts/archive/tests/test_phase114_overlap.py |
| tests/test_phase123.py | scripts/archive/tests/test_phase123.py |
| tests/test_phase124.py | scripts/archive/tests/test_phase124.py |
| tests/test_phase152_drz_place.py | scripts/archive/tests/test_phase152_drz_place.py |
| tests/test_phase156_bankroll.py | scripts/archive/tests/test_phase156_bankroll.py |
| tests/test_phase165_drz_fav.py | scripts/archive/tests/test_phase165_drz_fav.py |
| tests/test_phase177.py | scripts/archive/tests/test_phase177.py |
| tests/test_phase181_ceiling.py | scripts/archive/tests/test_phase181_ceiling.py |
| tests/test_phase184_late_move.py | scripts/archive/tests/test_phase184_late_move.py |
| tests/test_phase84.py | scripts/archive/tests/test_phase84.py |
| tests/test_phase90.py | scripts/archive/tests/test_phase90.py |
| tests/test_phase94_trial_review.py | scripts/archive/tests/test_phase94_trial_review.py |
| tests/test_umaren_band_roi.py | scripts/archive/tests/test_umaren_band_roi.py |

## 2026-11-05 に移した物(phase213、ユーザーの了承。phase211 は 11/04 に閉じた、phase194〜196 は 11/03「一旦スルー」を閉じた)

| 旧パス | 新パス |
|---|---|
| scripts/phase194_tm_explore.py | scripts/archive/phase194_tm_explore.py |
| scripts/phase195_votes_explore.py | scripts/archive/phase195_votes_explore.py |
| scripts/phase196_umaren_t10_explore.py | scripts/archive/phase196_umaren_t10_explore.py |
| scripts/phase211_model_nagashi.py | scripts/archive/phase211_model_nagashi.py |
| scripts/phase211_model_partner.py | scripts/archive/phase211_model_partner.py |
| scripts/phase211_partner_wide.py | scripts/archive/phase211_partner_wide.py |
| tests/test_phase194_tm.py | scripts/archive/tests/test_phase194_tm.py |
| tests/test_phase195_votes.py | scripts/archive/tests/test_phase195_votes.py |
| tests/test_phase196_umaren_t10.py | scripts/archive/tests/test_phase196_umaren_t10.py |
| tests/test_phase211_model_nagashi.py | scripts/archive/tests/test_phase211_model_nagashi.py |
| tests/test_phase211_model_partner.py | scripts/archive/tests/test_phase211_model_partner.py |
| tests/test_phase211_partner_wide.py | scripts/archive/tests/test_phase211_partner_wide.py |

## 2026-11-12 に消した物(総点検、ユーザー「全部消していい」)

ここには移さず、作業の場から消した。中身は右のコミットに残る。見るのは `git show <コミット>:<パス>`、戻すのは `git checkout <コミット> -- <パス>`。
- 選び方: 固定・タスク・常駐の子・設定・運用の文書・メモを起点に読み込み(ast)をたどり、どこからも使われず、phase が閉じた物だけ。2027 年の材料・P-待機・表示の係数の作り直しの道具・取得と DB の道具は残した。
- phase236・237・253 は reports/phase211_logs/fade_tags_standout_2026-11-10.py(2027-04 の危険度の設計の材料)が読むので残した。
- このフォルダの phase196_umaren_t10_explore.py・umaren_band_roi.py(とそのテスト)は jvodds/r1_umaren.py を読むので、動かすときは先に r1_umaren を戻す。

| パス | 中身が残るコミット |
|---|---|
| scripts/phase197_race_probe.py | c6176d3 |
| scripts/phase227_dist_gate.py | fb19151 |
| scripts/phase260_mark_longshot.py | 8172f91 |
| scripts/phase264_v2_trio_long.py | fe1bfec |
| scripts/h004_pedigree_going.py | a8ce345 |
| scripts/h012_stability_detail.py | c496212 |
| scripts/jvodds/probe_post.py | 71c1162 |
| scripts/jvodds/r1_t3_detail.py | 403e0e1 |
| scripts/jvodds/r1_umaren.py | 1743a44 |
| tests/oneshot/test_phase260_mark_longshot.py | 89bff21 |
| tests/oneshot/test_phase264_v2_trio_long.py | 89bff21 |
| tests/test_h004_pedigree_going.py | 1724124 |
| tests/test_jvodds_r1_umaren.py | 1724124 |
| viz/mock/concept_easy.html・improve_inject.html(10/26 の画面の見本) | 0808471 |
| viz/mock/improve_home.html・improve_race.html・improve_results.html | 0848a71 |
| viz/predict_202506050811.html・_v2・viz/predict_202605021211_sim_demo.html・_sim_v2・viz/predict_202605040211.html・_scenario_demo・viz/replay_202506050811.html・viz/replay_202606040911.html(展開の見本 8 本) | 0848a71 |
