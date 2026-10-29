# phase154 の経緯(読みのボタン)

- 2026-10-29 午前: 設計 v1(`phase154_reads_button_design.md`)。reviewer は省いた(DB の構造・凍結・台帳・外部アクセスの方針に触らない)。
- 2026-10-29 昼: ユーザーの許可「両方許可」(実装と閲覧サーバーの再起動。phase153 の優先度の確定と同じ返事)。同日に実装した。

## 実装

| ファイル | 中身 |
|---|---|
| `src/keiba_ai/user_reads.py`(新規) | 検査(決まった語だけ・馬番 1〜18・余計な項目は捨てる)、追記と読み、判定(`race_facts`・`judge`)、集計(`summarize`) |
| `scripts/site_server.py` | `/api/reads` の GET・POST。守り・本文の上限・数える枠は /api/bets と共通。置き場所を渡さなければ bets の隣(テストが本物に書かない) |
| `scripts/bets_settle.py` | `run_reads`(毎時の精算の中。失敗しても馬券の精算は残す)→ `data/reads/settled.json`。記録が無ければ何も書かない |
| `scripts/site_reads.py`(新規) | 読みのカード(結果の取り込みの後は出さない)と、mybets の「読みの答え合わせ」の節(`#reads`) |
| `scripts/build_site.py`・`site_nar.py`・`site_bets.py` | カードを購入の記録の下に。読みの JS はカードのあるページだけ。mybets に節 |
| `src/keiba_ai/user_bets.py` | `parse_time`(ISO と "YYYY-MM-DD HH:MM"。ISO で読めなければ先頭 16 文字)。7 章の直し |

## 実装で決めた細部

- 前残りの差がちょうど 0(3 頭立てなど)は判定なし。1 番人気の 3着内の見込みも確定の単勝からの Harville(λ = 1)。
- 結果の確定の前は「結果待ち」、発走後の行は中央・地方ごとの件数だけを出す。
- 購入の記録の既存の中央の行(post_time が空)は追記だけの記録なので直さない。次の記録から入る。

## 検証(2026-10-29)

- テスト: 新規 `test_user_reads.py`・`test_phase154_reads_api.py` と既存の test_user_bets・test_phase149_bets_security・test_results_rules・test_phase63_site_polish で 117 件通過。全体 1,720 件通過(96 秒)。
- 前残りの値が `horse_aptitude.finish_race` と同じになることをテストで確かめた。
- 本物のデータで作業用のフォルダにサイトを作った(本番の viz/site は触らない): 地方の結果待ちの 54 レースにカード(購入の記録のフォームと同じ 54)。中央は発走前のレースが無く 0。
- 別のポート(8799)の一時のサーバーで、ブラウザから記録 → 開き直して読みが戻る → 発走後のレースでは late と注意の文、を確かめた。記録は作業用のフォルダだけ(本物の data/reads は作られていない)。
- 本物の DB(読み取りだけ)で答え合わせを通した: 結果待ち 1・発走後 1。確定済みの地方の 3 レースで判定の部品が筋の通る値を返した。

## 有効にした手順(2026-10-29、ユーザーの許可「両方許可」)

- 454ec1c のコミットの後、11:32 に古い閲覧サーバー(pid 30552 とその親の 28788)を止め、タスクから起きた live_launcher(pid 27360)がすぐ起こし直した(pid 33924。phase148・149 と同じ手順)。launcher 自身は起動し直していない。
- 新しいサーバーで GET `/api/reads?rid=…` が 200(`{"read": null}`)、rid なしは 400、`/api/bets` と index.html も 200。カードと JS は 11:32:49 の自動の作り直しから本番のページに入った。
