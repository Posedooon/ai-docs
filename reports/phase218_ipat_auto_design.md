# phase218 設計: 中央の自動投票の土台(計画のファイル → 守り → IPATGO、v1、2026-11-06)

元: ユーザー「自動投票のしくみでも整備するか」(11/05 深夜)。決め(11/06): **中央(IPATGO)から**、**土台だけ**(何を買うかは後で決める)、**別のタスクで当日だけ動く**、**1 点 100 円・1 日 1,000 円**から。お金と外部(IPAT)に触るので reviewer 必須。phase186(`scripts/ipat_buy.py`)の守りは変えず、その上に「計画を置けば締切の前に送る」経路を足す。

## 1. 決定

- **計画のファイル** `data/ipat/plan_<YYYYMMDD>.jsonl`(git の外、追記だけ)。行は `{"id","at","race_id","bet_type","numbers":[…],"amount","strategy","post"?}`、取り消しは `{"kind":"drop","id"}` の行。入れるのは `scripts/ipat_auto.py add --date --race --type --num --amount [--strategy auto] [--post HH:MM]`(`ipat_buy.to_line` で形を確かめ、`auto.bet_max` を超える額は受けない)。`list`・`drop --id`。後で予想の経路から書く場合も**このファイルに書くだけ**(送る側は変えない)。
- **送り手** `scripts/ipat_auto.py run [--date] [--dry]`(当日の計画を読み、各行を **発走 − `auto.send_before_sec`(既定 300 秒)** になったら `ipat_buy.place([bet])` で 1 件ずつ送る)。発走は `jra_live.post_times`(無ければ行の `post`)。発走が分からない行は待ち、`auto.end_time`(既定 17:30)を過ぎたら `not_sent:no_post_time` を記録して終わる。20 秒ごとに回り、計画が全部済むか end_time で終わる。`data/ipat/STOP` が出たら止まる。自分の lock `data/ipat/auto.lock`(二重に動かない。`place()` の `ipat.lock` とは別)。計画が無い日はすぐ終わる。
- **守りは phase186 のまま**: arm が無い日は dry(送るはずの行を記録するだけ)、STOP・上限(天井 1,000/3,000/30,000、1 日は arm の値)・締切(発走 1 分前 − 2 秒)・同じ鍵 1 日 1 回・不明 1 件で STOP・lock・記録は `place()` の中。足す守り: `config/ipat.json` に `auto: {bet_max: 100, send_before_sec: 300, poll_sec: 20, end_time: "17:30"}`。`run` は `auto.bet_max` を超える行を送らない(`refused: over_auto_bet_cap`)。1 日 1,000 円は arm(`ipat_buy.py arm --date … --day-cap 1000`)で**毎日ユーザーが**作る(前日の夜でもよい。印の変化は phase212 の P3 が知らせる)。
- **認証**: 無人で動くので環境変数は使わず、`scripts/ipat_auto.py cred set`(getpass)で DPAPI(`data/ipat/cred.bin`、用途の文字列 `keiba-ai phase218 ipat`)に置く。`run` は arm がある日だけ戻し、`place(env={**os.environ, **値})` に渡す(プロセスの環境には出さない。`call()` が ipatgo の引数にするだけ)。記録・表示・例外・状態のファイルに値を出さない。`cred status`(有無だけ)・`cred clear`。Claude は `cred set`・本物の `run`・`buy` を起こさない(phase186 1.1 と同じ)。
- **状態のファイル** `data/ipat/auto_<YYYYMMDD>.json`(`run` が回ごとに置き換え): `{"at","plan","armed","sent","dry","refused","pending","no_post","done"}`。件数だけ(組番・額・受付番号は書かない)。
- **通知**(phase212 の `notify/bets.py` に P8 を足す。中央だけ): ① 09:30 を過ぎて計画があるのに印が無い → warning(1 日 1 回)。② 10:00 を過ぎて発走が分からない行がある → warning(1 日 1 回)。③ 計画が残っているのに状態のファイルが 5 分以上更新されない(送り手が落ちた)→ warning(状態の条件、戻れば info)。受け付け・断り・不明・STOP は今の P1〜P7 がそのまま知らせる(`strategy` は本文に出さない)。
- **タスク** `keiba-ipat-auto`: 毎日 08:45 とログオン時、`.venv\Scripts\pythonw.exe scripts\ipat_auto.py run`、作業フォルダは本体、動いていれば起こさない。既定(計画なし・arm なし)は何もしないので Claude が登録してよい(ユーザーに確認)。launcher・予想の経路・閲覧のサーバーには足さない。
- **最初の本番の順**(ユーザー): `ipat_buy.py check` → `stat --ask` → 朝の早いレースで `buy` の単勝 100 円を 1 回 → `history` で受付 → `cred set` → 計画を 1〜2 件入れて **arm なし**で 1 日(dry の記録と時刻を見る)→ 次の開催日に `arm --day-cap 1000` で本番。IPATGO の使用許諾の解釈(phase186 4 章)は本番の前にユーザーが判断。
- **テストの守りの更新**: `tests/test_ipat_buy.py` の「`ipat_buy` を呼べる物が無い」は `ipat_auto.py` だけ許す(launcher・site・src・notify は引き続き不可)。`ipat_auto` を import する物も `ipat_auto.py` とテストの外に無いことを同じテストで確かめる。

## 2. ファイル

- 新規 `scripts/ipat_auto.py`(add・list・drop・run・cred)、`tests/test_ipat_auto.py`。
- 変更 `config/ipat.json`(`auto`)、`scripts/notify/bets.py`(P8)・`scripts/notify/texts.py`(許可の言葉があれば)、`tests/test_ipat_buy.py`(許可リスト)、`tests/test_notify_bets.py`(P8)、`OPERATIONS_LIVE.md`(phase186 の節に追記)、`STATUS.md`。
- `ipat_buy.py` は変えない。

## 3. 検証

- 偽の `place`・偽の時計・tmp の置き場で: 発走 − 300 秒で 1 件ずつ渡す、早すぎる行は渡さない、発走が分からない行は待って end_time で `no_post_time`、drop の行は送らない、`auto.bet_max` 超えは断る、STOP で止まる、lock で二重に動かない、arm が無ければ `env` に認証を混ぜない(cred を読まない)、状態のファイルに組番・額・認証が無い、`add` が `to_line` の形と額を確かめる。
- 本物の `place` を dry(arm なし)で通す 1 本: 台帳に `intent`(live false)と `result dry` が並ぶ。
- P8 のテスト、`test_ipat_buy.py` の許可リスト、`watch.py once --dry`。Claude は本物の IPATGO を起動しない。

## 4. 限界

- 送る時刻は発走の 5 分前で固定(オッズの最終は見ない。土台なので)。締切 10 分前から回線が混む(phase186 4 章)ので、送り直しはしない(不明は STOP)。
- 発走時刻は朝の launcher の出馬表の取得に頼る。launcher が止まっている日は行の `post` で手で入れるか、送られない(P8 ②で知る)。
- 何を買うかはこの phase では決めない。予想の経路から計画を書く段は、R4(お金の判断の基準)を通してから別の phase で。
