# フェーズ30: フォルダ構成の整理 計画 v1

- 作成: 2026-10-04
- ユーザー指示:「フォルダ構成を整理するとこに進もう。特に viz の中身が雑然としているから、一定の法則で整えよう。その他のフォルダも、必要ないもの、必要なもの、整理できるものとレビューアーを通して整えようか」
- 前提: 取得(地方・血統)が動いている間も壊れないこと。凍結の対象(model_freeze.json の main 区分)は変えない。**削除はユーザーの確認を取ってから**(不可逆)。

## 1. 今の状態(2026-10-04 調べ)
| 場所 | 中身 | 問題 |
|---|---|---|
| viz/ 直下 | predict_<race_id>.html 27(10/3・10/4 の展開アニメーション、生成物、git 対象外)、デモ・参考 6(predict_*_v2 / _sim_demo / _sim_v2 / _scenario_demo / _v2_reference、git 管理 5)、replay_<race_id>.html 2(git 管理) | 生成物とデモが同じ場所に混ざる。毎週 48 個ずつ増える |
| viz/site/ | 予想サイト(生成物、git 対象外) | 問題なし |
| backups/ | DB のスナップショット2つ(2026-10-02 の pre_phase3b 814MB・pre_phase6 820MB)、コードの控え pre_phase3_20261002(git 以前の控え) | 計 1.6GB。git があるのでコードの控えは不要。DB の控えはその後の変更(取り込み・予想の記録)で古い |
| keiba-ai-handoff/ | 最初の引き継ぎの写し(CLAUDE.md・指示書・prompt_spec。指示書のファイル名が文字化け) | 中身は直下の CLAUDE.md・指示書.md・docs と重複 |
| data/cache/v3_rows.pkl | v3 の学習データのキャッシュ 242MB | 作り直せる(git 対象外) |
| data/jra_baba/ | クッション値の PDF 136 と CSV(git 対象外) | 必要(phase15 の元データ) |
| scripts/ | 27 本が平置き | 使い終わったもの(下記)と、今使うものが混ざる |
| reports/ | 設計・報告 41 本+phaseNN_logs 21 | 多いが、コードや文書から「reports/phaseNN_…」で参照されている |
| logs/ | 取得・一括処理のログ 10 | 問題なし(git 対象外) |

## 2. 方針
- **動かす前に参照を調べ、参照ごと直す**。コード・テスト・文書の中のパスを grep で洗い出してから動かす。
- 生成物(毎回作り直すもの)と、残したい記録(デモ・参考)を分ける。
- 削除は「作り直せる/重複している/git で戻せる」ものだけを候補にし、**一覧をユーザーに見せて確認を取ってから**消す。

## 3. 案
### 3.1 viz(主な対象)
```
viz/
  site/                          … 予想サイト(生成物、今のまま)
  races/YYYYMMDD/predict_<race_id>.html   … レースごとの展開アニメーション(生成物)を開催日のフォルダに分ける
  replays/replay_<race_id>.html  … 結果の再生(cli replay の出力)
  demos/                         … 開発時のデモ・比較用(git 管理のもの)
```
- 変更が要るコード: cli.py の出力先(--replay の viz/predict_… と replay の既定 viz/replay_…)を、開催日のフォルダ(races/YYYYMMDD/)と replays/ に変える。build_site.py の読み込み(viz/predict_<rid>.html → viz/races/<日付>/predict_<rid>.html)と、レースページの「別のページで開く」の相対リンク。
- cli.py の変更は本命の予想には関係しない部分(出力先のパス)だが、変更後に回帰確認(regression_snapshot)で一致を確かめる。
- 既存のファイルは日付を DB から引いて移す(git 管理の5つは git mv)。

### 3.2 scripts
- 使い終わったもの(他から参照されていない、一度きりの作業)を scripts/archive/ に移す: backfill_all_tracks.py(中央の初期の取得)、capture_onsale_odds.py(10/3 の発売中オッズの記録)、eval_after_expansion.py(phase6)、judge_simulation.py(phase12)、parse_jra_baba.py(phase15、クッション値は採用せず)。
- 他から import されているもの(backfill_nar・jockey_lore・undervalued_factors・hist_recheck・chain_nar_after_hist など)は動かさない。
- scripts/README.md に、用途別(運用・取得・分析・学習)の一覧と使い方を書く。

### 3.3 reports
- ファイルは動かさない(コードの docstring や文書から多数参照されているため、動かすと参照が切れる)。
- reports/README.md に索引(フェーズ番号・題名・結論の1行・状態=採用/不採用/中止/進行中)を作る。SUMMARY.md との役割分担を書く。

### 3.4 削除の候補(ユーザーの確認が必要)
| 対象 | 大きさ | 理由 | 戻せるか |
|---|---|---|---|
| backups/pre_phase3_20261002/ | 0.6MB | git 以前のコードの控え。git の履歴に同じ内容がある | git で戻せる |
| keiba-ai-handoff/ | 小 | 直下の CLAUDE.md・指示書.md・docs と重複 | 中身が直下にある |
| data/cache/v3_rows.pkl | 242MB | v3 の学習データのキャッシュ。作り直せる(1分) | 作り直せる |
| backups/keiba_20261002_pre_phase3b.db・pre_phase6.db | 1.6GB | 10/2 の DB の控え。その後に結果の取り込み・予想の記録がある | **戻せない**(消したら控えは無くなる) |
- DB の控えは、消すか残すかをユーザーに決めてもらう(推奨: 今の keiba.db の控えを1つ作ってから古い2つを消す、または残す)。

### 3.5 そのほか
- 直下の DB(keiba.db など)は動かさない(多くのスクリプトが直下を前提にしている)。
- logs・config・docs・tests・src は今のまま。
- OPERATIONS.md に新しいフォルダの決まり(viz の置き場所など)を書き足す。

## 4. 手順
1. git でコミット(変更前)
2. 参照の洗い出し(grep)
3. viz の移動とコードの修正 → テスト・回帰確認・サイトの作り直しで確認
4. scripts の archive への移動、README の作成
5. reports の索引
6. 削除はユーザーの確認後
- 取得の実行中のスクリプト(backfill_nar・chain_*・backfill_pedigree)には触らない(実行中のファイルを動かさない)。
