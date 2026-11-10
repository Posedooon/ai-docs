# phase263 内外の偏りの「強」の札を一覧のカードにも出す

2026-11-10。ユーザー「内外強めの印もレースの一覧画面で見えるようにしたい」→ 4 つの案から「各レースに・強だけ」を選択。

## 決めたこと

1. 一覧のレースのカード(ホーム・中央・地方の開催日・過去の日のページ。部品は `site_day.race_card` の 1 つ)の最後の行(距離・頭数・状態・札の並び)に、当日の内外の偏りが「強」のレースだけ、直前の画面と同じ札「内有利 強 nR から」「外有利 強 nR から」(`site_soon.bias_badge(side, True, n)`)を出す。
2. 強でないレース・記録の無いレース・対象外・確定がまだ無いレースには何も出さない(灰色の「偏り —」も出さない)。場の見出しの下の行(前残り・差し)は変えない。
3. 札の中身はレース詳細・直前の画面と同じ記録(発走時刻より前に計算した最後の記録)。計算・記録は変えない(読むだけ)。
   - 中央: `keiba_extra.db` の `track_bias_live`。レースの日が `BIAS_FROM`(2026-10-10)より前は出さない(レース詳細と同じ)。対象外(excluded)・b_day なし・favored が内外でない物は出さない。
   - 地方: `keiba_nar.db` の `nar_bias_live`(`site_nar.load_bias`)。stage が hidden・対象外・b_day なしは出さない。
4. 中央は表を 1 回だけ読んで全レースに配る(`load_bias_live` はレースごとに DB を開くので一覧には使わない。表は 618 行)。地方は `load_bias`(主キーで引く)をカードで呼ぶ。
5. レビューは省く(凍結・事前登録・台帳・DB の構造・外部へのアクセスのどれにも触らない。固定の `track_bias_live.py` は変えない)。

## 変更するファイル(まだ実装していない)

| ファイル | 中身 |
|---|---|
| `scripts/site_race.py` | `central_bias_strong(rows_all, path=EXTRA_DB)`: `row["bias_strong"]` = `{"side", "n"}` か None。`BIAS_FROM` を site_base から読む |
| `scripts/build_site.py` | `from site_race import` に名前を足す。build() の `central_corner` の次で呼ぶ |
| `scripts/site_day.py` | `race_row` が `r.get("bias_strong")` の札を marks の最後に足す(site_soon は関数の中で import。読めなければ出さない) |
| `scripts/site_nar.py` | `bias_extra(conn, r)` を足し、`card()` の extra の最後と、`day_page` の extra(今は reason だけで card の extra を上書きしている)に足す |
| `tests/test_phase263_bias_list.py`(新規) | 下の検証の 1 |

編集の順は上から(作り直しは作業中のフォルダのコードを読むので、途中の状態でも動く順にする)。

## 検証

1. テスト(合成のデータ): 後の計算が残る・発走後の計算は使わない・対象外・b_day なし・弱い・`BIAS_FROM` より前は出ない・DB や表が無ければ出ない、`race_row`・`nar_row` に札が出る / 出ない、地方の hidden。
2. 関係するテスト(test_build_site・test_phase74_site_mobile・test_site_soon・test_nar_predict・test_phase216・test_site_ui_spec_v1)。
3. 画面: `http://127.0.0.1:8765/` のホーム・中央・地方の開催日のページをスマホの幅で。2026-11-10 の地方は 59 レース中 18 レース(門別 4R〜12R・金沢など)に札が出るはず。中央は 11/07 が 8 レース。
4. `pin_guard check`。コミットは `git commit -- <パス>`。`reports/README.md` の表に 1 行。

## 今の状態

- 2026-11-10: 設計だけ(番号を取るために先にコミット)。実装・テストはまだ。
