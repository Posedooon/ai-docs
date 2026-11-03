# phase132 設計: 運用の守り(監査 2026-10-27 の O-1〜O-7)(v1、レビュー前)

2026-10-27。元: `reports/audit_2026-10-27.md` 5 章と `reports/audit_2026-10-27_logs/audit_ops_code.md`。目的は「発走前の記録(Stage 3 の分母)が黙って欠けない」こと。研究の α・凍結・Forward の登録・DB の構造は変えない。T3(phase48)と常駐(phase59)の設計の変更を含み、netkeiba への要求が少し増える(O-1 の再試行)ので reviewer 必須。**実装は承認の後。**

## 1. 変える物(決定)

| # | 何が | 直し方 | 変えるファイル |
|---|---|---|---|
| O-1a | T3 の朝の予想が失敗したレース(netkeiba の名前解決の失敗など)が、そのまま T−10 の取得から落ちる(10/17 に 14 件) | **T3 の計画を朝の予想の成否から切り離す**: 前日の一覧(prev_day_lists)の全レースを計画し、朝の予想が無いレースも T−10 のオッズを記録する(`link_status = no_prediction`、区分の判定はオッズだけで行い、mixed_info は「判定できない」)。**朝の予想の作り直しはしない**(レビュー 1・2: 後の情報が混ざる・T3 の時刻が遅れる・netkeiba への要求が増える、の 3 つをまとめて避ける)。JRA 公式への要求は計画どおり 1 レース 1 回のまま | `scripts/oddscap/capture.py`・`morning.py`(計画の作り方だけ) |
| O-1b | `failure_streak:transient` で T3 が止まると再開しない(10/25 に 13 件) | 停止でなく **30 分の休止 → 自動で 1 回だけ再開**。2 回目の streak で停止(今の `resume_after_failure` の「1 日 1 回」と同じ枠) | `scripts/oddscap/capture.py`・`state.py` |
| O-1c | 作業ツリーの汚れで朝の予想が 1 日まるごと止まる(10/18・10/24 に各 36 件) | **worktree は使わない**(レビュー 3: git の外の物・絶対パス・detached HEAD・片付けの落とし穴)。止める条件を「作業ツリーが汚れている」から「**実際に読み込んだモジュールと config のハッシュが凍結(model_freeze の main)と一致しない**(`freeze_ok`・`module_baseline_ok`)」だけに変える。汚れは `dirty`・`dirty_other` に記録して警告(今の列のまま)。凍結のハッシュは読み込んだファイルそのもので照合する(今の `module_digest` の仕組み) | `scripts/oddscap/morning.py:124-128`・`live_launcher.py` の警告 |
| O-2 | T3 が途中で止まっても終了コード 0 で警告に出ない | `summary["stopped"]` か「取れた件数 < 計画 − no_prediction」なら終了コード 4。launcher は rc 4 を DAY_STOP の警告に。12〜21 時の `missing_records` に「T3 の runs < 朝の予想の ok」を足す | `scripts/odds_capture.py`・`live_launcher.py` |
| O-3 | 地方の子の「通信の不調」(Stop 8 → rc 28)が Bot 対策と同じ全体停止になる(10/25 に中央の 30 分前の版 7 件が欠けた) | `action()` で `rc − 20` を見て、2(403・Bot)・5(HTTP エラーの連続)だけ ALL_STOP、8(通信)は DAY_STOP、0・3・4・6 は RETRY。**28 が 2 開催日続いたら ALL_STOP に上げる**(レビュー 4: 通信の不調に見えるアクセス制限の可能性)。live の子の `NET_RETRIES` は 2 回(10 分)で、要求の総数は今(12 回・1 時間)より減る。`docs/scraping_design.md` 5 章(エラーの扱い)と食い違わないことを実装の前に確かめ、変わる所は同じコミットで直す | `scripts/live_launcher.py`・`nar_bias_live.py`・`nar_pre.py`・`backfill_nar.py`(引数だけ) |
| O-4 | 中央の 30 分前の版の「窓を過ぎた」「発走時刻が読めない」が journal に書かれない | nar_pre と同じく `skipped` を書く。発走時刻が読めなければ `failed` にして 5 分後に取り直す(その日 1 回で諦めない) | `scripts/jra_live.py` |
| O-5 | Stage 3 の事後判定 `odds_capture evaluate` が一度も走っていない | 夜の一括処理(weekend_batch)の後に `odds_capture.py evaluate --date` を launcher の子として足す(読み取りだけ、α なし、R2 の範囲)。**出力の項目を固定する**(レビュー 5): レースごとの 区分 1〜4・link_status・mixed_info・D の秒数・発走時刻の出どころ・欠けの理由、日ごとの件数。**着順・払戻・的中・回収率・予想の成績は出さない**(評価の表 odds_capture_eval にそれらの列を作らない)。サイト・STATUS には出さず、`reports/confirm` にも写さない。Forward(v3・v4)と A1 の判定期間のレースも区分と件数だけ(成績を推し量れる量は無い) | `scripts/live_launcher.py`・`scripts/oddscap/evaluate.py`(列の確認)・`reports/phase127_weekly_roi_design.md` |
| O-6 | 自分の馬券の精算に返還・特払いが無い。発走後の記録も API が受け付ける | `settle` に取消の集合を渡して該当の点を cost から除く(中央 = 着順なし・単勝なし、地方 = 同じ基準)。払戻の行が無い券種は `settled=False` + 理由。サーバーで `rid` から発走時刻を引き `now ≥ post` なら `late: true` を付けて集計から外す | `src/keiba_ai/user_bets.py`・`scripts/bets_settle.py`・`scripts/site_server.py` |
| O-7 | ログの肥大(build_site.log 14MB、回転なし) | launcher の子のログを日付ごとのファイルにし、build_site の標準エラーは WARNING 以上だけ | `scripts/live_launcher.py` |

## 2. 変えない物

- T3 の時点の規則(窓・D の判定・1 レース 1 回)、JRA 公式へのアクセスの経路と間隔、netkeiba の 3 秒間隔と上限ページ数、凍結の main・display、Forward の登録、`predictions`・`keiba_odds.db` の表の構造。
- 0B41(phase130)が T3 を置き換える判断は別(R1 の後)。この phase は置き換えまでの穴ふさぎ。

## 3. テスト

- `tests/test_oddscap.py`: 失敗分の朝の予想の作り直しが 1 回だけ・同じ as_of、streak の休止→再開→停止、終了コード 4。
- `tests/test_phase59_live.py`: `action()` の終了コードの表(28 → DAY_STOP、22・25 → ALL_STOP)、rc 4 の警告、evaluate の子の起動。
- `tests/test_jra_live.py`: skipped の journal、発走時刻が読めないときの failed と取り直し。
- `tests/test_user_bets.py`: 返還・特払い・発走後の記録。

## 4. 手順

1. 設計のコミット → reviewer → 修正 → 承認。
2. O-2・O-4・O-6・O-7(常駐の挙動を変えない物)→ テスト → 常駐の再起動は不要な物から反映(launcher は次の再起動で)。
3. O-1・O-3・O-5(常駐の挙動を変える物)→ テスト → 開催日の前日に launcher を再起動(OPERATIONS_LIVE 2 章)。
4. 2 開催日の後に `missing_records` と T3 の件数で効果を確かめ、設計書の末尾に記録。

## 5. リスク

| リスク | 対策 |
|---|---|
| 朝の予想が無いレースの T3 の行の扱い | link_status = no_prediction の行は区分の判定に使えるが、朝の予想との照合(mixed_info)は「判定できない」。phase48 の時点の規則(窓・D)は変えない |
| 凍結の照合だけで止める条件にすると、凍結外のコードの汚れが本番に入る | 凍結外の変更は本命の確率・買い目に入らない(model_freeze の rule)。記録(dirty_other)で追える |
| 全体停止を緩めると Bot 対策の警戒が弱まる | 2・5 は ALL_STOP のまま。8 は DAY_STOP だが 2 開催日続けば ALL_STOP。要求の総数は減る |
| evaluate を自動で走らせると研究の α に触れる | 出力の項目を固定(成績の列を持たない)。サイト・STATUS に出さない。R2 の範囲と台帳に書く |

## 6. レビューの指摘と対応(reviewer、2026-10-27、v1 → v2)

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 作り直した朝の予想に後の情報が入る | 採用(作り直しをやめる)。T3 の計画を朝の予想の成否から切り離し、予想の無いレースもオッズを記録。O-1a |
| 2 | 作り直しが T3 の記録時刻を遅らせる | 同上(作り直しをしないので遅れない)。JRA への要求も増えない |
| 3 | worktree の落とし穴(git の外の物・絶対パス・detached HEAD・片付け) | 採用(worktree をやめる)。止める条件を「読み込んだ物のハッシュが凍結と不一致」だけにし、汚れは記録と警告。O-1c |
| 4 | DAY_STOP への緩和でアクセス制限を見落とす | 採用。28 が 2 開催日続けば ALL_STOP。scraping_design 5 章と照らす。O-3 |
| 5 | evaluate の自動化が途中閲覧になりうる | 採用。出力の項目を固定し、成績の列を持たない。サイト・STATUS に出さない。O-5 |

## 7. 実装(2026-10-27、ユーザーの承認「承認」。コミット bcac473 ほか)

- 設計どおり。違い: O-3 は終了コード 28(通信の不調)だけを DAY_STOP にし、0(停止ファイル)・2・5 などは今のまま全体の停止(既存のテストの決まりを保つ)。O-7 は古いログを自動では消さない。
- **追記(2026-10-28)**: O-3 は phase147 で変えた(`reports/phase147_nar_pre_net_design.md`)。
- **追記(2026-11-03)**: O-3 の「2 開催日で全体の停止」は phase192 でやめた(印と警告だけ。`reports/phase192_nar_net_no_allstop_design.md`)。
  - nar_pre の 28 は、その刻みを飛ばす。dns 以外は 1 日の累計 3 回でその日を止める。
  - 名前解決の失敗は、格上げに数えない。
- 発走時刻の出どころが jra_live の行は `post_time_source = jra_live`。T3 の時点の規則(窓・D・1 レース 1 回)は変えていない。
- テスト: `tests/test_phase132_capture.py`・`tests/test_phase132_live.py`・`tests/test_user_bets.py` の追加分。全体 1,434 件が通る。
- **反映は live_launcher の再起動の後**(OPERATIONS_LIVE 2 章)。地方の開催の時間帯(〜21:00)を避けて、22:00 以降か朝 6:00 前に再起動する。
