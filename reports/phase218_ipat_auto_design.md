# phase218 設計: 中央の自動投票の土台(計画のファイル → 守り → IPATGO、v1、2026-11-06)

元: ユーザー「自動投票のしくみでも整備するか」(11/05 深夜)。決め(11/06): **中央(IPATGO)から**、**土台だけ**(何を買うかは後で決める)、**別のタスクで当日だけ動く**、**1 点 100 円・1 日 1,000 円**から。お金と外部(IPAT)に触るので reviewer 必須。phase186(`scripts/ipat_buy.py`)の守りは変えず、その上に「計画を置けば締切の前に送る」経路を足す。

## 1. 決定

- **計画のファイル** `data/ipat/plan_<YYYYMMDD>.jsonl`(git の外、追記だけ)。行は `{"id","at","race_id","bet_type","numbers":[…],"amount","strategy","post"?}`、取り消しは `{"kind":"drop","id"}` の行。入れるのは `scripts/ipat_auto.py add --date --race --type --num --amount [--strategy auto] [--post HH:MM]`(`ipat_buy.to_line` で形を確かめ、`auto.bet_max` を超える額と、**同じ買い目(鍵 = 日・レース・券種・組番・戦略)の重複**は受けない。2 口なら額を 200 に)。`list`・`drop --id`。後で予想の経路から書く場合も**このファイルに書くだけ**(送る側は変えない)。
- **印と計画の結びつき**(レビュー 1): 印は `ipat_auto.py arm --date --day-cap`(ユーザー)で作り、`date`・`day_cap`・`at` に加えて**その時点の計画のハッシュ(sha256)と行数**を書く(`ipat_buy.armed_cap` は余分な欄を無視するので phase186 の守りはそのまま)。`run` は印にある行数までの行のハッシュが合うときだけ本番で送り、**印の後に足した行は送らず**(`refused: after_arm`)、取り消し(drop)は印の後でも受ける。ハッシュが合わない(印より前の行が書き換わった)ときは全部 `refused: plan_changed` で止め、知らせる。`ipat_buy.py arm` で作った印(ハッシュ無し)なら、行の `at` が印の `at` より後の物を送らない。
- **送り手** `scripts/ipat_auto.py run [--date] [--dry]`(当日の計画を読み、各行を **発走 − `auto.send_before_sec`(既定 300 秒)** になったら `ipat_buy.place([bet])` で 1 件ずつ送る)。送る窓は `[発走 − send_before_sec, 発走 − send_before_sec + auto.late_sec(既定 120 秒)]`。窓を過ぎた行(PC のスリープ・起き直し)は**送らない**(`refused: too_late_for_auto`。安全側。レビューの確認事項)。発走は `jra_live.post_times`(無ければ行の `post`)。両方あって食い違えば送らない(`refused: post_conflict`)、発走が当日の 09:00〜18:30 の外なら送らない(`refused: post_out_of_range`)。発走が分からない行は待ち、`auto.end_time`(既定 17:30)を過ぎたら `not_sent:no_post_time` を記録して終わる。20 秒ごとに回り、計画が全部済むか end_time で終わる。`data/ipat/STOP` が出たら止まる。自分の lock `data/ipat/auto.lock`(二重に動かない。`place()` の `ipat.lock` とは別)。計画が無い日はすぐ終わる。済んだ行の判定は run の状態でなく**台帳**(`intent`・`refused` の行の鍵)から毎回引き直す(送った直後に落ちて起き直しても 2 回送らない。`place()` の同じ鍵 1 日 1 回も効く)。
- **守りは phase186 のまま**: arm が無い日は dry(送るはずの行を記録するだけ)、STOP・上限(天井 1,000/3,000/30,000、1 日は arm の値)・締切(発走 1 分前 − 2 秒)・同じ鍵 1 日 1 回・不明は送り直さない(phase243 から止めない)・lock・記録は `place()` の中。足す守り: `config/ipat.json` に `auto: {bet_max: 100, send_before_sec: 300, late_sec: 120, poll_sec: 20, end_time: "17:30"}`。`run` は `auto.bet_max` を超える行を送らない(`refused: over_auto_bet_cap`)。1 日 1,000 円は arm で**毎日ユーザーが**作る(前日の夜でもよい。印の変化は phase212 の P3 が知らせる)。
- **認証**: 無人で動くので環境変数は使わず、`scripts/ipat_auto.py cred set`(getpass)で DPAPI(`data/ipat/cred.bin`、用途の文字列 `keiba-ai phase218 ipat`)に置く。`run` は arm がある日だけ戻し、`place(env={**os.environ, **値})` に渡す(プロセスの環境には出さない。`call()` が ipatgo の引数にするだけ)。記録・表示・例外・状態のファイルに値を出さない。`cred status`(有無だけ)・`cred clear`。Claude は `cred set`・本物の `run`・`buy` を起こさない(phase186 1.1 と同じ)。`run` の最外側の例外は型の名前だけを `data/ipat/auto.log` に残す(env・引数・例外の文は書かない)。知っている限界(レビュー 3): IPATGO の口は引数だけなので、ipatgo.exe が動いている数秒はプロセスの一覧から引数が見える(phase186 と同じ。この PC は 1 人で使う)。DPAPI は同じユーザーのどのプロセスでも戻せるので、「Claude が `cred` を読む命令を作らない・起こさない」(11/08 phase241 で、画面の端末で y を打つ手の buy・stat・history に限って作った。起こさないのは同じ)が守り(phase201・212 と同じ)。
- **状態のファイル** `data/ipat/auto_<YYYYMMDD>.json`(`run` が回ごとに置き換え): `{"at","plan","armed","sent","dry","refused","pending","no_post","done"}`。件数だけ(組番・額・受付番号は書かない)。
- **通知**(phase212 の `notify/bets.py` に P8 を足す。中央だけ): ① 09:30 を過ぎて計画があるのに印が無い → warning(1 日 1 回)。② 10:00 を過ぎて発走が分からない行がある → warning(1 日 1 回)。③ 計画が残っているのに状態のファイルが 5 分以上更新されない(送り手が落ちた)→ warning(状態の条件、戻れば info)。④ 印の後に足した行・計画の書き換え・送る窓を過ぎた行(`after_arm`・`plan_changed`・`too_late_for_auto`・`post_conflict`・`post_out_of_range`)は台帳の `refused` に残るので P5 が知らせる(理由の言葉を `REASON_WORDS` に足す。`plan_changed` は critical)。受け付け・断り・不明・STOP は今の P1〜P7 がそのまま知らせる(`strategy` は本文に出さない)。
- **タスク** `keiba-ipat-auto`: 毎日 08:45 とログオン時、`.venv\Scripts\pythonw.exe scripts\ipat_auto.py run`、作業フォルダは本体、動いていれば起こさない。既定(計画なし・arm なし)は何もしないので Claude が登録してよい(ユーザーに確認)。launcher・予想の経路・閲覧のサーバーには足さない。
- **最初の本番の順**(ユーザー): `ipat_buy.py check` → `stat --ask` → 朝の早いレースで `buy` の単勝 100 円を 1 回 → `history` で受付 → `cred set` → 計画を 1〜2 件入れて **arm なし**で 1 日(dry の記録と時刻を見る)→ 次の開催日に `arm --day-cap 1000` で本番。IPATGO の使用許諾の解釈(phase186 4 章)は本番の前にユーザーが判断。
- **テストの守りの更新**: `tests/test_ipat_buy.py` の「`ipat_buy` を呼べる物が無い」は `ipat_auto.py` だけ許す(launcher・site・src・notify は引き続き不可)。`ipat_auto` を import する物も `ipat_auto.py` とテストの外に無いことを同じテストで確かめる。

## 2. ファイル

- 新規 `scripts/ipat_auto.py`(add・list・drop・run・cred)、`tests/test_ipat_auto.py`。
- 変更 `config/ipat.json`(`auto`)、`scripts/notify/bets.py`(P8)・`scripts/notify/texts.py`(許可の言葉があれば)、`tests/test_ipat_buy.py`(許可リスト)、`tests/test_notify_bets.py`(P8)、`OPERATIONS_LIVE.md`(phase186 の節に追記)、`STATUS.md`。
- `ipat_buy.py` は変えない。

## 3. 検証

- 偽の `place`・偽の時計・tmp の置き場で: 発走 − 300 秒で 1 件ずつ渡す、早すぎる行は渡さない、窓(+120 秒)を過ぎた行は `too_late_for_auto`、発走が分からない行は待って end_time で `no_post_time`、行の post と記録の食い違い・範囲外は送らない、drop の行は送らない、印の後の行は `after_arm`・ハッシュ違いは `plan_changed`、`auto.bet_max` 超えは断る、`add` が同じ買い目を断る、STOP で止まる、lock で二重に動かない、送った直後に落ちて起き直しても 2 回渡さない(台帳から引き直す)、arm が無ければ `env` に認証を混ぜない(cred を読まない)、状態のファイル・ログ・台帳に組番(状態)・認証の値が無い、`add` が `to_line` の形と額を確かめる。
- 本物の `place` を dry(arm なし)で通す 1 本: 台帳に `intent`(live false)と `result dry` が並ぶ。
- P8 のテスト、`test_ipat_buy.py` の許可リスト、`watch.py once --dry`。Claude は本物の IPATGO を起動しない。

## 4. レビュー(reviewer、11/06。要約に対して)

| 指摘 | 対応 |
|---|---|
| 1 計画に誰でも追記でき、印がある日はそのまま送られる | 印に計画のハッシュと行数を書き、印の後の行は送らない(`after_arm`)、書き換えは `plan_changed` で止める。drop は受ける |
| 2 発走時刻の取り違えが送り時刻と締切の両方に効く | 行の post と記録の食い違い・当日 09:00〜18:30 の外は送らない。記録は日ごとのファイルなので前日の値は混ざらない |
| 3 認証が引数・ログから漏れる | 引数は IPATGO の唯一の口(限界として明記)。最外側の例外は型だけ、記録・状態・ログに値が無いことをテストで固定 |
| 4 重複の鍵が不明・起き直しの二重送信 | 鍵 = 日・レース・券種・組番・戦略。`add` で重複を断る。済みは台帳から引き直す。起き直しのテストを足す |
| 確認: 遅れて起きたとき送るか | 送らない(窓は送り時刻から 120 秒) |

## 5. 限界

- 送る時刻は発走の 5 分前で固定(オッズの最終は見ない。土台なので)。締切 10 分前から回線が混む(phase186 4 章)ので、送り直しはしない(不明はその買い目だけ送らない。phase243 から止めない)。
- 発走時刻は朝の launcher の出馬表の取得に頼る。launcher が止まっている日は行の `post` で手で入れるか、送られない(P8 ②で知る)。
- 何を買うかはこの phase では決めない。予想の経路から計画を書く段は、R4(お金の判断の基準)を通してから別の phase で。

## 6. v1.1(2026-11-08): 印を作り直したら、前の印のせいで断った行を送れるようにする

- 元: 11/08 に phase239 の係が印(13:28)の後に計画を書き直し、送り手が 14:01 の回で 27 行を `after_arm` で断った。ユーザーが 14:15 に印を作り直しても、`_done_keys` が断った鍵を「済み」に数える(起き直しの二重送信の守り)ので送られない。ユーザー「設計して」。
- **決定**: `_done_keys(day, live, arm_at)` で、断りの理由が **`after_arm` か `plan_changed`**(どちらも「その時の印と計画が合わない」という断りで、買い目そのものの問題ではない)で、かつ **断った時刻 `at` が今の印の `at` より前**の行は済みに数えない。印を作り直す(`arm` は上書き)のは「今の計画を受け入れる」というユーザーの明示の行為なので、その後の回で普通に印との結びつき(行数・ハッシュ)と時刻の守りを通せば送る。他の理由(`too_late_for_auto`・`post_conflict`・`post_out_of_range`・`over_auto_bet_cap`・`no_post_time`・place の断り)は今までどおり最終。`intent` の行はこれまでどおり最終(送った物は送らない)。
- 変わらない物: 断りの行は消さない(台帳は追記だけ)。印が無い・印より後の断りは済みのまま。`ipat_buy.py arm` のハッシュ無しの印も `at` で同じに扱う。`place()` の「同じ鍵 1 日 1 回」は intent の行で数えるので影響しない。
- 変更: `scripts/ipat_auto.py` の `_done_keys`(引数 `arm_at` を足す。`once` が印の `at` を渡す)。`tests/test_ipat_auto.py` に 2 本: 印の後の行 → after_arm → 印を作り直す → 次の回で送る(台帳に refused と intent が並ぶ)、印を作り直さなければ送らない・他の理由(too_late)は印を作り直しても送らない。
- 限界: 印を作り直すと、その時点の計画の行は全部「受け入れた」ことになる(前の印で意図して外した行も含む)。作り直す前に `ipat_auto.py list` で計画を見るのはユーザーの手順(OPERATIONS 10 章に 1 行)。

| 指摘(reviewer、11/08) | 対応 |
|---|---|
| 1 once の arm_at はハッシュ無しの印のときだけ入るので、arm() の印(今日の事故の形)では直しが効かない | 印の at を印の種類に関係なく読んで渡す。テストは arm() の印で書く |
| 2 断りの at・印の at が読めない・tz なしだと比べるところで例外になり、送る前に落ちてその日が全部止まる | 読めない・比べられない行は済みのまま(今までどおり)に倒す。壊れた at の行のテストを足す |
| 3 印の前に送った行(intent)が、印を作り直しても送り直されないことのテストが無い | 「intent がある鍵 → 印を作り直す → 送らない」を 1 本足す(11/14 の実装では偽の place で書いた。偽も本物と同じ形の intent を台帳に書く) |
| 4 once が時刻を決めた後に印が作り直されると、断りの at が新しい印より前になり、毎回断り直して台帳が増える | 断りの行にその時に読んだ印の at(`arm_at_seen`)を書き、今の印の at と違うときだけ済みから外す(時刻の前後で比べない) |
| 確認: plan_changed の後に作り直すと、同じレースで前に送った鍵と新しい鍵の両方が送られうる(歯止めは race_max だけ) | 11/14 ユーザー「進める」で限界として受け入れた(歯止めは race_max)。`list` にレースごとの送り済みを出す案は未着手 |

- 11/08 14:30 に一度止めた(自動モードの判定が「守りを弱める変更」として止め、元に戻した)。**11/14 夜にユーザー「進める」で実装**(確認の 1 点 = 同じレースで前の鍵と新しい鍵の両方が送られうる、は限界として受け入れ。歯止めは race_max)。
- 形: 断りの行に `arm_at_seen`(その回に読んだ印の at の文字列)を書く。`_done_keys(day, live, arm_seen)` は、理由が after_arm・plan_changed で、行の `arm_at_seen` と今の印の at がどちらも文字列で違うときだけ済みから外す(時刻は解かずに文字列で比べる。欠け・型違いは済みのまま)。`once` の時刻の規則(ハッシュ無しの印の `arm_at`)は変えず、印の at は別の変数で印の種類に関係なく読む。`same_bets`(手の buy の重なりの守り)も同じ規則で今の印を見る。
- テスト 5 本(`tests/test_ipat_auto.py`): ① 印の後の行 → after_arm → 印を作り直す → same_bets が「計画にある」を出し、次の回で送る ② 作り直さなければ次の回も送らず断りの行も増えない ③ too_late_for_auto は作り直しても送らない ④ intent のある鍵は作り直しても送り直さない ⑤ `arm_at_seen` の無い古い行・型違いの行は済みのまま(例外なし)。

## 今の状態(2026-11-06、STATUS から移した。phase186・187・218)

- 既定は買わない。IPATGOX は入っていて `version` が通る(11/05)。本物の 1 回(`stat --ask` → 単勝 100 円の `buy`)はまだ。phase187(直接通信)は 11/03 に中止(IPATGO に絞る)。IPATGO は Ver6.00(それより前は 2027-01 から動かない)。地方への対応は IPATGO の説明に無い。
- phase218: 計画 `scripts/ipat_auto.py add` → 印 `ipat_auto.py arm`(計画と結びつく、1 日 1,000 円)→ タスク `keiba-ipat-auto` の `run` が発走 5 分前に `ipat_buy.place()` で送る(窓 2 分、過ぎたら送らない)。認証は `ipat_auto.py cred set`(DPAPI)。何を買うかは決めていない(予想からの計画は R4 の後に別 phase)。使い方は OPERATIONS_LIVE 10 章。
- ユーザーの順: 手の buy 1 回 → cred set → 印なしで 1 日 → arm。Claude は cred set・arm・本物の run を起こさない。タスクはまだ 1 回も動いていない(11/06)。
- **11/07 本物の 1 回 済み**: ユーザーが `arm --day-cap 100` → `buy`(東京 6R 単勝 100 円、11:25、rc 0、1.3 秒)→ IPAT の画面で受付を確認 → `disarm`。`cred set` も済み(cred.bin)。タスクは 08:45 から毎時走り、計画が無い回はすぐ終わる(auto_<日>.json に plan 0・done)。11/08 の印(11/03 の `ipat_buy.py arm`、上限 100、ハッシュ無し)が残っているので、11/08 を本番にするなら計画を足した後に `ipat_auto.py arm` で作り直す。残り: 印なしの dry の 1 日 → 次の開催日に `arm --day-cap 1000`。
