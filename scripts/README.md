# scripts の一覧(2026-11-03 に作り直し。前の版は 10/04 の phase30 のまま古かった)

実行は作業フォルダ(競馬AI)で `uv run python scripts\<名前>.py`。DB は特に書いていなければ読み取りのみ。
研究のスクリプトは `phaseNN_*.py`・`hNNN_*.py` の名前で、何のための物かは reports/README.md の phase の行を見る。
閉じた phase の物は `archive/`(旧パス → 新パスの表は archive/README.md)。

## 常時の自動運用(OPERATIONS_LIVE.md)
| スクリプト | 用途 |
|---|---|
| live_launcher.py | Windows のタスクから起こす常駐。下の子を時刻どおりに起こし、子が終わるたびにサイトを作り直す |
| jra_live.py・nar_pre.py・nar_predict.py・nar_bias_live.py・track_bias_fetch.py | 中央・地方の朝と発走前の予想、地方の当日の偏り(launcher の子。手で動かすことは普段ない) |
| weekend_batch.py | 開催日の結果の取り込みと一括の予想の記録(launcher が 17:30〜23:00 に起こす) |
| odds_capture.py・phase104_odds_digest.py | T3 のオッズの記録と、その日のまとめ(phase104 は固定) |
| bets_settle.py・site_server.py | 自分の馬券の精算と、閲覧のサーバー(8765、/api/bets・/api/reads・/api/review) |
| build_site.py・site_*.py | 予想サイト(viz/site/)。地方は site_nar.py、札は site_fade・site_signals・site_jockey_trial・site_nar_jockey など |
| pin_guard.py | 固定のハッシュの見張り(コミット前のフック・launcher の毎日の check) |
| training/trial_launcher.py | 調教の取得の試行(phase50) |
| jvodds/weekly_task.py | 火 22:00 の 0B41・0B42 の週次(Windows のタスク) |

## 期日のある 1 回の処理(STATUS.md の「次に動く日」)
| スクリプト | 用途 |
|---|---|
| confirm_report.py(forward_jockey.py) | A1 の確認期間の判定(11/28〜 `--judge` を 1 回) |
| k1_forward.py・h113_forward.py・nar_place_trial.py・nar_v4_forward.py・v3_forward.py・h003_forward.py・h009b_forward.py | 前向きの記録の counts と、期日の look・run(途中で見ない) |
| training/trial_report.py | 調教の試行の報告(11/21〜) |
| phase185_rt_probe.py | 11/07 の 0B31 と JRA 公式のページの試し(起動の前に承認) |
| ipat_buy.py・ipat_har_redact.py | 馬券の自動購入(phase186・187。既定は買わない、arm はユーザー) |

## 道具
| スクリプト | 用途 |
|---|---|
| regression_snapshot.py | 本命の出力の回帰確認(cli.py を変えたとき) |
| freeze_models.py | 凍結の記録(reports/model_freeze.json。変えるのはユーザーの承認のとき) |
| hypothesis_status.py・ledger_summary.py | 仮説の状態と研究全体の集計の文書を作る(ledger_summary は oos_ledger の索引 reports/oos_ledger_index.md も書く) |
| backfill_hist.py・backfill_nar.py・backfill_pedigree.py・fetch_graded_history.py | 過去の結果・血統の取り直し(netkeiba、間隔は 3 秒。一括処理の実行中は止まる) |
| nar_rules.py・nar_top3_display_fit.py・manbaken_fit.py・market_band_roi.py・nar_jockey_track.py など `*_fit.py` | 表示や判定で使う config を作り直す(作り直しは各設計書の手順で) |

## 学習
| スクリプト | 用途 |
|---|---|
| train_nar.py・train_nar_market.py | 地方のモデル(nar_v1)と市場の土台(固定。地方 v4 の Forward が使う) |
| train_v3.py・v3_features.py | 中央 v3(固定。v3 の Forward が使う) |
| nar_market_base.py | 地方の市場の土台の作り直し(phase190、探索) |

## 注意
- 研究のスクリプトでも、サイトや固定のスクリプトから import されている物がある(例: site_fade → phase109・phase114_nar_transfer・phase116・phase141、site_jockey_trial → phase78_jockey_trial → h036 → h010)。閉じた phase に見えても、import されている物は動かさない。
- 固定の一覧は `uv run python scripts/pin_guard.py check`。固定のファイルは表示のためでも変えない。
