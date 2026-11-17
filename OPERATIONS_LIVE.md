# 予想サイトの自動更新の運用(phase59)

- 作成: 2026-10-11。設計は `reports/phase59_live_automation_design.md`(v3.1)。
- 個人の私的利用に限る(公開・配布しない)。

## 1. 何が動くか

`scripts/live_launcher.py` を 1 つ常駐させると、次が自動で動く。

| 時刻(JST) | 地方(毎日) | 中央(開催日だけ。開催一覧で判定) |
|---|---|---|
| 06:30 | — | 開催の確認(`jra_live.py races`) |
| 07:00〜15:00 | — | T3(`odds_capture.py run`、常駐。1 日 1 回だけ) |
| 07:30〜 | — | 朝の版(`jra_live.py morning`。T3 の朝の予想の後) |
| 07:50〜08:50(15 分おき) | — | 初ブリンカーの材料(`blinker_today.py run`、タスク `keiba-blinker-today`。0B15 を開催日に 1 回(失敗でも 3 回まで)、第 1 レースの発走の 67 分前まで(09:00 からの直前の呼び出しのタスクより前)。調教の取得の前後・TARGET の起動中は呼ばない。止めるのは `data/blinker_today/STOP`、状態は `blinker_today.py status`、phase287) |
| 初ブリンカーの後〜最後のレースの発走 + 30 分 | — | 当日の天候・馬場の記録(`weather_live.py run`、タスク `keiba-weather-live` 07:40〜17:40 の 30 分おき(動いている間は次を起こさない)、2026-11-21 から。0B14 を最初の開催日は 15 分おき、前の開催日に止め・困る待たせ方・時間切れ・遅い呼び出しが無ければ 10 分おき、最後のレースの発走 + 15 分まで + 発走 + 30 分に 1 日分。07:00 より後・初ブリンカーの写しが ok か締め切りの後に始める。直前オッズ・急落・1 時間で売れた馬の窓・調教の取得の前後・TARGET の起動中は呼ばない(窓にかかるときは次の予定の時刻まで待つ)。止めるのは `data/weather_live/STOP`、状態は `weather_live.py status`・`counts`、phase288) |
| 08:30 | 朝の予想(`nar_predict.py run`) | — |
| 発走の 30〜10 分前(5 分ごと) | — | 30 分前の版(`jra_live.py pre`) |
| 発走の 10 分前・2 分前 | — | 締切前の最後のオッズの記録(`late_odds.py run`、タスク `keiba-late-odds` 09:00〜16:30 の 30 分おき。0B31、1 日 120 回まで、調教の取得の 2 分前〜15 分後(その枠の取得が終わったと調教のログで分かれば 3 分後まで。取得中はいつでも、phase247)と TARGET の起動中は呼ばない。止めるのは `data/late_odds/STOP`、phase240) |
| 発走の 10 分前ごろ・締切の 45 秒前ごろ | — | 締切直前の急落に乗る自動投票(`late_drop.py run`、タスク `keiba-late-drop` 09:00〜16:30 の 30 分おき。0B31・0B32・0B34 をまとめて 1 レース 2 回、1 日 100 回まで。締切前の回は phase240 のそのレースの 2 分前が ok で済んでから。phase240 の他の回の窓・調教の取得の前後・TARGET の起動中は呼ばない。既定は dry、止めるのは `data/late_drop/STOP`、phase242) |
| 発走の 9 分前〜5 分 30 秒前 | — | 1 時間で急に売れた馬の札の材料(`hour_move.py run`、タスク `keiba-hour-move` 09:00〜16:30 の 30 分おき。0B41 を 1 レース 1 回、1 日 50 回まで。そのレースの phase242 の 10 分前の回が済んでから(−450 秒まで待つ)。phase240 の各回・phase242 の締切前の回と送りの窓・調教の取得の前後・TARGET の起動中は呼ばない。lock を持った間に phase240・242 が始めたら記録し、困る待たせ方(phase240 の各回・phase242 の締切前の回)が 1 日 3 回でその日は止める。表示だけ、止めるのは `data/hour_move/STOP`、件数は `hour_move.py counts`、phase246。タスク `keiba-hour-move` は 2026-11-09 に登録済み(keiba-late-drop と同じ形)) |
| 発走の 35〜15 分前(10 分ごと) | 30 分前の確かめ(`nar_pre.py`)。保存の後に同じレースのオッズのページ(単勝・複勝)を 1 回(phase235、1 日 80 まで、止めるのは `logs/nar_pre/ODDS_STOP`) | — |
| 09:40〜22:10(10 分おき) | 当日の天候・馬場の記録(`weather_live_nar.py read`、タスク `keiba-weather-nar`、2026-11-15 18:20 から。keiba_nar.db の出馬表・結果ページを読むだけで取得はしない。記録は `data/weather_live/nar_<日>.json`、状態は `weather_live_nar.py status`、phase289) | — |
| 09:45〜22:00 の :00/:15/:30/:45 | 当日の偏り(`nar_bias_live.py`) | — |
| 09:52〜17:30 の :07/:22/:37/:52 | — | 当日の偏り(`track_bias_fetch.py`) |
| 17:30 以降(T3 が終わってから) | — | 夜の一括処理(`weekend_batch.py`、1 回) |
| 21:00 以降 | — | 発走前の予想のオッズの指紋(`phase104_odds_digest.py`、1 回。v3 の Forward の記録) |
| 18:00〜06:59 の 1 時間ごと | 作業ツリーの未追跡・変更の確認(あれば「次の T3 の朝の予想が止まる」と警告) | 同左 |
| 12:00〜21:59 の 1 時間ごと | 影の記録の点検(地方の印 `data/signals` と、11/03 からは地方の ◎ の複勝 `data/place_trial`。発走前の予想が 1 回でも終わった後に 0 件なら「影の記録が 0 件」と警告)。記録の書き込みが例外で落ちたレースがあれば「記録の書き込みに失敗したレース」と警告(`logs/record_errors_<日>.json`、11/03〜) | 中央の印・平場の影 `data/shadow_special`(10/31〜) |
| 1 時間ごと(11/03〜。前は日に 1 回) | 固定のハッシュの点検(`pin_guard.py` の check。合わなければ「固定が合わない」と警告) | 同左 |
| 10:20〜23:20 の毎時 :20 | 自分の馬券の精算(`bets_settle.py`) | 同左 |
| 21:00〜23:50(一括処理の後) | — | T3 の事後の区分(`odds_capture.py evaluate`、1 回。8 章) |
| 00:30(開催日に限らず毎日) | — | 天候の直し(`weather_fix.py apply --trigger daily`、タスク `keiba-weather-fix`、2026-11-16 から。keiba.db の 2026-10-24 からの中央の天候だけを keiba_jv.db の値に、食い違いだけ。一括処理・keiba_jv.db の取り込みの lock があれば書かない。取り逃した回は後から走らせない。記録は `data/weather_live/fix/`、状態は `weather_fix.py status`、phase290) |
| 06:00(毎日) | 朝のまとめの「数えている記録」の数え(`notify_counts.py`、タスク `keiba-notify-counts`、2026-11-18 から。各記録の道具の書かない関数だけを呼び、`data/notify/counts_latest.json` だけを書く。ばんえいの発売中 14〜21 時は売れた馬の記録を数えない。取り逃しは後で動かす。phase307) | 同左 |
| 常時 | 閲覧のサーバー(127.0.0.1:8765)・調教の取得(`trial_launcher.py`) | 同左 |
| 火 22:00(別のタスク) | — | 0B41・0B42 の週次(`jvodds/weekly_task.py`、タスク `keiba_jv_odds_weekly`。初回は 11/03) |
| 月 21:00(別のタスク) | — | 中央の RACE の週次 → keiba_jv.db(`phase200_task.py`、タスク `keiba_jv_race_weekly`。11/03 登録、初回は 11/09。時間割 `config/jvlink_schedule.json` の外でなければ始めない。ログ `logs/jvrace/`) |

各処理の後にサイト(`viz/site`)を作り直す。サイトの一番上の「自動の更新の状態」で、最後の成功の時刻・警告・その日の取得のページ数が見られる。

## 2. 起動・停止

```powershell
# 起動(切り離して起動する。画面は出ない)
Start-Process -WindowStyle Hidden -FilePath .venv\Scripts\pythonw.exe -ArgumentList scripts\live_launcher.py -WorkingDirectory C:\Users\kudou\競馬AI

# 停止(30 秒以内に終わる。動いている子は最後まで動く)
New-Item -ItemType File logs\live_launcher.stop
```

- 再開するときは `logs\live_launcher.stop` を消してから起動する。
- 二重に起動しても、2 つ目はすぐに終わる(`logs\live_launcher.lock` をロックしている)。
- **Claude の会話から起動し直すときは `Start-ScheduledTask -TaskName keiba-live-launcher`(5 章のタスク)を使う**。会話のシェルは Windows のジョブの中にあり、そこから `Start-Process` で起こした物は Claude アプリの更新・終了で一緒に止まる(2026-10-28 23:38 の更新で launcher・閲覧サーバー・0B41 の backfill が止まった。10/29 00:25 にタスクから起動し直した)。会話の始めにプロセスの有無とポート 8765 を確かめる。
- **閲覧のサーバーは launcher を起こし直しても入れ替わらない**。launcher はポート 8765 が使われていれば「前の起動のサーバー」とみなして起動しない。`scripts/site_server.py` と、その中で読み込む物(`user_bets`・`user_formation`・`user_reads`・`jra_live`)を変えたら、8765 を聞いているプロセスを止める(強制の停止なので、Claude はユーザーの確認の後)。空いたポートは launcher が見回りで見つけて、新しいコードで起こす(2026-11-10 23:36 は約 11 秒。その間はサイトが見られない)。どの時点のコードで動いているかは、8765 を聞いているプロセスの起動の時刻で分かる。

## 3. 止まったとき

| 印 | 意味 | すること |
|---|---|---|
| `logs\live_launcher.blocked` | Bot 対策・403、取得の停止で全体を止めた | 原因(`logs\live_launcher\<日>.log` と各子のログ)を確かめてから、ファイルを消して起動し直す |
| サイトの「その日は止めた」 | その処理だけ、その日は止めた | 翌日に自動で再開する。続くなら原因を確かめる |
| 「jra_races をその日は止めた(3 回失敗した)」 | 06:30 からの開催の確認が 3 回とも失敗(通信の不調でも起きる。例 2026-10-26) | 中央の開催日なら手で `uv run python scripts/jra_live.py races --date <日>` を実行し、0 で終われば起動し直す。開催が無い日は放置でよい |
| 「nar_predict をその日は止めた(4 回失敗した)」 | 朝の地方の予想が 4 回落ちた(例 2026-11-07、コードの不具合)。止まったままだと 30 分前(nar_pre)と速報(nar_bias)もその日は動かず、地方が全部「結果待ち」になる | 原因(`logs\live_launcher\nar_predict_<日>.log`)を直してから手で `uv run python scripts/nar_predict.py run --date <日>` を通す。launcher は 10 分以内に DB の予想を見つけて止めた印を外し、nar_pre・nar_bias を再開する(起動し直しは要らない。2026-11-07 に追加) |
| サイトの「残っている lock」 | 子が途中で終わり、lock が残った | 子が動いていないことを確かめてから、その lock を消す(自動では消さない) |
| サイトの「影の記録が 0 件」 | phase105/107 の記録が書かれていない(固定のハッシュの不一致・例外。build_site は黙って続ける) | `logs\live_launcher\build_site_<日>.log`(phase132 から日付ごと) と `reports\phase107_logs\fixed.json` のハッシュを確かめる。記録は後から作れない |
| サイトの「T3 は今日すでに起動されている」 | T3 は自動では起動し直さない | 手で起動すると phase48 19.9 の扱い(再起動の後のレースは朝の予想とつなぐ評価から外す) |
| 調教の取得が stopped | phase50 の停止の規則 | `data\raw\jravan\daily\status.json`(state)を確かめる。再開はユーザーの判断 |
| サイトの「前の開催日の結果が DB にそろっていない」 | 中央の偏りをその日は止めた(普段の差が欠けたまま固定されるのを防ぐ) | 前の開催日の夜の一括処理を確かめる |

- 全体を止める条件: 取得の子が Bot 対策・HTTP 403/429/503 を返したとき(一時的な保守の 503 でも止まる)と、`logs\backfill_nar.stop` を置いたとき(地方の子が「取得の停止」を返す)。
- 1 日の上限のページ数: 中央の予想は「出馬表 1 + オッズの描画 1(Playwright。中の再試行・通信を含めて 1 と数える)」を 1 レース 2 ページと数える。
- 展開のアニメーション(`viz\predict_<race_id>.html`)は朝の版のときだけ作る。30 分前の版で騎手が変わっても、アニメーションの表示は朝のまま。

## 4. スマートフォンから見る(Tailscale)

1. PC とスマートフォンに Tailscale を入れ、同じアカウントでログインする(tailnet には自分の端末だけを入れる)。
2. PC で `tailscale funnel --bg 8765` を 1 回実行する(今の設定。2026-10-26 に `tailscale funnel status` で Funnel ON を確認)。
3. スマートフォンのブラウザで、`tailscale funnel status` に出る `https://<PC名>.<tailnet>.ts.net/` を開く。

- Funnel はインターネットに公開する(URL を知っていれば誰でも見られる。phase59 設計 v3.1 の「使わない」から変えた)。URL は人に教えない。予想・データの公開・配布をしない方針(個人の私的利用)は変わらないので、tailnet の中だけでよければ `tailscale funnel off` → `tailscale serve --bg 8765` に戻す。
- HTTPS を使うと、PC の名前と tailnet の名前が証明書の公開のログに載る。

## 5. ログオン時の自動起動(タスクスケジューラー)

ユーザーが PowerShell で 1 回実行する(内容: ログオン時に起動、実行時間の上限なし、AC 電源の条件なし、既に動いていれば新しく起動しない)。

```powershell
$a = New-ScheduledTaskAction -Execute "C:\Users\kudou\競馬AI\.venv\Scripts\pythonw.exe" -Argument "scripts\live_launcher.py" -WorkingDirectory "C:\Users\kudou\競馬AI"
$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "keiba-live-launcher" -Action $a -Trigger $t -Settings $s
```

- 取り消すとき: `Unregister-ScheduledTask -TaskName keiba-live-launcher`
- PC がスリープしている間は動かない。戻ったら、過ぎた回をまとめずに次の予定から続ける。
- **2026-11-03 に 06:00 から 1 時間ごとのトリガーを足した**(ユーザーの指示「起動するようにして」。落ちても 1 時間以内に起き直す。動いていればタスクの「既に動いていれば新しく起動しない」で何もしない)。今のトリガーはログオン時と 1 時間ごとの 2 つ:

```powershell
$t1 = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$t2 = New-ScheduledTaskTrigger -Once -At 06:00 -RepetitionInterval (New-TimeSpan -Hours 1)
Set-ScheduledTask -TaskName keiba-live-launcher -Trigger $t1,$t2
```

- **黒い画面を出さない(2026-11-08)**: タスクが pythonw で起こす入口は `if __name__ == "__main__":` で `no_window.install()` を呼ぶ(`scripts/no_window.py`。画面なしの親から起こす git・powershell・python.exe などに CREATE_NO_WINDOW を足す)。新しいタスクの入口も同じにして `tests/test_no_window.py` の ENTRIES に足す。子を起こすときに CREATE_NEW_CONSOLE を使わない(既定の端末の Windows Terminal では最小化の指定が効かず前に出る)。

## 6. 研究の決まりとの関係

- 自動の中央の予想は印 `auto` で記録する。事前登録の主指標(一括)・副指標(発走前の before・same_day)には入らない。サイトの成績のページには「参考」として出す。
- 地方の毎日の表示は参考表示で、前向きの判定には使わない(oos_ledger 5 節)。
- T3 の評価の日は 2026-10-10〜12 に固定する。10/13 以降の取得は運用の記録として扱う。
- `scripts/track_bias_live.py`(凍結)・`src/keiba_ai/cli.py`(T3 の基準)は変えていない。
- 中央の画面は 2026-11-14 のレースから印が予想2(phase266、`config/central_gauge.json` の switch。戻すなら switch を来ない日付にすれば、次の作り直しから今までの形)。予想の記録(予想1 が is_primary)・成績のページは変わらない。目安の記録 `data/central_gauge/` は月の始めに `uv run python scripts/central_gauge.py counts`(件数だけ)。

## 7. JV-Link の時系列オッズの取得(phase130、2026-10-27〜)

- 段 1(過去分 2020-01〜2026-10-26、約 23,000R)は 10/27 に `uv run python scripts/jvodds/fetch.py backfill --from 2020-01-01 --to 2026-10-26` で開始(最初の起動は会話の背景タスクで、止めたときに一緒に終わった。12:50 に `Start-Process` で切り離して再開。ログ `logs/jvodds/backfill_20261027b.log`)。15:35 に間隔 5 秒・一時的な失敗の後回し(90 秒待ち、1 日 3 回)に直して `backfill_20261027c.log` で再開。18:28 に `--interval 3` で 100 件を試し(失敗 0、1 件 約 4.5 秒)、18:37 から `--interval 3` で `backfill_20261027e_3s.log` に続けた(ユーザーの指示。-413 が固まったら 5 秒に戻す)。古い日から順、約 1.5 日。**再開や毎週の実行は必ず切り離したプロセス(Start-Process か別の端末)で行う**。止めるには `data/raw/jravan/odds_ts/STOP` を置く(次のレースの前に止まる)。19:21 に段 3 の試しのため STOP で止め、19:23 に `backfill_20261027f_3s.log` で再開(切り離し、継続中)。**注意: 切り離したプロセスの標準出力はブロック単位で書かれるので、ログは 30 分ほど遅れて見える。生きているかは `data/raw/jravan/odds_ts/` の最新ファイルの時刻か、プロセスの有無で確かめる**(fetch.py は flush 済みなので、遅れは `.venv\Scripts\python.exe` が実体の python を子に起こす経路の疑い。未確認。次回は `uv run` か実体の python で起動して確かめる)。
- 止まった・落ちたときの再開: `data/raw/jravan/jvlink.lock` が残っていれば、python のプロセスが無いことを確かめてから消し、同じコマンドを打つ(取れたレースは飛ばす。一時的な失敗は 1 日 3 回まで、該当データなしは 1 日 1 回)。会話から再開するときは `$env:PYTHONUNBUFFERED = "1"` の後に `Start-Process` で `uv run python scripts/jvodds/fetch.py ...` を起こす(10/29 00:26 の再開ではログが遅れずに出た)。会話から起こした物は Claude アプリの更新で止まる(2 章)。
- 進み具合: `uv run python scripts/jvodds/fetch.py counts`(件数だけ)。
- 段 2(毎週): `uv run python scripts/jvodds/fetch.py weekly`(直近 8 日)。**Windows のタスク `keiba_jv_odds_weekly`(毎週火 22:00、2026-10-29 にユーザーの許可で登録。phase160 H113 の Forward の入力)**: `.venv\Scripts\pythonw.exe scripts\jvodds\weekly_task.py`(0B41 の `fetch.py weekly` の後に 0B42 の馬連 `fetch_o2.py weekly` も。ログは `logs\jvodds\odds_weekly_task.log`・`umaren_weekly_task.log`。11/03 に `cmd.exe /c` から替えた: 取得の間ずっと黒い画面が開き、前の画面が後ろに回っていた)、作業フォルダは本体、時間の上限なし、電池でも止めない、二重起動は無視、逃した回は起動時に実行。手で起こすなら `Start-ScheduledTask -TaskName keiba_jv_odds_weekly`。取り消すなら `Unregister-ScheduledTask`。**火 22:00〜24:00 は keiba_jv_odds.db・keiba_jv_umaren.db を開かない**(`h113_forward.py` は lock とタスクの実行中を確かめて止まる)。調教の取得(trial_launcher)と同時には動かない(lock と枠の待ち)。週を逃したら `fetch.py backfill --from --to` で追いつける。
- R1(品質の試験、段 1 の後に 1 回): `uv run python scripts/jvodds/r1_check.py` → `reports/phase130_logs/r1.json`。着順・払戻は読まない。
- **0B42 馬連の時系列(phase155、2026-10-29〜)**: 別の DB `keiba_jv_umaren.db`・生は `data/raw/jravan/umaren_ts/`(取り込み後に gz)。段 1 は `uv run python scripts/jvodds/fetch_o2.py backfill --from 2020-01-01 --to 2026-10-26`(古い日から、5 秒、約 36 時間。切り離したプロセスで。ログ `logs/jvodds/umaren_backfill_<日付>.log`)。止めるには `data/raw/jravan/umaren_ts/STOP`。空きが 10 GB を切ると自分で STOP を置いて止まる(STOP を消してから再開)。lock はレースごとに取って放す。再開は同じコマンド(取れたレースは飛ばす)。進み具合 `fetch_o2.py counts`。段 2 は `fetch_o2.py weekly`(0B41 の weekly と一緒に予約の相談)。取得中は `keiba_jv_umaren.db` を開かない(0B41 の DB は読んでよい)。
- **0B41 の過去ブロック 2014-06-07〜2019-12-28(phase163、2026-10-31〜)**: Windows のタスク `keiba_jv_odds_backfill`(ユーザーの許可 10/31「タスク登録して起こす」)。中身: `cmd.exe /c ".venv\Scripts\python.exe -u scripts\jvodds\fetch.py backfill --from 2014-06-07 --to 2019-12-28 --interval 3 >> logs\jvodds\odds_backfill_task.log 2>&1"`、作業フォルダは本体、トリガーなし、時間の上限なし、電池でも止めない、二重起動は無視。対象 19,259R(race_id は keiba_jv_hist.db から列挙)。**間隔は 10/31 21:3x に 5 秒 → 3 秒(ユーザーの決定。一括取得の基本の 3 秒。10/27 昼の −413 の固まりが出ても 90 秒待って後回し・1 日 3 回で自動で持ち越す)**。1R 約 4.4 秒(待ち 3 秒 + JV-Link 約 1.4 秒)で残り約 23 時間 + 調教の枠の待ち。止めるときは `data/raw/jravan/odds_ts/STOP` を置く(今のレースの後に止まる。起こし直す前に STOP を消す)。**取得中は keiba_jv_odds.db を開かない**(h113_forward・r1_umaren はこのタスクの実行中を確かめて止まる)。止まっていたら `Start-ScheduledTask -TaskName keiba_jv_odds_backfill`(取れたレースは飛ばす)。取り消すときは `Unregister-ScheduledTask -TaskName keiba_jv_odds_backfill`。終わったら phase163 の counts(STATUS 1 章)。
- **0B41 の生のファイルは gz(2026-10-31〜)**: 容量のため、取り込み済みの `data/raw/jravan/odds_ts/YYYYMMDD/*.txt` は `scripts/jvodds/gz_raw.py data/raw/jravan/odds_ts --min-age-min 60` で `*.txt.gz` にした(gz を読み戻して sha256 が元と一致してから元を消す。更新 60 分以内の取得中のファイルは触らない。10/31 21:18 に 23,606 本 3,625 → 635 MB)。取得(fetch.py)は生のまま書き、飛ばしの判定は DB の fetch_log なので gz は影響しない。DB の src_file は .txt の名前のまま(本文の sha は同じ)。**backfill や weekly の後に同じコマンドをもう 1 回回す**(取得中は --min-age-min 60 のまま)。同じ道具で `race_hist`(phase163 の写しの TAB 形式)と `phase49_verify` も gz にした。`umaren_ts` は fetch_o2 が自分で gz にする。
  - **段 1 は Windows のタスク `keiba_jv_umaren_backfill` から動かしている**(ユーザーの許可 10/29「タスク登録」。11:50 に会話のプロセス(289R 取得)を STOP で止めてタスクに引き継いだ)。中身: `cmd.exe /c ".venv\Scripts\python.exe -u scripts\jvodds\fetch_o2.py backfill --from 2020-01-01 --to 2026-10-26 >> logs\jvodds\umaren_backfill_task.log 2>&1"`、作業フォルダは本体、トリガーなし(手で起こす)、時間の上限なし、電池でも止めない、二重起動は無視。止まっていたら `Start-ScheduledTask -TaskName keiba_jv_umaren_backfill`(取れたレースは飛ばす)。取り消すときは `Unregister-ScheduledTask -TaskName keiba_jv_umaren_backfill`。

## 8. 運用の守りの変更(phase132、2026-10-27。**live_launcher の再起動で有効**)

- T3(発走 10 分前の JRA 公式オッズ): 朝の予想が無い・失敗したレースも、jra_live の手元の記録(posts・journal)で発走時刻が分かればオッズを記録する(区分 3、紐付けなし)。17:00 まで分からなければ欠けとして記録。
- T3 の `failure_streak:transient`(通信の揺れの連続)は 30 分休んで 1 回だけ自動で再開する(`resume_after_failure` と同じ 1 日 1 回)。途中で止まったら終了コード 4 で launcher の警告に出る。
- T3 の朝の予想は、予測が読み込むモジュール・凍結のファイル・T3 自身のコード(`scripts/oddscap/`・`odds_capture.py`・`weekend_batch.py`)に未コミットの変更があるときだけ止まる。それ以外の dirty(`config/nar_*.json`・予測に読み込まれない `src/`)は `dirty_other` に記録して続ける。
- 地方の子(nar_pre・nar_bias)の通信の不調(終了コード 28)はその日だけ止める(前は全体の停止)。2 開催日(2 日以内の別の日)続けば全体を止めて人が確かめる(`logs/live_launcher/net_stop_days.json`)。live の子の通信の再試行は 2 回(10 分)。
  - **phase147(2026-10-28、launcher の再起動で有効)**: 子は不調の種類(dns = 名前解決の失敗 / conn / timeout)を `logs/live_launcher/net_fail/<子>.json` に書く。dns は待ち 60 秒(約 2 分で諦める)。
  - **nar_pre の 28 は、その日の停止ではなく、その刻みを飛ばして次の 10 分で取り直す**。dns は回数の上限なし。dns 以外は、その日の累計 3 回でその日を止める。
  - **dns の 28 は、全体の停止への格上げに数えない**(要求が netkeiba に届かないため)。dns 以外は今までどおり 2 開催日で全体の停止。
  - サイトの警告「nar_pre は通信の不調で刻みを飛ばしている」が出たら、地方 v4 の入力が欠けている恐れがある(回数は `state_<日>.json` の `net28_skips:nar_pre`)。
  - **phase225(2026-11-06、ユーザー「DNS 障害なら制限なく再開」「接続断も広げて」。launcher の起こし直しで有効)**: 通信の不調(名前解決の失敗・接続断・タイムアウト = 28)はどの子でも回数・その日の停止・全体の停止に数えない。nar_pre・nar_bias は刻みを飛ばして次の刻み、nar_predict・jra_morning・jra_races は 20・10 分後に取り直す(tries に数えず上限なし)、jra_pre・jra_bias は次の刻み。子の側は 60 → 120 → 240 → 300 秒あけて 1 回の実行で 5 分まで待ってから 28(jra_live・track_bias も 28)。上の「名前解決以外は 1 日 3 回でその日の停止」「nar_bias は 1 回でその日の停止」「T3 の transient の連続 3 で停止・30 分後に自動の再開」はやめた。残る守り: 403・429・Bot 対策・HTTP の連続は今までどおり、名前解決以外が 2 開催日続いた印 `logs/live_launcher.nar_net`、その日 3 回で状態の警告 1 回(止めない)。状態の `net_retries:<子>`・`net28_skips:<子>`・`net28_other:nar/jra` が回数。
  - **phase192(2026-11-03、ユーザー「止めないで」。上の「2 開催日で全体の停止」はやめた)**: 名前解決以外の 28 が 2 開催日続いても全体は止めず、`logs/live_launcher.nar_net` に日を書いて状態の先頭に警告を出す(地方のページが開けるか確かめ、ユーザーが消す)。1 日の上限は地方の 3 つの子(nar_pre・nar_bias・nar_predict)の合計 3 回で、届いたらその日の地方を全部止める(翌日は動く)。nar_bias は今までどおり 1 回でその日の停止。nar_predict の 28 は全体の停止をやめ、20 分後に取り直す(4 回まで)。停止ファイル・Bot 対策・HTTP エラーの連続(20・22・25)は今までどおり全体の停止。中央は jra_live が 5 回続けての失敗でその日を止める。
- 中央の 30 分前の版: 窓を過ぎたレースは journal に `missed_window`、発走時刻が 3 回読めなければ `no_post_time` を書く。
- 夜(21:00〜、一括処理の後)に `odds_capture.py evaluate --date <日>` を子として動かす(区分・紐付け・b1 の判断だけ。回収率・的中は出さない)。
- 自分の馬券: 取消・除外の馬を含む組は返還、券種の払戻の行が無いレースは未精算(理由つき)、発走の後に記録した行は `late` を付けて回収率から外す(発走時刻はサーバーの手元の記録から)。
- 子の出力のファイルは日付ごと(`<名前>_<日>.log`)。古いファイルは自動では消さない。

## 9. 通知(phase212、2026-11-05。設計 `reports/phase212_notify_bet_design.md`)

- 運用の不調・購入・期日を Discord に知らせる(LINE は critical と朝のまとめだけ、月 150 通まで)。予想の中身・成績・払戻・残高は送らない。重さは本文の先頭の札で分かる(11/05 の 4 段階): `[CRITICAL]` 今すぐ手を動かす(急ぎ・音あり・夜も鳴る)、`[WARNING]` 今日中に見る(急ぎ・音あり。23:30〜06:30 は音なしで送り 06:30 にもう 1 回)、`[INFO]` 朝 07:30・夜 22:30 のまとめに 1 行、debug は送らない(`once --dry` で見える)。朝のまとめは毎日届く(届かなければ見張りが止まっている)。条件ごとの重さは `reports/phase212_history.md` 6 章。
- 見張りはタスク `keiba-notify`(ログオン時と毎時、動いていれば起こさない): `.venv\Scripts\pythonw.exe scripts\notify\watch.py run`、作業フォルダは本体。`config/notify.json` の `enabled` が true でなければ何もせずに終わる。今どんな文が出るかは `uv run python scripts/notify/watch.py once --dry`(送らない・何も書かない)。
- 送り始め(ユーザーが行う): ① `uv run python scripts/notify/cred.py set`(webhook の URL・LINE のトークンと userId。画面に出ない入力で `data/notify/cred.bin` に暗号化) → ② `uv run python scripts/notify/send.py test`(試しの 1 通。届いたか確かめる) → ③ `config/notify.json` の `enabled` を true にして**コミットする**(コミットしないと、夜の launcher が「未コミットの変更」と警告し続ける。朝の予想は止まらず、通知もこの phase212 の設定 4 つだけの警告は送らない)。秘密は環境変数からは読まない。
- 止め方: `enabled` を false にする(見張りは次の回で終わる。これもコミットする)か `Stop-ScheduledTask -TaskName keiba-notify`。送り先を消すなら `cred.py clear`。送り直しの待ちは `send.py flush` で今送る。動いている間に `config/notify.json` を書き損じても見張りは前の設定で続け、3 回続けば知らせる。
- 地方を手で買う: `uv run python scripts/nar_bet/manual.py plan --date <日> --race <12 桁> --type 馬連 --num 3-5 --amount 500 --route spat4 [--post 20:15]` → 上限・同じ買い目・締切 5 分前を確かめて記録し「【手で買う】」が届く → 自分で買い、`manual.py done --id <id>`(やめたら `skip --id <id>`)。記録しないままの分も使った額に数える。一覧は `manual.py list`。上限は `config/nar_bet.json`(1 点 1,000・1 レース 3,000・1 日 30,000 円)。
- SPAT4 の自動操作(`scripts/nar_bet/spat4.py`)は既定で買わない(試しの記録だけ)。本番になるのは、ユーザーが ① `spat4.py probe`(窓で自分でログインし、画面の欄の名前を記録) → ② `config/spat4_selectors.json` の選び方を埋める → ③ `spat4.py verify`(VERIFY と打つ) → ④ `nar_bet/cred.py set` → ⑤ その日の `spat4.py arm --date <日> --day-cap <円>` までそろえたときだけ。選び方を直すと verify からやり直し。門の有無は `spat4.py check`。押す直前にも門を見直すので、途中の `disarm` でも動いている 1 件は押さない。`spat4_selectors.json`・`nar_bet.json` を直したらコミットする(上と同じ警告のため)。
- `data/nar_bet/STOP` があれば地方の投票は全部止まる(買えたか分からない券・知らない画面のとき自分で作る)。照会で確かめてからユーザーが消す。送り直しはしない。

## 10. 中央の自動投票(phase186・218、2026-11-06。設計 `reports/phase186_ipat_buy_design.md`・`phase218_ipat_auto_design.md`)

- 道具は IPATGO(`C:\umagen\ipatgo\ipatgo.exe`)。守りは `scripts/ipat_buy.py`(既定は買わない=dry、印 `arm` がある日だけ本番、上限の天井 1 点 1,000・1 レース 3,000・1 日 30,000 円、締切は発走 1 分前、同じ買い目は 1 日 1 回、買えたか分からない買い目は送り直さず、止まらずに次の買い目を送る(2026-11-08 phase243。`data/ipat/STOP` は手で置く止めの印)。
- 送り手(phase218): 計画のファイルに買い目を置くと、発走 5 分前に 1 件ずつ送る。① `uv run python scripts/ipat_auto.py add --date <日> --race <12 桁> --type TANSYO --num 5 --amount 100 [--post 10:05]`(1 点 100 円まで=`config/ipat.json` の auto.bet_max、同じ買い目は断る。`list`・`drop --id`) → ② `uv run python scripts/ipat_auto.py arm --date <日> --day-cap 1000`(印。その時点の計画と結びつく。**印の後に足した行は送らない**、取り消しは受ける。印を作り直すと、前の印のせいで断った行も送る(phase218 v1.1、2026-11-14)ので、作り直す前に `list` で計画を見る) → ③ タスク `keiba-ipat-auto`(毎日 08:45 から毎時、動いていれば起こさない)が `scripts\ipat_auto.py run` で当日の分を見て送る。送る窓は発走 5 分前から 2 分(PC が寝ていて過ぎたら送らない)。発走は朝の launcher の出馬表の記録(無ければ `--post`)。
- 認証は `uv run python scripts/ipat_auto.py cred set`(INET-ID・加入者番号・暗証番号・P-ARS 番号。画面に出ない入力で `data/ipat/cred.bin` に暗号化)。印がある日の送り手と、画面で y を打った手の buy・stat・history(phase241)が使う。環境変数には置かない。`cred status`(有無だけ)・`cred clear`。
- **手の 1 点・残高・履歴(phase241、2026-11-08。設計 `reports/phase241_ipat_saved_cred_design.md`)**: `uv run python scripts/ipat_auto.py buy --date <日> --race <12 桁> --type WIDE --num 1 8 --amount 100`、`ipat_auto.py stat`、`ipat_auto.py history [--latest]`。保存済みの認証を使うので 4 つの入力は要らない。PowerShell の窓か端末パネルで直接打ち、内容が出たら `y` と Enter(先に打った分は捨てる。Claude Code のシェル・パイプ・タスクからは動かない)。buy は今日の印が無ければ dry。同じ組を今日すでに送った・計画にあって送り手が送りうるときは断る(重ねるなら `--again`)。送る途中で止まった買い目があれば「買えたか分からない」と記録して知らせ、その買い目は送り直さない(止めない、phase243。確かめは history)。うまくいかないのが続けて 2 回なら `cred set` をするまで断る。`ipat_buy.py … --ask` の口も残っている。
- 最初の本番(ユーザー): `ipat_buy.py check` → `stat --ask` → 朝の早いレースで `ipat_buy.py buy … --amount 100 --ask`(単勝 100 円を 1 回) → `history --ask` で受付 → `cred set` → 計画 1〜2 件を **印なし**で 1 日(台帳に dry が並ぶのを見る) → 次の開催日に `arm --day-cap 1000`。即PAT の入金は少額に(最後の歯止め)。IPATGO の使用許諾(連携が主目的のソフトからの利用は禁止)の解釈は本番の前に自分で判断する。
- 知らせ: 受け付け・断り・買えたか分からない・止めの印は通知(9 章)の P1〜P7、送り手の見守り(09:30 に計画があるのに印が無い・10:00 に発走が分からない行・送り手が 5 分止まった)は P8。今の様子は `data/ipat/auto_<日>.json`(件数だけ。今日の買えたか分からない数は `today`)と `ipat_buy.py check`(`results_live`)。
- 止め方: `ipat_buy.py disarm --date <日>`(以後は dry)、`data/ipat/STOP` を作る(全部止まる。消すのはユーザー)、`Stop-ScheduledTask -TaskName keiba-ipat-auto`。
- **計画を書く係(phase239、2026-11-08。設計 `reports/phase239_up_wide_plan_design.md`)**: `scripts/plan_up_wide.py plan` が、札「上がり好走」の馬のワイドを計画に書く(1 点 100 円、発走順に 1 日 12 レースまで)。◎(朝の予想の本命)が札なら ◎ → 他の札の馬へ流し(戦略 up_axis、札の頭数は問わない)、◎ が札でなければ札が取消を除いてちょうど 3 頭のレースだけ 3 頭の BOX 3 点(up_wide3)。◎ は朝の版で固定(後の予想で変わっても動かさない)。札が 5 頭より多いレースは買わない。タスク `keiba-plan-up-wide` が毎日 08:15 から 16:15 まで 10 分おきに走り(レースの無い日は件数のファイルを置くだけ)、取消で条件を外れたレースの自分の行は取り消す。**印はユーザー**: 08:20 以降に `uv run python scripts/ipat_auto.py arm --date <日> --day-cap 3600`(同じ日に他の戦略の行があれば、その合計を足す。係が件数を知らせる)。期間でまとめて 1 回にするなら下の期間の印(phase244)。印の後に条件に入ったレースは送らない(安全側)。件数は `data/ipat/up_wide_<日>.json`、月の始めに `uv run python scripts/plan_up_wide.py report --from <日> --to <日>`(分母 = 受け付けられた額、分子 = 払戻 + 返還)。試すだけなら `plan --date <日> --dry`(書かない)。**2026-11-14 からの ◎ は予想2 の朝の予想**(phase267。前の日は予想1)。arm の前に件数のファイルの `axis_model` が `v2`、`no_axis`(◎ が決まらなかったレース)が見たレースの半分より少ないかを見る(多ければ予想2 の朝の予想が欠けていて、BOX だけになる)。数えは `report --from 2026-11-14` から。タスクの登録(ユーザーが 1 回):

```powershell
$a = New-ScheduledTaskAction -Execute "C:\Users\kudou\競馬AI\.venv\Scripts\pythonw.exe" -Argument "scripts\plan_up_wide.py plan" -WorkingDirectory "C:\Users\kudou\競馬AI"
# 毎日の繰り返しは -Daily に Repetition を足す(-Once に期間を付けると初日だけで止まる。11/08 に起きた)
$t = New-ScheduledTaskTrigger -Daily -At 08:15
$t.Repetition = (New-ScheduledTaskTrigger -Once -At 08:15 -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration (New-TimeSpan -Hours 8)).Repetition
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "keiba-plan-up-wide" -Action $a -Trigger $t -Settings $s
```

- **期間の印(phase244、2026-11-08。設計 `reports/phase244_ipat_period_arm_design.md`)**: 開催日ごとの印を、期間でまとめて 1 回にする。`uv run python scripts/ipat_period.py arm --from 2026-11-14 --to 2026-11-29 --day-cap 3600`(PowerShell の窓か端末パネルで直接打ち、内容が出たら `y`。Claude Code のシェルからは作れない)。期間は今日以降に始まり 31 日まで、1 日の上限は 100〜4,800 円、戦い方は上がり好走の係の 2 つ(up_wide3・up_axis)だけ。期間の中の開催日は、送り手が 08:40 以降に、係が書き終えた今朝の計画へ今日の印を自動で作る(封。1 日 1 回。作ったら警告の通知「今日は期間の印で…本番の日にしました」、期間の土日の前の晩と最後の日はお知らせ)。封をしないのは、今日作った手の印がある・STOP がある・通知が送られない設定・係が 20 分以内に書いていない・計画に期間の戦い方でない行がある、など(そのときは今のとおり 09:30 に P8)。前もって作った日の印は、期間の印を作るときに外し、封のときも置き換える。今の様子は `ipat_period.py status`・`ipat_period.py check`(読むだけ)と `auto_<日>.json` の `period`。やめるのは `ipat_period.py disarm`(今日の封の印も外す。残すなら `--keep-today`)。今日だけ止めるのは `ipat_buy.py disarm --date <日>`(その日は作り直さない)か STOP。入金は手のまま(即PAT の残高は節の最終日の翌日の午前に口座へ戻るので、週に 1 回)。

- **締切直前の急落に乗る送り手(phase242、2026-11-08。設計 `reports/phase242_late_drop_bet_design.md`)**: `scripts/late_drop.py run` が中央の全レースで、発走 10 分前ごろと締切の 45〜40 秒前に 0B31・0B32・0B34 を呼び、10 分前から 2/3 以下に下がった馬・組を選ぶ(単勝 1・馬連 2・馬単 2 点まで)。**既定は dry**(`data/late_drop/decisions_<日>.jsonl` に選んだ点と送るはずの点を書くだけ)。本番は、その日に IPAT の印(`ipat_auto.py arm`)と、この戦い方の印 `uv run python scripts/late_drop.py arm --date <日> --cap <円>` の両方があるときだけ。印は自分の PowerShell の窓か端末パネルで打つ(Claude Code のシェルからは作れない)。`config/late_drop.json` を変えると、その日の印は dry に戻る。本番で送るのは初期値で 1 レース単勝 1 点(config の live)、各点を送る前に発走 75 秒前を過ぎていないかを見る。件数は `uv run python scripts/late_drop.py counts`。止め方は `late_drop.py disarm --date <日>` か `data/late_drop/STOP`。タスク `keiba-late-drop` は 2026-11-08 に登録済み(ユーザーの確認の後。登録したコマンド):

```powershell
$a = New-ScheduledTaskAction -Execute "C:\Users\kudou\競馬AI\.venv\Scripts\pythonw.exe" -Argument "scripts\late_drop.py run" -WorkingDirectory "C:\Users\kudou\競馬AI"
$t = New-ScheduledTaskTrigger -Daily -At 09:00
$t.Repetition = (New-ScheduledTaskTrigger -Once -At 09:00 -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Hours 7 -Minutes 30)).Repetition
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 8) -MultipleInstances IgnoreNew -StartWhenAvailable
Register-ScheduledTask -TaskName "keiba-late-drop" -Action $a -Trigger $t -Settings $s
```
