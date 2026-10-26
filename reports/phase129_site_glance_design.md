# phase129 サイトの一目の改善(判定の色の段・スマホの「次」ボタン・レース詳細の 3 行サマリ)設計

2026-10-28。改善案帳(2026-10-27 夜、claude.ai の artifact「KEIBA LAB 改善案帳」)のモック M14・M13・M2 から、デザインの観点で先に入れる 3 つ。表示だけで、予想・買い目・判定・凍結・Forward・印の記録・DB は変えない。**phase128(直前ページ `soon.html`)のコミットの後に着手する**(同じ `build_site.py`・`site_nar.py` を触るため)。

## 1. 決定

### 1a. 判定の色の段(M14)

- 対象: `build_site.verdict_tag`・`build_site.signal_tag`・`site_nar.signal`。判定が「買い」で grade があるときだけ、既存のクラスに `g-S` / `g-A` / `g-B` / `g-C` を 1 つ足す(例 `<span class="signal buy g-S">`)。文字はそのまま(「買い判定 S」「買い判定 地方S」)。
- CSS: `.buy.g-S` は今の緑(`--lime`)、`g-A` は `#a6d65a`、`g-B` は `#7fa547`、`g-C` は `#56713a`(文字は `#e6f2d6`)。背景は `.buy` のまま薄い緑。少額(`watch`/`small`)・見送りは変えない。地方は点線の縁を付けず、今の「地方」タグで区別する(改善案帳の評価どおり)。
- 判定の値・grade の出どころは記録のまま。grade が無い「買い」は今の色。

### 1b. スマホの「次」ボタン(M13)

- `page()` の下ナビ(`.bnav`、800px 以下)の真ん中に丸いボタンを 1 つ足す。飛び先は phase128 の `soon.html`。文字は「次」と、ページを開いた時に JS で出す「あと n 分」(次に発走するレースまで)。
- 「次のレース」の決め方: `soon.html` と同じく「今日のレースで発走がまだの物の最初」。ホーム・日別のページは一覧の `.race` の `data-post`・`.rtime` から(TOP_JS の `pick` と同じ探し方)、それ以外のページは `soon.html` のリンクだけ(「あと n 分」は出さない)。発走が無い日は「次」だけ。
- 下ナビの列は phase128 の 7 列のまま、真ん中の列を丸いボタンに置き換える(列は増やさない)。上のタブ(PC)は変えない。
- 確率の頻度の絵(10 個の点)は今回は入れない(本命カードが混む。別に相談)。

### 1c. レース詳細の 3 行サマリ(M2)

- 置き場所: 中央 `build_site.race_page`・地方 `site_nar.race_page` の、状態の行(判定・的中・netkeiba のリンク)の直下。本線の買い目より上。カード 1 枚に 3 行。
- 3 行の中身(**新しい計算はしない。phase128 の `site_soon` と同じ部品を使う**):
  1. **割安**(中央だけ): `site_soon.value_picks`(モデルの勝率 ÷ 市場の勝率 ≥ 1.3、勝率 5% 以上、比の高い順 3 頭)を「7 番 名前 ×1.6」のチップで。発走前のオッズが無ければ「発走前のオッズなし」。地方は発売中のオッズを持たないので行ごと出さない(2 行のカード)。
  2. **危ない人気馬**: `site_soon.jra_item` の `dangers` と同じ(消し候補 R≥2・危険な人気馬・印の − が付く 1〜3 番人気)。地方は `site_nar` の `fade_tag`・`signal_tags` の材料を同じ形で。該当なしは「該当なし」。
  3. **展開**: 逃げ候補の数(中央 `site_soon.front_count`、地方 `formation.n_front`)と当日の偏り(中央 `track_bias_live`、地方 `nar_bias_live` の要約文を `pace_bias_section`・`bias_section` から流用)。3 頭以上は注意の色(phase125 と同じ `FRONT_MANY`)。
- 2 本棒(市場とモデルの棒)は入れない。比のチップだけ。
- 注記(カードの下に 1 行): `site_soon.NOTE` と同じ文(参考・効果は未確認・確率と買い目には入っていない・市場の勝率は予想の時点のオッズ)。
- 結果の出たレースでも出す(内容は発走前の予想のまま。post_hoc の一括の予想だけのレースは割安の行を出さない。phase128 と同じ)。

## 2. 触らない物

- 予想・判定・買い目 A/B・grade の決め方・凍結・v3/v4 Forward・`data/signals/`・keiba.db・`src/keiba_ai/cli.py`。
- phase128 の `site_soon.py` の関数の中身(使うだけ。しきい値も `site_soon` の定数を参照する)。
- 成績ページ・自分の馬券ページ。

## 3. 実装の順(1 日)

1. 1a: 3 つの関数にクラスを足す + CSS。テスト: `verdict_tag`・`signal_tag`・`site_nar.signal` が grade ごとに `g-X` を含む/見送り・少額には含まない。
2. 1c: `scripts/site_glance.py` に `glance_card(kind, item, helpers) -> str`(純粋な関数。`site_soon.jra_item` / 地方の材料の dict を受ける)。`race_page` 2 つから呼ぶ。テスト: 割安あり・なし、危ない人気馬なし、地方(割安の行なし)、逃げ候補 3 頭の注意の色。
3. 1b: `page()` の下ナビ + 小さい JS(`GLANCE_JS`、一覧のページだけ)。テスト: `page()` の出力に `soon.html` の丸いボタンがある、7 列のまま。
4. 検証: `tests/test_build_site.py`・`tests/test_site_nar.py`・`tests/test_site_soon.py`・新しいテスト。手元で `build_site` を一度作り、スマホ幅(375px)でホーム・レース詳細・soon を目で確認(横スクロールが出ない、下ナビの丸が他の列に重ならない)。実データの一括の確かめは共通コードを変えないので省く(test-scope の決め)。

## 4. リスクと守り

- phase128 と同じファイルを触る: phase128 のコミットを待ってから始める(未コミットの間は着手しない)。
- `site_soon` の関数の引数が phase128 の実装で変わる可能性: 着手時に `site_soon.py` を読み直し、変わっていれば本書 1c を直してから。
- 下ナビの丸いボタンが小さい画面で隣の列に重なる: 幅 54px・列は `repeat(7,1fr)` のまま、375px で確認。
- 3 行サマリがレース詳細を長くする: 3 行(地方 2 行)+注記 1 行まで。折りたたまない。

## 5. 実装の記録・レビューの指摘

表示だけなので reviewer は省いた。2026-10-28 実装(ユーザーの承認の後、phase128 のコミット `cb2ae36` の後)。

| 項目 | 内容 |
|---|---|
| 1a | `build_site.grade_class`(買い × S/A/B/C のときだけ ` g-X`)を `verdict_tag`・`signal_tag`・`site_nar.signal` に付けた。CSS `.buy.g-S〜g-C` は文字の色と背景の濃さの段 |
| 1c | `scripts/site_glance.py` `glance_card(item, helpers)`。中央は `build_site.glance_html(row)`(`site_soon.jra_item` を post_hoc=False で呼び、post_hoc のときは割安の行を「発売中のオッズなし」に)、地方は `site_nar.glance_html(r, conn, jd)`(`soon_item` を使い割安の行なし)。両方の `race_page` の状態の行の直下 |
| 1b | `build_site.bottom_nav_item`(「直前」の列を丸い「次」のボタンに)+ `NEXT_JS`(`data-post=` か `.rtime` のあるページだけ。今日の発走前のレースの最小の分を「あとn分」) |
| 設計との差 | 1b の「あと n 分」は地方の一覧(`.race` の `.rtime` + `data-state='結果待ち'`)と `.soon`/`.feature` の `data-post` から。それ以外は設計どおり |
| テスト | `tests/test_site_glance.py`(5 件)。`tests/test_phase106_site_ui.py` のナビの数は phase126・128 で 7 になっていたので直した(本 phase の変更ではない)。build_site・site_nar を使うテスト 104 件すべて通過 |
| 目視 | `build_site.py` を走らせて 375px 幅で確認: ホームの下ナビの丸(横にはみ出さない)、地方のレース詳細(2 行)、中央のレース詳細(3 行・割安 ×2.6 など・逃げ候補 3 頭の注意の色)、地方の日別の一覧(S/A/B/C の濃さ) |
| 未確認 | 「あと n 分」の実物(10/27 は作成の時点で発走前のレースが無かった)。次の開催日に下ナビを見る |
