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

## 未解決
- 10/18・10/24 の欠けた分の扱い(T−10 のオッズは後から取れない)は 4 章。

| 指摘 | 対応 |
|---|---|
| (レビューは対象外: 凍結・台帳・DB の構造・外部アクセスに触らない) | — |
