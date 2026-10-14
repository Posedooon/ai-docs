# STATUS(作業の入口。これだけ読めば始められる)

- 更新: 2026-10-14(下書き)。フェーズが終わるたびに、この 1 ファイルだけを直す(目安 2KB 以内)。
- このリポジトリ(ai-docs)は本体 `C:\Users\kudou\競馬AI` の文書の鏡。`main` は文書、`code` はコードの写し。修正は本体に入れてから同期する。
- 以下の事実とファイル名は本体(`code` ブランチ、2026-10-14 時点)のもの。ai-docs の `main` は部分的な鏡で、索引は phase48 まで、`OPERATIONS_LIVE.md`・`config/`・`reports/model_freeze.json` などは無い。

## 1. いま

- 最新フェーズ: phase61(地方の当日の結果の速報表示、2026-10-11)。索引 `reports/README.md` は phase49 まで。phase50〜61 は `git log --oneline` と各 `reports/phaseNN_*.md` の冒頭を見る。
- 予想の本命: A1(影で v2)。確認期間 2026-10-03〜、判定は 2026-11-28 ごろ。
- 自動運用: `scripts/live_launcher.py` 常駐(OPERATIONS_LIVE.md)。T3(オッズ記録)の評価日は 2026-10-10〜12 に固定。
- 研究: research_policy v3(Stage 1〜3)。仮説の状態は `reports/hypothesis_registry.md`、期間の使用は `reports/oos_ledger.md`。

## 2. 触ってはいけない物(凍結・取り置き)

- `reports/model_freeze.json` の main 区分: コード model.py / model_v2.py / pace.py / features.py / probabilities.py / recommend.py / calibration.py / train_v2.py、config の betting_rules.json / betting_rules_v2.json / calibration.json / model_v2.json。ハッシュが変わると predict が止まる。
- 同 display 区分(表示だけ。本命の確率・買い目・見送りには入らない): plan_b.py / jockey_adj.py、`scripts/track_bias_live.py` / `track_bias_check.py`(前向き判定は 2026-12-28 より後に 1 回、ハッシュは事前登録済み)、config の course_master / model_scenario / model_simulation / pace_accuracy / track_bias_live / track_bias_a1_ref。
- `src/keiba_ai/cli.py` は T3(オッズ記録)の基準として変えていない。
- 期間 2026-01〜09 は取り置き(v3 の最終検証用)。過去走として読む以外に使わない。
- 事前登録・台帳・oos_ledger の既存の行は書き換えない(追記のみ)。

## 3. 作業の種類ごとに読む文書(これ以外は必要になってから)

| 作業 | 読む物 |
|---|---|
| 予想を出す・運用する | `使い方.md`、`OPERATIONS_LIVE.md` |
| 予想の出力・買い目・見送りを変える | `docs/prompt_spec.md`、該当の `reports/phaseNN_*design.md` の決定の節 |
| 研究(仮説の検証)を始める | `reports/research_policy.md` の 0章(要約)と、必要な章だけ、`hypothesis_registry.md`、`oos_ledger.md` |
| データ取得・スクレイピング | `docs/scraping_design.md`、オッズは phase48 の 1〜6 章、地方は phase14 |
| 予想サイト | `scripts/build_site.py` の該当関数、phase20 |
| 経緯を調べる | `reports/README.md` の該当行 → その設計書の末尾の章 |

## 4. 読まないファイル(大きい。必要なら grep か行範囲だけ)

`tests/fixtures/**`(最大 300KB の HTML)、`config/model_simulation.json`(128KB)、`uv.lock`、`.venv/**`、`viz/predict_*.html`、`viz/site*/**`。
全文が 80KB 超: `src/keiba_ai/cli.py`、`reports/phase48_odds_capture_design.md`。見出しから節を選んで読む。

## 5. 次にやる 1 件

- (フェーズの終わりにここを書き換える)
