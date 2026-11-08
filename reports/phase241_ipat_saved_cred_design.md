# phase241 設計: 手の buy・stat・history を保存済みの認証で(画面の端末で y を 1 回、v1.1、2026-11-08)

元: ユーザー「ログインだるいから自動ログインにしてよ」(11/08)→ 選択「手で買うときの入力」。今は `ipat_buy.py buy|stat|history --ask` が INET-ID・加入者番号・暗証番号・P-ARS 番号の 4 つを毎回尋ねる。保存済みの認証(phase218 の `cred set`、DPAPI の `data/ipat/cred.bin`)は自動の送り手だけが読んでいた。お金と外部(IPAT)への口と認証に触るので reviewer 必須(4 章、v1.1 で反映)。

## 1. 決定

- **口**: `scripts/ipat_auto.py` に `buy`・`stat`・`history` を足す(手で使う。認証は保存済みの物)。`ipat_buy.py` は変えない(`--ask` の口も残す。照会の表示の数行は ipat_auto に写す)。
- **門 1 画面の端末だけ**: 標準入力と標準出力の両方が Windows のコンソール(`GetConsoleMode` が通る)のときだけ動く。NUL・パイプ・ファイル・pythonw・タスクは断り、認証を読まない。`isatty()` だけは使わない(11/08 にこの PC で確かめた: NUL は `isatty()` が True、`GetConsoleMode` は False)。
- **門 2 Claude Code のシェルで断る**(レビュー 3 の網): 環境変数 `CLAUDECODE` があれば断る。11/08 に確かめた: Claude のシェルは `CLAUDECODE=1`(標準入力 NUL・標準出力パイプ)、端末パネルのタブは無し(標準入力・出力ともコンソール)。
- **門 3 y を 1 回**: 何をするかを出し、**尋ねる直前に先打ちの入力を捨て**(`FlushConsoleInputBuffer`、レビュー 3)、`y` のときだけ認証を戻して呼ぶ(EOF・Ctrl+C・y 以外は何もしない)。buy は送る 1 行(`to_line` の形)と今日の印の上限・使った額を出す。stat・history も y を尋ねる。門 1〜3 は事故と自動の起動を防ぐ物で、Claude を止めるのは「起こさない」の決まり(5 章)。
- **buy で印が無い日**: 認証を読まず尋ねず、`place` が dry にする(今までどおり)。strategy は `manual`。守り(上限・締切・同じ鍵 1 日 1 回・不明は送り直さない・lock・記録)は `ipat_buy.place` のまま(phase243 から不明で止めない)。
- **途中で止まった送り**(レビュー 1。phase243 で STOP を書かないように変えた): buy は `place` を `BaseException` で包み、Ctrl+C などで抜けたら、その鍵に `result unknown` を足して投げ直す。尋ねる前に、lock が無いのに今日の本番の intent に result が無い鍵(窓を閉じた・強制終了)があれば、その鍵に `result unknown`(note `orphan`)を足して知らせ、先へ進む(その鍵は送り直さない。旧: STOP を書いて断る)。
- **同じ買い目**(レビュー 2): 尋ねる前に、同じレース・券種・組(戦略は見ない)が、今日の台帳の本番の intent か、計画の生きている行で送り手がまだ送りうる物(台帳で済みでない)にあれば、出して断る。`--again` を付けたときだけ通す。
- **失敗の重なり**(レビュー 4): 本番の照会・購入の答えが 0 でなければ `data/ipat/manual_fail.json`(回数・時刻・命令の名前だけ)に足し、0 なら消す。1 回なら尋ねる前に「前回は失敗」と出し、続けて 2 回なら `cred set` をするまで断る(`cred set` で消す。読めなければ断る側)。
- **値を出さない**: 表示・記録・例外に認証の値を出さない(認証は `place`・`query` の env に渡すだけ)。戻せなければ「cred set を」と出して止める。
- **Claude は起こさない**(今までどおり、phase186 1.1・phase218)。phase218 1 章の「Claude が cred を読む命令を作らない」は、この 3 つ(門 1〜3)に限って改める。

## 2. ファイル

- 変更 `scripts/ipat_auto.py`(`buy`・`stat`・`history`、端末の判定・y・途中の送り・同じ買い目・失敗の数え、`cred set` の文言と失敗の消し)、`tests/test_ipat_auto.py`、`OPERATIONS_LIVE.md` 10 章、`reports/phase218_ipat_auto_design.md` 1 章に 1 行、`STATUS.md`、`reports/README.md`。
- 変えない: `ipat_buy.py`、`config/ipat.json`、送り手の `run`、タスク。

## 3. 検証

- 偽の端末の判定・偽の y・偽の cred・偽の place と query で: 端末でない・`CLAUDECODE` があれば認証を読まない・送らない・照会しない、y 以外(n・空・EOF)は何もしない、尋ねる前に先打ちを捨てる、y で place・query に認証が渡る、印が無い日の buy は認証を読まず尋ねず dry、出力に認証の値が無い、形の違う買い目は尋ねる前に断る。
- 途中: 偽の place が intent の後に KeyboardInterrupt → STOP があり例外が上がる。intent だけ残った鍵 → result unknown と STOP を足して断る。同じ組が台帳の intent・済みでない計画の行にあれば断り、`--again` で通る、済み(断られた)計画の行は妨げない。失敗: rc ≠ 0 で 1 → 注意、2 → 断る、0 と `cred set` で消える。
- 実の NUL・パイプ・文字列の流れで端末の判定が False(この PC で)。pytest の下の `main(["stat"])` が断り、DPAPI を呼ばない。
- 本物の IPATGO は Claude が起動しない。最初の 1 回はユーザーが `stat` で確かめる。

## 4. レビュー(reviewer、11/08。要約に対して)

| 指摘 | 対応 |
|---|---|
| 1 送る途中で Ctrl+C・窓を閉じると intent だけ残り、STOP も result も無い(call は Exception だけ捕まえる) | buy は place を BaseException で包んで STOP を書いて投げ直す。尋ねる前に、lock が無いのに intent だけの鍵があれば result unknown と STOP を足して断る |
| 2 鍵に戦略が入るので、手(manual)と計画(auto・up_axis)の同じ組を二重に買える | 同じレース・券種・組が台帳の本番の intent か、済みでない計画の行にあれば断る。`--again` のときだけ通す |
| 3 先打ちの y が素通り。Start-Process と SendKeys なら Claude も門 1 を通って y を打てる | 尋ねる直前に FlushConsoleInputBuffer。`CLAUDECODE` があれば断る網(端末パネルには付かないと確かめた)。「Claude は y を打てない」を理由にしない(5 章) |
| 4 古い認証だと y のたびに失敗のログインが重なり、IPAT が使えなくなりうる | rc ≠ 0 を数え、1 回で注意、続けて 2 回で cred set まで断る。何回で止まるか・rc で認証の失敗を見分けられるかは未確認 |

## 5. 限界

- 同じユーザーのどのプロセスも DPAPI を戻せる(phase218 と同じ)。門 1〜3 は事故と自動の起動を防ぐ物。Claude のシェルから窓のある端末を開いてキーを送る道(Start-Process と SendKeys)は門を通りうるので、Claude を止めるのは「起こさない」の決まり。
- y は慣れで押しうる。buy は毎回 1 行と印の上限・使った額を出し、先打ちは捨てる。
- IPAT が認証の誤りを何回で止めるか、IPATGO の rc で認証の失敗を見分けられるかは確かめていない。
- `cred set` は暗証番号だけを 2 回尋ねる。他の 3 つの打ち間違いは、本番の最初の照会・購入まで分からない(11/08 に起きた疑い)。
- 地方の SPAT4 の `verify`(phase212)も `isatty()` で端末を見ている。NUL でも通るが、`VERIFY` を打つ入力が NUL では EOF になるので記録はされない(今回は変えない)。

## 今の状態(2026-11-08)

- v1 → reviewer 4 件 → v1.1 → 11/08 実装(`ipat_auto.py` の buy・stat・history、テスト 11 本、ipat の 3 ファイルで 52 本通過)。11/08 に端末パネルで確かめた: 目印なし・標準入力と出力ともコンソール(門 1・2 を通る)。Claude のシェルは目印あり・NUL とパイプ(両方で断る)。
- 本物の IPAT の照会・購入は Claude は起こしていない。最初の 1 回はユーザーが端末で `stat` を打って確かめる。
- 11/08 15:1x の最初の本番: 保存した認証の `stat` と `buy`(東京12R ワイド 5-7)がどちらも答え 1。buy は unknown → STOP、続けて 2 回で 3 回目を断った(守りは設計どおり)。同じ日 14:47〜48 に打った認証の buy 2 件は答え 0。値を IPATGO に渡す道は両方 `Secrets(env)` の同じ順の引数なので、保存した値の誤りの疑い。次はユーザー: `cred set` で打ち直し → `history` で 5-7 を確かめて STOP を消す。
- 11/08 18:05 にユーザーが `cred set` で打ち直した後、`history` は答え 0(2.05 秒)。東京12R ワイド 5-7 は履歴に無く、買えていない。STOP を消すのはユーザー。
