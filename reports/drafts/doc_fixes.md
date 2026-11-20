下書き(2026-11-20、無人の作業)。決めていない。

# 古い設計書の食い違いの直しの表(N-B1-1・N-B1-2・N-B7-1・N-B10-1・P12・P132 の残り・P159)

- 読んだ元: `reports/fix_overview_2026-11-18_logs/issues_appendix.md:251-269`(P12)・`:1575-1599`(P132)・`:2117-2127`(N-B1-1・N-B1-2)・`:2195-2199`(N-B7-1)・`:2227-2231`(N-B10-1)。`reports/issue_ledger.md:43,105,159`。
- 設計書の行: `phase43_h010_jockey_condition_design.md:234-235`・`phase55_feature_group_comparison_design.md:34,127`・`archive/phase70_manual_weights_design.md:8,23`・`phase311_central_output_fix_design.md:7-106`・`phase239_up_wide_plan_design.md:36-51`・`phase48_odds_capture_design.md:521-528`・`phase314_a1_fixed_shadow_design.md:130-136`・`phase317_guard_gaps_design.md:96-108`・`phase271_eval_order_design.md:125`。
- コードの行: `src/keiba_ai/cli.py:218-227,346-355,378-420`・`backtest.py:125-139`・`optimize.py:105-158`・`scripts/ipat_buy.py:376-388`・`phase311_a1_rule_compare.py:80-97`・`a1_fixed_parts.py:64-69,360-375,440-476`・`a1_fixed_shadow.py:128-141`(と probe・no_t3 の grep)・`eval_order.py:220-289`・`config/eval_order.json:900-921`・`reports/model_freeze.json:1-27`・`config/model_v2.json:196-223`・`config/predict_modules.json`(grep で行番号だけ)。
- 決まり: 既存の行は消さず、**日付つきの注記を足す**(付録 P12・P132 の案と同じ)。コードの文字列(P132)だけは置き換え。
- 固定の対象か: どの行も pinned_paths.txt に無い(固定の .md は phase107・phase95・phase96 の 3 本だけ)。
- 印: **確** = 今日コードか文書を読んで確かめた。**写** = 付録を写した(今日は読んでいない)。

## 1. 表

| ID | 直すファイル:行 | 今の文(抜粋) | 足す注記・直す文の案 | 確かめ |
|---|---|---|---|---|
| N-B1-1 (a) | `reports/phase43_h010_jockey_condition_design.md`:235 の後に 1 行 | 「本番の A1 は同じ日の先のレースの track_bias を使うので、それとの違いを記録する。」 | 「注記(2026-11-2x): 本番の予想1 も当日の track_bias は中立。before_date が開催日で(cli.py:224)、履歴は build_feature_history(cli.py:352)で作り、同じ日のレースは履歴から外れる(backtest.py:132-136)。この節の比べは本番と同じ中立の上で、『違いを記録する』は当たらない(問題台帳 N-B1-1)。」 | 確(cli.py:224,352・backtest.py:132-136)。写(track_bias が同じ日の先のレースから作られる点。features.py は読んでいない) |
| N-B1-1 (b) | `reports/phase55_feature_group_comparison_design.md`:34 の後に 1 行 | 「本番の A1 は同じ日の先のレースの偏りを使う。…(要確認。phase43 は中立値で作った)。」 | 「注記(2026-11-2x): 要確認の答え。本番の A1 は当日の偏りを使わない(中立。phase43 13.4 の注記と同じ根拠)。一方、再現の側(optimize.build_training_rows・backtest_bets.load_race_cases)は 1 レースごとに履歴を更新するので、枠番が DB にあれば当日の偏りが効く。本番と再現が逆の向きで食い違う(:127 の中3 の前提も同じ。問題台帳 N-B1-1)。」 | 確(optimize.py:140-156 の毎レースの update)。写(backtest_bets.py:104-145、track_bias が同じ日の先のレースから作られる点は features.py を読んでいない) |
| N-B1-1 (c) | `reports/archive/phase70_manual_weights_design.md`:24 の後に 1 行 | 表の行「track_bias(過去は常に中立)」 | 「注記(2026-11-2x): 『過去は常に中立』は、:8 の経路(optimize.build_training_rows)では成り立たない。この経路は 1 レースごとに履歴を更新するので、枠番が DB にあれば同じ日の先のレースの偏りが効く。本番の予想1 は当日を中立に扱う(cli.py:224・backtest.py:132-136)。M005 の読みの前提の違い(問題台帳 N-B1-1)。」 | 確・写は (b) と同じ |
| N-B1-2・P12 (1) | `reports/phase311_central_output_fix_design.md`:84 の後(5c の末尾)に 1 行 | :25 の A-2 の行「…`config/model_v2.json` の calibration.a1 の作り直し。…」 | 「注記(2026-11-2x): A-2 の『model_v2.json の calibration.a1 の作り直し』は要らない。calibration.a1 は model_v2.json の :201-211 にある。中は v2 :202 と a1 :207 で、本番が読む一番上の calibration(:676)とは別。予想2 の学びの中で、比べる相手に当てた値。src・scripts に読み手は無い。本番の予想1 は λ=1(cli.py:398)、β は betting_rules.json から取る。触ると凍結 main(model_freeze.json:11)と v3 の登録(v3_forward_registration.json:25)を余計に止める(問題台帳 P12 (1)・N-B1-2)。」 | 確(model_v2.json:196-223 を読んだ。:219 の a1 は「tau_by_block(参考)」の子で別。読み手の grep 0 件・cli.py:398・model_freeze.json:11)。写(:201 の親が metrics であること・v3_forward_registration.json:25・model_v2.py・train_v2.py の作り方) |
| P12 (2) | 同じファイル :80 の後に 1 行 | 「凍結の設定・コードを変えると、夜の一括…と朝の予想(T3…)が止まる。`backtest.py`・`features.py`・`model.py` は T3 の基準(predict_modules.json)にも入る。」 | 「注記(**2026-11-20 時点**): backtest.py は凍結 main のコード(model_freeze.json:13-22)に無く、T3 の基準だけにある。backtest.py だけを変えると止まるのは T3 で、夜の一括は止まらない。T3 の止まり方: 作業ツリーが汚れている間は morning.py:125-130、コミットの後は model_mismatch。**守りの穴(phase317)の ④⑤ が入ると変わる**: backtest・betting・bias・rating が凍結 main に入り、夜の一括も T3 の基準とのずれで止まる(phase317 1.4)。その後はこの注記は古い。」 | 確(model_freeze.json:13-22・phase317 1.4)。写(morning.py・capture.py の行) |
| P12 (3) | 同じファイル :83 の後に 1 行 | 「変わらない: 印の重なり・…・v3 の人気(予想1 の行とオッズを運ぶだけ)。…」 | 「注記(2026-11-2x): 次の 2 つも予想1(is_primary=1)の行を読む。上がり好走のワイドの自動購入の馬の一覧と取消(plan_up_wide.py:63-76,220-236)と、当日の中央の出馬表(site_today_card.py:45-67)。A-2 で変わるのは勝率の値だけで、馬の集合・名前・取消の名前は変わらないので『変わらない』側。ただし予想1 の記録が欠けると(jra_live が止まると)、そのレースは買わない・出ない(問題台帳 P12 (3))。」 | 写 |
| N-B10-1 | 同じファイル :106 の後(5d の末尾)に 1 行 | 5d の「今の決まり」の腕の数字(:102-106) | 「注記(2026-11-2x): 比べの道具は keiba.db の entries の jockey_name(印 + 3 文字まで)で予想1 の履歴を作る(phase311_a1_rule_compare.py:91-94)。本番の予想1 は出馬表の名前のまま引く(cli.py:383。名前をそろえるのは予想2 の回だけ、:418-420)。そのため 4 文字以上の騎手は、本番では既定値になる。2 つの腕の差は同じ名前の上なので向きは保たれるが、『今の決まり』の腕の数字は今の本番の姿としては読めない。1 (b) の ◎ が 91% しか合わない件の原因の候補にもなるが、1 (b) の道具はリポジトリに無いので確かめられない(問題台帳 N-B10-1)。」 | 確(道具 :91-94・cli.py:383,418-420)。写(91% の件) |
| N-B7-1 (a) | `reports/phase239_up_wide_plan_design.md`:44 の後(4 章の表の後)に 1 行 | :40 の指摘 1「…unknown なら STOP で他の戦略も止まる」 | 「注記(2026-11-2x): 11/08 の phase243 から、place は不明(rc ≠ 0)でも STOP を書かない。その鍵はその日は送り直さず、上限に数えて次を送る(ipat_buy.py:381-385)。指摘 1 の『STOP で他の戦略も止まる』は phase243 の前の動き(問題台帳 N-B7-1)。」 | 確(ipat_buy.py:383 の注記) |
| N-B7-1 (b) | 同じファイル :49 の後に 1 行 | 「…『unknown』(rc ≠ 0 → STOP で全部止まる)で返すかは確かめていない。」 | 「注記(2026-11-2x): 『rc ≠ 0 → STOP で全部止まる』は phase243 の前の動き。今は止まらず、その鍵を上限に数えて次を送る(ipat_buy.py:381-385)。台帳の unknown を見る手順はそのまま(問題台帳 N-B7-1)。」 | 確 |
| N-B7-1 (c) | メモリ `phase239-up-wide-plan.md`:21(**リポジトリの外。本体が直す**) | 「…『断り』と『unknown』(→ STOP)のどちらで返すか。…」 | 「(→ STOP)」を「(phase243 から STOP は書かず、上限に数えて次へ)」に | 確(メモリの行を grep) |
| P132 ③-1 | `scripts/eval_order.py`:284(コードの文字列。置き換え) | `"closed": "H006 は 1 回目で決着(登録どおり行わない。済み扱いの行で済みにする)"` | `"closed": "H006 は 1 回目で決着(登録どおり行わない)"`。済み扱いの行が無くても、:226-227 で自動で「行わない」になる。:384 の言い方とそろう。テストにこの文字列は無い(tests の grep 0 件)。 | 確 |
| P132 ③-2 | `config/eval_order.json`:911・914(v5_train の行) | needs `"done:h028_29"` と needs_text「…h028_29(使うなら)」 | 案を並べるだけ(ユーザーの決め次第)。(ア) 地方 v5 の設計で h028_29 を使わないと決めたら、needs から外し、needs_text を「v4 の終わり・設計の固定」に。(イ) 使うと決めたら、needs_text の「(使うなら)」を外す。(ウ) **決めるまで何もしない**(おすすめ。:912 の tool が空で今は開かず、実害は無い。phase271 設計:125 も「地方 v5 の設計で使わないと決めたら外す」)。 | 確 |
| P159 | 置き場は 4 つの候補(下の 2 章) | (手順の文が無い) | 下の 2 章の 1 行 | 確(a1_fixed_parts.py・predict_modules.json の grep) |

## 2. P159 の 1 行

### 2.1 文の案

> 事前登録(phase314)の後に、T3 の基準(predict_modules.json)か凍結を作り直すときは、先に 2 つを見る。
> ① 予想1 の計算のコードの直しで `a1_fixed_parts.probe_digest()` が前後で替わるか。これは見本の入力で予想1 を 1 回動かした出力のハッシュ(:366-374)。
> ② `OWN_FILES`(:68-69)に触るか。results_rules.py・jockey_names.py を含み、jockey_names.py は T3 の基準にもある。
> どちらかが替わると、その日から修正版の記録の行は「version」で判定の外になる(:472-475)。そのときは作り直しの前に、残りの件数への影響をユーザーに伝える(問題台帳 P159)。
> もう 1 つ。予想の経路のコードを替えてから T3 の基準を作り直すまでの間は、T3 の行が ok でなくなる(model_mismatch)。その間の日は no_t3 で判定の外になる(a1_fixed_shadow.py:295、a1_fixed_parts.py:451-452)。替えたら、開催日の朝より前に作り直す。
> 中身の同じファイルを凍結の一覧に足すだけ(phase317 1.4 の 1)なら、① も ② も替わらない。

- 判定から外す理由は a1_fixed_parts.py:451-475 で全部見た。
  - 版に関わるのは version(own・probe)と no_t3・current_(T3 の記録との一致)。
  - 記録の module_digest(T3 の基準のファイルの sha をまとめた値、a1_fixed_shadow.py:130-140)は「行に残すだけで、判定の対象に入れるかには使わない」。

- 最後の文の根拠: probe は出力のハッシュで、設定のファイルを読まない(:367-369)。`OWN_FILES` に model_freeze.json・predict_modules.json は無い。
- この最後の文は読み方の上だけで、走らせて確かめてはいない。
- ① の注意: phase314 の注記(:133)は「コードが変われば値も変わる」と書く。実際は出力が替わるときだけ替わる。
  - 例: 11/11 の phase265 の cli.py の直しは予想2 の回だけ。こういう直しは probe を替えない見込み。

### 2.2 置き場の候補(決めない)

| 候補 | 中身 | 注意 |
|---|---|---|
| (A) `reports/phase48_odds_capture_design.md` 19.1 の末尾(:528 の後) | T3 の基準の作り直しの記録が並ぶ所 | 文書だけ |
| (B) `reports/phase317_guard_gaps_design.md` 3 章の ⑤ の前(:105) | 凍結の作り直しの段 | 文書だけ。phase317 は reviewer の前なので、要約(5 章)に入れるかも一緒に |
| (C) `scripts/pin_guard.py`:227(T3)と :185・:187(凍結)の直し方の文 | 固定の警告に出る | コード。11/24〜12/03 は phase314 の事前登録と phase317 ① が同じ pin_guard.py を触る(phase314:134、phase317:108)ので、重ねない日に |
| (D) メモリ `t3-predict-modules-baseline.md` の How to apply | 会話の始めに読まれる | リポジトリの外。本体が直す |

- おすすめの印: (A) と (B)。コードに触らず、作り直しの手順を読む所に置ける。

## 3. 優先の目安(付録・台帳から)

- P12: Q1 は A-3 に決まった(ff364f8c)ので急がない(issue_ledger:43)。ただし (2) の注記は phase317 の ④⑤ の前に入れないと、入れた時点で古くなる。
- N-B7-1: 上がり好走のワイドの自動購入の影響の見積もりが今の動きと逆になる。文書だけ。
- P132 ③: 春の評価の順番の表(phase271)の言葉だけ。実害なし。

## 使った grep・コマンド

```
Grep "track_bias|same_day|neutral" src/keiba_ai/cli.py        # 0 件(当日の偏りの扱いは before_date と :416 の文で見た)
Grep "\[.calibration.\]\s*\[.a1|calibration\.a1|calibration.\)\.get\(.a1|metrics.\]\[.calibration" src scripts   # 0 件
Grep "\"calibration\"|\"a1\"" config/model_v2.json            # 201・207・219・427・676
Grep "\"modules\"|keiba_ai\.(jockey_names|cli|parser|backtest)\"" config/predict_modules.json   # jockey_names は 40 行
Grep "済み扱いの行で済みにする|1 回目で決着" tests scripts config reports   # tests は 0 件
Grep "STOP" memory/phase239-up-wide-plan.md                   # 21 行
Grep "own_sha256|OWN|def own|\"own\"" scripts/a1_fixed_parts.py
Grep "return False, \"|module_digest|t3_digest|modules_sha" scripts/a1_fixed_*.py
Grep "no_t3|match_t3|model_mismatch" scripts/a1_fixed_shadow.py
Grep "probe" scripts/a1_fixed_shadow.py
```
