# phase238 設計: ハンデを重くされた人気馬の札(中央、表示だけ)(v1、2026-11-08)

phase237 で「前走もハンデ戦で、今回ハンデを重くされた 1〜3 番人気」は 2021〜24 の中央で 140 頭、3着内が市場の見込みより −12.4pt、複勝の回収率 60.7% だった(前走が定量・別定から来て重くなった 149 頭は差なし)。ユーザー 11/08 に 3 案(札・2025 で確かめる・止める)から「1」= 札にする。
研究方針 v5 の札(15.3 A1「表示が登録」)。表示だけ。予想・判定・買い目・R4・成績の集計には使わない。reviewer なし(表示だけの札で、台帳は 6 章に追記だけ。phase227・228 と同じ形)。

**注意(札の説明にも書く)**: phase236 の結果を見た後の同じ窓の中で見つけた形で、確かめていない。頭数も少ない。

## 1. 決定

- 対象: 中央の平地のハンデ戦(条件の文字に「ハンデ」。レースの meta の条件、無ければ keiba.db の races.conditions)の馬で、表示の時点の人気(`site_signals.central` の info の pop。phase233 と同じ)が 1〜3 番人気、かつ前走(下)がハンデ戦で、今回の斤量 > 前走の斤量。
- 前走 = その日より前の中央の芝・ダートの最後の出走(取消・競走除外・発走除外を除く)で 365 日以内。元は keiba_jv.db(entries_jv・races_jv.weight_code = 1)と keiba.db・keiba_hist.db(着順か確定単勝のある行、条件の文字に「ハンデ」)。同じ日に 2 つあれば race_id の大きい方。phase236・237 の前走と同じ選び方(DB の中の直前の平地の出走)。
- 今回の斤量: keiba.db の entries.weight_carried(出馬表)。無ければ keiba_jv.db。無ければ札を出さない。
- 文言(案。ユーザーが見本で決める): 札と押したときの説明(2 文)は `config/handicap_up.json` に置く。決まるまで `enabled: false`(何も出さず、記録もしない)。
- 置き場所: 中央のレース詳細の馬の行の札(来にくい人気薄の札の次、`build_site.all_horses` の tags)。直前の画面・一覧のカードには出さない。1 頭 5 の上限は今のまま。
- 記録: `data/handicap_up/YYYY-MM.jsonl`(phase233 の `site_unwon.record` と同じ形。発走前の pre・auto だけ、内容が前の行と違うときだけ、結果なし)。全頭の 人気・今回と前走の斤量・前走の日付と race_id・前走がハンデか・札の有無・config の sha。件数は年 35 頭ほどの見込みなので、前向きの確かめは今は登録しない(記録だけ残す)。

## 2. 変えるファイル

- 新規 `scripts/site_handicap.py`: 定義・`central(row)` → {馬キー: entry}・`tag_html`・`record`。ハンデ戦でなければすぐ None(1 日 140 回の作り直しでも重くしない)。
- 新規 `config/handicap_up.json`(enabled・人気の範囲・365 日・文言)、`tests/test_site_handicap.py`。
- `scripts/build_site.py`: `row["handicap_up"] = central_handicap(row)` と `handicap_tags` を tags の末尾に(phase233 と同じ 3 か所、作れなくてもサイトは止めない)。pin_guard の対象でないことを `scripts/pin_guard.py check` で確かめる。
- `reports/oos_ledger.md` 6 章に 1 行(札 A1、出した日)、`reports/README.md` の表に 1 行。

## 3. 手順

1. 実装 → テスト → 11/07・11/08 と 10 月のハンデ戦で、記録なしに判定して札の数を数える(件数だけ)。
2. 見本(Artifact)で文言をユーザーが決める。
3. config の文言を決めた物にして `enabled: true` → コミット → 台帳 6 章に 1 行 → コミット。次の build_site から表示と記録。

## 4. 結果

- 11/08 実装: `scripts/site_handicap.py`・`config/handicap_up.json`(enabled false)・`tests/test_site_handicap.py` 3 件、build_site に 3 か所(サイトのテスト 24 件も通った)。pin_guard check は全部一致。
- 件数だけの試し(2026-10-01〜11-08 の keiba.db のハンデ戦、人気は確定の人気、着順は読まない): 20R で札 6 頭(10/11 三年坂S 7 番 2 人気 52→53、10/17 北陸S 15 番 1 人気 54→56、10/24 日本農業新聞杯 10 番 3 人気 54→55、10/25 カノープスS 3 番 3 人気 53→54、11/1 古都S 5 番 3 人気 53→56、11/7 キビタキS 6 番 1 人気 56→57)。
- 見本(Artifact https://claude.ai/artifact/F1d1bkwQJjL2F9d6NW6ibt): 案 1「ハンデ増の人気馬(前走+1kg)」・案 2「人気ほど来ない: ハンデ増(前走+1kg)」・案 3「前走からハンデ+1kg」。説明は 3 案とも同じ 2 文。
- 11/08 ユーザーの決定: 案 1「ハンデ増の人気馬(前走+Nkg)」。config を `enabled: true` にして、台帳 6 章に札 A1 の 1 行。次の build_site から表示と記録(launcher の起こし直しは要らない)。
- 11/14 夜に見つけた穴(読むだけ): `current_weights` が今回の斤量を keiba.db → keiba_jv.db の entries から読むが、中央の当日のレースは結果の後でしか入らない。記録の 2 レース(11/08 東京11R・11/14 京都9R)とも全頭の今回の斤量が None で、札は 1 度も出ていない(11/08 の 1 頭は meta の斤量なら出るはずだった)。上の件数の試しは結果の後の DB で通っていた。ユーザー 11/14「入れる」= STATUS 5 章「当日の中央の出馬表の穴」の直し(平日 11/16〜20、11/21 から)に 4 つ目として入れる。記録は後から補わない。
- 11/17: 穴は phase282 で直した(`current_weights` は行の日が今日なら当日の出馬表の card の斤量、無い馬は今の DB の順)。11/21 の作り直しから。
