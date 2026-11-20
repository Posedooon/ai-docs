下書き(2026-11-20、無人の作業)。決めていない。

# 取消と中止の見分けの写しの一覧(P125)

読んだ元(HEAD 008fbfd8、読むだけ): `reports/issue_ledger.md:120`、`reports/fix_overview_2026-11-18_logs/issues_appendix.md:1970-1999`、`src/keiba_ai/results_rules.py:1-33`、`tests/test_results_rules.py` 全文、下の表の各行、固定の一覧(pinned_paths.txt)、`config/yosou3_model.json`・`config/three_views_model.json`・`config/phase314_refit.json` のファイルの欄、`scripts/a1_fixed_parts.py:66-69`、`reports/phase316_banei_sold_guard_design.md:19`、`reports/phase233_logs/registration.json`。
探し方: `fin… is None and …odds… is None` などの形・`is_scratched`・`NOT_STARTED =`・`"取消"` を scripts と src で grep(archive は外した)。

「固定」は pin_guard の固定の一覧。「版の印」は pin_guard の外で sha を持つ設定(予想3 など)。

## 1. 着順・オッズの列で見分ける(取消 = 着順もオッズも無い、中止 = 着順なし・オッズあり)

| 場所 | 決まり | 呼べるか | 固定・版の印 |
|---|---|---|---|
| `src/keiba_ai/results_rules.py:19-28` `is_scratched`・`scratched_numbers` | 本体。オッズ 0 は取消にしない | 呼べる | 固定に無い。版の印: `config/phase314_refit.json:32`・`a1_fixed_parts.py:68-69`(予想1 を直した別の版)。phase316 の照らす物の予定(設計 19 行) |
| `src/keiba_ai/model_v2.py:94-103` `split_runners` | 同じ | 呼べる | 凍結 main・v3・勘①(K1)・T3・地方 v4。版の印: 予想3。見張り済み(`test_results_rules.py`) |
| `scripts/oddscap/evaluate.py:95`(`results` の中) | 同じ | `results(race_id, src)` で呼べる | 固定に無い(T3 の道具)。見張り済み |
| `scripts/bets_settle.py:87-93` `scratched_of` | 同じ(SQL) | 呼べる | 固定に無い。**お金の経路**(自分の馬券の清算) |
| `scripts/site_race_level.py:133` | 同じ | 呼べない(読み込みの中の 1 行) | 版の印: 予想3。前走の相手の札(phase255)の記録の部品 |
| `scripts/site_yosou3.py:111` | 同じ(裏返し: 着順かオッズがあれば出走) | 呼べない | 固定にも版の印にも無い(付録は予想3 の版としているが、`config/yosou3_model.json` の欄に無い) |
| `src/keiba_ai/tracking.py:167` | **違いあり**: オッズ 0 も取消に数える(`not he[3]`) | 呼べない(`evaluate_predictions` の中) | 固定に無い。A1 の判定の集計(results_rules:4 が「変えない側」に挙げる) |
| `src/keiba_ai/nar_model.py:354` | **違いあり**: オッズだけで見る(オッズ 0・馬の ID なしも外す) | 呼べない(`_iter_races` の中) | 勘①(K1)。地方の予想の学習と予想 |
| `scripts/phase311_a1_rule_compare.py:49-51` `runners_of` | 同じ | 呼べる | 固定に無い(1 回だけの比べの道具) |
| `scripts/phase146_retro.py:175-176`(`Start.scratched`)・`:348` | 同じ | 175 は呼べる、348 は呼べない | 固定に無い(閉じた調べの道具) |

写しではなく本体を呼ぶ所: `weekend_batch.py:87-89`・`site_nar.py:133`・`site_base.py:97`・`banei_sold.py:269`・`signal_join.py:46,407`・`site_place_trial.py:23,118,128`・`a1_fixed_parts.py:104-116,396-406`・`phase314_refit.py:138-148`。このうち `signal_join.py`(phase272)と `site_place_trial.py`(phase183)は固定に入っているが、呼ぶ先の results_rules.py はその登録に無い(phase183 の側は P167。phase272 の側の行は問題台帳を grep した範囲では見当たらない)。

## 2. JV の異常の印で見分ける(取消・発走除外・競走除外 = 走っていない、中止・失格 = 走って着外)

| 場所 | 決まり | 呼べるか | 固定・版の印 |
|---|---|---|---|
| `src/keiba_ai/jvdata.py:238-239` `entry_row` | 取消 3 つはオッズを空に、中止・失格は着順を空に(1 章の約束に写す) | 呼べる | 固定に無い(付録は phase233 の登録としているが、登録にあるのは `scripts/training/jvdata.py` で、取消の語は無い) |
| `scripts/site_race_level.py:29-30`(使う所 :120-122) | 同じ 3 つ + 着順を使う印(なし・降着・再騎乗) | 定数は import できる | 版の印: 予想3 |
| `scripts/yosou3_features.py:51-52`(:315-316) | 同じ | 定数は import できる | 版の印: 予想3・3 つの見方(`config/three_views_model.json`) |
| `scripts/phase214_sale_price.py:55-56`(:188,284,335) | 同じ | 定数は import できる | phase233。版の印: 予想3。`site_unwon.py:41` はこの定数を使う |
| `scripts/site_handicap.py:25`(:126 の SQL) | 同じ 3 つ(着順の印は無い) | 定数は import できる | 固定に無い(ハンデ差の札の記録の部品) |
| `scripts/site_blinker.py:26` `NOT_RUN` | **違いあり**: 取消・競走除外だけで発走除外が無い(C-2) | 定数は import できる | 固定に無い(初ブリンカーの札) |
| `scripts/jvhist/rules.py:94`(SQL)・`retro_common.py:93`(`runners_pre` の中) | 同じ 3 つ(着順の印は無い) | rules は SQL の中、retro_common は `runners_pre` で呼べる | 固定に無い(付録に無い。今回の grep で見つけた。`records.py:20` は印の番号の表で、`jvdata.py:30` と同じ) |
| `scripts/phase294_going_ai.py:72-73` | 同じ | 定数は import できる | 固定に無い(閉じた調べ) |

## 3. ほかの扱い(取消と中止を分けない・発走前の表示)

| 場所 | 決まり | 固定 |
|---|---|---|
| `src/keiba_ai/backtest.py:142` | 着順の空いた馬が 1 頭でもいるレースを丸ごと外す(予想1 の履歴。P01) | T3 |
| `src/keiba_ai/backtest_bets.py:110` | 同じ | 版の印: `config/phase314_refit.json` |
| `src/keiba_ai/odds.py:72,178` | 発走前のオッズの語(取消・取り消し・除外・中止)を取消に数える | T3 |
| `src/keiba_ai/cli.py:303-307,317-320` | 発走前の表示で外す(元が JRA なら外さない) | T3 |
| `src/keiba_ai/nar.py:191,212-213` | 地方の出馬表は Cancel の class と語(取消・除外)。「中止」は取消に数えない | 勘①(K1)・地方 v4 |

## 4. 今の食い違い(コードを読んだ範囲)

- 本番に効くのは付録どおり予想1 の件(3 章の backtest、P01)。
- 1 章の tracking.py と nar_model.py はオッズ 0 の扱いが本体と違う(本体の説明 :20-21 では 2026-10-27 に中央・地方とも 0 件)。
- 2 章の site_blinker.py は発走除外を走に数える(C-2)。
- それ以外の写しは、今は同じ答え。

## 5. 見張りのテストの案(先に本数: 2 本、任意 1 本)

置き場所は `tests/test_results_rules.py`(固定の外。テストを足すだけで固定のファイルは変えない)。閉じた調べの道具(phase311・phase146・phase294)は見張らない(棚卸しの候補)。

1. 「列で見分ける写しのうち、走っている物(`bets_settle.scratched_of`、`jvdata.entry_row` を通した行)が `results_rules.is_scratched` と違う答えを出すようになったら落ちる」: 今の `ROWS`(着・中止・取消)を使う。お金の経路の bets_settle を含む。
2. 「JV の取消の印の集まりが 1 か所だけ替わったら落ちる」: `site_race_level`・`yosou3_features`・`phase214_sale_price`・`site_handicap` の `NOT_STARTED` と、`jvdata.entry_row` がオッズを空にする印の集まりが同じ。site_blinker は C-2 を直すときに足す。
3. (任意)「新しいファイルに列の取消の決まりを手で書いたら落ちる」: scripts と src の中の形を数え、1 章の表に無い場所が出たら落ちる。形の読み違いで落ちやすいので ★ は付けない。

## 6. 決めてほしいこと

1. テスト 1・2 を足すか(固定に触らないので事前登録の前でも後でも足せる)。3 も足すか。
2. 寄せる直し(results_rules に集める)は、phase314 の事前登録の後〜2027-04-30 は results_rules.py を変えると予想1 を直した別の版の記録が止まる(問題台帳 120 行)。直すなら寄せる側(呼ぶ側)だけにするか、2027-05 以降に回すか。
3. phase272 の側の受け皿(signal_join.py が呼ぶ results_rules.py が登録に無い)を問題台帳に 1 行足すか。
