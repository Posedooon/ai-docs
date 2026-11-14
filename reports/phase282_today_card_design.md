# phase282 設計: 当日の中央の出馬表を朝の予想の記録から作る v1.0(2026-11-14)

## 1. 目的

- 中央の当日の出馬表は keiba.db に結果の後でしか入らない。朝に当日の races・entries を読む 4 つが 0 頭・判定なしになる: 「前走の相手のその後」の札(phase255、11/14 は 503 頭すべて unknown)・予想3(phase268、11/21〜)・「3 つの見方がそろう」札(phase277、11/15〜)・ハンデ増の札(phase238、11/08・14 とも今回の斤量なし)。今の作りは、最初の結果が入った後に「結果の入ったレースだけ」の出馬表で日ごとの材料を保存しうる。
- 当日の出馬表を朝の予想の記録と jra_live の meta から作って 4 つに渡す。札の定義・境・守り・記録の形は変えない(元だけ替える)。ユーザー 11/14「1」「入れる」= 平日(11/16〜20)に直し 11/21 から。11/15 は何も変えない。

## 2. 決め

- 新しい部品 `scripts/site_today_card.py`(読むだけ、build_site を import しない)。`card(D)` → `{"races": {rid: {surface, dist, dir, heads, conditions, track, horses: {馬番: {hid, name, sex_age, w}}}}, "complete", "why", "counts"}`。1 つの process で D ごとに 1 回読む。
  - 元: (a) `logs/jra_live/races_<D>.json`(その日のレースの一覧。06:30 に 1 回書かれ、書き直されない)、(b) keiba.db の predictions(race_date = D・is_primary = 1)のレースごとの一番早い行の probs_json(キー = horse_id、値の name)、(c) `logs/jra_live/meta/<rid>.json`(race の surface・distance_m・direction・conditions・date・head_count、horses の num・name・sex_age・weight)。track = race_id の 5〜6 文字目。
  - hid = 同じレースの (b) と (c) の名前を NFKC と空白の除去で 1 対 1 に合わせた物。合わない・重なる馬は hid なし(counts の no_hid)。
  - complete = (a) の全レースに (b) と (c) があり、(c) の date が D。でなければ why「当日の出馬表がそろっていない(n / N レース)」。
  - **当日の出馬表のために keiba.db の races・entries を読まない**(結果の後の行が一部だけ混ざるのを防ぐ)。
- 使う側(D が今日のときだけ。前の日は今のまま、保存した物を読むだけ):
  1. `site_race_level.levels_for`: `compute(..., cards=平地の hid)`(今ある引数)。そろわなければ保存せず `.try` も書かない(day_guard「まだ計算していない(当日の出馬表がそろっていない)」)。
  2. `site_yosou3.features_for`・`site_three_views.features_for`: `build_day` の前にそろいを見て、そろわなければ pending(「まだ作っていない(…)」、`.try` なし)。`day_sources` の card は部品から今の形に直す(平地・hid のある馬)。
  3. `site_handicap.current_weights`: 行の日が今日なら部品の斤量(hid → w)、無い馬は今の DB の順。レースごとなのでそろいは見ない。
- build_site は回ごとに別の process(launcher の子)なので、「まだ」は次の作り直しで読み直される。

## 3. ユーザーに聞くこと

- 予想の記録が最後まで来ないレースがある日: (A) 待つ(日ごとの 3 つがその日は出ない)/(B) 9:00 を過ぎたら、そろったレースだけで作って保存(おすすめ。欠けたレースの馬は今と同じ unknown、counts に欠けを残す)。STATUS の「全レースがそろってから」を変えるので答えを待つ。答えまでは (A)。

## 4. 台帳と固定

- oos_ledger 6 章に 1 行(実装のコミットで): 元の替え・新しい `site_race_level.py` の sha(phase255 の開始の行の 6deff532… は登録の時の版)・突き合わせの結果・11/14・15 の札の記録は unknown のまま補わない。
- `config/yosou3_model.json` の DEPS の sha は作ったときの記録で、実行時には確かめていない(load_model は列の並びだけ)。書き換えない。sha を確かめる `phase275_three_views.py` は触らない。pin_guard の対象は 4 つとも無い(11/14 に確かめた)。

## 5. 手順

0. 11/15 の朝(8:15〜9:30、最初の書き直しの前): `races_2026-11-15.json` と 11/15 の meta を `data/today_card/probe/2026-11-15/` に写す(朝の中身を確かめるための写し)。
1. 11/15 の結果の後: 11/14 と同じ突き合わせを、朝の写しと夕方の meta の両方で。違いがあれば止めて相談。
2. 11/16〜: 部品・4 か所・テスト → 関係のテスト → 全体のテスト(site_* を変えるため)と pin_guard。
3. 部品の card(D) を 11/14・15 に当てて、結果の後の DB の出馬表と同じか(1 回だけ)。
4. 台帳 6 章に 1 行 → コミット(次の作り直しで本番)。11/20 までに。
5. 11/21 の朝: `levels_2026-11-21.json` の馬の数、予想3 と 3 つの見方の feat の races、ハンデの札の w_now を見る。

## 6. テスト(5 本、`tests/test_phase282_today_card.py`)

1. keiba.db に当日の races・entries が無く、予想の記録と meta がある朝に、levels の馬が予想の記録の平地の馬と同じ(元を DB に戻すと 0 頭で落ちる)。
2. 一覧の 1 レースに予想の記録が無いと、levels も feat も保存せず `.try` も書かない(そろいの守りを外すと落ちる)。
3. keiba.db に当日の一部のレースの結果があっても、出馬表は予想の記録と meta から(DB の当日の行を読むと一部だけで落ちる)。
4. 名前が 1 対 1 に合わない馬は hid なしで、他の馬の hid を付けない(合わせを緩めると落ちる)。
5. ハンデ戦で、当日の斤量が meta から入り、前走より重い 1〜3 番人気に札(current_weights が DB だけなら落ちる)。

## 7. リスク

- 朝の予想が出ない日(T3 の停止)は日ごとの 3 つが出ない(今と同じ、出さない側)。名前の表記の違いは hid なしで数える(11/14 は 516 頭とも合った)。
- meta は日中に書き直される(取消・騎手変更)。levels・feat は 1 日 1 回なので朝の中身、ハンデの札は作り直しのたびの中身。朝の後の取消の馬も出馬表に残る(札は印の info にいる馬だけ)。

## 8. 変更するファイル

新 `scripts/site_today_card.py`・`tests/test_phase282_today_card.py`、`scripts/site_race_level.py`・`site_yosou3.py`・`site_three_views.py`・`site_handicap.py`、oos_ledger 6 章に 1 行、README・STATUS・phase255・268・277・238 の今の状態。

## 9. レビューの指摘と対応

| # | 指摘 | 対応 |
|---|---|---|
