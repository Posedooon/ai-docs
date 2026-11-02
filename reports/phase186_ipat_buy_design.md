# phase186 設計: 馬券の自動購入の仕組み(IPATGO、v1、2026-11-02)

元: ユーザーの決定(11/02)「リアルタイムで購入する方法も実装したい」「そのルールは撤廃。普通に実装して」。CLAUDE.md 4 の旧「購入の自動化はしない」を外した。外部(JRA-IPAT)に触れるので reviewer 必須。

## 1. 決定

- **経路**: IPATGO(JRA-VAN データラボのソフト IPATGOX に付属の `ipatgo.exe`、作者 UMAGEN、データラボ会員は無料)。`data` モードで 1 件ずつ送る(書式 `ipatgo.exe data INET-ID 加入者番号 暗証番号 P-ARS番号 投票データ`、戻り値 0 = 正常)。入れるのはユーザー(会員のページから)。場所は環境変数 `IPATGO_EXE`、既定 `C:\umagen\ipatgo\ipatgo.exe`。即PAT の画面の自動操作はしない。
- **投票データ**: `yyyyMMdd,場,R,券種,NORMAL,,組番,金額`(説明書 blog-entry-6)。場は race_id の 5〜6 桁(01 SAPPORO 〜 10 KOKURA)、R は先頭の 0 なし、馬番・枠番は 2 桁、連の順不同の券種は若い順。v1 は NORMAL だけ(単勝・複勝・枠連・馬連・ワイド・馬単・3連複・3連単)。WIN5・フォーメーション等は作らない。
- **認証**: 環境変数 `IPAT_INET_ID`・`IPAT_SUBSCRIBER`・`IPAT_PIN`・`IPAT_PARS`(ユーザーが設定)。値はコード・記録・画面・例外の文に出さない(ipatgo.exe の引数に渡すだけ。subprocess の例外は値を含まない文に替える)。Claude は値を見ない。IPAT にログインする起動(購入・照会)はユーザーが行う。
- **既定は買わない**: その日の `data/ipat/armed_<YYYYMMDD>.json`(`arm` で作る。1 日の上限を書く)があるときだけ本番。無ければ dry-run(送るはずだった行を記録するだけ、ipatgo を呼ばない)。`data/ipat/STOP` があれば何も送らない。
- **上限(送る前にコードで止める)**: `config/ipat.json` に 1 点・1 レース・1 日の上限の天井(既定 1,000・3,000・30,000 円)。1 日の上限は arm の値(天井以下)。使った額は記録から数え、結果が不明の行も使ったとみなす。金額は 100 円単位。JRA の「一節の購入上限額」(Club JRA-Net)をユーザーが別に設定する(二重の歯止め)。
- **送る前の確かめ**: 中央の当日のレースで発走時刻が分かる(`jra_live.post_times`、無ければ `--post` で手で)、締切の前(今 ≤ 発走 − 60 秒 − 2 秒。即PAT の締切は発走 1 分前)、馬番 1〜18・枠番 1〜8、同じ鍵(日・レース・券種・組番・戦略)は 1 日 1 回。
- **送り直さない**: rc ≠ 0・時間切れ(30 秒)は「不明」と記録し、再送しない(二重買いを防ぐ)。確かめは `history`(当日の受付、`receipt.csv`・`result.csv`)と `stat`(当日の購入額・限度額)で、ユーザーが起動する。
- **1 回ずつ**: `data/ipat/ipat.lock` を持って呼ぶ(ipatgo の重複起動は「起動しています」の失敗になる)。続けて送るときは 1 秒あける(説明書)。
- **記録**: `data/ipat/ledger_<YYYYMMDD>.jsonl`(git の外、.gitignore に足す)。送る前に `intent` の行、後に結果の行(dry/live、rc、所要秒、締切までの秒)。IPATGO のログ(`20xxxxxx.log`)は写さない。
- **戦略はまだつながない**: 直前の動きの札(phase185 7 章)は 10〜20 件見てから。つなぐときは `place()` を呼ぶ。launcher・タスクには足さない。

## 2. ファイル

- 新規 `scripts/ipat_buy.py`: `Bet`・`to_line()`・`place(bets, …)`(守りをすべて通す入口)と、コマンド `check`(exe の有無・`version`・環境変数が入っているかの有無・arm・STOP・今日の額)・`arm --date --day-cap`・`disarm`・`buy`(1 件を手で)・`stat`・`history`。`stat`・`history` は値の要約だけ表示。
- 新規 `config/ipat.json`(上限の天井・時間切れ・余裕の秒)、`tests/test_ipat_buy.py`。`.gitignore` に `data/ipat/`。
- 予想の経路(cli.py・凍結の対象)には触らない。

## 3. 検証

- 偽の ipatgo(subprocess の差し替え)で: 説明書の例と同じ行、既定が dry、arm・STOP、上限(不明も数える)、締切、同じ鍵、rc ≠ 0 で再送しない、lock、記録・表示・例外に認証の値が出ない。
- 本物は Claude が起動しない。ユーザーの最初の確かめ: `check` → `stat`(所要秒が出る)→ 朝の早いレースで単勝 100 円を `buy` 1 回 → `history` で受付を確かめる。

## 4. 限界・注意

- JRA は連携の投票の成否と内容を保証しない。締切 10 分前から回線が混む。IPATGO の所要時間は未知(`stat` で測る)。
- IPATGO の使用許諾は「JRA-IPAT 投票連携機能を主な目的とするソフトからの利用」を禁じる。この仕組みは予想の道具の一部で、配らない(私的利用)。
- 投票の内容・額は個人の金の情報。記録は git の外で、ai-docs に送らない。
