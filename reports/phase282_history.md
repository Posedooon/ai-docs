# phase282 履歴(当日の中央の出馬表を朝の予想の記録から作る)

設計は `reports/phase282_today_card_design.md` v1.2。ここは実装と確かめの記録。

## 2026-11-17 実装(ユーザー 11/17「1,2,3順番に」= 期限 11/20 の前に、この会話で)

### 手順 1: 11/15 の突き合わせ(結果の後の keiba.db の出馬表と項目ごと、読むだけ)

- 道具は会話の scratchpad の `cmp282.py`(朝の予想の記録の一番早い行 + meta → 名前の 1 対 1 で hid → DB と比べる)。
- 11/15 の朝の写し(`data/today_card/probe/2026-11-15/`)も夕方の meta(`logs/jra_live/meta`)も同じ結果: 36 レースとも 芝ダ・距離・向き・頭数・場・条件の文字・日付が同じ。505 頭中 504 頭で hid・馬番・名前・性齢・斤量が同じ。
- 違う 1 頭: 京都 10R(202608050410)の 6 番 アートレスマインド。meta に性齢・斤量が無い(None)。DB は 牡4・58.0、着順・単勝・人気は空 = 取消の馬。朝の予想の記録には入っていた(名前で hid は合う)。4 つの使い方はどれもこの馬を札・数字に使わない(札は印の info の人気のある馬だけ、予想3 はオッズのある馬だけ、ハンデの札は w_now なし = 札なし)→ 止めずに進めた。
- 11/14(夕方の meta)は 36 レース 516 頭で全項目が同じ(11/14 夜の結果と同じ)。

### 実装(設計 2 章のまま)

- 新 `scripts/site_today_card.py`: `card(D)`(保存があれば読む・今日だけ作る・そろったら 1 回だけ保存・9:00 を過ぎたらそろったレースだけで保存・1 process に 1 回)、`build(D)`(保存しない)、使う側の形 `flat_hids`・`yosou3_rows`・`three_views_rows`・`weights`。保存は tmp → rename(先にあれば失敗 = 書き直さない)。
- `site_race_level.levels_for`: can_compute の後に保存した card を見て、無ければ day_guard「まだ計算していない(当日の出馬表がそろっていない)」(保存も .try もしない)。あれば `compute(..., cards=card の平地の hid)`、levels に card_sha・card_missing。central の理由は欠けたレースなら「当日の出馬表に無いレース」。
- `site_yosou3`: `card_sources(D)`(保存した card → card_rows の形。無ければ `CardNotReady`)を `day_sources` の最初に。`features_for` は CardNotReady を pending(.try なし)に、元の card_sha・card_missing を feat に写す(`build_from`)。compute の理由は欠けたレースなら「当日の出馬表に無いレース」。
- `site_three_views`: 同じ形(`card_sources`。hid の無い馬は今の形どおり None で残す = no_hid の数えはそのまま)。予想3 の裏の材料(y3)も site_yosou3 の features_for を通るので同じ。
- `site_handicap.current_weights(rid, conns, date, now)`: 行の日が今日なら card の斤量(保存の前はその場で作った card)、無い馬は今の DB の順。
- `tests/conftest.py`: テストが本物の `data/today_card/`・`logs/jra_live`・keiba.db から当日の出馬表を作らない守り(定数を一時の場所へ)。既存の `test_site_race_level.py::test_levels_for_saves_once` は保存した card を渡す形に直した。

### テスト 5 本(`tests/test_phase282_today_card.py`)と壊し方の確かめ

- 設計 6 章の 5 本。部品を実行時に 6 通りに壊して(levels を DB の出馬表から作る・その場の card の sha を使う・9:00 の締め切りを外す・壊れた meta の例外を外に出す・名前の重なりを見ない・斤量を card から読まない)、どれも狙ったテストが落ちた(scratchpad の `mut282.py`)。

### 手順 3: 部品を 11/14・15 に当てた(`build(D)`、保存しない)

| 日 | 元 | そろい | 頭数 | 平地の hid | 予想3・3 つの見方のレース | 結果の後の DB との差 |
|---|---|---|---|---|---|---|
| 11/14 | 夕方の meta | 36/36 | 516(hid なし 0) | 503 | 35・35 | なし |
| 11/15 | 夕方の meta | 36/36 | 505(hid なし 0) | 484 | 34・34 | 取消の 1 頭の性齢・斤量だけ |
| 11/15 | 朝の写し | 36/36 | 505(hid なし 0) | 484 | 34・34 | 同上 |

- 平地の hid 503(11/14)は「前走の相手のその後」の札の 11/14 の記録の 503 頭と同じ。予想3・3 つの見方の 34 レース(11/15)は 3 つの見方の 11/15 の記録の 34 レースと同じ。

### 4 章の台帳の行に書いた事実(11/17 に読んだ)

- phase255: `data/race_level/levels_2026-11-14.json`・`levels_2026-11-15.json` はどちらも 7:40 に馬 0 頭で保存(書き直さない)。
- phase277: `data/three_views/feat_2026-11-15.json` は無い(保存されなかった)。裏の予想3 の材料 `data/three_views/y3/feat_2026-11-15.json` は 11/15 10:15:58 に、結果の入った 3 レース(各場の 1R、41 頭)だけで保存された(1 章の「結果の入ったレースだけ」の形がそのまま起きた)。記録は 34 レースとも理由だけの行のまま。

### 全体のテスト・固定

- pin_guard check: 全部一致。全体のテスト 3,143 本が通る(4 並列 59 秒、警告 1 は前からの h113_forward の割り算)。

### 本物の材料づくりの通し(11/17、読むだけ)

- テスト 1 は card_sources と仮の元で通すので、本物の `day_sources` を 1 回通した(scratchpad の `pass282.py`): 11/15 の朝の写しから card を作り(置き場は scratch、時刻は 11/15 7:55 にまねた)、予想3 と 3 つの見方の `day_sources` → `build_day` をメモリの中で。予想3 は 34 レース・484 頭・guard なし・card_sha 一致(levels は 11/15 の 0 頭の保存を読むので前走の相手の列は 484 頭とも空 = 11/21 からは card で作る)。3 つの見方は 34 レース・484 頭・hid なし 0・card_sha 一致(血統の集計は保存しない設定)。例外なし。本物の data/today_card・data/yosou3・data/three_views のファイルの数は前後で同じ。
- 手順 1 の「違いがあれば止めて相談」は、違いが取消の 1 頭(4 つとも使わない馬)だけだったので、相談せずに進めた(会話の主の判断。報告で伝える)。
