# phase107 H068 の合わせ方を中央の平場に広げて影で記録 設計 v1(決定と手順だけ)

- 元: `reports/ideas_backlog.md`「今の予想と印の組み合わせ」案2(2026-10-25)。
- 記録だけ。A1 の確率・本命・買い目・見送り、サイトの表示、phase96(H068)・phase105 の記録は変えない。
- 凍結(model_freeze.json)・v3 の登録・固定のハッシュのファイル(graded_special.py・phase96 の計画書など)は変えない。graded_special は import して呼ぶだけ。
- レビュー: 仮説台帳・oos_ledger に追記の行を足すので reviewer に 1 回(6 章)。

## 1. 目的
- phase96 の「A1 の 3着内率 + 仮の量」の合わせ方が、重賞の外(件数の多い平場)でも A1 より 3着内の対数損失を良くするかを、前向きに記録して 1 回だけ見る(探索、α なし)。
- 2027-04 からの前向きの登録の候補選び(H003・H056・H006 の量を足す形が使えるか)の材料にする。採用は決めない。

## 2. 対象と量
- 対象: 中央の平地で重賞でないレース(重賞は H068 が扱うので外す)。A1 の発走前の予想(src が pre / auto)があるもの。
- 材料: phase96 の M2〜M5。M1(重賞の候補)は重賞だけの物なので使わない(cands を空で `graded_special.adjust` を呼ぶ)。
  - M2 前走逃げ勝ち −3pt(`prev_front_win`)、M3 当日の内外の偏りの delta_pt(`bias_deltas`、記録が無ければ使わない)、M4 予想で前 −0.7pt(`front_set`)、M5 前の馬は M3 ×1.5。和は ±8pt で頭打ち、0.01〜0.99 に収める。
- 量の値: phase96 の固定(`reports/phase96_logs/fixed.json` の amounts)と同じ。平場の結果を見て変えない。

## 3. 記録
- 置き場所: `data/shadow_special/YYYY-MM.jsonl` に追記だけ(DB の構造は変えない)。
- 1 行 = (race_id, predicted_at) ごとに 1 回。中身: 馬ごとの A1 の top3・材料の当たり(front_win・pos・bias の側と delta_pt)・特化の sp・人気。結果は書かない。
- 書くのは発走前に作ったサイトの時点だけ(phase105 の `site_signals.record` と同じ守り。発走後・一括の予想は書かない)。
- 期間: 2026-10-31(v3 の Forward と同じ開始)〜2027-03-31。固定の後の最初の開催日から。
- 同じ行に A1 の top3(adjust の前)と sp(adjust の後、馬ごとに 0.01〜0.99 に収めるだけで、レースの中で正規化しない。phase96 と同じ)を書く。
- M3 の出どころ: その時点で DB にある track_bias_live の最後の記録(作った時刻・n_prior・prior_race_ids も行に写す)。track_bias_live は作る時点で確定済みのレースだけから b_day を出す(phase39)。
- 評価に使う行: レースごとに、発走前の最後の 1 行(built_at < post_time の最大)。

## 3.1 対象・集計の細部(fixed.json に入れてハッシュの対象にする)
- 障害は外す。取消・除外の馬(着順が無い)は評価から外す。新馬戦も含める(前走の無い馬は M2 が当たらないだけ)。頭数の下限なし。
- M3 の記録が無いレースは M3・M5 を 0 とし、レースは外さない。印 has_bias を残して副に「M3 がある/ないレース」の別も出す。記録の無い開催日はそのまま欠け(補わない)。
- 1 つ抜いた版: M2・M3・M4・M5 の 4 本。
- ブートストラップ 2,000 回、seed 0、開催日のブロック。
- `graded_special.adjust` は cands を空で呼ぶ(M1 の項は cands の数だけ足すので 0。重賞かどうかで振る舞いは変わらない)。graded_special.py のハッシュは記録のたびと評価のときに phase96 の fixed.json と照らし、違えば書かない・止まる。

## 4. 途中で見ない仕組み
- サイトに欄・成績を出さない(記録だけ)。
- 評価は **2027-05-07 以降、H003・H009b の `--forward` を実行した後に 1 回**。理由: M2 は H003 の量そのもので、途中の成績から H003 の前向きの結果が推し量れるため。v3 の Forward(2027-03-31 終了、4 月に判定)とも重ならない。
- 評価のスクリプト `scripts/phase107_evaluate.py`: 固定のハッシュの一致・評価の印(1 回だけ)・日付と H003 の Forward の出力があることを確かめてから動く。開始の行を oos_ledger に先に書く。
- 量: 主 = 3着内の対数損失の差(特化 − A1、全馬、×1000/頭)、開催日のブロックのブートストラップ 2,000 回。副 = ◎ の 3着内率、材料を 1 つ抜いた版(M2〜M5)。

## 5. 手順
1. 実装: `scripts/shadow_special.py`(馬の行を作る・`graded_special.adjust` を呼ぶ・記録)。build_site.py の central_signals の近くで呼ぶ行を足すだけ。失敗しても今のサイトは作る(try/except)。
2. テスト: `tests/test_shadow_special.py`(重賞を外す・M1 を使わない・発走後は書かない・同じ予想を 2 回書かない・量が phase96 の固定と同じ)。
3. 固定: `reports/phase107_logs/fixed.json` に shadow_special.py・phase107_evaluate.py・この文書の sha256 と期間。hypothesis_registry に H076、oos_ledger に記録の行を追記。
4. 検証: 直近の開催日 1 日分でサイトを一時フォルダに作り、HTML の差が無いこと・記録の件数(発走時刻の無いレースを除く)・`model_freeze` の確認が通ることを確かめる。

## 5.1 決定(2026-10-25、ユーザー: 1〜3 は推奨どおり、4 は b)と実装の細部
- 量は phase96 と同じ・評価は 2027-05-07 以降で H003・H009b の forward.json の後・サイトに出さない。
- 4(b): phase96 の評価も同じ条件に遅らせる。`scripts/phase96_evaluate.py` に守りを足した(このファイルは phase96 の固定のハッシュの外。graded_special.py・計画書・fixed.json は変えていない)。oos_ledger に追記。
- 重賞かどうか: build_site の `graded_info` が例外なく動いたとき(`row["graded_known"]`)だけ判定し、重賞の索引が無いときは書かない。
- M3 は `load_bias_live`(発走時刻より前に計算した最後の記録)。サイトを作る時点で DB にある物だけなので、作った時刻より後の記録は入らない。
- 評価の前に oos_ledger に `phase107_evaluate_started` を含む開始の行を書く(スクリプトが確かめる)。
- 実装: `scripts/shadow_special.py`、`scripts/phase107_evaluate.py`、build_site.py(central_signals から呼ぶ・graded_known)、`tests/test_shadow_special.py`。固定 `reports/phase107_logs/fixed.json`。
- M3 の守りを 2 重に: 記録の時刻より後に計算した track_bias_live の記録は使わない(computed_at ≤ 記録の時刻)。
- 検証(2026-10-25、一時フォルダ、記録の時刻を予想の時刻 + 1 分にして 10/12〜10/24 で試した): 842 ページで記録あり・なしの差は生成の時刻だけ。記録 124 レース・1,608 頭、前走逃げ勝ち 17 頭、量 −4.9〜+1.9pt。テスト 16 件(新)と既存のサイトのテスト 80 件は通過。

## 6. レビューの指摘と対応
| 指摘 | 対応 |
|---|---|
| 重大1 評価に使う時点が未定・A1 の確率を同じ行に | 発走前の最後の 1 行。top3 と sp を同じ行に。正規化しない(3 章) |
| 重大2 M3 に後の情報が入らないか | track_bias_live は作る時点で確定済みのレースだけ。prior_race_ids と作った時刻を写す。記録の時刻より後に計算した記録は使わない(テストあり) |
| 重大3 phase106 でバイアスのページをやめた | d12e7bd はページだけで記録は残す(コミットの文)。開始の前に 10/31 の記録の有無を確かめる。欠けたら M3=0(3.1) |
| 重大4 phase96 は 3/31 に M2 込みで評価する | phase96 は変えない(固定)。ユーザーに伝えて判断を仰ぐ |
| 重大5 細部の不足 | 3.1 に記入、fixed.json の対象 |
