# phase147 地方の 30 分前の取り直し(nar_pre)の通信の不調の扱い

- 由来: `deep_dive_2026-10-28.md` の gap2。ユーザーの決定(10/28)「変える」。外部アクセス方針に触れるので reviewer 必須。
- 背景: phase132 O-3 で、地方の子の通信の不調(rc 28)はその日の停止(DAY_STOP)になり、2 開催日続くと全体の停止(ALL_STOP)になった。
  - この規則を実際の不調に当てはめると、10/25 は 42R 中 37R、10/27 は 59R 中 51R を v4 の入力から落とす(実際の欠けは 7R・4R)。10/16〜27 の除外は 19.3% になり、上限の 20% に迫る。
  - 観測した停止は、どれも名前解決の失敗(NameResolutionError。要求は netkeiba に届かない)。
  - 今の規則のままだと、look 1 までに全体の停止へ格上げされる見込みは約 70%(推測の模型)。

## 1. 変える物(決定)

| ID | 物 | 変え方 | ファイル |
|---|---|---|---|
| N-1 | 失敗の種類を記録する | `_with_network_retry` で、各試行の例外を dns・conn・timeout に分ける(判定の順は dns → conn → timeout)。dns とするのは**全部の試行が dns のときだけ**で、1 回でも conn があれば conn にする。Stop(8) に kind を持たせる。launcher が子ごとに渡す環境変数 `KEIBA_NET_FAIL_FILE` があるときだけ、そこに {at, kind, kinds, pid} を書く(launcher の外の取得は書かない)。**終了コードは 28 のまま**(古い launcher と食い違わない) | `scripts/backfill_nar.py` |
| N-2 | 名前解決の失敗の待ちを短くする | 常駐の子は、dns のときの待ちを 300 秒から 60 秒(2 回)にする。直列の launcher をふさぐ時間は、10 分から約 2 分に減る。conn・timeout は 5 分のまま | `backfill_nar.py`(`Runner.dns_wait`)、`nar_pre.py`・`nar_bias_live.py`(各 1 行) |
| N-3 | nar_pre の rc 28 | その刻みを諦めて、次の 10 分の刻みで取り直す。dns は回数の上限を置かない(要求が届かないため)。dns 以外は **1 日の累計 3 回**でその日を止める(成功を挟んでも数は戻らない) | `scripts/live_launcher.py` の `finish_seq` |
| N-4 | 全体の停止への格上げ | dns の 28 は `net_stop_days` に数えない(nar_pre・nar_bias とも)。dns 以外の 28 は、出るたびに今と同じく `net_stop_escalates` を呼ぶ(2 開催日で ALL_STOP) | 同上 |
| N-5 | 見える化 | nar_pre が刻みを飛ばしたら、その日の状態に回数(`net28_skips:nar_pre`)を書き、警告「v4 の入力が欠ける恐れ」を 1 日 1 回出す | 同上 |
| N-6 | 子ごとの記録ファイル | `Proc` が起動の前に `logs/live_launcher/net_fail/<子の名前>.json` を消し、その場所を環境変数で渡す。launcher は、子の開始より後の `at` を持つ読めるファイルだけを使う。無い・読めない・古いときは conn とみなす(安全側) | `scripts/live_launcher.py` の `Proc` |
| N-7 | 方針の文書 | `docs/scraping_design.md` 5 章、`OPERATIONS_LIVE.md` の終了コードの節、phase132 の O-3 に、phase147 の行を足す | 文書 |

## 2. 変えない物

- `action()` の表(nar_bias の 28 は DAY_STOP のまま、2・5 などは ALL_STOP)。
- 1 日 80 ページ・3 秒間隔・窓 35〜15 分・nar_predict の扱い(rc ≥ 20 は ALL_STOP。朝の 1 時間の再試行も今のまま)。
- 凍結・v4 の登録・nar_predict の CODE_FILES(`nar_predict.py` は変えない)。live_launcher・nar_pre・backfill_nar・nar_bias_live は、どの登録・凍結にも入っていない(10/28 に grep で確認)。

## 3. 要求の量と取得の方針

- dns: 名前が引けないので、netkeiba には接続しない。1 刻みで名前解決を 3 回するだけ。
- conn・timeout: 1 刻みで最大 3 回の要求。連続 3 刻みで止まるので、最大 9 回。今(1 刻みで止まる)より最大 6 回多い。
- `docs/scraping_design.md` 5 章「ネットワークエラー時は当該ページのみスキップし、バッチ全体は継続」に、今より近づく。

## 4. 古い launcher との関係と、移る時の扱い

- 子の変更(N-1・N-2)はすぐに効く(子は毎回新しく起動されるため)。古い launcher は環境変数を渡さないので、子はファイルを書かない。28 は今のまま DAY_STOP になり、dns の時はそれが 2 分早く来るだけで、今より悪くはならない。
- N-3〜N-6 は launcher の再起動で効く。再起動は動いているタスクを止めることになるので、**ユーザーの許可を得て、地方の開催の後(22:00 以降)に OPERATIONS_LIVE 2 章の手順で行う**。
- `logs/live_launcher/net_stop_days.json` は 10/28 の時点で無い(まだ一度も 28 が出ていない)ため、移る時に古い日を読み違える問題は無い。

## 4.1 地方 v4 の Forward との関係

- phase122:42「運用のコードは変えない」は phase122 で作る物の範囲の記述。phase134 G4 の確認(:35)は、Forward 中に「運用で除外の原因を直すこと」だけを許し、上限・期間・量・除外の定義・登録の対象は変えないとしている。この変更は、その許された範囲に入る。
- 窓(発走 −35〜−15 分)・除外の定義・`nar_v4_forward.py` は変えない。取り直すのは `nar_pre.due()` が窓の中と判定したレースだけで、窓を過ぎたレースは今のまま「skipped」と書く。
- 変えた日とコミットは oos_ledger 5 章に 1 行書き、counts で前と後を分けられるようにする。

## 5. テスト(ネットワークなし)

- 分類: NameResolutionError を含む ConnectionError は dns、ほかの ConnectionError は conn、Timeout は timeout。
- 待ち: dns は `dns_wait`、conn は `NET_WAIT`。ファイルに kind が書かれる。終了コードは 8 のまま。
- launcher(nar_pre):
  - 28(dns)のとき、その刻みは done になり、day_stopped に入らず、net_stop_days にも書かない。
  - conn・成功・conn・成功・conn で、その日を止める(1 日の累計)。
  - conn が 1 回ずつ 2 日続くと ALL_STOP。
  - ファイルが無い・読めない・古いときは、conn として扱う。
- launcher(nar_bias): 28(dns)はその日の停止になるが、net_stop_days には書かない。
- 既存の `test_phase132_live.py`・`test_phase59_live.py`・`test_nar_predict.py` を流す。

## 6. リスク

- 分類の誤り(dns と判定したが、実はサイト側の拒否): 名前解決の失敗は、サイトの拒否の形にならない(403 は 22、HTTP の連続は 25)。サイト側の DNS が落ちた場合も、要求は届かない。
- 再起動を忘れると N-3〜N-5 が効かない: STATUS に書く。
- 1 刻みが dns で 2 分ふさがる間に、ほかの子が遅れる: 今の 10 分より短い。

## 6.1 実装(2026-10-28、d22fa2d)

- 設計 v2 のとおり。ファイルは `logs/live_launcher/net_fail/<子>.json`、環境変数は `KEIBA_NET_FAIL_FILE`。
- テスト: `tests/test_phase147_net.py` に 15 件(実際の例外の入れ子・urllib3 1.x の形・全部 dns のときだけ dns・環境変数が無ければ書かない・conn と成功の交互で止まる・2 日で全体の停止・古いファイルと壊れたファイルは conn・nar_bias・Proc の環境変数)。テスト全体は 1,555 件が通った。
- 子の側(N-1・N-2)は保存の時点から効く。launcher の側(N-3〜N-6)は再起動の後に効く。
- **再起動: 2026-10-28 22:06:06(pid 24360、ユーザーの許可)**。古い launcher は停止のファイルで 22:06:01 に終わった。
- oos_ledger 5 章の末尾に、変えた日とコミットの行と、再起動の時刻の行を書いた。

## 7. レビューの指摘と対応(reviewer、2026-10-28、v1 → v2)

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 最後の例外だけで分けると、conn・conn・dns が dns になる。urllib3 の版で例外の形が違う | 採用。全部の試行が dns のときだけ dns。判定の順は dns → conn → timeout。実際の入れ子(ConnectionError ← MaxRetryError ← NameResolutionError)と、1.x の形(NewConnectionError・getaddrinfo failed)でテストする(N-1) |
| 2 | 1 つのファイルと `at` だけでは、launcher の外の取得の dns を取り違える | 採用。子ごとのファイルを環境変数で渡し、渡された子だけが書く。起動の前に消す。読めなければ conn(N-6)。venv の python.exe は別のプロセスを起こしうるので、pid の一致は使わない |
| 3 | 「連続 3 回」は成功で数が戻り、途切れ途切れの制限で止まらない | 採用。1 日の累計 3 回にし、dns 以外の 28 は出るたびに net_stop_escalates を呼ぶ(N-3・N-4) |
| 4 | 移る時の net_stop_days・再起動の許可・方針の文書 | net_stop_days は 10/28 の時点で無い。再起動はユーザーの許可を得て 22:00 以降。文書は N-7(4 章) |
| 5 | v4 の Forward への副作用 | G4 の許された範囲(運用の直し)。窓・除外の定義は変えない。oos_ledger 5 章に変えた日とコミットを書く(4.1) |
