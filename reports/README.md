# reports の索引(2026-10-04 作成、reports/archive/phase30_folder_cleanup.md)

- `phaseNN_…` のファイルは動かさない(コード・文書から `reports/phaseNN_…` と章番号で参照されているため)。新しいフェーズはこの表に1行足す。
  例外: 2026-11-04 に、閉じた phase1〜74 のうちコード・台帳・事前登録・固定から名前の出ない 30 本を `archive/` へ移した(夜間の総点検 3 章 9、ユーザーの了承)。表の `archive/…` がそれ。
- 日付付きの文書・古いまとめは `archive/` に置く(2026-10-14〜)。この索引の各行の結論の全文は `archive/README_full_2026-10-14.md`、最新の状態は各設計書の末尾の章を見る。
- phaseNN_logs/ は各フェーズの集計の元データ(JSON)。confirm/ は確認期間の事前登録と週の報告。model_freeze.json は凍結の記録(中央の確認期間の基準)。

| フェーズ | ファイル | 題名 | 状態・結論 |
|---|---|---|---|
| 1 | phase1_analysis.md | 解析 | 完了 |
| 2 | phase2_design.md / archive/phase2_review.md | ギャップ分析と改造計画 | 完了 |
| 3a | archive/phase3_report.md | オッズ取得と期待値計算の修正 | 完了(期待値は使わない方針へ) |
| 3b | phase3b_design.md / archive/phase3b_report.md | 1-2-3着率・推奨買い目・見送り判断 | 採用 |
| 4 | phase4_model_design.md / archive/phase4_report.md | 確率モデルの改善 | 採用 |
| 5 | phase5_speed_figure_design.md / archive/phase5_report.md | 自前の馬場差補正タイム指数 | 採用(v2 の特徴量) |
| 6 | phase6_design.md | データ拡充・着順全体の学習・発売中オッズ | 完了 |
| 7 | phase7_pace_design.md | 隊列予想と展開 | 採用(表示) |
| 8 | phase8_scenario_design.md / archive/phase8_report.md | 枠色・ペース手動切替・馬場切替 | 採用(表示) |
| 9 | archive/phase9_course_view_design.md | ゴールへ進むコース表示 | 採用(表示) |
| 10 | phase10_course_map_design.md | 近似コース図 | 採用(表示) |
| 11 | phase11_simulation_design.md | 展開シミュレーション | 不合格(表示しない) |
| 12 | archive/phase12_report.md | 全10場の拡充後の再評価・凍結 | 完了(★1 採用、v2 は影) |
| 13 | phase13_redesign.md | シミュレーション/ペース切替の再設計 | v2 基準は合格・A1 基準は不合格 |
| 14 | phase14_nar_design.md | 地方のデータ収集 | 完了(品質確認済み) |
| 15 | (phase15_logs のみ) | JRA のクッション値 | 予測への効果なし・不採用 |
| 16 | phase16_onsale_status_design.md | netkeiba の発売中オッズの扱い | 採用 |
| 17 | phase17_jra_odds_design.md | JRA 公式の発売中オッズ | 採用 |
| 18 | phase18_weekend_batch_design.md | 週末の一括処理と途中経過 | 採用(毎週運用) |
| 19 | archive/phase19_business_design.md / archive/phase19_data_sources.md | 予想情報の販売 | **中止**(個人の私的利用に限る) |
| 20 | phase20_site_design.md | 個人用の予想サイト | 採用(v3 まで改修) |
| 21 | phase21_plan_b_design.md | 連系の買い目B(参考) | 採用(参考表示) |
| 22 | phase22_ana_model_design.md | 穴狙いモデル(オッズ使用) | 段階1で**不合格** |
| 23 | phase23_undervalued_design.md | 過小評価の条件(オッズ不使用) | 該当なし |
| 24 | phase24_jockey_lore_design.md | 騎手の経験則 49 項目 | BH 後に有意なし |
| 25 | phase25_jockey_adj_and_history_design.md | 騎手補正(参考)と過去データ | 採用(参考表示) |
| 26 | phase26_nar_conditions_design.md | 地方の条件・騎手の検証 | 該当なし |
| 27 | archive/phase27_nar_model_policy.md | 地方モデルの方針 | 決定済み |
| 28 | phase28_nar_model_design.md | 地方モデルの本設計 | **保留**(3着内の校正が合わず。判定の期間は未使用で残す) |
| 29 | phase29_v3_draft.md | 中央モデル v3(長い履歴・血統・経験則) | 実装中(血統の取得後に調整) |
| 30 | archive/phase30_folder_cleanup.md | フォルダ構成の整理 | 進行中 |
| 34 | archive/phase34_site_danger_and_notes_design.md | サイト: 危険な人気馬の印・細かい注記の削除 | 採用(表示のみ) |
| 33 | phase33_head_fixed_design.md | 危険な人気馬を頭に固定した連系(探索) | 根拠なし |
| 32 | phase32_fade_design.md | 人気の割に来ない馬(危険な人気馬) | 印だけ(買い目Aからは外さない) |
| 31 | phase31_horse_aptitude_design.md | 馬ごとの得意条件・着順に出ない好走 | 通過なし。H4 血統は取得後 |
| 35 | phase35_blinker_design.md | 初ブリンカーの検証 | 確認できない |
| 36 | archive/phase36_research_survey.md | 研究計画 v1 の Step 1(検証できるかの調査) | 完了 |
| 37 | phase37_market_lore_design.md | 経験則4つ(減量騎手・連番・前走逃げ勝ち・馬体重) | 連番は確認できた / 前走逃げ勝ち 保留(前向きで確認)/ 他は超過なし |
| 38 | phase38_track_bias_design.md | 当日の内外の偏り(H6 の深掘り) | 開発期間と準確認(2025)で再現。最終の判定は前向き |
| 39 | phase39_track_bias_live_design.md | 当日の内外の偏りを発走直前に表示(参考) | 実装済み(表示だけ)。前向きの判定は 2026-12-28 の後に1回 |
| 40 | phase40_h8_rework_design.md | 前走逃げ勝ち(H8)の作り直し: 今回も逃げを再現できるか | 確認できない。Issue #3 |
| 41 | phase41_h003_prev_content_design.md | 前走逃げ勝ち(H003)を前走の中身で説明できるか | 確認できない。FG-011。Issue #3 |
| 42 | phase42_h009_escape_pressure_design.md | H009 逃げ圧力(逃げ馬の頭数 × 逃げ依存度) | 不採用。頭数版は H009b として前向きへ。Issue #9 |
| 43 | phase43_h010_jockey_condition_design.md | H010 騎手 × 条件の得意は市場と現行モデルに追加の情報を持つか | 探索で終了(ユーザーの決定)。FG-007。Issue #10 |
| 44 | phase44_h004_pedigree_going_design.md | 血統×馬場(H012、phase31 の H4 を置き換え) | 探索で終了(ユーザーの決定)。FG-008。Issue #12 |
| 45 | phase45_h009c_escape_pressure_rework_design.md | H009c 逃げ圧力の作り直し(逃げ依存度を測り直す) | 探索で終了。FG-009。Issue #9 |
| 46 | phase46_h011_class_change_design.md | H011 クラスの昇級・格下げ(中央) | 昇級初戦は確認できない。格下げは探索。FG-010。Issue #13 |
| 47 | phase47_h013_field_style_pace_design.md | H013 出走馬全体の脚質の構成とペース | Q1a 不通過(2025、1回だけ)。FG-012 |
| 48 | phase48_odds_capture_design.md / archive/phase48_history.md | 発走前の固定の時点(約10分前)の JRA 公式オッズの記録(Stage 3 の土台) | 設計 v5(2026-10-09 承認)。試験 T0〜T3(18章)。実装はこれから |
| 49 | phase49_training_time_design.md | 調教タイム(JRA-VAN の坂路・ウッド)の取り込みと探索 H014(Stage 1) | 取り込み 443.8 万行、JV-Link の 1 年分と完全に一致(照合は合格)。Dev(1 回だけ): 14 日の本数 T6 は市場に対して +1.55pt(+0.98〜+2.12)・v2 に対して +1.48pt、T2・T8 も正の向き。Stage 2 の検出力が 2 ブロックで 50% に届かず、T2・T6・T8 が P-待機、ほかは P-低(案)。回収率は計算していない |
| 50 | phase50_training_fetch_trial_design.md | 調教データの取得の試行 | 試行中(〜11/20)、11/21 以降に trial_report を 1 回 |
| 51 | phase51_nar_live_design.md | 地方の予想の実用化 | 採用 |
| 52 | phase52_nar_bias_design.md | 地方の当日の偏りの参考表示 | 試行(10/11〜12)、設計 9 節 |
| 53 | archive/phase53_market_neglect_plan.md | 市場が軽視する馬の研究方針の整理 | 方針の案(13章で反映) |
| 54 | archive/phase54_display_calibration_plan.md | 表示の校正・研究 A・B の期間 | 計画(10章) |
| 55 | phase55_feature_group_comparison_design.md | 特徴量群を変えた複数モデルの比較 | 設計(M003 へ) |
| 56〜58 | archive/phase56_* / archive/phase57_* / archive/phase58_window_loader_and_ledger_drafts.md | 期間を絞るローダー db_window と oos_ledger | 採用(`scripts/db_window.py`) |
| 59 | phase59_live_automation_design.md | 常時の自動運用 live_launcher | 採用(稼働中) |
| 60 | phase60_passing_from_corner_table.md | 中央の通過順位の欠けを補う | 採用 |
| 61 | archive/phase61_nar_live_results_display.md | 地方の当日の結果の速報表示 | 採用 |
| 62 | phase62_site_ui_spec_v1_design.md | 予想サイトを UI 仕様 v1 に合わせる(表示だけ) | 実装(62a 画面構成・結果状態・予想の履歴 / 62b 仕様 5.4 の回収率・的中率(中央・参考)/ 62c トップの要約は数字を出さない設定)。傾向分析・イチオシ馬・レース分類・地方の集計は見送り(5章) |
| 63 | archive/phase63_site_polish_design.md | サイトの見た目の調整 | 採用 |
| 64 | archive/phase64_m003_run.md | M003 の実行(H025) | G3・G2 P-待機、他は P-低 |
| 65 | archive/phase65_freeze_eol_investigation.md | 凍結のハッシュと改行コード | config を LF に戻して一致 |
| 66 | phase66_nar_market_model_design.md | 地方の市場 + モデル | 上積みは確認できない(案C) |
| 67 | phase67_h016_stage1_and_t6_plan.md / phase67_nar_beyond_market_design.md | H016 Stage 1・T6 の計画・地方の市場の外 | H016 P-不安定 |
| 68 | phase68_nar_display_parity_design.md | 地方の表示を中央にそろえる | 採用、H028・H029 の記録を登録 |
| 69〜72 | archive/phase69_* / archive/phase70_* / archive/phase71_* / archive/phase72_dirt_fig_correction_design.md | 条件別の重み・手動の重み・タイム指数・ダートの補正 | H030・H031・H033 P-低、H032 V1・V2・H034 P-待機(期限 2027-03-31) |
| 73 | phase73_nar_display_top3_design.md | 地方の3着内率の表示の補正 | 採用(10/16〜) |
| 74 | archive/phase74_site_mobile_redesign_design.md / archive/phase74_history.md | スマートフォン向けのサイト | 採用 |
| 75 | phase75_race_shape_sim_design.md / phase75_history.md | 展開の連動(3連複、H035) | 登録・未実行、保留の見直しは 2027-07-31 まで |
| 76 | phase76_t6_forward_prep_design.md | 調教 T6 の Forward の準備 | 11/21 以降に準備(10・11 章) |
| 77 | phase77_h036_jockey_market_excess_design.md ほか | 騎手の人気超過(H036) | A の jc_all P-待機(期限 2027-03-31) |
| 78 | phase78_integrated_plan.md ほか | 騎手補正の拡張・試行(H037) | 段 B の評価は 2027-03-31 以降に 1 回 |
| 79 | phase79_h004_recount_design.md | H004 の再検証(H004r) | 台帳に追記 |
| 80 | phase80_counts_deff_design.md | 遡及評価の件数・設計効果 | 値は地方 10/29・中央 11/28 の後に出す |
| 81・82 | phase81_graded_race_trends_design.md / phase82_graded_history_fetch_design.md | 重賞の傾向・過去の取得 | 取得完了(`keiba_graded.db`) |
| 83 | phase83_lore_explore_design.md | 経験則の探索 | 設計書の末尾 |
| 84 | phase84_weight_silverstate_design.md | 体重・シルバーステート(H044) | 地方の補正 −2pt を採用(10/23〜) |
| 85 | phase85_nar_formation_design.md | 地方の隊列予想 | 採用(表示だけ) |
| 86 | phase86_formation_market_design.md | 予想で前の馬と市場(H045) | 前の馬は見込みより約1.5pt来ない |
| 87 | phase87_front_bias_design.md | 前後の偏りの持続(H051〜H053) | 地方で続くが隊列の予想では使えない |
| 88 | phase88_position_battle_design.md | 中央の前の人気馬(H056・H054) | 中央でも見込みより来ない |
| 89 | phase89_model_front_check.md | モデルの前の馬の3着内率 | 高すぎるとは言えない、11 月末に再点検 |
| 90・91 | phase90_lore_misc_design.md / phase91_front_forward_draft.md | 経験則の探索・前の人気馬の前向きの登録の下書き | 下書き(2027-03 の配分の材料) |
| 92・93 | phase92_adjacent_pairs_design.md / phase93_adjacent_adj_design.md | 隣の馬番の組 | 地方の補正 ×1.10 を採用(10/24〜)、中央は凍結の解除の後 |
| 94 | phase94_nar_pair_design.md / phase94_trial_review.md | 地方の馬単のお試し | 10/29 に見直し |
| 95・96 | phase95_graded_candidates_plan.md / phase96_graded_special_plan.md | 重賞の候補(H066)・合わせ方(H068) | 記録中、評価は 2027-03-31 / 05-07 以降 |
| 97 | phase97_front_prev_design.md | 前走で前の馬の買いかぶり(H069・H070) | 2027-03 の相談の材料 |
| 98・99 | phase98_adjacent_bias_design.md / phase99_adjacent_proximity_design.md | 隣の組 × 偏り・位置の近さ(H073・H074) | 位置の近さでは分けられない |
| 100 | phase100_nar_bias_forward_design.md / phase100_history.md | 地方の当日の偏り × 予想の位置 | S1-6 で一区切り(V2-a)、記録しない |
| 101 | phase101_jump_return_design.md | 前走が障害(H075) | −0.7pt(区別できない)、サイトの印だけ |
| 102 | phase102_t3_worktree_design.md | T3 の作業ツリー・欠けの記録 | 採用 |
| 103・104 | phase103_v3_going_design.md / phase104_v3_forward_design.md | v3 と Forward の登録 | 10/31〜3/31、2027-04 に 1 回判定 |
| 105 | phase105_signal_overlap_design.md | 印の重なりの記録 | 記録中(10/25〜)、2027-03 / 05-07 以降に見る |
| 106 | phase106_site_ui_design.md | サイトの基本ページ | 採用 |
| 107 | phase107_shadow_special_design.md | 平場の影の記録(H076) | 記録中(10/31〜3/31) |
| 108 | phase108_long_distance_jockey_design.md / phase108_history.md | 長距離の騎手の重み(H077) | P-低で終了 |
| 109 | phase109_prev_decompose_design.md | 前走の分解(H078) | C2 は H003 の形に乗る、別には登録しない案 |
| 110 | phase110_big_loss_design.md | 前走の大敗(H080・H081) | D1 P-待機 |
| 111・112 | phase111_front_signals_design.md / phase112_front_adjacent_design.md | 前の馬の印・前の隣の組 | 記述(2027-03 の材料) |
| 113 | phase113_first_corner_design.md | 最初のコーナーと隣の組 | 設計書の末尾 |
| 114 | phase114_nar_transfer_design.md | 地方の転入・休み明け(H088) | 全部抜くと −2.6pt、印の本数で単調 |
| 115 | phase115_audit_fixes_design.md | 横断の点検の対応 | v3 の登録を守りの追加で登録し直し |
| 116 | phase116_payout_focus_design.md | 配当特化(H089〜H091) | H089 P-終了・H090 P-待機・H091 P-低、影の記録なし |
| 117 | phase117_fade_candidates_design.md | 平場の消し候補の表示 | 表示だけ、評価は 2027-03 以降 |
| 118 | phase118_pricing_explore_design.md | 馬連・3連複の隣の組(H094・H095) | H094 P-終了・H095 P-待機 |
| 119・120 | phase119_graded_elimination_design.md / phase120_graded_fade_display_design.md | 重賞の消し条件(H092) | P-低、0-0-0-N を表示だけ |
| 121 | phase121_danger_bundle_design.md | 危険度の束ね方(H090) | 地方 P-有望・中央 P-待機、2027-04 に相談 |
| 122 | phase122_nar_v4_design.md | 地方 v4(市場 + G4 市場の形 + G7 隣の馬番) | 10/28 に Forward を登録(2026-10-28〜2027-04-27、look 12/28・2/28・4/28、途中で見ない、サイトに出さない)。開発の後半 D +0.0044 [+0.0024, +0.0064]。土台 M0 の歪みの注意は audit_2026-11-03 |
| 123 | phase123_front_jockey_design.md | 騎手の「前で残す力」と前の馬の買いかぶり(H097・H098、探索) | P-低で終了 |
| 124 | phase124_front_count_upset_design.md | 逃げ候補の数と荒れ方(H099・H100、探索) | P-低で終了 |
| 125 | phase125_front_battle_display_design.md | 地方の「逃げ候補が多いレース」の見せ方(表示だけ) | 10/27 実装。注とカードの札、確率・買い目は変わらない |
| 126 | phase126_bet_form_design.md | 予想ページの馬券フォーム(自分の購入の記録、目指す形の B) | 10/27 実装(フォーム・/api/bets・精算・自分の馬券のページ)。合言葉は 10/28 に外した(phase148) |
| 127 | phase127_weekly_roi_design.md | 週ごとの回収率の参考表示(成績のページ) | 10/27 実装。表示だけ、印ごとの回収率は出さない |
| 128 | phase128_soon_page_design.md | 直前の 1 画面(「直前」のページ) | 10/27 実装。既存の部品を並べるだけ |
| 129 | phase129_site_glance_design.md | 判定の色の段・スマホの下ナビの「次」ボタン・レース詳細の 3 行サマリ | 10/28 実装(表示だけ) |
| 130 | phase130_jvlink_odds_ts_design.md / phase130_history.md | JRA-VAN の時系列オッズ(0B41)の取り込み | 段 1 済み(23,605R)・R1 で確定の一致 99.99%。生のファイルは gz に |
| 131 | phase131_central_market_base_design.md / phase131_history.md | 中央の市場の土台 M0 とずれの補正 D(探索) | 2024 の D − M0 +0.0007(差を確認できない)、P-待機 |
| 132 | phase132_ops_guards_design.md | 運用の守り(O-1〜O-7、黙って欠ける・止まるのを防ぐ) | reviewer の反映(v2)の後に実装済み(O-1〜O-7) |
| 133 | phase133_research_policy_v4_design.md | 研究方針 v4 の差分(α の 3 族・二層の Forward・候補の束ね) | 10/27 承認・実装(research_policy 14 章・ledger_summary・db_window_nar)。10/31 の v5 で一部を外した |
| 134 | phase134_forward_guards_design.md | Forward の判定の守りと読み方の固定 | 実装済み(G1〜G4)。開始の行は 2027-05-07 の判定の直前 |
| 135 | phase135_shared_rules_design.md | 結果の読み方の共通化(確定・取消・人気の判定を 1 か所に) | 10/27 実装。振る舞いは変えない |
| 136 | phase136_nar_front_s_design.md | 地方の印の合成 S(表示だけ) | 10/27 実装。効果は確認されていない |
| 137 | phase137_hana_model_design.md | ハナのモデル(最初のコーナーで先頭に立つ確率、表示だけ) | 10/27 実装。中央・地方とも表示の基準を満たす |
| 138 | phase138_training_open_explore_design.md / phase138_history.md | OP 以上の調教時計の探索(H101) | P-不安定 |
| 139 | phase139_graded_fade_training_design.md / phase139_history.md | 重賞の消し条件に坂路の調教を足す(H102、2010〜2019 の 1 回) | P-待機(2010〜2019 の重賞は使用済み) |
| 140 | phase140_nar_top3_direct_design.md / phase140_history.md | 地方の3着内を直接学ぶモデル(影) | dev で止めた(P-待機)。今の表示に対して差を確認できない。07〜09 は未使用のまま |
| 141 | phase141_buried_three_design.md / phase141_history.md | 監査の埋もれた材料 3 本(H103〜H105) | H103 C3 はモデルも取りこぼす(中央 +2.8・地方 +4.3pt)、H104 休み明け 2 走目 地方 −2.9pt、H105 モデルも 1 位の人気馬 中央 −2.9pt。優先度は案 |
| 142 | phase142_nar_v4_value_bands_design.md / phase142_history.md | 地方 v4 の比の帯ごとの回収率(参考の試算) | 割安の表示の根拠は見つからない。比 ≥ 1.3 は穴で回収率が低く、M0 だけでも同じ形 |
| 143 | phase143_danger_bundle_add_design.md / phase143_history.md | 危険度の束(H090)に H104・H105 を足す(記述) | どちらも束に足す候補(地方 −3.5pt・中央 −2.7pt の上乗せ)。中央は足しても検出力 1 年 24% |
| 144 | phase144_buried_three_display_design.md | H103〜H105 をサイトの表示に組み込む(表示だけ) | 消し候補の R に地方 R8・中央 R9 を足し、H103 は「上がり好走」の印と直前の画面の 1 行。確率・判定・買い目は変えない。中央 D の群 GC は H103 と同じ定義(順序は変えない) |
| 145 | phase145_market_base_display_design.md / phase145_history.md | 「土台」(人気帯の市場の平均)と物差しの表示(roi_issues_2026-10-28 の A) | 「A1 が強気」を外し土台の行。地方の週の表に 1 番人気の複勝の列(中央は A1 の判定の後)。診断: ◎は 1 番人気 39%、20 倍以上を含む点は馬連 23%・単勝 5% |
| 146 | phase146_prep_2026-10-28.md / phase146_retro_design.md / phase146_report.md | 0B41 のさかのぼり(#1〜#4、Stage 3 の候補探し) | #1 は下調べで閉じた。#2・#3・#4 とも切る(10/29)。Stage 3 の候補は空 |
| 147 | phase147_nar_pre_net_design.md | 地方の 30 分前の取り直し(nar_pre)の通信の不調の扱い(deep_dive_2026-10-28 gap2) | 実装済み(d22fa2d)。28 は刻みを飛ばす、名前解決の失敗は全体の停止に数えない。launcher の側は 10/28 22:06 の再起動から有効 |
| 148 | phase148_bets_no_token_design.md | 自分の馬券の記録(/api/bets)の合言葉を外す(ユーザーの決め) | 実装済み。合言葉なし。POST は 2 秒に 1 回・1 日 300 行まで(429)。サーバーは 10/28 22:07 に入れ替え、JS はサイトの次の作り直しから |
| 149 | phase149_bets_api_hardening_design.md | /api/bets への攻撃を想定した守り(ユーザーの指示) | 15 の攻撃を再現して塞いだ: 日付のパス・UNC、送り主ごとの上限、他サイト・Host、取り消しの範囲、時間切れ、精算の late_server ほか。認証が無いことによる残りは 3 章 |
| 150 | phase150_k1_forward_design.md / phase150_history.md | H106 勘 K1(地方の重・不良 × 抜けた馬、ハナの上位 2 頭の 3着内)の前向きの記録 | 10/29 登録、10/30〜。途中で見ない。月ごとに counts(STATUS 1 章) |
| 151 | phase151_blinker_t10_design.md / phase151_report.md | ブリンカーの見直し(H109) | 初ブリンカーの勝ちは T−10 の見込みどおり(比 1.03 [0.83, 1.24])、P-終了 |
| 152 | phase152_drz_place_design.md / phase152_report.md | H110 単勝 → 複勝の公正価格(Dr. Z 型、C1) | v1.2(50 倍未満)で印 643 頭の複勝 91.4% [77.0, 107.4]・比 1.19 [0.98, 1.46]、P-終了 |
| 153 | phase153_k2_k3_design.md / phase153_report.md / phase153_history.md | ヒアリングの勘 K2(笹川が飛ぶ、H111)・K3(横山和生・岩田望来の複勝、H112)の下見 | K2: 勘より前の期間で差 +2.8pt [−5.2, +11.0]、切る(P-終了で確定 10/29)。K3: 3着内の R 1.031・他の騎手との比 0.999、複勝 83.6%、窓では市場どおり(P-待機で確定 10/29、期限 2027-03-31) |
| 154 | phase154_reads_button_design.md / phase154_history.md | 読みのボタン(発走前の読みの記録と自動の答え合わせ。来る/飛ぶ・前残り/差し・荒れる/固い) | 実装済み(10/29)。レース詳細の購入の記録の下に「読み」のカード、/api/reads、毎時の bets_settle で答え合わせ、mybets に「読みの答え合わせ」。購入の記録の中央の発走時刻の形も直した |
| 155 | phase155_jv_0b42_design.md | 0B42(馬連の時系列オッズ)の取り込み(C2) | 段 1 は 10/31 に 23,605/23,607R、R1 一致 99.84%。週次は火 22:00 のタスク |
| 156 | phase156_bankroll_design.md / phase156_report.md | 要る元手の計算(地方、市場の平均の形だけ。hearing_2026-10-29b 案 1) | 済み(10/29)。抜けた馬 → 2〜4 番人気の馬単の土台 77.3%・抜けた馬の複勝 95.3%。月 1 万円の馬単は半年で中央値 −13,500 円・要る元手 21,000〜27,000 円、複勝 100 点/月は SD 2.2% で半年で 89% と 100% を見分けられる。仮説ではない |
| 157 | phase157_standout_soon_design.md / phase157_history.md | 「抜けた馬 → 2〜4 番人気の馬単」の形を直前の画面に(表示だけ。hearing_2026-10-29b 案 3) | 実装済み(10/29)。土台の表に S1 の行(地方 馬単 77.3%・複勝 95.3%、中央 88.6%・96.1%)、直前の画面に「抜けた馬のレース」の節とカードの 1 行。地方の直前のオッズは nar_live_odds。予想・判定・買い目・記録は変えない |
| 158 | phase158_paper_wallet_design.md | 仮想の財布(確かめ用の複勝・ワイドの多点)を購入の記録に足す(hearing_2026-10-29b 案 2) | 実装済み(10/29)。記録に wallet(paper / real)、フォームの切り替え、mybets に「財布ごと」の表と「確かめ」の節(回収率・SE・要る点数の目安、SE 2.75% が目標)。受け口は閲覧サーバーの再起動の後に有効(10/29 15:35 に再起動済み)。記述だけで台帳の外 |
| 159 | phase159_review_tags_design.md | 見返しのタグ(結果の後の「持ったまま」「前残り / 差し」。hearing_2026-10-29b 案 4) | 実装済み(10/29)。結果の後のレース詳細に「見返し」のカード、/api/review、記録 data/reads/review.jsonl、mybets に「見返しのタグ」(自動の判定・事前の読みとの一致)。「前走 持ったまま」の表示はタグが貯まってから別に決める |
| 160 | phase160_fresh_maiden_forward_design.md | H113 中央の「固い」(初出走馬が 1/4 以上の未勝利戦の既走 T−10 人気 1〜3 の複勝)の Forward | 10/29 登録、2026-10-30〜印 250 頭の月末・最長 2028-04-29。月ごとに counts |
| 161 | phase161_site_feedback_design.md | サイトを使った感想 5 点の反映(表示と購入の記録の方式) | 設計 v1(10/30)。中身は設計書 |
| 162 | phase162_h114_retro_design.md / phase162_nar_odds_lag_design.md / phase162_nar_odds_lag_report.md | H114(別の判定)と、地方の出馬表のオッズの遅れの試し(番号が重なった) | H114 は counts で印 249 頭、門に届かず判定せず閉じた(10/31)。遅れの試しは 30/30 一致で遅れていない |
| 163 | phase163_past_block_design.md / phase163_history.md | 過去ブロック 中央 2014-06-07〜2019-12-28 に H115・H116(TARGET の手元のファイル) | 11/02 run 済み(各 1 回)。H115 残さない: S1 の 1 番人気で R ≤ 1 の複勝 94.5% [92.1, 96.7]、100% は排除。H116 残す規則を満たした: 1〜3 番人気で R ≥ 2 の 3着内は見込みより −9.37pt [−13.54, −5.16]。回収率は確かめていない。表示の書き換えは相談(history) |
| 164・165 | phase164_drz_soon_design.md / phase165_drz_fav_design.md | H110 の札を直前の画面に出す / 中央 2023-10〜2024-12 で 1 回見る | 繰り返されず、10/31 に札を外した |
| 166 | phase166_record_first_policy_design.md | 研究方針 v5「記録第一(表示が登録)」 | 10/31 確定(research_policy 15 章)。灰色の棚の解放は A5 |
| 167 | phase167_course_elevation_design.md | 展開予測の改善: コースの起伏(高低差・坂の区間)の表示と、位置の流れ・ペース・誰に向くかの計画 | 段 1 実装済み(10/31、JRA 10 場・地方 14 場の公式の本文)。段 2〜4 は計画だけ |
| 168 | phase168_formation_prob_design.md | 位置の流れの見込み(段 2): 3角・4角の前・中・後の確率とハナ争い(ハナのモデル + Plackett–Luce、表示だけ) | 実装・run 1 回(10/31)。4 地点とも帯の校正(基準 2)を満たさず出さない。出るのはハナの行の「単騎の見込み / n 頭で争う / 混戦」だけ |
| 169 | phase169_formation_ties_design.md | 段 2 の正解をコーナーの同着に合わせる(同着の塊の中で等分。中央は 62% の馬が同着) | run 1 回(10/31)。中の帯のずれは消えたが、確率の低い帯(〜20%)で前 0.71〜0.80・後 1.16〜1.21 と平らすぎて 4 地点とも出さない。次は馬ごとの τ か校正を 1 段 |
| 170 | phase170_formation_tau_design.md | 段 2 のぶれの幅を前寄りの度合いで変える(κ_i = exp(δ·(0.5 − exp_i)) を Gumbel に掛ける。前の馬ほど後ろに落ちる尾が長い) | run 1 回(10/31)。δ = 1.0 で 4 地点とも帯の校正を満たし**表示する**(前・後の帯 0.92〜1.10)。レース詳細に馬ごとの前・中・後の割合と「流れ」の行 |
| 171 | phase171_umaren_t10_base_design.md / phase171_report.md | T−10 の馬連の帯ごとの市場の回収率と S1 の馬連 3 点(C2、記述) | 100 倍未満で 75% 前後・300 倍以上 45%、S1 の馬連 3 点 82.1% |
| 172 | phase172_race_sim_design.md | 展開のシミュレーション(中央、見るたびに変わる 1 回分、表示だけ) | 10/31 実装。ρ_c 0.99・ρ_f 0.55(中央 2021) |
| 173 | phase173_pace_prob_design.md | ペースの見込み(段 3、表示だけ) | run 1 回で試しの相関 0.125 [0.093, 0.157](基準 1 未達)、帯の校正は満たし、ユーザーの決定で表示(11/01) |
| 174 | phase174_longshot_info_need_design.md | 穴の帯で 120% に要る情報量(案 6、計算だけ) | 要る情報は M003 の 0.2〜0.4 倍で、総量からは閉じられない |
| 175 | phase175_sim_lead_keep_design.md | シミュレーションの 3角の先頭を 4角につなぐ | 切り分けで主の原因はハナの馬のつながりの欠け。run 1 回(11/01): π 0.85・ρ_c 0.99・ρ_f 0.60、3角→4角の似かた 0.856 → 0.950(実際 0.944)、2024 の 4角の帯を満たし採用 |
| 176 | phase176_flow_favor_design.md | 展開予想 段 4「誰に向く流れか」(場合ごとの記述 + 向く馬、市場の見込みとの差) | run 1 回(11/01): 速めなら後ろ・遅めなら前が見込みより 0.3〜1.0pt 多く 3着内。門は満たしたが、レースごとの向きは小さく(相関 0.008)閾値 +0.5pt にほぼ届かない |
| 177 | phase177_subtract_roi_design.md | 買う形(1 番人気・抜けた馬の複勝、抜けた馬の馬単)から R≥2 を引いた回収率(記述) | 16 の量のどれも差の区間が 0 を含む。地方の馬単で S1 の R≥2 を外すと +1.8pt [−0.1, +3.8] |
| 178 | phase178_h088_transfer_tag_design.md | H088 単独の札「人気ほど走らない(転入)」(地方、表示だけ、棚卸し 3 章 c) | 11/01 実装。新しい計算なし。10/26〜31 の実データで 1 日 3〜17 頭(56 頭中 1〜3 番人気 35 頭) |
| 179 | phase179_manbaken_design.md | 万馬券の見込み(万馬券見つける君、表示だけ。単勝のオッズ → Harville → 校正) | 11/01 実装。確かめの期間で 4 組とも校正が合う(帯の比 0.90〜1.18)。レース詳細のサマリと直前の画面の節に出す。同日に表示名「高配当期待」・3連複 1 万円以上の見込みを大・中・小だけで出す形に変えた |
| 180 | phase180_site_fixes_design.md | サイトの直し 3 点(発走前の展開の見込み・展開の欄の文字・危ない人気馬のまとめ) | 11/01。中央の発走前のレースには展開の見込み(ハナ〜シミュレーション)が出ていなかった(entries が結果の後にしか無い)。予想と出馬表の事実から作るように直し、結果ありの 5R で値が一致 |
| 181 | phase181_ceiling_leak_design.md / phase181_report.md | note の記事との比べから: 上限の物差し(D の 2024 で控除の境に届く割合と帯ごとの回収率、記述)とリークの自己点検 | 11/02 済み。B1: 対象の日以降の結果を書き換えても特徴は 4 経路とも完全に一致。A: D の普段のずれ ±3.9% で単勝の境はその 5.8 倍、D の動きのうち当たりに効くのは約 15%、帯の回収率は最高 83%(全馬 70%)で 100% を越える帯は無い。B2: 日付の入れ替わり 12R(2025 京都の代替開催とみられる)だけで実害なし |
| 182 | phase182_nar_bettype_design.md / phase182_report.md | 地方の券種ごとの回収率と 2・3 着の荒れ方(記述、ユーザーの見立て「連系をやめて単複・ワイドに」) | 11/01 済み。相手の荒れ方は中央の方が大きく配当に入っている。地方は複勝 89%(抜けた馬 95%)だけが抜け、ワイド・馬連・単勝 78〜80%、3連複 75〜77%、3連単 70〜71%。買い目A の連系を止めても差を確認できない(+2.3pt)。変えるなら R4 |
| 183 | phase183_nar_place_trial_design.md | 地方の ◎ の複勝 1 点を買い目A と前向きに比べる(R4 の候補 1 本目) | 11/01 登録(2,000 レース、98.75%、11/02 から、1 月中旬の見込み)。記録は build のたび `data/place_trial/`、会話の始めに `nar_place_trial.py counts` |
| 184 | phase184_late_move_design.md / phase184_report.md | 直前のオッズの動きと勝ち(記述、ユーザーの案「直前に大きく動いた馬が勝つ。AI の自動投票」) | 11/01 済み。大きく売れた馬は 10 分前の値段の約 2 倍、確定の値段でも 1.2 倍勝つ(単勝 103%、100% をはさむ)。動きの大半と票の約半分は見える最後(0B41 で発走 6 分前)の後。見える動きに便乗すると 68〜74%(大きな動きの 91% は戻る)。便乗 P-終了・先回り P-低 |
| 185 | phase185_rt_odds_probe_design.md | 締切の直前のオッズ(JV-Link 0B31 と JRA 公式のページの試し) | 設計 v1.2(11/02)。試しは 11/07、起動は当日の承認の後 |
| 186 | phase186_ipat_buy_design.md | 馬券の自動購入(IPATGO、既定は買わない) | 11/02 実装。その日の arm はユーザー、Claude は IPAT にログインしない。戦略はまだつながない |
| 187 | phase187_ipat_direct_design.md | 即PAT と直接通信する購入(IPATGO を使わない) | 設計 v0 と HAR から番号を消す道具(段 1)。通信の記録はユーザーの作業 |
| 188 | phase188_pin_guard_design.md | 固定のハッシュで記録が黙って止まらないように(pin_guard・`* -text`) | 11/03 実装。平場の影は 10/31〜11/03 が 0 件(補わない)、11/7 の昼に確かめる |
| 189 | phase189_nar_jockey_track.md / phase189_nar_jockey_tag_design.md | 地方の場ごとの騎手の勝率と人気以上に持ってくるか(記述、ユーザーの依頼)と札 | 11/03 済み。3着内の超過に騎手の差は少しある(前後半の相関 0.21、真の SD 1.2pt)。勝率の上位の騎手は買われすぎの向き。複勝 100% 超えの騎手は確認できない。札「人気以上に来る/人気ほど来ない騎手(この場)」を地方のレース詳細に(81 組、後半では見込みの約 6 割)。札の種類 12(上限) |
| 190 | phase190_nar_market_base.md | 地方の市場の土台の作り直し M0*(勝ちだけ・節は log q、夜間の総点検 audit_2026-11-03 の続き) | 11/03 済み。登録の M0 は段の重みで勝率が平ら(1 番人気 1.12・9 番以下 0.79)で素の 1/オッズより悪い。M0* は素より 0.0030 良い。登録の v4・K1 は変えず、look の前の読み方を相談 |
| 191 | phase191_nar_tree_residual.md | 地方の M0* の上に木(条件付きのブースティング、探索) | 11/03 済み。M0* より勝ちの対数損失 0.0070 [0.0044, 0.0094] 良い(主に馬の履歴、木は線形より良い)。割安の帯は見込みどおりだが、確定オッズの回収率は控除を越えない。確認は取り置きで 1 回(事前登録・承認が要る) |
| 192 | phase192_nar_net_no_allstop_design.md | 地方の通信の不調で全体を止めない(ユーザー 11/03「止めないで」、reviewer 済み) | 11/03 済み。2 開催日続いても印 `logs/live_launcher.nar_net` と警告だけ。1 日の上限は地方の 3 つの子の合計 3 回。nar_predict の 28 は取り直す。Bot 対策・403 などは今までどおり全体の停止 |
| 193 | phase193_v4_look_side_design.md | 地方 v4 の look の副の比べ(ユーザー 11/03「足す」、reviewer 済み) | 11/03 登録。look k の直後に S0 = 登録の M0 − M0*・S1 = M0* − v4・S2 = 素の q − v4・S3 = M0* − v4τ。主の合否は変えず、S1 か S2 が 0 以下なら報告の最初に書く |
| 194 | phase194_tm_market_design.md / phase194_report.md | JRA-VAN の対戦型マイニング(TM、TARGET の手元)の点数を T−10 の市場に足す(記述) | 11/03 済み。勝ちでは差を確認できない(−0.00008 [−0.0015, +0.0013])。3着内は割安の候補 +3.2pt・危ない人気馬の候補 −3.7pt で 4 年とも同じ向き、単勝の回収率は 100% に届かない。複勝は見ていない |
| 195 | phase195_votes_design.md / phase195_report.md | 確定票数(H1・H6、TARGET の手元)の券種の間の票のずれを確定の単勝の市場に足す(記述) | 11/03 済み。6 券種で勝ちの対数損失 +0.0077 [+0.0054, +0.0100](3連単1着・馬単1着・馬連が効く、複勝は悪くなる)。1〜3 番人気で他の券種の順位が 2 つ以上下の馬は 3着内 −7pt 前後で 4 年同じ向き。穴の側は回収率 100% 未満。確定の票なので T−10 で残るかは未(0B42 で見られる) |
| 196 | phase196_umaren_t10_design.md / phase196_report.md | 発走 10 分前の馬連の票のずれを同じ時点の単勝の市場に足す(記述、phase195 の続き) | 11/03 済み。T−10 でも +0.0046 [+0.0018, +0.0075](D の上 +0.0056、確定の版と同じ大きさ)。他の券種で売れていない人気馬は 3着内 −6.0pt で 4 年同じ向きだが、単勝・複勝の回収率は人気馬の全体と変わらない。使うなら今の馬連の値段が要る。11/03 ユーザーの決定「一旦スルー」で取らずに閉じた |
| 197 | phase197_jv_central_db_design.md | 中央のデータを JV-Data(TARGET の手元)から作る keiba_jv.db を netkeiba と並べる(ユーザーの案 11/03「JRA-VAN 経由に」、reviewer 済み) | 11/03 段 1 済み。2020〜2026-10-04 を 43 秒・153 MB で作り、keiba_hist・keiba.db とレース数・頭数・着順・タイム・払戻の金額が全件一致。ずれは表し方だけ(D7-結果)。固定・登録・記録中の物は keiba.db のまま。次は段 2(毎週の更新、JV-Link の試しは承認つき) |
| 198 | phase198_storage_design.md | 時系列オッズの 2 つの DB(42 GiB)の容量の見直し(ユーザーの承認 11/03、reviewer 済み) | 11/05 済み。馬連・単複とも新しい形へ入れ替え(照合すべて一致)、元の 42.3 GiB はユーザーの指示で消した(生の gz は C と D:\keiba_raw)。作り直し(出所の列を別表・WITHOUT ROWID・重なる索引を外す、読み手には同じ列の VIEW)。11/11 に週次が足されたかを見る |
| 200 | phase200_data_architecture_design.md | データ取得の全体の組み替え(JRA-VAN を中心に、ユーザー 11/03、reviewer 済み) | 11/03 設計 v1.1・段 A 実装済み。中央の正は keiba_jv.db、読み手の入口 sources.py(research は古ければ止める・display だけ keiba.db に戻す)、JV-Link の時間割、月 21:00 の RACE の週次(成功の後にだけ fromtime を進める)。固定の読み手は変えない。netkeiba の中央の停止は登録物が終わるか同値を示して移す承認の後 |
| 202 | phase202_masters_laps_design.md | 馬のマスタ(血統)とラップを keiba_jv.db に(phase200 段 B の前半、reviewer 済み) | 11/03 済み。TARGET の手元の UM 215,202 頭を 29 秒、変わらない項目と今の値(性別・馬主・調教師)を別の表に、累計は入れない。netkeiba の血統と父 99.2%・母 98.8%・母の父 98.0% 一致(残りは表し方)。ラップの合計は勝ちタイムと 20,018R 全部一致。作り直しは前の版と全表一致を確かめてから |
| 203 | phase203_jvlink_broker_design.md | JV-Link の窓口(段 G、下書き、reviewer 済み) | 11/03 下書き v0.1。おすすめは共通の lock の部品(OS の排他・奪わない・優先度・開催日の守り・週次の完了の印)。実装は段 C の前に別に承認 |
| 204 | phase204_past_years_policy_check.md | keiba_jv.db を 2007 年まで延ばすことの方針の確かめ(読むだけ) | 11/03 済み。確認・お金の判断には使えない(過去ブロックは使い切り、R4 は基準の後だけ)。探索は明示の許可と台帳の行で可。2007〜2011 の条件戦は結果を読んだ記録の無い最後の期間なので、今は延ばさない案 |
| 199 | phase199_nar_data_survey.md | 地方競馬DATA(UmaConn)の下調べ(公開ページだけ) | 11/03 済み。運営はインター通信社、月額 2,970 円(税込)、2005 年から・オッズ 2010-02 から。自作プログラムからの取得の可否は規約に書かれておらず、契約の前に事務局へ問い合わせを勧める |
| 205 | phase205_k1_look_side_design.md | 勘①(K1、H106)の look の副の比べ(ユーザー 11/04「助かる」、reviewer 済み) | 11/04 登録。look の直後に 1 回、B1 = M0* + λ\*・B2 = 素の q・B3 = 帯の比で補正・B4 = 確定オッズ。λ は登録と同じ 7,568R で土台ごとに当てはめ直した。引き金は B1 の heavy だけ(主が届き B1 が届かなければ主の結論の直後に注記)。主・D8 は変えない |
| 206 | phase206_nar_tree_display_design.md | 地方の木(phase191 B7)を札「人気のわりに来そう」に(ユーザー 11/04 Q1〜Q5 了承、台帳は reviewer 済み) | 11/04 実装。v = 木 ÷ M0*(発走前の出馬表の単勝)≥ 1.25 かつ 1〜8 番人気、馬の行とサマリの 1 行。合成 S を外した(札 12 のまま)。2026-01〜06 で勝ち 実際÷市場 1.29・実際÷木 0.96。記録 data/nar_value、11/05 以後の札の馬 600 頭かつ v4 look 1 の後に勝ちの量だけ 1 回(counts) |
| 207 | phase207_banei_market_design.md・phase207_report.md | ばんえいの市場の物差し(ユーザー 11/04「1,3は進めて良い」、記述・取得なし) | 11/04 済み。2023-10〜2025-12 の 3,892R。市場は平地の地方とほぼ同じくらい正しく、回収率の上は単勝 1.0〜1.9 倍の 87%。水分 1.3% 以下で 1 番人気が見込みの 1.12 倍だが控除は越えない(P-低)。2026-01〜06 は段 2 の確かめに残す |
| 208 | phase208_banei_odds_record_design.md | ばんえいの発走前の単勝オッズの記録(朝・60・30・20・10・5 分前、reviewer 済み) | 11/04 実装(scripts/banei_odds.py、launcher の最後の 2 行、data/banei_odds)。1 開催日 73 ページ・上限 90。11/04 06:46 に有効(ユーザーの了承) |
| 209 | phase209_banei_model_design.md・phase209_report.md | ばんえいのモデルの上積み(市場 + 重量・水分・馬体重・近走・騎手、reviewer 済み) | 11/04 済み。VAL で選んだ線形が TEST(2026-01〜06、1 回だけ)で D −0.0038 [−0.0122, +0.0045]、上積みは確認できない。重量・水分は効かず。モデルは閉じる案、記録 phase208 は続ける |
| 210 | phase210_banei_passing_design.md | ばんえいの障害ごとの通過順位と上りの取得(db.netkeiba、夜だけ)と、脚質・馬場の向き × 水分の探索(ユーザー 11/04、reviewer 済み) | 11/04 取得を実装し有効(D:\keiba_banei、1 夜 6,000・1 回 150 ページ・6 分)。上り = 第2障害の頂上からゴール(check で 97.1% 一致)。手元の「後3F」は別の値で使わない。探索(phase210_report.md)で通過からの特徴が VAL を改善(ΔD +0.0057 [+0.0010, +0.0104])。確かめは登録済み(モデル固定 1a02aacafbd6…、2026-10 以降の 930R・1,800R で 2 回、2027-03 下旬・09 ごろ) |
| 211 | phase211_partner_wide_design.md | 抜けた人気(中央 1.9・地方 1.5 倍以下)の相手のワイド(記述、ユーザーの見立て 11/04「相手のワイドの方が高くつく」) | 11/04 閉じた(ユーザーの決定、設計 11 章)。ワイド 2-3 は中央(発走 10 分前)81.5%・地方 79.9% で、抜けていないレースと同じ水準(P-低)。3連複 1-2-3 との差は中央 +9.6pt・地方 +1.2pt。両方当たったときワイドの方が高いのは中央 1%・地方 12%(幅の上側は 1 番人気が飛んだときの値)。v1.1(11/04、設計 7・8 章): 1 番人気を除くモデルの上位 2 頭のワイドは市場の 2-3 番人気より低い(中央 T−10 −9.4pt・地方 2026-01〜06 −14.8pt)、1 番人気の危ない印(R ≥ 2)で絞っても W23 は上がらない(P-低)。v1.2(11/04、設計 9・10 章): モデルの ○ 軸 → ▲△☆ のワイド流しは同じ形の市場の人気と同じか低い(中央 T−10 −5.6pt・地方 −0.7pt)、1 番人気が危ない印(R ≥ 2)のレースでも流しは 71〜79%、割安の相手(「C」の受け取り違いで足した形)は 47〜62% に下がる(P-低) |
| 213 | phase213_bloat_design.md | テストとデータの肥大化の整理(ユーザー 11/05) | 11/05 テストだけ実装: 全体 146 → 84 秒(2,091 件同じに合格)、sys.path の差し込みを conftest に 1 回(差し引き約 −710 行)。ユーザーの了承で、古いログ・学習のキャッシュ・records_dry・odds_ts の生を gzip(sha の一致を確かめて元を消す、計約 −300 MB)、phase211・194〜196 を scripts/archive へ(pytest 2,049 件)。phase198 の続きは 11/05 の昼に馬連から(設計 2 章)。page_cache の圧縮・target_snapshot は固定・登録に触れるのでしない |
| 214 | phase214_sale_price_design.md・phase214_report.md | セリの価格(TARGET の手元の HS)と中央の初出走の馬の市場(記述、ユーザー 11/05「a,b並行で」の b) | 11/05 済み。高く売れた馬が買われすぎの形は見えず、向きは逆: 発走 10 分前の市場では Q5 − Q1 の 3着内 実際 − 見込み が 2020〜24 +3.5pt・2014-06〜19 +3.8pt(11 年すべて正)、確定では半分ほどに縮む。控除を越える帯は無い(Q5 の複勝 80%・85%)。外国産の初出走は見込みより来ない向き。P-低。札「セリで高かった新馬」は今は出さず 2027-04 の棚卸しで候補に(ユーザー 11/05) |
| 201 | phase201_paddock_design.md / phase201_stage3a_design.md / phase201_autologin_design.md / phase201_nocap_design.md / phase201_looks_design.md / phase201_variable_ideas.md / phase201_history.md | パドック映像(パドックアイ)の取得と歩き方の数値・見た目の調べ | 段 1・2 済み(11/03〜04、315 本で基準 3 つ合格)。段 3a 済み(11/04〜08、2,180 頭の最初の 2 走 4,360 本、取得 4,353・関節と数値 4,353、repro 1 回): 後脚の開きは馬の性質(前半と後半 0.70・2 走 0.37)、後脚の踏み込みと首の高さはその日の状態の候補(2 走 0.22〜0.26)、テンポ・前脚の 2 つ・首の振れは測りの誤差で使わない。対照は 7 つとも 0 を含む。段 3b は別の設計。見た目は毛艶だけ測れる(ICC 0.85〜0.90)、腹の形は足りず、泡は確かめられない |
| 212 | phase212_notify_bet_design.md / phase212_history.md | 通知(Discord・LINE)と地方の投票(SPAT4) | 11/05 実装。Discord は 11/05 夜から送る(critical・warning・info・debug の 4 段階)。SPAT4 の自動操作は既定で買わない(probe → verify → arm はユーザー)。未決: 中央と地方の合算の上限 |
| 215 | phase215_perf_size_design.md | 性能とサイズ(サイトの作り直し 350 秒の原因 = `entries(horse_id)` の索引なし) | 11/05 済み。3 DB に索引、作り直し 350 → 64 秒。写しは D:\keiba_backup\phase215(消すのはユーザーの手で) |
| 216 | phase216_site_rebuild_design.md | サイトの作り直しの回数・書く量・読み直し | 11/05 済み。同じページはハードリンク(2 回目 49 秒・書くのは 14 ページ)、CSS は 1 本、launcher は入力が変わらなければ作り直さない(1 時間に 1 回は作る) |
| 217 | phase217_jockey_trainer_difn_design.md | 騎手・調教師のマスタと DIFN の週次(phase200 段 B の後半) | 11/05 済み。TARGET の手元から騎手 1,566・調教師 1,477 人、今の値は `*_now` の表。DIFN の週次は 11/05 22:25 に有効(止めるのは `config/jvlink_schedule.json` の enabled) |
| 218 | phase218_ipat_auto_design.md | 中央の自動投票の土台(計画 → 印 → 発走 5 分前に place) | 11/06 実装(reviewer 4 件を反映)。計画 `ipat_auto.py add` → `arm`(計画のハッシュと結びつく、1 日 1,000 円)→ タスク `keiba-ipat-auto` の `run`。何を買うかは R4 の後に別 phase。`cred set`・`arm`・本物の `run` はユーザー |
| 219 | phase219_phase_pages_design.md | 開発の記録のページ(phase ごとのまとめと設計書の HTML を予想サイトに) | 11/06 実装。`phases.html`(この表を新しい順に、絞り込み)と `phases/*.html`(各文書)。表に無い phase も文書から並べる。元は `scripts/site_phases.py`、build_site の中で作る |
| 220 | phase220_fade_jockey_cross_design.md | 地方の消し候補 × 人気ほど来ない騎手の重なり(記述、前半で騎手を選び後半で見る) | 11/06 済み、P-低(確定)。重なりの 1〜3 番人気は見込みより −4.2pt(R≥2 だけ −3.1pt、差は区間が 0 を含む)。1 番人気が重なりのレースの相手はワイド 2-3 の 85% が最高で 100% に届かない。表示・買い方は変えない |
| 221 | phase221_pool_depth_design.md | 市場の深さ(発走 10 分前の単勝の売上)とレース番号で市場の甘さは違うか(中央 2020〜24、記述) | 11/06 済み、P-待機。穴バイアス(複勝 1〜3 番人気 − 8 番人気以下)は 1〜3R +22pt → 10〜11R +4pt(12R 対 1〜3R −11.3pt [−19.8, −2.9])。1〜3 番人気の 3着内は前半 +2.4pt・メイン −1.4pt、人気薄の複勝は 62% → 75%。売上の差はメインに大きいレースが集まる分でほぼ説明できる。買い方・表示は変えない。次の問いはクラスで切る形 |
| 222 | phase222_class_split_design.md | クラスで切ると phase221 のレース番号の形は同じか(中央 2020〜24、記述) | 11/06 済み、P-待機。穴バイアスは未勝利 +21.7pt、他のクラスは +3〜+12pt(未勝利との差 −10〜−19pt)。未勝利の 1〜3 番人気は 3着内 +2.4pt・複勝 84%、人気薄の複勝 63%。同じクラスの中では番号の差を確認できない → phase221 の形はクラスで説明できる。2027-04 の危険度の設計で「未勝利か否か」を校正の切り分けの候補に。表示・買い方は変えない |
| 225 | phase225_dns_retry_design.md | 通信の不調(名前解決の失敗・接続断・タイムアウト)は失敗に数えず制限なく取り直す(ユーザー 11/06「429 や 403 で弾かれていないなら止める意味がない」「接続断も広げて」) | 11/06 v1.1 実装済み。PoliteFetcher が 60 → 300 秒あけて取り直す(一括は上限なし、常駐の子は 5 分で 28)、launcher は 28 を回数・その日の停止・全体の停止に数えない(3 回で警告だけ)、T3 の transient の停止と自動の再開をやめた、パドック・オッズの描画も数えない。403・429・parse は今までどおり。launcher の起こし直しで有効 |
| 224 | phase224_win5_carryover_design.md | WIN5 のキャリーオーバーの回の実効の期待値(計算機、TARGET の手元の WF を読むだけ、研究の本数に数えない) | 11/06 済み。894 回(2011-04〜2026-10)の市場並みの払戻は 100 円あたり 69.6 円。持ち越しのある回は 17 回(年 1 回ほど)で 91.5 円、100 円を越えたのは 4 回(2011〜2014、最高 108.8 円)、120 円以上は 0。2015 以降の 7 回は売上が普段の 3 倍に膨らみ届かない。買い目・表示は変えない |
| 226 | phase226_jra_rating_design.md | JRA 公式のレーティング(重賞ランキングの月別ページ、全オープン級レースの 1〜4 着の馬ごと)を取り込み、重賞の発走 10 分前の市場に対して記述(reviewer 済み、取得はユーザー 11/06 承認) | 11/06 済み、P-待機。106 ページ・8,951 頭分、QC 100%、重賞の出走馬の 62% に直近 1 年の評価。重賞では評価あり − なし −0.1pt で織り込み済み。一撃の切り口(順位 1〜3 × 単勝 10 倍以上)+1.9pt だが単勝 65%、危ない人気馬の候補(人気 1〜3 × 順位 7 以下か評価なし)−2.6pt(5 年とも負、区間は 0 を含む)。OP は評価あり − なし +1.3pt(両側 5/5)。表示・買い方は変えない、2027-04 の危険度の材料の候補 |
| 227 | phase227_dist_gate_tag_design.md | ジョッキーの言「距離短縮は外枠・延長は内枠」のざっくりの記述と、地方の札「距離を大きく縮めて外枠」(表示だけ) | 11/07 実装済み(地方のレース詳細の馬の行)。地方は短縮 400m 以上 × 外枠で 3着内が人気からの見込みより +1.9pt(1500m 以下 +2.2pt、1〜3 番人気 +4.3pt、前半 +0.7 → 後半 +3.1)。延長 × 内枠は + が出ない。中央は差が見えない |
| 228 | phase228_tag_words_design.md | 札の言葉と押したときの説明(スマホで見る前提、ユーザー 11/07 見本で案 1) | 11/07 実装済み。消し候補は「人気ほど来ない: 前走大敗・休み明け」のように当たった印の言葉を札に(直前の画面の理由も同じ、カードは「1番人気が危ない」)。馬の行の札の説明は 1〜2 文、▾ で押せると分かる。札の種類の上限 12 を外した(1 頭の 3・5 は残す) |
| 229 | phase229_banei_display_design.md | ばんえい(帯広)のサイトの表示: 予想なしで、発走前のオッズ(phase208 の記録)・水分・過去走の通過(phase210 の記録)を出す。モックは Artifact(数値は架空) | 11/07 実装済み(ナビ「ばんえい」・トップの欄・レース詳細・日の一覧)。予想なしで、単勝 60 分前 → 最後・換算の 3着内率・水分・近 5 走・通過の平均・いちばん売れた馬。作り直しは朝の計画と 60・5 分前の後だけ(launcher の起こし直しで効く)。ばんえいのモデルは閉じていない(phase210 の確かめは 2027-03) |
| 230 | phase230_market_map_design.md | 条件別の市場の甘さの地図(中央 2020〜24、記述)。クラス・競走種別・芝ダ × 距離帯・場・馬場・頭数・斤量 × 人気帯で、3着内のずれ・単複の回収率・穴バイアスを 1 枚に。次の段(条件に市場が使っていない情報を足す)の入口 | 11/07 run 済み(16,644R、マス 239)。危ない人気馬は 3勝クラス(1〜3 番人気 −1.9pt、1 番人気 −6.0pt)、来る人気馬は未勝利(+2.4pt、複勝 84.3%)、穴が来る条件(8 以下の複勝 ≥ 80%)はなし(最高 79.6%)、穴が来ないのは未勝利 × 中山・ダート マイル・中京・東京(51〜57%)。種別・斤量の差はクラスの代理、競馬場の 8 以下(札幌・函館・小倉 +、東京 −)はクラスをそろえても残る。条件だけでは控除を越えない。次は情報を足す段(phase231) |
| 231 | phase231_cond_info_design.md | 候補の条件に市場が使っていない情報を足す(3 本。3勝クラスに前走の着順・日数・クラス・同じクラスでの出走回数、未勝利にセリ・キャリア・調教師と父の前年までの超過・坂路の最速 4F、競馬場に同じ場の過去走・枠・洋芝の経験。中央 2021〜24、記述、情報の群ごとの差と C の外との比べ) | 11/07 run 済み(評価 13,315R、組 72)。3勝クラスの危ない人気馬は「3勝クラスで 2〜3 走目」(複勝 73.4%)、4 走目以上は来る(+7.6pt、複勝 86.1%)、前走の着順・日数・昇級では分けられない。未勝利の人気薄は セリ low 46%・初出走 41%・坂路が遅い 49%・父の超過が低い 51% で来ず、キャリア 7 走以上 79%・坂路が速い 68% は市場並み以上(市場がセリ・坂路・キャリアを使い切っていない)。競馬場の 8 以下の違いは同じ場の経験・枠・洋芝では説明できない。複勝の最高は 86.1% で控除を越えない。札の候補は別に相談 |
| 232 | phase232_unwon_overlap_design.md | 未勝利の人気薄のセリ × 坂路 × キャリアの重なり(phase231 の 3 つの情報を 来ない / 中立 / 来る の 3 段にし、「来ない」「来る」の数・3×3×3 の格子・各情報の「残り」(他の 2 つが中立の中・9 層をそろえた差)。中央 2021〜24、記述) | 11/07 run 済み(評価 66,320 頭、組 42)。「来ない」の情報は足し算で効き(8 以下の複勝: 0 個 72.8% → 1 個 49.8% → 2 個 44.2% → 3 個 78 頭で 0%)、3 つは他の 2 つをそろえても残る(セリ 安い −18pt・初出走 −20pt・坂路 遅い −16pt)。「来る」側は 7 走以上だけが残り(+18pt)、来る 2 個以上 2,460 頭は複勝 82.8% [66, 101]、3 個 120 頭の 235% は高配当 1〜2 本の形。候補は札にも R4 にもしない、札の候補は別に相談 |
| 233 | phase233_unwon_fade_tag_design.md | 未勝利の人気薄の「来にくい」札(中央のレース詳細、8 番人気以下で セリ安い・初出走・坂路遅い の 1 個以上。表示だけ)と、表示した札の前向きの確かめ(記述、主 = 札を出した馬の複勝 − 出さなかった馬の複勝、3,000 頭で 1 回)。買い方への組み込みは look の後に R4 で | 11/07 設計 v1(reviewer 4 件の反映後)→ ユーザーの決定(案 1「来にくい人気薄」・3,000 頭)→ 実装・config の固定・登録(ea90868 の上)。札は次の作り直しから、記録 `data/unwon_fade/`、月の始めに `counts`、3,000 頭(見込み 2027-07)で look 1 回。見本 `phase233_logs/tag_sample.html` |
| 234 | phase234_hit_ev_pages_design.md | 的中率ページ(hit.html: 発走前に出した見込みの帯ごとの実際の率と回収率、前向きの記録だけ)と期待値ページ(ev.html: 見込みを帯の実績で直した値 × 発走前オッズ = 100 円あたりの戻り)。「自分用」の切り替え。表示だけ、phase3a の「期待値は使わない」を替える | 11/08 ユーザーの依頼「購入の目安」→ 設計 v1 → 決定(自分用・前向きだけ・題そのまま・地方の複勝は phase235 で取得を足す)→ 実装 `scripts/site_ev.py`・`config/ev_bands.json` |

## その他
| ファイル | 中身 |
|---|---|
| research_policy.md | 研究の評価方針 v3(0章に要約。2026-10-09 承認) |
| hypothesis_registry.md | 仮説の台帳(H001〜、phase37・38 の ID との対応表つき) |
| oos_ledger.md | 期間の使用記録(どの期間で何を何回見たか・α・事前登録) |
| feature_registry.md | 特徴量の3層の整理 |
| feature_graveyard.md | 不採用の特徴量・仮説(墓場) |
| ideas_backlog.md | 検証したい観点のメモ(ユーザーのアイデア 1〜8、各項目の状況つき) |
| token_usage_review_2026-10-14.md | トークン消費が大きい原因の整理と改善案(STATUS.md・CLAUDE.md 改訂の根拠) |

## archive/(日付付きの文書・古いまとめ。参照用)
| ファイル | 中身 |
|---|---|
| archive/README_full_2026-10-14.md | この索引の 2026-10-14 時点の写し(各行の結論の全文) |
| archive/指示書.md | 初期の指示書(フェーズ1〜4。オッズ取得と期待値の課題は phase3a で終了) |
| archive/SUMMARY.md | フェーズ12 時点の作業サマリー(古い) |
| archive/status_2026-10-07.md | 現状の課題と今後の方針(2026-10-07、ユーザーの決定つき) |
| archive/handoff_2026-10-07.md | ai-docs のセッションから手元のセッションへの引き継ぎ |
| archive/chatgpt_cross_review_2026-10-07.md | 横断レビューと新しい観点(2026-10-08 に取り込み) |
| archive/questions.md | 夜間作業中に置いた仮定と確認事項(初期) |
| archive/arima2025_comparison.md | 2025 年有馬記念の予想と実際の比較 |
| archive/onsale_capture_20261003.md | 2026-10-03 の発売中オッズの記録 |
| archive/OPERATIONS_history_2026-10-14.md | OPERATIONS.md から分離した実績・結果・変更履歴 |
