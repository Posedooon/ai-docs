# phase212 設計: 通知(Discord・LINE)と地方の投票(v1.2、2026-11-05、reviewer 2 回。v1.2 は重さの 4 段階だけ)

元: ユーザーの依頼(11/05)「即PAT か SPAT4 の投票のコードかツールとの連携」「特定の条件で LINE か Discord に通知」「通知の条件を考えて」。調べと案の全文は `reports/phase212_history.md`。外部(discord.com・api.line.me・SPAT4)とお金に触れるので reviewer 必須。

## 1. ユーザーの決定(11/05)

- 送り先は **Discord と LINE**。LINE は至急と朝のまとめだけ(無料は月 200 通、設定で月 150 通に止める)。
- v1 の通知は **運用・購入・期日だけ**。予想の中身(割安・危ない人気馬・高配当期待など)は送らない(後で決める)。
- 地方は **両方**: A「上限と締切の守りつきで記録して知らせ、手で買う」を先に、C「SPAT4 の画面の自動操作」も作るが既定で動かない。即PAT の中央は phase186(IPATGO)のまま。IPATGO の地方への対応はユーザーが作者に問い合わせる(説明書の場は中央の 10 場だけ)。
- 見張りのタスクは Claude が「送らない状態」で登録してよい。送り始める(秘密の登録・enabled)と試しの送信はユーザー。

## 2. 共通の守り

- **秘密**(webhook の URL・LINE のトークンと userId・SPAT4 の加入者番号・利用者 ID・暗証番号)はユーザーが `cred set`(getpass)で入れ、DPAPI(追加の鍵の文字列は用途ごと)で `data/notify/`・`data/nar_bet/` に置く。config・コード・記録・通知の本文・例外の文に出さない。Claude は値と環境変数の一覧を読まず、本物の送信・ログイン・購入を起こさない。
- 標準の部品だけ(urllib。新しい依存を足さない。uv.lock は v3・v4 の登録に入る)。urllib3・requests の記録は WARNING 以上。例外は型の名前だけ残す。追跡しているファイルに webhook の URL・LINE のトークンの形が無いことをテストで確かめる。
- 既定は送らない・買わない(dry)。予想の経路・凍結の物・launcher・build_site・閲覧のサーバー・`scripts/ipat_buy.py` は変えない。notify と nar_bet は `ipat_buy` の名前を書かない(`tests/test_ipat_buy.py` の検査)。
- 宛先は自分だけ(自分しかいない Discord のサーバー、LINE は自分の userId)。

## 3. 通知(`scripts/notify/`)

- 送り手 `send.py`: `notify(Message)` は例外を外に出さない。Discord は webhook(`allowed_mentions` 無効、音なしは flags 4096、2,000 字で切る、429 は retry_after だけ待ち 2 回まで、404・401 はその送り先を止める)。LINE は Messaging API の push(`X-Line-Retry-Key`、月の通数を数える)。5xx・時間切れは `logs/notify/outbox.jsonl` で 30 秒→2 分→10 分→30 分、24 時間で捨てる。記録 `logs/notify/sent_<日>.jsonl`(鍵・送り先・結果・番号・字数だけ)。
- 重さ(v1.2、11/05 夜にユーザーが 4 段階に決めた。古い 至急・普通・まとめ は critical・warning・info に読み替え): **critical**=今すぐ手を動かす(お金・取り返せない物。急ぎ・音あり・夜も鳴る)、**warning**=今日中に見る(急ぎ・音あり。静かな時間は音なしで送り 06:30 に残っていればもう 1 回)、**info**=知っておけばよい(朝 07:30・夜 22:30 のまとめに 1 行、音なし)、**debug**=記録にだけ残す(送らない。`state.json` の debug と `once --dry` で見える)。本文の先頭に `[CRITICAL]` などの札。直った知らせは info、critical が直った分だけ warning。LINE は critical と朝のまとめ。音ありは 1 日 12 通(critical は数えない)、10 分に 5 件を超えたら束ねる。条件ごとの重さの表は history 6 章。
- 状態 `logs/notify/state.json`: 正常→異常で 1 回、戻ったら「直りました」を 1 回。文は普通の言葉で 4 行以内(処理の名前は `texts.py` の表で直す。表に無い警告は件数だけ)。パス・URL・認証の値・投票の生の行・閲覧のページのリンクを載せない。
- 見張り `watch.py run`(30 秒ごと、自分の lock だけ、pythonw)。`enabled=false` ならすぐ終わる。`once --dry` は本物のファイルを読み、送るはずの文を出すだけ(状態を書かない・**秘密を戻さない**。テストも秘密は差し込みで DPAPI を呼ばない)。読むだけで、DB・launcher の日のログ・購入の lock・止めの印に触らず、外のサイトも見ない。購入の記録は追記だけの JSONL を短く開いて読み、末尾の改行の無い行は次の回へ(書き手の邪魔をしない)。タスク `keiba-notify`(ログオン時と毎時、動いていれば起こさない)。

## 4. 条件 v1

- 運用(5 分ごと): N1 自動運用が止まった(pid のプロセスが無いのを 2 回)・N2 全体の停止の印・N3 地方の通信の不調の印・N4 固定が合わない・N5 発走前の記録の欠け・N6 未コミットで朝の中央の予想が止まる(金・土の夜は至急)・N7 中央の開催日の取得の失敗・N8 C・D の空き(段ごと)・N9 調教の取得が止まった・N10 パドックの夜の取得(止まった理由・自動ログインの失敗の印)・N11 通知そのものの故障。出どころは `logs/live_launcher_status.json` の warnings と各ジョブ、各印のファイル(詳細は history の表)。
- 購入(30 秒ごと、`data/ipat/`・`data/nar_bet/` を読むだけ): P1 買えたか分からない・止めの印(至急、夜も音あり)・P2 結果の無い送信・P3 本番の日の印の変化・P4 受け付けた(使った額と上限を添える)・P5 断った(理由で重さを変える)・P6 1 日の上限の 8 割・P7 lock の残り。M1 地方の手買いの締切 10 分前で未記録(普通)・M2 締切を過ぎて未記録(まとめ)。arm の有効の判定は写しで持ち、`tests/` で phase186 の関数と同じ答えかを確かめる。
- 期日: S1 朝のまとめ(毎日必ず。届くこと自体が見張りの生きている印)・S2 夜のまとめ(件数と使った額だけ、払戻・回収率は書かない)・S3 期日の表 `config/notify_schedule.json`(STATUS 3 章を普通の言葉で)・S4 月の件数を数える日・S5 地方の ◎ の複勝の記録が 2,000 件・S6 パドックの 400 本の晩の翌朝。
- **出さない物**: 前向きの記録の途中の成績と向き(件数と状態だけ)、本命モデルの確かめの途中、的中・払戻・収支・回収率、SPAT4・即PAT の残高。送ってよい項目は許可リストで持ち、外の項目が文に入らないことをテストする。購入の戦略を前向きの登録につなぐときは、その分を件数だけにする。

## 5. 地方の投票(`scripts/nar_bet/`)

- 共通の守り `guard.py`(phase186 と同じ型): 1 点・1 レース・1 日の上限の天井(`config/nar_bet.json`、既定 1,000・3,000・30,000 円)、100 円単位、`data/nar_bet/STOP`、lock、記録 `data/nar_bet/ledger_<日>.jsonl`(送る前に intent を書いて fsync、後に結果)。**同じ鍵(日・場・R・券種・組番)は A・C・買う口を問わず先着の 1 回だけ**。A の intent も C の結果の無い intent も使った額に数える。intent が書けなければ送らない、送った後の記録が書けなければ STOP。締切は買う口ごと: SPAT4 の南関東は発走 60 秒前・他地区 120 秒前、即PAT の地方 120 秒前。券種は単勝・複勝・馬連・ワイド・馬単・3連複・3連単。中央(phase186)と地方の 1 日の天井は別々(合わせるかはユーザーが決める)。
- **A 手で買う** `manual.py`: `plan`(場・R・券種・馬番・金額・買う口、発走時刻は手元の地方の出馬表か `--post`)→ 守りを通して記録 →「【手で買う】」を普通の重さで送る。締切の 5 分前を過ぎたら受けない。`done`・`skip` をユーザーが記録。買い目を作る買い方はまだつながない(R4 の基準と直前オッズの試しの後)。
- **C SPAT4 の自動操作** `spat4.py`(Playwright、ユーザーが起動): 本番は次の全部がそろうときだけ。
  - SPAT4 専用の arm `data/nar_bet/armed_spat4_<日>.json`(ユーザーが作る、その日だけ有効、1 日の上限は天井以下)。中央の `data/ipat/` の arm は読まない。
  - 秘密の登録、STOP なし、守りを全部通る。
  - **verified**: `data/nar_bet/spat4_verified.json` に、ユーザーが対話のコマンド(`spat4.py verify`、確認の文字を打つ)で記録した `config/spat4_selectors.json` の sha256 があり、今の選び方のハッシュと一致する。選び方を直したら門は閉じる。v1 の選び方は仮の値(Claude はログインして画面を確かめられない)。
- 1 回の購入の流れ: ログイン → **照会で同じレースの券が既にあれば止める** → 入力 → **確認の画面から日付・場・R・券種・組番・金額・合計を読み、intent と完全に一致したときだけ押す** → 受付番号を読む。読めなければ照会で探し、見つからなくても送り直さず STOP。画像の認証・二段階の認証・知らない画面・読み違い(一致しない)は止まり、回避しない。入金指示は自動にしない。
- **probe**(ユーザーが起動、自分でログインする窓): 欄の tag・name・id・type とボタンの文言だけを許可リストで記録し、value・本文は残さない。trace・HAR・スクリーンショット・動画は使わない。プロファイルは持ち越さない(毎回まっさらの context)。出力は `data/nar_bet/`(git の外、テストで確かめる)、数字の長い列が無いことをテストする。Claude が読むのはこの出力だけ。
- SPAT4 の 1 日の設定上限額はユーザーが別に決める(二重の歯止め)。
- 規約: SPAT4 は自動投票を名指しで禁じていないが、主催者の判断で予告なく解約されうる(history)。C を本番にする前にユーザーがもう一度判断する。

## 6. ファイル

- 新規: `scripts/notify/{__init__,send,cred,texts,state,ops,bets,schedule,watch}.py`、`scripts/nar_bet/{__init__,guard,manual,spat4,cred}.py`、`config/{notify,notify_schedule,nar_bet,spat4_selectors}.json`、`tests/test_notify_*.py`・`tests/test_nar_bet_*.py`。
- 変更: `.gitignore`(`data/notify/`・`data/nar_bet/`・`logs/notify/`)、`OPERATIONS_LIVE.md`(節を 1 つ)、`STATUS.md`。

## 7. 検証

- 偽の HTTP・偽のページ・tmp の root で: 既定は送らない/買わない、429・404・待ち行列、記録・例外・状態に秘密が出ない、各条件が 1 回だけ・直った知らせ・静かな時間・上限・束ね、守り(上限・不明も数える・締切・同じ鍵・STOP・lock・verified=false で拒む・知らない画面で止まる)、notify が `data/ipat`・`data/nar_bet` に書かない、arm の写しが phase186 と同じ。関係するテストと `test_ipat_buy.py`。
- 加えて: 確認の画面の読み違い(1 項目でもずれたら押さない)、照会に既存の券があれば止める、受付番号が無ければ STOP、verified のハッシュの不一致で拒む、中央の arm で SPAT4 が動かない、probe の出力に value・数字の列が無い、読み手がファイルを開いたままでも書き手が落ちない(fail closed)。
- Claude は pytest と `watch.py once --dry` まで。ユーザーは `cred set` → `send.py test` → enabled、`spat4.py probe` → 選び方を埋めた後に `spat4.py verify`。

## 8. レビュー(reviewer 2 回目、v1.0 に対して。1 回目は history 3 章)

| 指摘 | 対応 |
|---|---|
| C の二重買い・誤った券(確認の画面・照会・受付番号) | 確認の画面と intent の完全一致、押す前の照会、受付番号が無ければ照会→STOP(5 章) |
| probe と Playwright の記録から秘密・口座が漏れる | 許可リストの属性だけ、trace 等なし、プロファイルなし、git の外、数字の列のテスト(5 章) |
| 本番の門を Claude が書き換えられる | verified は選び方の sha256 をユーザーの対話のコマンドで記録、arm は SPAT4 専用(5 章) |
| A・C・口の間の上限の数え方 | A の intent も数える、同じ鍵は口を問わず先着 1 回、中央との合算はユーザーが決める(5 章) |
| 見張りの読みと書き手の競合 | lock を取らない、追記の JSONL、末尾の半端な行は次へ、intent が書けなければ送らない、後の記録の失敗は STOP(3・5 章) |
| 確認: dry で秘密を戻さないか・まとめの残高 | dry とテストは DPAPI を呼ばない(3 章)、残高は出さない(4 章) |

## 9. 変更

| 日 | 変更 |
|---|---|
| 11/05 21:4x | 送り始め(Discord の急ぎ・まとめ、enabled=true)。LINE は未登録 |
| 11/05 夜 | v1.2: 重さを critical・warning・info・debug の 4 段階に(ユーザー「お知らせ: というだけじゃわかんない」→ 表を出して「まあいいんじゃないか」)。条件ごとの重さは history 6 章。送り先の鍵(discord_urgent・discord_digest)は変えない |

## 今の状態(2026-11-06、STATUS から移した)

- 通知(Discord・LINE。v1 は運用・購入・期日だけ、予想の中身・成績は送らない)の見張りはタスク `keiba-notify`(ログオン時と毎時)。11/05 21:4x に送り始めた(Discord の急ぎ・まとめ、enabled=true。LINE は未登録)。重さは critical・warning・info・debug の 4 段階、本文の先頭に札(v1.2、表は history 6 章)。止めるのは enabled を false にしてコミット。
- 地方の手買い `scripts/nar_bet/manual.py`、SPAT4 の自動操作 `scripts/nar_bet/spat4.py` は既定で買わない(probe → 選び方を埋める → verify → cred → arm はユーザー。Claude は起こさない)。
- 期日の表 `config/notify_schedule.json` は 11/06 から STATUS 3 章の正(STATUS には直近 3 つだけ)。直すときはテスト `tests/test_notify_schedule.py`(日付と文だけ・普通の言葉・日付順)。
- 未決: 中央と地方を合わせた 1 日の上限を持つか、IPATGO の作者への地方の対応の問い合わせ(ユーザー)。11/06 の決定: 週次の失敗は通知の条件に足さない。
