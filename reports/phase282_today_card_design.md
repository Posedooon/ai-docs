# phase282 設計: 当日の中央の出馬表を朝の予想の記録から作る v1.1(2026-11-14)

## 1. 目的

- 中央の当日の出馬表は keiba.db に結果の後でしか入らない。朝に当日の races・entries を読む 4 つが 0 頭・判定なしになる: 「前走の相手のその後」の札(phase255、11/14 は 503 頭すべて unknown)・予想3(phase268、11/21〜)・「3 つの見方がそろう」札(phase277、11/15〜)・ハンデ増の札(phase238、11/08・14 とも今回の斤量なし)。今の作りは、最初の結果が入った後に「結果の入ったレースだけ」の出馬表で日ごとの材料を保存しうる。
- 当日の出馬表を朝の予想の記録と jra_live の meta から作って 4 つに渡す。札の定義・境・守り・記録の形は変えない(元だけ替える)。ユーザー 11/14「1」「入れる」= 平日(11/16〜20)に直し 11/21 から。11/15 は何も変えない。

## 2. 決め

- 新しい部品 `scripts/site_today_card.py`(読むだけ、build_site を import しない)。`card(D)` → `{"races": {rid: {surface, dist, dir, heads, conditions, track, horses: {馬番: {hid, name, sex_age, w}}}}, "complete", "why", "counts", "_sha256"}`。
  - 元: (a) `logs/jra_live/races_<D>.json`(その日のレースの一覧。06:30 に 1 回書かれ、書き直されない)、(b) keiba.db の predictions(race_date = D・is_primary = 1)のレースごとの一番早い行の probs_json(キー = horse_id、値の name)、(c) `logs/jra_live/meta/<rid>.json`(race の surface・distance_m・direction・conditions・date・head_count、horses の num・name・sex_age・weight)。track = race_id の 5〜6 文字目。
  - hid = 同じレースの (b) と (c) の名前を NFKC と空白の除去で 1 対 1 に合わせた物。合わない・重なる馬は hid なし(counts の no_hid)。
  - complete = (a) の全レースに (b) と (c) があり、(c) の date が D。でなければ why「当日の出馬表がそろっていない(n / N レース)」。読めない・壊れた meta(書き直しの途中など)は例外を外に出さず、そろっていないに数える。
  - **そろった時点で 1 回だけ `data/today_card/card_<D>.json` に保存**し(書き直さない)、その後はそれだけを読む。そろう前は保存しない。
  - **当日の出馬表のために keiba.db の races・entries を読まない**(結果の後の行が一部だけ混ざるのを防ぐ)。
- 使う側(D が今日のときだけ。前の日は今のまま、保存した物を読むだけ):
  1. `site_race_level.levels_for`: 保存した card の平地の hid を `compute(..., cards=)`(今ある引数)に渡す。card が無ければ保存せず `.try` も書かない(day_guard「まだ計算していない(当日の出馬表がそろっていない)」)。levels に `card_sha` を入れる。
  2. `site_yosou3.features_for`・`site_three_views.features_for`: `build_day` の前に保存した card を見て、無ければ pending(「まだ作っていない(…)」、`.try` なし)。`day_sources` の card は保存した card から今の形に直す(平地・hid のある馬)。feat に `card_sha` を入れる。
  3. `site_handicap.current_weights`: 行の日が今日なら card の斤量(hid → w。保存の前はその場で作った card のそのレース)、無い馬は今の DB の順。
- build_site は回ごとに別の process(launcher の子)なので、「まだ」は次の作り直しで読み直される。

## 3. ユーザーに聞くこと

- 予想の記録が最後まで来ないレースがある日: (A) 待つ(日ごとの 3 つがその日は出ない)/(B) 9:00 を過ぎたら、そろったレースだけで card を保存する(欠けたレースの一覧を card に入れ、記録では「出馬表なし」を他の unknown と分けて数える。保存は 1 回なので、後から来た予想は拾わない)。STATUS の「全レースがそろってから」を変えるので答えを待つ。答えまでは (A)。

## 4. 台帳と固定

- oos_ledger 6 章に 1 行(実装のコミットで): 元の替え・新しい `site_race_level.py` の sha(phase255 の開始の行の 6deff532… は登録の時の版)・突き合わせの結果。**実質の数え始めは 11/21**: phase255 の 11/14・15 は全頭 unknown で札の馬 0 頭(300・600 頭の数えに入らない)、記録は unknown のまま補わない。phase277 の 11/15 は、`data/three_views/feat_2026-11-15.json` が一部のレースだけで保存されたかを 11/15 の後に見て同じ行に書く。
- `config/yosou3_model.json` の DEPS の sha は作ったときの記録で、実行時には確かめていない(load_model は列の並びだけ)。書き換えない。sha を確かめる `phase275_three_views.py` は触らない。pin_guard の対象は 4 つとも無い(11/14 に確かめた)。

## 5. 手順

0. 11/15 の朝(8:15〜9:30、最初の書き直しの前): `races_2026-11-15.json` と 11/15 の meta を `data/today_card/probe/2026-11-15/` に写す(朝の中身を確かめるための写し)。
1. 11/15 の結果の後: 結果の後の DB の出馬表との突き合わせを、朝の写しと夕方の meta の両方で、項目ごとに数える(hid・馬番・名前・性齢・斤量・条件の文字・距離・向き・頭数・場。11/14 は夕方の meta で全項目が同じ)。取消の日の頭数の差は差として残す。違いがあれば止めて相談。
2. 11/16〜: 部品・4 か所・テスト → 関係のテスト → 全体のテスト(site_* を変えるため)と pin_guard。
3. 部品の card(D) を 11/14・15 に当てて、1 と同じ項目で結果の後の DB と同じか(1 回だけ。保存はしない)。
4. 台帳 6 章に 1 行 → コミット(次の作り直しで本番)。11/20 までに。
5. 11/21 の朝: `card_2026-11-21.json` のそろい・`levels_2026-11-21.json` の馬の数と card_sha、予想3 と 3 つの見方の feat の races と card_sha、ハンデの札の w_now を見る。

## 6. テスト(5 本、`tests/test_phase282_today_card.py`)

1. keiba.db に当日の races・entries が無い朝に、card が保存され、levels と feat の馬が card の平地の hid と同じで、同じ card_sha を持つ(元を DB に戻すと 0 頭、保存した card を読まないと sha がずれて落ちる)。
2. 一覧の 1 レースに予想の記録が無い、または meta が壊れていると、card・levels・feat を保存せず、例外も `.try` も出ない(そろいの守りを外す・例外を外に出すと落ちる)。
3. keiba.db に当日の一部のレースの結果があっても、card は予想の記録と meta から作る(DB の当日の行を読むと一部だけで落ちる)。
4. 名前が 1 対 1 に合わない馬は hid なしで、他の馬の hid を付けない(合わせを緩めると落ちる)。
5. ハンデ戦で、当日の斤量が card から入り、前走より重い 1〜3 番人気に札(current_weights が DB だけなら落ちる)。

## 7. リスク

- 朝の予想が出ない日(T3 の停止)は日ごとの 3 つが出ない(今と同じ、出さない側)。名前の表記の違いは hid なしで数える(11/14 は 516 頭とも合った)。
- meta は日中に書き直される(取消・騎手変更)。card は朝に 1 回保存するので、4 つとも朝の中身。朝の後の取消の馬も card に残る(札は印の info にいる馬だけ)。

## 8. 変更するファイル

新 `scripts/site_today_card.py`・`tests/test_phase282_today_card.py`、`scripts/site_race_level.py`・`site_yosou3.py`・`site_three_views.py`・`site_handicap.py`、保存先 `data/today_card/`(git の外、消さない)、oos_ledger 6 章に 1 行、README・STATUS・phase255・268・277・238 の今の状態。

## 9. レビューの指摘と対応(v1.0 → v1.1、reviewer 1 回)

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 朝の出馬表が残らず、levels・feat が別の中身の出馬表から作られうる | そろった時点で card を 1 回保存し、3 つともそれだけを読む。levels・feat に card_sha |
| 2 | 突き合わせの項目が分からない(予想3・3 つの見方は条件の文字・性齢・斤量・向き・頭数・場を使う) | 手順 1・3 を項目ごとの一致に。朝の写しでも行う。取消の日の頭数の差は差として残す |
| 3 | 書き直しの途中の meta で例外 → `.try` で 30 分止まる | 部品の中で読めない meta を「そろっていない」に数え、例外を外に出さない。テスト 2 に入れた |
| 4 | (B) は今回直す壊れ方と同じ形(欠けたレースはその日ずっと材料なし) | (B) を採るなら欠けたレースの一覧を card に入れ、記録で「出馬表なし」を分けて数える。答えまでは (A) |
| 5 | 台帳の行に実質の数え始めが無い | 「実質の数え始めは 11/21」・11/14・15 は札の馬 0 頭・3 つの見方の 11/15 の feat の保存を見て書く、を 4 章に |
