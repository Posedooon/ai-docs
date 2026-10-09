# reports の索引(2026-10-04 作成、reports/phase30_folder_cleanup.md)

- 各ファイルは動かさない(コード・文書から `reports/phaseNN_…` で参照されているため)。新しいフェーズはこの表に1行足す。
- SUMMARY.md はフェーズ12 時点の作業のまとめ(古い)。最新の状態はこの索引と各フェーズの末尾の章を見る。
- phaseNN_logs/ は各フェーズの集計の元データ(JSON)。confirm/ は確認期間の事前登録と週の報告。model_freeze.json は凍結の記録(中央の確認期間の基準)。

| フェーズ | ファイル | 題名 | 状態・結論(1行) |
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
| 14 | phase14_nar_design.md | 地方のデータ収集 | 完了(品質確認済み。2023-10〜2025-09 の拡張を取得中) |
| 15 | (phase15_logs のみ) | JRA のクッション値 | 予測への効果なし・不採用 |
| 16 | phase16_onsale_status_design.md | netkeiba の発売中オッズの扱い | 採用 |
| 17 | phase17_jra_odds_design.md | JRA 公式の発売中オッズ | 採用 |
| 18 | phase18_weekend_batch_design.md | 週末の一括処理と途中経過 | 採用(毎週運用) |
| 19 | phase19_business_design.md / phase19_data_sources.md | 予想情報の販売 | **中止**(個人の私的利用に限る) |
| 20 | phase20_site_design.md | 個人用の予想サイト | 採用(v3 まで改修) |
| 21 | phase21_plan_b_design.md | 連系の買い目B(参考) | 採用(参考表示)。回収率は 58〜70% |
| 22 | phase22_ana_model_design.md | 穴狙いモデル(オッズ使用) | 再開して段階1で**不合格**(A1 はオッズに対して逆向き。単勝で EV≥1.2 が0頭) |
| 23 | phase23_undervalued_design.md | 過小評価の条件(オッズ不使用) | 該当なし(芝⇔ダ替わりは過大評価) |
| 24 | phase24_jockey_lore_design.md | 騎手の経験則 49 項目 | BH 後に有意なし。名目上4項目 |
| 25 | phase25_jockey_adj_and_history_design.md | 騎手補正(参考)と過去データ | 採用(参考表示)。過去では確認できない |
| 26 | phase26_nar_conditions_design.md | 地方の条件・騎手の検証 | 該当なし(指定騎手の参考あり) |
| 27 | phase27_nar_model_policy.md | 地方モデルの方針 | 決定済み |
| 28 | phase28_nar_model_design.md | 地方モデルの本設計 | **保留**(3着内の校正で弱い馬の群が外れる。12章の方法3(2・3着の強さを別に学ぶ)、14章の方法5(isotonic)でも両方の向きは合わず。外れの大きさが期間で揺れる。判定の期間は未使用で残す) |
| 29 | phase29_v3_draft.md | 中央モデル v3(長い履歴・血統・経験則) | 実装中(血統の取得後に調整) |
| 30 | phase30_folder_cleanup.md | フォルダ構成の整理 | 進行中 |
| 34 | phase34_site_danger_and_notes_design.md | サイト: 危険な人気馬の印・細かい注記の削除 | 採用(表示のみ) |
| 33 | phase33_head_fixed_design.md | 危険な人気馬を頭に固定した連系(探索) | 根拠なし: 馬単は単勝より −8.8pt、3連単 102% は55万円の1件(除くと 80%) |
| 32 | phase32_fade_design.md | 人気の割に来ない馬(危険な人気馬) | 芝⇔ダ替わりは3着内で −1.9pt(3期間で再現、1〜5番人気は −4.8pt)。買い目Aから外しても回収率は上がらない → 印だけ(表示は別設計) |
| 31 | phase31_horse_aptitude_design.md | 馬ごとの得意条件・着順に出ない好走 | 通過なし(H6 展開補正の上がりが名目上 +1.7pt。同コース得意・持ちタイムは過大評価)。H4 血統は取得後 |
| 35 | phase35_blinker_design.md | 初ブリンカーの検証 | 確認できない(超過3着内 −0.02pt、区間 ±1.5pt。好走が多く見えるのは人気が織り込み済み) |
| 36 | phase36_research_survey.md | 研究計画 v1 の Step 1(検証できるかの調査) | 完了 |
| 37 | phase37_market_lore_design.md | 経験則4つ(減量騎手・連番・前走逃げ勝ち・馬体重) | 減量騎手×短距離 超過なし / 連番 確認できた(内外にまとまる。隣どうしの効果ではない)/ 前走逃げ勝ち 保留(−2.7pt、前向きで確認)/ 休み明けの体重 増は超過なし・減は件数不足 |
| 38 | phase38_track_bias_design.md | 当日の内外の偏り(H6 の深掘り) | 開発期間: 当日の前のレースの偏りは後のレースに持ち越す(γ +0.104、有利な側 +0.5pt / 不利な側 −0.7pt)。前の開催日からは持ち越さない。**準確認(2025)でも再現**(γ +0.155、有利な側 +1.1pt / 不利な側 −1.4pt)。最終の判定は 2026-10 以降の前向き |
| 39 | phase39_track_bias_live_design.md | 当日の内外の偏りを発走直前に表示(参考) | 実装済み(表示だけ。γ 0.128 固定)。前向きの判定は 2026-10-10〜12-28 の後に1回(ユーザーの決定: 12/28 まで) |
| 40 | phase40_h8_rework_design.md | 前走逃げ勝ち(H8)の作り直し: 今回も逃げを再現できるか | 今回のデータからは差を確認できない(競合・枠とも差の差の区間が 0 を含む)。k・枠は逃げた割合を分けるが、過大評価の大きさは変わらない。Issue #3 |
| 41 | phase41_h003_prev_content_design.md | 前走逃げ勝ち(H003)を前走の中身で説明できるか | 今回のデータからは説明できることを確認できない(Δβ −0.66pt、区間 −1.42〜+0.09、説明 17%)。過大評価の大部分は残る。クラスの判定を直して集計し直しても同じ(Δβ −0.69pt、独立した追試ではない)。FG-011。Issue #3 |
| 42 | phase42_h009_escape_pressure_design.md | H009 逃げ圧力(逃げ馬の頭数 × 逃げ依存度) | 不採用。増分(+0.113 ×1000、区間 +0.006〜+0.219)と展開(実際のペースを +0.21 SD)は通ったが、予想の動きが ±0.7pt と小さく、頭数版を上回らない。逃げ依存度は安定して測れず検証できなかった。頭数版は H009b として前向きへ。Issue #9 |
| 43 | phase43_h010_jockey_condition_design.md | H010 騎手 × 条件の得意は市場と現行モデルに追加の情報を持つか | 探索(counts で事前の決まりにより検定せず)。条件別の得意は同じ騎手の中でも安定して測れない(相関 0.03〜0.05)、検出力 24%。探索で終了(ユーザーの決定)。FG-007。Issue #10 |
| 44 | phase44_h004_pedigree_going_design.md | 血統×馬場(H012、phase31 の H4 を置き換え) | 探索で終了(ユーザーの決定)。道悪の得意の安定性を確認する根拠が不十分(相関 0.035、検出力 2%)。0.448 は馬の行の単位の値で、父の単位の安定性ではない。FG-008。Issue #12 |
| 45 | phase45_h009c_escape_pressure_rework_design.md | H009c 逃げ圧力の作り直し(逃げ依存度を測り直す) | 探索で終了。依存度の3候補とも p を除いた折半の信頼性 0.024〜0.035(基準 0.2)。2025 は使っていない。FG-009。Issue #9 |
| 46 | phase46_h011_class_change_design.md | H011 クラスの昇級・格下げ(中央) | 昇級初戦は市場のズレを確認できない(−0.13pt、区間 −1.6〜+1.1)。格下げは検出力 32% で探索。クラスの判定を作り直した(旧判定は特別戦の多くをオープンに誤っていた。phase41 は直して集計し直し、判定は同じ)。FG-010。Issue #13 |
| 47 | phase47_h013_field_style_pace_design.md | H013 出走馬全体の脚質の構成とペース | 設計 v2(レビュー済み)。判定は 2025 で1回だけ(Q1a: H009 の再試 → 通ったときだけ Q1b 新規)。counts: Q1b の検出力 99% で検定できる(Dev の見込みの増分 ΔR² 0.001〜0.006 は基準 0.01 未満)。2025 の判定はユーザーの確認待ち |

## その他
| ファイル | 中身 |
|---|---|
| arima2025_comparison.md | 2025 年有馬記念の予想と実際の比較 |
| onsale_capture_20261003.md | 2026-10-03 の発売中オッズの記録 |
| questions.md | 夜間作業中に置いた仮定と確認事項(初期) |
| SUMMARY.md | フェーズ12 時点の作業サマリー |
| ideas_backlog.md | 検証したい観点のメモ(ユーザーのアイデア 1〜8、各項目の状況つき) |
| chatgpt_cross_review_2026-10-07.md | 横断レビューと新しい観点(ai-docs で作成、2026-10-08 に取り込み) |
| hypothesis_registry.md | 仮説の台帳(H001〜、phase37・38 の ID との対応表つき) |
| feature_registry.md | 特徴量の3層の整理 |
| feature_graveyard.md | 不採用の特徴量・仮説(墓場) |
| status_2026-10-07.md | 現状の課題と今後の方針(2026-10-07、ユーザーの決定つき) |
| handoff_2026-10-07.md | ai-docs のセッションから手元のセッションへの引き継ぎ |
