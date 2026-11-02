# scripts の一覧(2026-10-04 整理、reports/phase30_folder_cleanup.md)

実行は作業フォルダ(競馬AI)で `.venv\Scripts\python scripts\<名前>.py`。DB は特に書いていなければ読み取りのみ。

## 運用(毎週)
| スクリプト | 用途 |
|---|---|
| weekend_batch.py | 開催日の結果の取り込みと一括の予想の記録(例: `weekend_batch.py 2026-10-04`)。実行中は logs/weekend_batch.lock を置き、取得を一時停止させる |
| confirm_report.py | 確認期間の途中経過(週の報告、reports/confirm/)。騎手補正の前向きの確認も含む |
| build_site.py | 個人用の予想サイト(viz/site/)を作り直す |
| forward_jockey.py | 騎手補正の規則の前向きの確認(confirm_report から呼ばれる) |
| regression_snapshot.py | 本命の出力の回帰確認(cli.py を変えたときに必ず実行) |
| freeze_models.py | モデルの凍結の記録(reports/model_freeze.json) |

## 地方競馬の予想(暫定版・未承認モデル、reports/phase51_nar_live_design.md)
| スクリプト | 用途 |
|---|---|
| nar_predict.py | `nar_predict.py run [--date YYYY-MM-DD] [--tracks 44,45]`: 前日までの地方の結果を取り込み(`--skip-history` で飛ばす)、その日の出馬表を取得して地方モデルで予想し、keiba_nar.db の nar_predictions に保存。日付は今日以降だけ。開催日の欠けがあれば止まる(`--allow-stale` で「履歴が欠けている」印つきで予想)。`nar_predict.py status --date …` で状態。3 秒間隔、一括処理の一時停止に従う。終了コードは先頭の説明 |
| site_nar.py | サイトの地方のページ(build_site.py から呼ばれる。nar_index.html・nar_day_*.html・nar_race_*.html・nar_guide.html) |
| nar_bias_live.py | 当日の内外の偏り(参考・未検証、reports/phase52_nar_bias_design.md)。`nar_bias_live.py` を当日の地方の予想の後、レースの合間に手で実行(発走を過ぎたレースの結果を確かめ、次のレースの偏りを計算。各場 4・1日 200 ページまで)→ build_site.py で地方のレースページに欄が出る。確率は変えない |
| nar_bias_check.py | 地方での連番・当日の偏りの検証(`--counts` 何度でも / `--dev` 1回 / `--confirm --confirmed` 1回、ユーザーの確認の後) |
| nar_shutuba_check.py | 出馬表の解析と DB の項目・特徴量の一致の確認(1回だけの確認用。結果は reports/phase51_logs/) |

手順(毎日): `.venv\Scripts\python scripts\nar_predict.py run` → `.venv\Scripts\python scripts\build_site.py` → viz/site/nar_index.html を開く。

## データの取得(netkeiba、2秒以上の間隔。一括処理の実行中は止まる)
| スクリプト | 用途 |
|---|---|
| backfill_hist.py | 中央の過去の結果(2020-01〜2023-09)→ keiba_hist.db(完了) |
| backfill_nar.py | 地方の結果 → keiba_nar.db(`--from=` `--to=` `--interval=`) |
| backfill_pedigree.py | 中央の馬の血統 → keiba_extra.db |
| chain_nar_after_hist.py | 中央の過去データの完了後に地方の取得を始める見張り役(2秒→弾かれたら3秒) |
| chain_ped_after_nar.py | 地方の取得の完了後に血統の取得を始める見張り役 |

## 分析・検証(結果は reports/)
| スクリプト | 用途 |
|---|---|
| backtest_plan_b.py | 買い目B(連系)の過去の的中率・回収率(phase21) |
| undervalued_factors.py | 過小評価されがちな条件の検証(phase23)。他のスクリプトが条件判定・ブートストラップを使う |
| jockey_lore.py | 騎手の経験則 49 項目の検証(phase24)。v3 の特徴量も使う |
| jockey_popularity_table.py | 騎手の人気別の成績表(記述) |
| hist_recheck.py | 過去データでの騎手の規則の確かめ直し(phase25)。中央の DB の結合(union_connection)も提供 |
| nar_conditions.py | 地方の条件・騎手の検証(phase26) |
| ana_stage.py | 穴狙いモデルの段階0・1(phase22。A1+単勝オッズ) |
| fade_check.py | 人気の割に来ない馬(芝⇔ダ替わり)の確認と、買い目Aから外したときの回収率(phase32。`--counts` / `--run` は1回だけ) |
| head_fixed_check.py | 危険な人気馬を頭に固定した単勝・馬単・3連単の探索(phase33。`--counts` / `--run` は1回だけ) |
| horse_aptitude.py | 馬ごとの得意条件・着順に出ない好走の検証(phase31。`--counts` / `--run` は1回だけ) |

## 学習
| スクリプト | 用途 |
|---|---|
| train_nar.py | 地方競馬モデル(phase28。dev / train / judge) |
| train_v3.py | 中央モデル v3(phase29。build / tune) |
| v3_features.py | v3 の追加の特徴量(経験則・血統) |

## archive/(使い終わったもの。記録として残す。通常は実行しない)
| スクリプト | 何に使ったか |
|---|---|
| backfill_all_tracks.py | 中央の初期の全場の取得(phase6 の拡張) |
| capture_onsale_odds.py | 2026-10-03 の発売中オッズの記録。tests/fixtures/odds_candidates の元 |
| eval_after_expansion.py | データ拡張後の評価(phase6) |
| judge_simulation.py | 展開シミュレーションの合否(phase12) |
| parse_jra_baba.py | JRA のクッション値の PDF の読み取り(phase15。予測への効果がなく不採用) |
