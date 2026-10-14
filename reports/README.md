# reports の索引(2026-10-04 作成、reports/phase30_folder_cleanup.md)

- `phaseNN_…` のファイルは動かさない(コード・文書から `reports/phaseNN_…` と章番号で参照されているため)。新しいフェーズはこの表に1行足す。
- 日付付きの文書・古いまとめは `archive/` に置く(2026-10-14〜)。この索引の各行の結論の全文は `archive/README_full_2026-10-14.md`、最新の状態は各設計書の末尾の章を見る。
- phaseNN_logs/ は各フェーズの集計の元データ(JSON)。confirm/ は確認期間の事前登録と週の報告。model_freeze.json は凍結の記録(中央の確認期間の基準)。

| フェーズ | ファイル | 題名 | 状態・結論 |
|---|---|---|---|
| 1 | phase1_analysis.md | 解析 | 完了 |
| 2 | phase2_design.md / phase2_review.md | ギャップ分析と改造計画 | 完了 |
| 3a | phase3_report.md | オッズ取得と期待値計算の修正 | 完了(期待値は使わない方針へ) |
| 3b | phase3b_design.md / phase3b_report.md | 1-2-3着率・推奨買い目・見送り判断 | 採用 |
| 4 | phase4_model_design.md / phase4_report.md | 確率モデルの改善 | 採用 |
| 5 | phase5_speed_figure_design.md / phase5_report.md | 自前の馬場差補正タイム指数 | 採用(v2 の特徴量) |
| 6 | phase6_design.md | データ拡充・着順全体の学習・発売中オッズ | 完了 |
| 7 | phase7_pace_design.md | 隊列予想と展開 | 採用(表示) |
| 8 | phase8_scenario_design.md / phase8_report.md | 枠色・ペース手動切替・馬場切替 | 採用(表示) |
| 9 | phase9_course_view_design.md | ゴールへ進むコース表示 | 採用(表示) |
| 10 | phase10_course_map_design.md | 近似コース図 | 採用(表示) |
| 11 | phase11_simulation_design.md | 展開シミュレーション | 不合格(表示しない) |
| 12 | phase12_report.md | 全10場の拡充後の再評価・凍結 | 完了(★1 採用、v2 は影) |
| 13 | phase13_redesign.md | シミュレーション/ペース切替の再設計 | v2 基準は合格・A1 基準は不合格 |
| 14 | phase14_nar_design.md | 地方のデータ収集 | 完了(品質確認済み) |
| 15 | (phase15_logs のみ) | JRA のクッション値 | 予測への効果なし・不採用 |
| 16 | phase16_onsale_status_design.md | netkeiba の発売中オッズの扱い | 採用 |
| 17 | phase17_jra_odds_design.md | JRA 公式の発売中オッズ | 採用 |
| 18 | phase18_weekend_batch_design.md | 週末の一括処理と途中経過 | 採用(毎週運用) |
| 19 | phase19_business_design.md / phase19_data_sources.md | 予想情報の販売 | **中止**(個人の私的利用に限る) |
| 20 | phase20_site_design.md | 個人用の予想サイト | 採用(v3 まで改修) |
| 21 | phase21_plan_b_design.md | 連系の買い目B(参考) | 採用(参考表示) |
| 22 | phase22_ana_model_design.md | 穴狙いモデル(オッズ使用) | 段階1で**不合格** |
| 23 | phase23_undervalued_design.md | 過小評価の条件(オッズ不使用) | 該当なし |
| 24 | phase24_jockey_lore_design.md | 騎手の経験則 49 項目 | BH 後に有意なし |
| 25 | phase25_jockey_adj_and_history_design.md | 騎手補正(参考)と過去データ | 採用(参考表示) |
| 26 | phase26_nar_conditions_design.md | 地方の条件・騎手の検証 | 該当なし |
| 27 | phase27_nar_model_policy.md | 地方モデルの方針 | 決定済み |
| 28 | phase28_nar_model_design.md | 地方モデルの本設計 | **保留**(3着内の校正が合わず。判定の期間は未使用で残す) |
| 29 | phase29_v3_draft.md | 中央モデル v3(長い履歴・血統・経験則) | 実装中(血統の取得後に調整) |
| 30 | phase30_folder_cleanup.md | フォルダ構成の整理 | 進行中 |
| 34 | phase34_site_danger_and_notes_design.md | サイト: 危険な人気馬の印・細かい注記の削除 | 採用(表示のみ) |
| 33 | phase33_head_fixed_design.md | 危険な人気馬を頭に固定した連系(探索) | 根拠なし |
| 32 | phase32_fade_design.md | 人気の割に来ない馬(危険な人気馬) | 印だけ(買い目Aからは外さない) |
| 31 | phase31_horse_aptitude_design.md | 馬ごとの得意条件・着順に出ない好走 | 通過なし。H4 血統は取得後 |
| 35 | phase35_blinker_design.md | 初ブリンカーの検証 | 確認できない |
| 36 | phase36_research_survey.md | 研究計画 v1 の Step 1(検証できるかの調査) | 完了 |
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
| 48 | phase48_odds_capture_design.md / phase48_history.md | 発走前の固定の時点(約10分前)の JRA 公式オッズの記録(Stage 3 の土台) | 設計 v5(2026-10-09 承認)。試験 T0〜T3(18章)。実装はこれから |
| 49 | phase49_training_time_design.md | 調教タイム(JRA-VAN の坂路・ウッド)の取り込みと探索 H014(Stage 1) | 取り込み 443.8 万行、JV-Link の 1 年分と完全に一致(照合は合格)。Dev(1 回だけ): 14 日の本数 T6 は市場に対して +1.55pt(+0.98〜+2.12)・v2 に対して +1.48pt、T2・T8 も正の向き。Stage 2 の検出力が 2 ブロックで 50% に届かず、T2・T6・T8 が P-待機、ほかは P-低(案)。回収率は計算していない |
| 62 | phase62_site_ui_spec_v1_design.md | 予想サイトを UI 仕様 v1 に合わせる(表示だけ) | 実装(62a 画面構成・結果状態・予想の履歴 / 62b 仕様 5.4 の回収率・的中率(中央・参考)/ 62c トップの要約は数字を出さない設定)。傾向分析・イチオシ馬・レース分類・地方の集計は見送り(5章) |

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
