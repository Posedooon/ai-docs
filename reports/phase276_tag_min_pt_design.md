# phase276 画面の札は 1 ポイント未満の量を出さない(表示だけ)

- 2026-11-13 ユーザーの指示「画面に出す札のうち、1ポイント未満の指標は出さないようにしたい。例えば、ルメール×1,2番人気」。
- 表示だけ。予想・判定・買い目・記録は変えない。

## 1. 決め

- 対象は、札の量(押したときの説明の「○ポイント」)が 1 ポイント未満の札。今あるのは中央の「騎手の傾向(探索・参考)」(phase78 段 B の候補を画面に出した札)の 3 つだけ。
  - C19 ルメール・芝の1〜2番人気の勝ち −(勝率 −0.6)
  - C22 丹内・1番人気の勝ち切り −(勝ちの割合 −0.7)
  - C24 高杉・平場 +(3着内率 +0.9)
  - ちょうど 1.0 の C41 浜中・C07 上里は出す(未満ではない)。
- ほかの札は当たらない(11/13 に確かめた): 説明の量が固定の言葉の札は約 2〜12 ポイント(危険な人気馬・人気ほど来ない・上がり好走・転入・障害帰り・ハンデ増・距離を縮めて外枠)。地方の騎手の札は 1 ポイント以上だけ(`nar_jockey_track.TAG_TH` 0.010)。地方の合成 S は 11/04 に外した(台帳 6 章)。騎手補正は 3.2〜4.1。重賞の傾向は頭数の数えで量を出さない。
- 消す場所(画面の 5 か所。同じ判定 1 つを使う):
  1. 馬の行の札(`site_race.trial_tags`)
  2. 分析マークの「騎手の傾向」の欄(`site_jockey_trial.section_html`。全部消えた馬の行は出さず、残りが無ければ「該当なし」)
  3. 分析マークを 1 行に縮める判定(`site_race.reference_empty`)
  4. 「印 +○ −○」の数と押したときの「当たった印」(`site_signals.tag_html`。残りが無ければ札を出さない)
  5. 直前の画面の危ない人気馬の「印 −○」(`site_soon.jra_item` の数え。`site_day.soon_helpers` の count)
- 下限は 1 か所の定数(`site_jockey_trial.MIN_SHOW = 0.01`)。仮の量の絶対値 < 0.01 なら出さない。
- 変えない物: 札の判定 `trial_hits`・`LABELS`、印の重なりの記録 `data/signals`(phase105。突き合わせの phase272 は `site_signals.count` を使う)、`site_signals.count`・`central`・`record`、平場の影(phase107)、騎手補正の試しの記録(phase78 段 B は別の道具で数える)。画面の「印」の数は、記録の数より小さいことがある(記録は 3 つも今までどおり数える)。
- 今後の札: 量を持つ札は 1 ポイント未満なら出さない。研究方針 15.3 A3 に 1 文、STATUS 2 章の札の行に一言。

## 2. 変えるファイル

- `scripts/site_jockey_trial.py`: `MIN_SHOW`・`shown(cid)`・`shown_hits(trial)`。`section_html` は `shown_hits` を使う。
- `scripts/site_race.py`: `trial_tags`・`reference_empty` は `shown_hits` を使う。
- `scripts/site_signals.py`: `shown_sigs(sigs)`・`shown_count(sigs)` を足す。`tag_html` は `shown_sigs` の後で数える。
- `scripts/site_day.py`: `soon_helpers` の count を `shown_count` に(使うのは直前の画面の中央だけ。地方は `site_signals.count` を直に呼ぶので変わらない)。
- `reports/oos_ledger.md` 6 章: 外した(A4)の 1 行(末尾に追記。HEAD のバイト列 + 1 行、numstat が 1 行)。
- `reports/README.md` の表に 1 行、`reports/research_policy.md` 15.3 A3 に 1 文、`STATUS.md` 2 章に一言。

## 3. テスト 3 本

1. 1 ポイント未満の候補が当たっても、記録に回る `hits` と印の `by_key` はそのままで、画面(馬の行の札・騎手の傾向の欄・「印」の札)には出ない。絞りを記録の側に入れたら・画面の 1 か所で絞り忘れたら落ちる。
2. 境目: 0.9 は出さず、ちょうど 1.0 は出す。未満を以下にしたら落ちる。
3. 直前の画面: ルメールの札だけの人気馬が「印 −1」で危ない人気馬に出ない。直前の画面の数を記録の count に戻したら落ちる。

## 4. 検証

- 関係するテスト(`test_site_jockey_trial`・`test_site_soon`・印の重なり)と全体のテスト(`site_signals` は共通のコード)、`pin_guard.py check`。
- 次の作り直しの後に 8765 で、当たる馬のいるレースのページを 1 つ見る(無ければ「まだ見ていない」と報告する)。

## 5. レビュー

- 記録の道は変えず、台帳は A4 の決まった追記だけなので reviewer は省く。記録の道(1 章の「変えない物」)を変えることになったら必須。

## 今の状態

- 11/13 設計 v1.0(承認待ち)。
