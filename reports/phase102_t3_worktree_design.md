# phase102 T3 の朝の予想が未追跡のファイルで止まる問題(2026-10-24)

## 原因
- T3(`scripts/odds_capture.py run`)は朝の予想の前に `git status` を分類し、unknown が 1 つでもあれば朝の予想を出さない(phase48 7.3「不明なら保留」)。朝の予想が 0 件なので、その日の T−10 の記録も 0 件になる。
- 10/18: `scripts/phase78_k5_power.py`(研究中の未追跡)、10/24: `data/graded_races.json`(`build_site.py` → `graded_master.update` の生成物)で止まった。
- 起動スクリプトは DB の行の有無しか見ず、30 分後に「30分で終わらない」と原因と違う警告を出していた。

## 決定(ユーザーの指示 2026-10-24: 止まらないように直す)
1. `scripts/oddscap/modules.py` `classify_changes`: 予測の経路(基準の一覧・`_AFFECT_PREFIX`)の外の変更はすべて dirty_other(記録して続ける)。unknown(開始しない)は、リポジトリの直下か `scripts/` 直下にあって、標準ライブラリ・入っているパッケージ・keiba_ai・oddscap の名前を隠しうる `.py` だけにした。T3 が読み込むのは keiba_ai・oddscap・weekend_batch だけで、どれも dirty の側にある。phase48 7.3 の「不明なら保留」はこの規則に置き換えた。
2. `.gitignore` に `data/graded_races.json` を追加した。空の `file` は削除した(ユーザーの許可を得た)。
3. `scripts/live_launcher.py`
   - T3 の要約(`logs/odds_capture.log` の「朝の予想:」の行)に reason があれば、30 分待たずに本当の理由で警告して進む。
   - 18:00〜06:59 は 1 時間ごとに `classify_changes` を確かめ、dirty か unknown があれば「次の T3 の朝の予想が止まる」と警告する。片づけたら警告を消す。

## 検証
- `tests/test_oddscap.py`、`tests/test_phase59_live.py`: 10/18・10/24 の実際のパスを使ったテストを追加し、129 件成功した。
- 実際の作業ツリーで `t3_worktree_block()` を実行し、コミットの前は自分の変更(modules.py)だけが dirty になることを確かめた。

## 4. 朝の予想が出なかった日の欠けの記録(ユーザーの選択 2026-10-24: 欠けとして記録)
- 原因: `Capture.plan()` は morning_predictions からしか作らないので、朝の予想が 0 件の日は runs に 1 行も入らず、欠けの分母から日ごと消えていた。
- 今後の分: `Capture.record_morning_skipped`。朝の予想が理由つきで 0 件の日は、日の event `morning_skipped`(理由・件数)を必ず書く。ローカルの `logs/jra_live/races_<日>.json` の全レースを、`not_attempted`・`no_prediction`・区分1 で記録する。外部には問い合わせない。`worktree_summary` に `{"morning_skipped_event": seq, "reason"}`。既存の行は変えず、同じ日にやり直しても取り直さない(1 レース 1 回)。`evaluate.report` に `morning_skipped` の日を出す。
- 過去の分: `scripts/phase102_backfill_missing.py` を 10/18・10/24 で各 1 回実行し、各 36 行を記録した(2026-10-24)。
  - 守り: その日の runs と morning_predictions が 0 件、一覧と中央の朝の版の件数の一致、入力の sha256、T3 の理由。
  - 記録の流れ: event `backfill_start` → 行 → `backfill_end` を 1 つの取引で書く。後日の行は `worktree_summary` の `backfill_event` で機械的に分けられる。
  - 値: オッズ・予想の値は入れていない。
  - sha256: 10/18 は d50c1864…、10/24 は 81fe8bca…
- 影響: 区分1 の欠けが 72R 増える(実際に欠けたので正しい側)。

| 指摘(reviewer) | 対応 |
|---|---|
| 1 止まっている日に外部へ問い合わせる | 外部に問い合わせず、ローカルの一覧を使う |
| 2 早期 return の理由が残らない | event と worktree_summary に理由を残す |
| 3 一覧が無いと日ごと消える | 件数 0 でも event を書き、report に出す |
| 4 後日の行と「後から埋めない」 | 値は埋めない。ユーザーが欠けとしての記録を選んだ。event の seq で区別できる |
| 5 当日のやり直し | 既存の行は飛ばす(1 レース 1 回)。テストに入れた |
