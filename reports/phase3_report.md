# フェーズ3a 実装・検証レポート(オッズ取得と期待値計算の修正)

- 実施: 2026-10-02 深夜(ユーザー指示「レビューが済んでいたら実装・テストまで進めてよい」に基づく)
- 設計: `reports/phase2_design.md` v1.1 / レビュー記録: `reports/phase2_review.md`
- バックアップ: `backups/pre_phase3_20261002/`(変更前のコード一式。keiba.db・.venv は除く)
- **keiba.db は変更していない**(検証はすべて読み取り専用で接続)

## 1. 変更ファイル

| ファイル | 種別 | 内容 |
|---|---|---|
| `src/keiba_ai/odds.py` | 新規 | OddsStatus(FINAL/FORECAST_ONLY/USER_SUPPLIED/UNAVAILABLE)、OddsQuote、OddsSnapshot、純粋なパース関数(単勝・複勝の範囲、取消、欠損、不正値、999.9)、API status の判定、Bot判定、手動入力の Snapshot |
| `src/keiba_ai/odds_fetcher.py` | 書き直し | 戻り値を dict から OddsSnapshot に変更。ページ自身が呼ぶ API の応答から status を取得。予想オッズを判定。画像・フォント・広告通信を遮断。RateLimiter を共有。リトライ(5秒・15秒)。Bot対策ページを検知したら即中止。すべての失敗を理由付きで WARNING に出す。描画待ちを `load` から `domcontentloaded`+API応答待ちに変更 |
| `src/keiba_ai/ev.py` | 新規 | EVResult(確率×オッズの下限・上限、無効理由のリスト、取得元・時刻)、市場の示唆勝率 |
| `src/keiba_ai/calibration.py` | 新規 | 温度βの推定(開催日単位の時系列分割、条件付きロジットの最尤推定)、検証指標、ゲート判定、`config/calibration.json` への保存と読み込み |
| `src/keiba_ai/cli.py` | 変更 | predict_race の作り直し(出馬表はキャッシュ不使用、as_of、Snapshot、EV の理由、取消馬の除外、notices)。`format_prediction`、`calibrate` サブコマンド、`--as-of`、`--show-uncalibrated-ev`、`logs/` へのログ出力、RateLimiter の共有 |
| `src/keiba_ai/betting.py` | 変更 | `scores_to_win_probabilities(scores, beta=1.0)`(既定値は従来と同じ動作) |
| `src/keiba_ai/backtest.py` | 変更 | `build_feature_history(conn, before_date=None, exclude_race_ids=())` |
| `src/keiba_ai/parser.py` | 変更 | 出馬表の `<title>` から開催日を取得。出馬表オッズを EV に使わない旨のコメント |
| `src/keiba_ai/optimize.py` | 変更 | TrainingRow に finish_position を追加(既定値 None で互換を保つ) |
| `src/keiba_ai/pipeline.py` | 変更 | RacePrediction にフィールドを追加(既定値ありで互換を保つ) |
| `tests/test_odds.py`、`test_calibration.py`、`test_as_of.py` | 新規 | 計66件 |
| `tests/test_cli.py` | 変更 | 既存3件は契約の変更(dict → Snapshot、EV はゲート合格時のみ)に合わせて修正。新規5件 |
| `tests/fixtures/odds/*.html` | 新規 | 実ページの描画後HTMLを3頭分に切り詰めた最小限の fixture(予想オッズ版/確定版) |
| `config/calibration.json` | 新規 | 実データでの校正結果 |
| `OPERATIONS.md` | 変更 | 5.4.0節を追加(新しい使い方) |
| `.gitignore` | 変更 | `logs/`、`backups/` を追加 |

## 2. テスト結果

- `pytest`: **243件すべて成功**(変更前166件 → 243件。実装後のコードレビューの指摘を受けて8件を追加。レビューの記録は phase2_review.md の3回目)
- 確認したケース:
  - 確定 fixture: 単勝と複勝の範囲が取れる。単勝の値は keiba.db の確定オッズと一致
  - 予想 fixture: FORECAST_ONLY と判定し、EV の値は計算しない
  - API と DOM が食い違うときは安全側に倒す / 未知の status は UNAVAILABLE
  - 空の表、表なし、取消、除外、欠損、0、1未満、NaN、上下逆の範囲、999.9
  - 手動入力も同じ検証を通る / 手動入力が優先される
  - リトライ3回後に UNAVAILABLE になり、ログが出る / 403 では再試行しない / RateLimiter の共有 / 広告ドメインの遮断
  - EV の手計算: **0.25×4.0=1.00**、複勝 0.4×[2.0, 3.5]=[0.80, 1.40]
  - 9種類の無効理由 / ゲート不合格のときは既定で EV を表示しない
  - βの推定で真値(6.0)を復元できる / 開催日単位の分割 / ゲートの最低件数
  - as_of でリークを除外できる / タイトルから開催日を取れる / 出馬表キャッシュを使わない / 出馬表の静的オッズを EV に使わない / 取消馬を除外して再正規化する

## 3. 実データ・実ネットワークでの検証(ログ: `reports/phase3_logs/`)

| 検証 | 結果 |
|---|---|
| 改修前後の backtest(a1 general) | **完全に一致**(単勝的中率22.22%、回収率73.09%、順位相関0.3727)。既存機能への影響なし |
| 毎日王冠(10/4、発売前)の predict | API status=yoso を正しく判定。表示は「netkeiba予想オッズ(実際のオッズではない・EV計算不使用)」。**EV は「確認できない(予想オッズのみ…)」になり、理由が出力とログの両方に出る**。開催日 2026-10-04 をタイトルから取得 |
| スプリンターズS(9/27、確定)の predict | status=result → 確定オッズ。**単勝16頭すべてが keiba.db の確定オッズと一致**。複勝の範囲(例: 9.2-13.8)も取得。「事後検証モード」と表示。開催日 2026-09-27 より前のデータだけで特徴量を作成 |
| 描画1回の所要時間 | 約2.2秒(改修前は約12秒) |
| 途中で見つかった不具合 | 通信を遮断すると `load` イベントが来ず、20秒でタイムアウトした(`e2e_predict_202605040211.log` は削除し、修正後のログで置き換えた)。待ち方を `domcontentloaded`+API応答待ちに変えて解消した |

## 4. 校正の結果(`reports/phase3_logs/calibrate.log`、`config/calibration.json`)

| 項目 | a1:general | a1:middle |
|---|---|---|
| β | 6.06 | 7.04 |
| 訓練 / 検証 | 2023-10-01〜2025-11-01(3,728R)/ 2025-11-02〜2026-09-27(1,624R) | 同左 |
| 検証 log loss(モデル、β=1.0のとき) | 2.320(2.524) | 2.324(2.535) |
| 市場 / 一様 | 1.925 / 2.607 | 同左 |
| モデル−市場 | **+0.395**(閾値0.05) | +0.398 |
| 予測/実績比 1-5倍 | **0.52**(市場 1.02) | 0.51 |
| 5-20倍 | 1.01(市場 0.97) | 1.01 |
| 20倍超 | **3.40**(市場 0.98) | 3.43 |
| ゲート | **不合格** | **不合格** |

**解釈**:
- βの導入で、確率の圧縮(R4)は大きく改善した。log loss は 2.52 から 2.32 になった。
- それでもモデルは市場より明確に劣る。
  - 人気馬の勝率を約半分に過小評価している。
  - 20倍超の馬の勝率を約3.4倍に過大評価している。
- この確率で EV を出すと、穴馬ほど「期待値が高い」と誤って表示される。そのため、**EV は既定で非表示にした(仕様どおり)**。
- これはオッズ取得の不具合ではなく、**予測モデル(層1)の性能の問題**。次の改善課題である。

## 5. 未対応・既知の制約

- 発売中のオッズ(前日発売・当日)の status は未確認。現状は「確認できない」として扱う。
- JRA・NAR 公式からの取得、odds_history への保存、組番オッズ、出力形式の12節化、3系統の買い目、見送り判断、LLM の層は範囲外(SUMMARY を参照)。
- predict では、対象日の当日に先に行われたレースも除外するため、track_bias は常に中立値になる(当日のレース結果を取得する機能が無いため。仕様として扱う)。
- `phase3_logs/e2e_predict_202605040211_forecast.log` は、レビューで指摘された修正(予想オッズ時に「該当馬が見つからない」を付けない)より前の出力。現在のコードでは、この理由は表示されない(テストで確認済み)。
- result.html の page_cache の再確認処理(stored_at が monotonic)が壊れている問題は未対応。
