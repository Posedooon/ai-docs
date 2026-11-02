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

## 5. レビュー(reviewer、2026-10-04)と対応 → v2
- 重大1 → viz の移動と同じコミットで .gitignore に `viz/races/` を加える(`viz/predict_*.html` は直下だけに効くため)。
- 重大2 → data/cache/v3_rows.pkl は**削除の候補から外す**(取得の途中で作り直すと中身が変わり、phase29 の数値を再現できない)。v3 の正式な学習のときに作り直して、それを記録の元にする。
- 重大3 → git 管理の viz 8 個の行き先を個別に決める:

| ファイル | 種類 | 行き先 |
|---|---|---|
| predict_202506050811.html | 2025 日本ダービーの展開アニメーション(生成物) | races/20250601/(サイトの対象外の日付) |
| predict_202605040211.html | 2026-10-04 東京11R(生成物、git 管理) | races/20261004/(git の管理から外し、生成物として扱う) |
| predict_202506050811_v2.html、predict_202605021211_sim_demo.html、predict_202605021211_sim_v2.html、predict_202605040211_scenario_demo.html | 開発時のデモ・比較 | demos/ |
| predict_202605040111_v2_reference.html(git 対象外) | v2 の参考表示 | demos/ |
| replay_202506050811.html、replay_202606040911.html | 結果の再生 | replays/ |
- 中4 → archive の5本は `ROOT = parents[2]` に直す。capture_onsale_odds が tests/fixtures/odds_candidates の元であることを README に書く。archive は「通常は実行しない(記録として残す)」と明記。
- 中5 → build_site は `viz/races/*/predict_<rid>.html` を glob で探す。cli の出力先は race["date"](無ければ races/unknown/)。tests/test_build_site.py の `../predict_…` の確認と cli の help(1176・1207 行)も直す。
- 中6 → 確認した: keiba-ai-handoff/ の4ファイルは直下の CLAUDE.md・指示書.md・docs/prompt_spec.md・.claude/agents/reviewer.md と**ハッシュが一致**(完全な重複)。backups/pre_phase3_20261002/ のコードは git の最初のコミット 3d8a266(「backups/pre_phase3_20261002 から復元したスナップショット」)に入っている(全ファイルが git の履歴にあることを確認)。
- 中7 → DB の控えは取得の完了後に sqlite の backup API で作る(コピー中の書き込みで壊れないように)。空き容量を事前に確認(今 約 45GB)。keiba_hist・keiba_nar・keiba_extra の控えは、取得が終わってから作るかユーザーに決めてもらう。
- 軽微8 → 動かさないもの: .claude/、tests/fixtures/、uv.lock、pyproject.toml、直下の DB、logs・config・docs・src。
- 軽微9 → 作業ごとにテスト全体・回帰確認・サイトの作り直しとリンクの確認。**viz の作業は取得の完了後**(血統の取得が終わる 10/6 朝以降)に行う。scripts の archive・README・reports の索引は取得に関係しないので先に行える(実行中のスクリプトには触らない)。

## 6. 実施(2026-10-04、ユーザーの承認「いいよ」)
- 削除: keiba-ai-handoff/(直下と完全に重複)、backups/pre_phase3_20261002/(git の最初のコミットに同じ内容)。
- scripts: 5本を scripts/archive/ へ(git mv、ROOT を parents[2] に修正、構文の確認済み)。scripts/README.md(用途別の一覧)。
- reports: reports/README.md(フェーズごとの索引)。ファイルは動かしていない。
- テスト 450 件合格。
- 残り: viz の再構成(取得の完了後、10/6 朝以降)、DB の控え(取得の完了後に新しい控えを sqlite の backup で作ってから、10/2 の控え2つを削除。ユーザーの承認済み)、OPERATIONS.md への新しい決まりの追記。
