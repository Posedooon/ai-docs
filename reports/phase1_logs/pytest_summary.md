# 既存テスト実行結果(2026-10-02、worker が実行)

コマンド: `.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q`(キャッシュへの書き込みを避けて実行)

- 合計 166件: 成功 166 / 失敗 0 / スキップ 0
- 事前確認: keiba.db や実ネットワークへアクセスするテストはない(すべてメモリ上の SQLite とモック)

| ファイル | 件数 |
|---|---|
| test_features | 20 |
| test_cli | 20 |
| test_backtest | 19 |
| test_fetcher | 18 |
| test_bias | 15 |
| test_parser | 14 |
| test_storage | 11 |
| test_cache | 10 |
| test_optimize | 10 |
| test_betting | 10 |
| test_pipeline | 9 |
| test_rating | 6 |
| test_model | 4 |

## オッズ・EVに関係するテスト

- `test_predict_race_auto_fetch_odds_uses_injected_fetcher`: 差し替えたオッズ取得関数が使われることを確認
- `test_predict_race_auto_fetch_odds_failure_does_not_crash`: 取得で例外が出てもクラッシュしないことを確認
- `test_expected_value`: p×odds−1 の計算
- `test_build_race_prediction_computes_expected_value_when_odds_given`: オッズを与えると EV が付くことを確認
- `test_predict_race_applies_manual_win_odds_by_horse_name`: `--odds` の馬名突合
- `test_win_roi_computed_from_win_odds` / `test_bias_filtered_backtest_excludes_races_with_missing_odds` / `test_evaluate_advisor_on_rows_computes_hit_rate_and_roi` / `test_insert_odds_history`

## テストで確認されていないこと(Claude による補足)

- odds_fetcher の HTML パース(実際のレスポンスを使ったフィクスチャがない)
- 予想オッズ(status=yoso)と実オッズの区別
- 取消馬、999.9、空の表の扱い
- 馬連・ワイドの EV が predict 経路で計算されないこと
- 確率の校正
