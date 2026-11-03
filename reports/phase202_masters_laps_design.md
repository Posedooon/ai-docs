# phase202 設計 v1: 馬のマスタ(血統)とラップを keiba_jv.db に(phase200 段 B の前半)(2026-11-03)

ユーザー 11/03「できる限り並行して」(提案の 1・2)。全体は phase200。DB の構造に触るので reviewer の後に実装。

## 1. 前提(11/03 に確かめた事実)

- TARGET の手元 `C:\TFJV\UM_DATA\{生年}\UM*.DAT` に JV-Data の生の UM(競走馬マスタ、1609 バイト)が 1936〜2025 年生まれ 115 ファイル・330 MB。SK(産駒マスタ)・UR・UD/UR の IDX(TARGET の索引)も同じフォルダ。騎手・調教師のマスタ(KS・CH)の生は手元に見当たらない(KT_DATA は TARGET 独自の形)。
- UM には 3 代血統(14 頭の繁殖登録番号と名前)・生年月日・性別・毛色・生産者・産地のほか、**今の時点の**馬主・調教師・抹消区分・賞金累計・着回数・脚質傾向が入る(作成日の時点の値)。
- RA には 200m ごとのラップ(25 × 3 バイト、F891)・前 3F/4F・後 3F/4F・障害のマイルタイムがある。今の keiba_jv.db は前 3F・後 3F だけ。

## 2. 決定

| ID | 決定 |
|---|---|
| M1 | 表 `horses_jv`(馬の番号 = 血統登録番号が PK): 生年月日・性別・品種・毛色・馬記号・父/母/母の父(番号と名前)・14 頭の血統(JSON)・生産者(番号・名前)・産地。**変わらない項目だけ** |
| M2 | **今の時点の値**(馬主・調教師・東西・抹消区分)は列の名前に `_now` を付けて分け、作成日 `made_on` を持つ。過去のレースの特徴には使わない(レースの時点の調教師は entries_jv の trainer_code を使う) |
| M3 | **賞金累計・着回数・脚質傾向・登録レース数は入れない**(作成日の時点の累計で、過去のレースに使うとリーク。必要なら races・entries から as-of で数える) |
| M4 | storage.py と同じ形の `horses` にも写す: horse_id・horse_name・birth_date・sex・sire・dam・breeder_name・origin。trainer_id・owner_name・career_record は**空**にする(今の値・累計を混ぜない) |
| M5 | 版の規則: 同じ馬は作成日の新しい方で上書き、データ区分 0(削除)は作成日が同じか新しければ消す。TARGET の手元は読むだけ(TFJV.EXE の実行中は始めない・読む前後でサイズと更新時刻が同じ) |
| M6 | ラップ: `races_jv` に `laps`(25 個の 0.1 秒単位の値の JSON、無い区間は省く)・`first_4f`・`last_4f`・`jump_mile`(障害の 1 マイルの通過、秒)を足す。既存の DB には列を足し、値は keiba_jv.db を TARGET の手元から作り直して入れる(43 秒。11/04 01:30 の試しの取得の前に) |
| M7 | 取り置き: horses_jv は属性なので印は要らない(レースの結果を持たない)。ラップは races_jv の holdout の印に従う |
| M8 | 騎手・調教師のマスタ(KS・CH)と UM の変更分は、JV-Link の DIFN(月曜 14:00 ごろの提供)を週次の更新(phase200 A4)に足す形で後で。今回は TARGET の手元の UM だけ |

## 3. 変更するファイル

`src/keiba_ai/jvdata.py`(parse_ra にラップ、parse_um・load の UM、表の追加・列の追加)、新規 `scripts/phase202_masters.py`(TARGET の UM_DATA → horses_jv・horses)、`tests/test_jvdata.py`(ラップ・UM・削除・今の値の分け方)。

## 4. 検証

- テスト(合成の UM・RA)。実行の後: horses_jv の件数、keiba_jv.db の 2020〜の出走馬の血統の欠けの率、netkeiba の horses(keiba.db)と重なる馬の父・母の一致率(名前)。ラップは 2020〜2025 の平地で `sum(laps)` と勝ちタイムの差の分布(1 秒以内の率)。

## 5. reviewer の指摘と対応

| # | 指摘 | 対応 |
|---|---|---|
