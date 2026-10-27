# phase132 設計: 運用の守り(監査 2026-10-27 の O-1〜O-7)(v1、レビュー前)

2026-10-27。元: `reports/audit_2026-10-27.md` 5 章と `reports/audit_2026-10-27_logs/audit_ops_code.md`。目的は「発走前の記録(Stage 3 の分母)が黙って欠けない」こと。研究の α・凍結・Forward の登録・DB の構造は変えない。T3(phase48)と常駐(phase59)の設計の変更を含み、netkeiba への要求が少し増える(O-1 の再試行)ので reviewer 必須。**実装は承認の後。**

## 1. 変える物(決定)

| # | 何が | 直し方 | 変えるファイル |
|---|---|---|---|
| O-1a | T3 の朝の予想が失敗したレース(netkeiba の名前解決の失敗など)が、そのまま T−10 の取得から落ちる(10/17 に 14 件) | 朝の予想の失敗分だけを、発走の 60 分前までに **1 回だけ**同じ `as_of`・同じ履歴の写しで作り直す(`run_morning` を race_id の指定で呼べるようにし、`Capture.run` のループの前に挟む)。netkeiba への要求は失敗分の出馬表 1 回ずつ(1 日 36 回が上限)。3 秒間隔は変えない | `scripts/oddscap/morning.py`・`capture.py` |
| O-1b | `failure_streak:transient` で T3 が止まると再開しない(10/25 に 13 件) | 停止でなく **30 分の休止 → 自動で 1 回だけ再開**。2 回目の streak で停止(今の `resume_after_failure` の「1 日 1 回」と同じ枠) | `scripts/oddscap/capture.py`・`state.py` |
| O-1c | 作業ツリーの汚れで朝の予想が 1 日まるごと止まる(10/18・10/24 に各 36 件) | 朝の予想は **`git worktree`(HEAD の写し)で動かす**(phase102 の題名。`ensure_odds_capture` の起動を worktree の ROOT に変える)。汚れの判定は残し、警告だけにする | `scripts/live_launcher.py`・`scripts/oddscap/morning.py` |
| O-2 | T3 が途中で止まっても終了コード 0 で警告に出ない | `summary["stopped"]` か「取れた件数 < 計画 − no_prediction」なら終了コード 4。launcher は rc 4 を DAY_STOP の警告に。12〜21 時の `missing_records` に「T3 の runs < 朝の予想の ok」を足す | `scripts/odds_capture.py`・`live_launcher.py` |
| O-3 | 地方の子の「通信の不調」(Stop 8 → rc 28)が Bot 対策と同じ全体停止になる(10/25 に中央の 30 分前の版 7 件が欠けた) | `action()` で `rc − 20` を見て、2(403・Bot)・5(HTTP エラーの連続)だけ ALL_STOP、8(通信)は DAY_STOP、0・3・4・6 は RETRY。live の子の `NET_RETRIES` を 2 回(10 分)に | `scripts/live_launcher.py`・`nar_bias_live.py`・`nar_pre.py`・`backfill_nar.py`(引数だけ) |
| O-4 | 中央の 30 分前の版の「窓を過ぎた」「発走時刻が読めない」が journal に書かれない | nar_pre と同じく `skipped` を書く。発走時刻が読めなければ `failed` にして 5 分後に取り直す(その日 1 回で諦めない) | `scripts/jra_live.py` |
| O-5 | Stage 3 の事後判定 `odds_capture evaluate` が一度も走っていない | 夜の一括処理(weekend_batch)の後に `odds_capture.py evaluate --date` を launcher の子として足す(読み取りだけ、α なし、R2 の範囲)。phase127 の文書に「週次回収率は払戻ベースの固定ルール。T3 は買う・買わないの材料」と書く | `scripts/live_launcher.py`・`reports/phase127_weekly_roi_design.md` |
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
| netkeiba への要求が増える | 失敗分だけ 1 回(上限 36/日)、間隔はそのまま |
| worktree で朝の予想を動かすと、凍結のハッシュの照合が本体と食い違う | freeze_ok は worktree の ROOT で照合(同じ HEAD)。dirty の判定は本体で行い記録だけ |
| 全体停止を緩めると Bot 対策の警戒が弱まる | 2・5 は ALL_STOP のまま。8 の DAY_STOP も「その子だけその日」で、中央の子は続く |
| evaluate を自動で走らせると研究の α に触れる | evaluate は区分と品質だけ(回収率を出さない)。R2 の範囲と台帳に書く |

## 6. レビューの指摘と対応

(reviewer の後に記入)
