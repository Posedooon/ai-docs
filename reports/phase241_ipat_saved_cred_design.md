# phase241 設計: 手の buy・stat・history を保存済みの認証で(画面の端末で y を 1 回、v1、2026-11-08)

元: ユーザー「ログインだるいから自動ログインにしてよ」(11/08)→ 選択「手で買うときの入力」。今は `ipat_buy.py buy|stat|history --ask` が INET-ID・加入者番号・暗証番号・P-ARS 番号の 4 つを毎回尋ねる。保存済みの認証(phase218 の `cred set`、DPAPI の `data/ipat/cred.bin`)は自動の送り手だけが読んでいた。お金と外部(IPAT)への口と認証に触るので reviewer 必須。

## 1. 決定

- **口**: `scripts/ipat_auto.py` に `buy`・`stat`・`history` を足す(手で使う。認証は保存済みの物)。`ipat_buy.py` は変えない(`--ask` の口も残す。照会の表示の数行は ipat_auto に写す)。
- **画面の端末だけ**: 標準入力と標準出力の両方が Windows のコンソール(`GetConsoleMode` が通る)のときだけ動く。NUL・パイプ・ファイル・pythonw・タスク・Claude のシェルは断り、認証を読まない。`isatty()` だけは使わない(11/08 にこの PC で確かめた: NUL は `isatty()` が True、`GetConsoleMode` は False。Claude のシェルの標準入力は NUL)。
- **y を 1 回**: 何をするかを出してから `y` を尋ね、`y` のときだけ認証を戻して呼ぶ(EOF・Ctrl+C・y 以外は何もしない)。buy は送る 1 行(`to_line` の形)と今日の印の上限・使った額を出す。stat・history も y を尋ねる(Claude が端末に命令を始められても y は打てないので、IPAT にログインできない)。
- **buy で印が無い日**: 認証を読まず尋ねず、`place` が dry にする(今までどおり)。strategy は `manual`。守り(上限・締切・同じ鍵 1 日 1 回・不明で STOP・lock・記録)は `ipat_buy.place` のまま。
- **値を出さない**: 表示・記録・例外に認証の値を出さない(今の守り。認証は `place`・`query` の env に渡すだけ)。戻せなければ「cred set を」と出して止める。
- **Claude は起こさない**(今までどおり、phase186 1.1・phase218)。phase218 1 章の「Claude が cred を読む命令を作らない」は、この 3 つ(画面の端末と y の 2 つの門)に限って改める。

## 2. ファイル

- 変更 `scripts/ipat_auto.py`(`buy`・`stat`・`history`、`console`・`confirm`、`cred set` の文言)、`tests/test_ipat_auto.py`、`OPERATIONS_LIVE.md` 10 章、`reports/phase218_ipat_auto_design.md` 1 章に 1 行、`STATUS.md`、`reports/README.md`。
- 変えない: `ipat_buy.py`、`config/ipat.json`、送り手の `run`、タスク。

## 3. 検証

- 偽の端末の判定・偽の y・偽の cred・偽の place と query で: 端末でなければ認証を読まない・送らない・照会しない、y 以外(n・空・EOF)は送らない・照会しない、y で place・query に認証が渡る、印が無い日の buy は認証を読まず尋ねず dry、出力に認証の値が無い、形の違う買い目は尋ねる前に断る。
- 実の NUL・パイプ・文字列の流れで端末の判定が False(この PC で)。pytest の下の `main(["stat"])` が断り、DPAPI を呼ばない。
- 本物の IPATGO は Claude が起動しない。最初の 1 回はユーザーが `stat` で確かめる。

## 4. レビュー(reviewer、11/08。要約に対して)

| 指摘 | 対応 |
|---|---|
| (記録) | |

## 5. 限界

- 同じユーザーのどのプロセスも DPAPI を戻せる(phase218 と同じ)。門は「画面の端末」「y」「Claude が起こさない」の 3 つ。画面を操作できる道具(リモートデスクトップ・画面の自動操作)なら y を打てる。
- y は慣れで押しうる。buy は毎回 1 行と印の上限・使った額を出す。
- 地方の SPAT4 の `verify`(phase212)も `isatty()` で端末を見ている。NUL でも通るが、`VERIFY` を打つ入力が NUL では EOF になるので記録はされない(今回は変えない)。

## 今の状態(2026-11-08)

- 設計を書いた。reviewer と実装はこれから。
