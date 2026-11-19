# phase313 の記録(実装と確かめの数字。設計書は reports/phase313_nar_going_record_shift_design.md)

## 2026-11-19 朝 実装(Opus 5.5、依頼文 reports/impl_handoff_2026-11-19.md の C)

- fit(`reports/phase313_logs/shift_fit.json`。着順は読まない): phase308 の境・行と枠組みの指紋・23,425 レース・2 つの側の合計 141,692 頭が phase308 の counts と一致。b = 良い側 +0.019308・悪い側 −0.019907(70,846 頭ずつ)。p=30% の馬で ±0.4 ポイントほど、1 ポイント以上動く馬は 0。
- 部品 `scripts/site_nar_going.py`・設定 `config/nar_going_shift.json`(from 2099)・道具 `scripts/nar_going_shift.py`(selftest 7 つ)・テスト 5 本 `tests/test_site_nar_going.py`(b4ffb88)。
- 部品の g_own と phase308 の値の照合(`check_own.json`): 80 日・33,714 頭で差の最大 4e-16、今日の群での走の数と側の食い違い 0。1 日分の過去走の読みは 0.06 秒前後。
- `scripts/site_nar.py` への差し込み(f9ba24b): `attach_going`(attach_venue の後)・`shown()` は phase313 → phase305 → 元の値の順・注記と印のカードの文の切り替えを「どちらかの足し引きがあるとき」に。worktree で作り、関係するテスト 21 ファイル 228 本を通してから 1 コミットで本体へ。
- 差し込みの確かめ(`check_insert.json`。記録を書く関数は数えるだけの物に替えて、記録のファイルは書いていない):
  - 切った状態(本物の config、from 2099): 1,699 ページ・1,658 カード(直前の画面の材料を含む)が前の版と同じ。
  - 試しの設定(from 10/11 の写し。11/14 までは確かめのためだけの代わり = DB の正式の馬場、11/15〜18 は本物の記録): 1,341 レース・8,689 頭に付いた。例外 0・r["horses"] と r["venue"] は変わらない・判定と買い目A・印・HTML に描いた印の並びは前の版と同じ。◎ が画面の数字で一番でないレース 29・上位 5 頭の順が替わる 261。1 頭の動きは最大 0.50 ポイント。
  - 付ける時間: 40 日分で 1.8 秒(1 日 0.045 秒)。1 年分たまると 1 回 16 秒ほどの見込み(伸ばして見積もった数で、測っていない)。
- 試しの登録(一時の置き場)での実物の counts(11/15〜18): 145 レース・1,000 頭(良い側 535・悪い側 465)、発走前の馬場が無くて数えなかったレース 0、1.5 秒。report は作り物の行(selftest)でだけ通した。
- 見本(非公開の Artifact、11/18 笠松 6R = phase313 だけ・園田 5R = 初コースの不利と重なる。着順は伏せた): https://claude.ai/artifact/PhnrCeWTabaaxYHcQmbYFy
- 差し込みの後の本番の作り直し(11/19 09:40): 普段どおり終わった(地方 1,658 レース・40 日で前と同じ、入れ替え済み)。今日の record_errors は無し。from 2099 なので画面は変わらない。
- テストは本物の天候の記録を読まない: 部品は `site_weather.DATA_DIR` を呼ぶたびに読むので、`tests/conftest.py` の差し替えがそのまま効く(conftest は変えていない)。
