# phase157 「抜けた馬 → 2 着候補の馬単」の形を直前の画面に(表示だけ)設計 v1

2026-10-29。`reports/hearing_2026-10-29b.md` 4 章の案 3(ユーザーの決定「1 → 3 → 2 → 4 の順」。案 1 = phase156 は済み)。予想・確率・判定・買い目・凍結(model_freeze の main・display)・Forward の登録・台帳の既存の行・印の記録(`data/signals/`)は変えない。reviewer は不要(表示だけ。CLAUDE.md)。**仮説ではない**(市場の人気だけで決める形。H 番号なし)。

## 1. 決定

| ID | 決定 |
|---|---|
| D1 | **S1(抜けた馬)の定義**: そのレースで単勝オッズが最も低い馬のオッズが **1.5 倍未満**(phase156 と同じ値 `S1_ODDS = 1.5`)。同じオッズは馬番の小さい順。2 着候補 = その次にオッズの低い 3 頭(2・3・4 番人気。良馬場でも同じ、ユーザーの決定 10/29)。 |
| D2 | **土台の行を `config/market_band_roi.json` に足す**(`scripts/market_band_roi.py`、1 回の再生成): 地域ごとに `s1 = {odds_lt: 1.5, races, exacta_234, place}`。exacta_234 = 馬単 抜けた馬 → 2・3・4 番人気 3 点(馬単の払戻の行が無い・出走 4 頭未満のレースは外す)、place = 抜けた馬の複勝 1 点。窓・人気・除外・区間は表の他の行と同じ(中央 2020-01〜2023-09、地方 2024-01〜2026-06、確定の人気・確定オッズ、ばんえい除く。**地方は芝も含む**ので phase156 の 77.3%・95.3%(ダートだけ)とわずかにずれ得る)。既存の行の値は同じ計算なので変えない(再生成の後に diff で確かめる)。 |
| D3 | **地方の直前のオッズ**: `site_signals.nar_live_odds(conn, rid, post_time)` を新設(発走 60 分前〜発走の最後の出馬表の単勝。`nar_popularity` はこれを使って人気を作る)。`site_signals.nar` の返り値に `"odds"`({馬番: 単勝})を足す。**記録(`record`)には渡さない**(info・by_num だけ。記録の中身は変わらない)。 |
| D4 | **材料**: `site_nar.soon_item`・`site_soon.jra_item` の item に `"s1"` を足す: `{num, frame, name, odds, rivals: [(num, frame, name)] }` か None。中央のオッズは予想の時点の発売中オッズ(`odds_json`、最大で約 1 時間前)、地方は D3。オッズが無ければ None。 |
| D5 | **表示**(`site_soon`): 直前の画面の注記の下に節「抜けた馬(単勝 1.5 倍未満)のレース」。今日のこれから発走する S1 のレースを発走順に 1 行ずつ(時刻・場 R・抜けた馬の馬番と名前と倍率・相手 = 2〜4 番人気の馬番・レースへのリンク)。節の頭に土台の行「馬単 抜けた馬→2〜4番人気 xx%・抜けた馬の複勝 yy%」(地域ごと、`site_market.s1_text`)。無ければ「該当なし」。発走の過ぎた行は既存の `data-post` の JS で隠す。カードにも S1 のレースなら 1 行「抜けた馬」(馬番 名前 倍率・相手の馬番・土台)。3 行サマリ(レース詳細)は変えない。 |
| D6 | **注記**: NOTE に「抜けた馬の行は、1 番人気の単勝が 1.5 倍未満のレースを市場の人気だけで並べた物。土台は開発期間の市場の平均(確定オッズで切った帯)で、買う時点では帯の中身が入れ替わる。買い目ではない」を足す。 |
| D7 | **変えない物**: `site_glance`、判定・買い目、`market_band_roi` の既存の行、印の記録、phase150 H106 の Forward(別の形。見ない)。 |

## 2. 限界(先に書く)

- 土台は確定オッズで切った帯の市場の平均。買う時点の 1.5 倍未満は確定で 1.5 倍以上になり得る(逆も)。地方 30 分前 → 確定は人気側に 0.76 倍(監査 E3)。
- 中央のオッズは予想の時点(最大で約 1 時間前)で、直前ではない。
- 相手を市場の 2〜4 番人気にする根拠は phase156 の土台(77%)だけ。ハナの見込みで選ぶ形(K1)は H106 の Forward の途中なので出さない。

## 3. 変更するファイル

- 変更: `scripts/market_band_roi.py`(S1 の行)、`config/market_band_roi.json`(再生成 1 回)、`scripts/site_market.py`(`S1_ODDS`・`standout`・`s1_text`)、`scripts/site_signals.py`(`nar_live_odds`・返り値の `odds`)、`scripts/site_nar.py`(`soon_item` の s1)、`scripts/site_soon.py`(jra_item の s1・節・カードの行・NOTE)
- テスト: `tests/test_site_market.py`(race_contrib の s1・standout・s1_text)、`tests/test_site_soon.py`(節とカードの行)
- 記録: `oos_ledger.md` 5 章(窓を読んだ記録 1 行 + 結果 1 行)、STATUS、`reports/README.md`、`reports/phase157_history.md`

## 4. 手順

1. テスト → 台帳に開始の行 → コミット → `uv run python scripts/market_band_roi.py` 1 回 → 既存の行が同じことを diff で確認 → 台帳の結果の行 → コミット。
2. サイトを作り直して直前の画面を目で確かめる(375px)。`model_freeze.json` の対象のハッシュが変わっていないこと(`git diff --stat` に対象のファイルが無い)。次の build_site から自動で反映(サーバーの入れ替えは不要)。
