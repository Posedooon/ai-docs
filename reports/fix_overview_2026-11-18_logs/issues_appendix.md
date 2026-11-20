# 付録: 問題ごとの詳しい記録(2026-11-18、commit e94eec4 の時点、読むだけの調べ)

- 本文は `reports/fix_overview_2026-11-18.md`。この付録は、束ねた 96 の問題を今のコードで確かめ直した結果をそのまま並べた物(調べのエージェントの記述。根拠の印 code_today = 今日コードで確かめた、doc:<名>@<日付> = 文書からの引用)。
- 判定: confirmed = 成り立つ / partly = 一部だけ成り立つ / resolved = 直っている / cannot_tell = コードだけでは言えない。refuted(成り立たない)は 0 件。

## B1 中央 予想1(A1)の中身

### P01 予想1(A1)の履歴が取消・中止の馬が 1 頭でもいるレースを丸ごと落とす(本番の材料・線と温度の再現・calibrate の 3 か所)

- **判定**: confirmed
- **今のコードの状態**: 今日のコードでも 5 か所で「着順の空いた馬が 1 頭でもいればレースごと飛ばす」: 本番の履歴 backtest.py:142-143(build_feature_history)、研究の walk-forward backtest.py:226-228、バイアスの検定 backtest.py:544、線と温度の再現 backtest_bets.py:110-111、calibrate の再現 optimize.py:93-94(calibration.py:82-83 は「build_training_rows の段階で除外済み」という説明文で、自分では外していない。前の調べの「calibration.py にもある」は言い方の誤り) [code_today]。どのファイルも 0848a71(改行の入れ直しで中身の差なし)の後に変わっていない [git log、code_today]。予想2 は split_runners(model_v2.py:94-103)で馬ごとに分け、予想1 由来の 8 列は着順のある馬だけ更新し(model_v2.py:360-367)、障害は丸ごと更新しない(model_v2.py:321-322)。地方の予想は中止を 99 位で残す(nar_model.py:414) [code_today]。障害では予想2 の記録も中身は予想1 の計算: 夜の一括は予想2 を adopted=True にして呼び(weekend_batch.py:140)、障害なら予想2 を使わず予想1 で計算する(cli.py:404-405) [code_today]
- **分類**: A+C
- **深刻度**: 中(障害だけは大)。予想: 10/03〜11/15 の 456 レースで決まりを馬ごとにすると ◎ が 74(16.2%。平地 65 = 14.8%、障害 9/17)替わる。これは誤りの大きさではなく決まりへの敏感さ [doc:phase311_central_output_fix_design@2026-11-18 1(b)・6 章 4]。過去 2021〜2023 の比べで平地の ◎ の 3着内率は +0.15pt [−0.42, +0.71] で差を確認できない、勝率 +0.54pt [+0.09, +0.99]、対数損失 −0.0114 で直すと良い向き。障害は 3着内 +5.01pt [0.00, +9.97]・勝率 +5.54pt [+1.84, +9.64] [doc:phase311@2026-11-18 5d]。判定: 平地で札が出る 106 のうち 8 が見送りに、見送り 333 のうち 10 が買いに、信頼度の文字は 98 のうち 18 で替わる [doc:phase311@2026-11-18 1(b)]。外れるレースは keiba.db の 1,100/10,839(10.1%)、障害 43%・オープン 14% [doc:phase311@2026-11-18 1(b)]。お金: 自動投票の IPAT・期間の印・直前の急落は予想1 を読まない [doc:phase311@2026-11-18 5c]
- **お金の経路**: 入る。「予想1 買い判定」の札・買い目A/B・札 R9 → 目安の買い 複勝(11/21 から)。障害では予想2 の記録の ◎ も予想1 の計算なので、上がり好走のワイドの自動購入が障害を対象にするなら入る(P08)。IPAT の自動投票・期間の印・直前の急落は読まない(doc:phase311 5c)
- **影響**: 予想1 のタブ(◎・印・買い目A/B・判定・信頼度)、「予想1 買い判定」の札(site_day.py:84 で a1_signal と目安の買いをつなぐ、code_today)、札 R9(site_fade.py:163-167,192 が予想1 の勝率の最大を読む、code_today)→ 目安 2 → 目安の買い 複勝(11/21 から)、障害の主の欄と障害の予想2 の記録(上がり好走のワイドの ◎ に入りうる = P08)、本命の記録(is_primary)、重賞特化 p96・平場の合わせ方 p107・騎手補正の試し 段 B の土台、成績・期待値・日別のページ
- **直し方の案**: A-3 今のまま出し重みの直し(R4)で線・温度と一緒に作り直す / A-J A-3 + 障害だけ主の欄の印と札を控える / A-1 札を画面から外す(11/14 の決定の取り消し、site_day.py:84 で目安の買いとつながる)/ A-2 凍結を外して今すぐ直す(レビュー必須の別の設計)。直した決まりは「取消は頭数から外し、中止は最下位」
- **触るファイル**: src/keiba_ai/backtest.py(build_feature_history)・src/keiba_ai/backtest_bets.py・src/keiba_ai/optimize.py をそろえて直し、config/betting_rules.json(β・線)と config/calibration.json を作り直す。config/predict_modules.json(T3 の基準)の作り直し。features.py には触らなくてよい(直した決まりの実装例は scripts/phase311_a1_rule_compare.py:54-73 の update_rule の "fix"、code_today)
- **触ると止まる物**: backtest.py だけ: T3 の基準(predict_modules.json:8-10)と pin_guard の T3 の元だけが止める。凍結 main(model_freeze.json:13-22 に backtest.py は無い)・v3 の登録(v3_forward_registration.json:5-21 に無い)・K1(h106_rebase_1.json は features.py・model.py・nar_model.py だけ)は止まらない [code_today]。betting_rules.json・calibration.json を作り直すと: 凍結 main(model_freeze.json:8,10)→ 夜の一括 weekend_batch.py:55-63 と朝の予想 morning.py:114-119 が止まる、v3 の登録(v3_forward_registration.json:26 betting_rules.json)が止まる、pin_guard [code_today]。backtest_bets.py・optimize.py はどの固定にも無い(predict_modules.json と登録の grep で 0 件、code_today)。前向きの記録 p96・p107・段 B は止まらず新旧が混ざる [doc:phase311@2026-11-18 5c]
- **別の版で横に作れるか**: できる。履歴を馬ごとに作る新しい関数(別のファイル)と、別の名前の基準ファイル(betting_rules.json とは別)を作り、影の予想1' として別の種類で記録すれば、凍結・T3・v3・K1 に触れない。phase311 の A-3(重みの直しの設計で一緒に作り直す)がこの形
- **再検証**: β(betting_rules.json:14 = 6.0547)・見送りの線 skip_cutoff・信頼度の線 grade_cutoffs・calibration.json のゲートの数字、回帰の確かめ(reports/phase13_logs/regression_before.json)、T3 の基準、札 R9 の根拠(fade_check.py:191・phase116_payout_explore.py:290 は load_race_cases の再現を読む、code_today)と目安 2、p96・p107・段 B の土台、成績・期待値のページ(版を分けずに足すので新旧が混ざる)
- **先に要る物**: P02(線と温度を一緒に作り直さないと逆向きの食い違い), P16(凍結の見張りの穴), P125(取消と中止の見分け)
- **これを待つ物**: P08, P11, P105
- **要る窓**: 5d は中央 2021-01〜2023-12(読み込み 2020〜、何度目かの読み)で使った。2024-01〜03 は phase312 の門に残す(P100)。10/03 以降の記録は p96・p107・段 B と重なるので結果を開けない(5d)。線と温度を作り直すなら元の訓練 2023-10-01〜2025-11-01(betting_rules.json:9-12)を読み直すことになり、2025 は使い切り(P109)
- **相談待ち**: phase311 の Q1(doc:phase311@2026-11-18 5 章・5b:75「答えの前に変えない」、STATUS.md:45)。ユーザーが求めた A-2 の影響の一覧(5c)と過去の比べ(5d)は出し済み
- **優先**: 待ち: phase311 の Q1(A-3・A-J・A-1・A-2)のユーザーの答えが先。おすすめの A-3 なら直るのは早くて 2027-04 以降
- **根拠**: backtest.py:111-172,218-228,544 code_today / backtest_bets.py:92-146 code_today / optimize.py:83-158 code_today / calibration.py:78-108 code_today / model_v2.py:94-103,319-367 code_today / nar_model.py:414 code_today / cli.py:352,378-395,401-416 code_today / weekend_batch.py:46,140 code_today / site_fade.py:163-167,192 code_today / site_day.py:84 code_today / doc:phase311_central_output_fix_design@2026-11-18(1(b)・2 章・5c・5d)/ doc:audit_factor_coverage_2026-11-17@2026-11-17 l.65,368(未コミット)

### P02 予想1 の見送りの線と温度は、当日の偏り・同じ日の前のレースの騎手と時計の基準が効く再現で当てたが、本番は当日の偏りが常に中立(直すなら線・温度も作り直し、直さないと逆向きの食い違い)

- **判定**: partly
- **今のコードの状態**: 成り立つ部分: 線と温度の再現は 1 レースごとに「採点 → 更新」で、同じ日の前のレースが入る(backtest_bets.py:104-145、optimize.py:109-124,140-156)。本番は開催日を before_date にして当日を丸ごと外す(cli.py:224,352 → backtest.py:132-136)ので、(場・芝ダ・日付)の集計が無く track_bias は全馬 0.5(features.py:256-263)、softmax で消える(betting.py:23-26) [code_today]。騎手の成績も直近 5 騎乗(features.py:250-251,334-335)なので、再現では同じ日の前の騎乗が入り、本番では入らない [code_today]。成り立たない部分: 「時計の基準にも当日の分が入る」は誤り。time_index は馬自身の過去走の指数の平均(features.py:253-254)で、指数は過去走の更新の時に作られる(features.py:337-346)。同じ日の前のレースは基準の統計を動かすだけで、その日の採点には効かないので、再現と本番で同じ値になる [code_today]。また「model_v2.json の calibration.a1 も丸ごと外す履歴で作られた」(E-designs-2)も誤り: calibration.a1 は予想2 の日ごとに更新・馬ごと・障害を外した履歴の上の予想1 で当てた物(model_v2.py:426-474、train_v2.py:82-85,219-228)で、本番の予想1 はこれを読まない(予想1 で計算する回は λ=1、cli.py:398。src・scripts に読み手なし) [code_today]。予想2 は同じ理由で track_bias を初めから外していた(model_v2.py:42「日付単位更新で常に中立値になるため除外、R3」、train_v2.py:287「同日リークなし」) [code_today]。本番の β は betting_rules.json:14 の 6.0547(cli.py:256-259)で、calibration.json:4 と同じ値
- **分類**: A+C
- **深刻度**: 未測定(doc:phase311_central_output_fix_design@2026-11-18 1(b)「線と温度の作りのずれ(当日の偏り)は測っていない」)。関係しうる既存の数字: 本番の中央の見送りは 75〜78%(10 月の設計上の見込み ≈ 60%、実際 130/173 = 75%)で差の約 15pt の理由は分けていない [doc:deep_dive_2026-10-28_logs/lenses/L2.json:73,304]、見送り 472/618 = 76% [doc:audit_2026-10-27_logs/audit_tests_data.md:99]。本番の点数が再現より平らなら自信スコアが下がり見送りが増える向きと合うが、原因の確かめではない。確率の順位(◎)は動かない(全馬に同じ値のため)
- **お金の経路**: 入る(「予想1 買い判定」の札と買い目A の判定の線)。自動購入は予想1 を読まない(doc:phase311 5c)
- **影響**: config/betting_rules.json の β・見送りの線・信頼度の線、config/calibration.json(どちらも凍結 main)→ 予想1 の判定・信頼度・「予想1 買い判定」の札・買い目A の確率の数字。札 R9 は勝率の最大の馬を見るので β の大きさには左右されないが、R9 の根拠の研究が再現(track_bias が効く)の上にある(P11)
- **直し方の案**: (1) 線・温度を日ごとの更新の再現で作り直す(A-3 の中、凍結の対象)/(2) 本番で当日の偏りを使う(H006 の後)/(3) 予想2 と同じく track_bias を材料から外す(重みの直しの中)
- **触るファイル**: 線と温度を作る側を日ごとの更新にそろえる: src/keiba_ai/backtest_bets.py(load_race_cases)・src/keiba_ai/optimize.py(build_training_rows)→ config/betting_rules.json・config/calibration.json を作り直す。逆に本番で当日の偏りを使う案は、当日の結果の取り込みが要り、H006 の後(doc:improvement_policy_2026-11-18 1 章、未コミット)
- **触ると止まる物**: backtest_bets.py・optimize.py はどの固定にも無い(predict_modules.json・凍結・登録の grep で 0 件、code_today)ので道具の直しだけなら何も止まらない。作り直した betting_rules.json・calibration.json を入れると凍結 main(model_freeze.json:8,10)→ weekend_batch.py:55-63・morning.py:114-119 が止まる。v3 の登録(v3_forward_registration.json:26)が止まる。pin_guard。calibration.a1 は作り直し不要なので model_v2.json に触る必要は無い(触れば model_freeze.json:11・v3_forward_registration.json:25 まで余計に止まる)
- **別の版で横に作れるか**: できる。日ごとに更新する再現の関数を新しいファイルに作り、結果を別の名前の基準ファイルに書けば、凍結の物を変えずに線と温度の違いを並べられる(影の予想1' 用)。点数の広がりの違いだけなら着順を読まずに数えられる形もあるが、β の当て直しは勝ち馬を読む
- **再検証**: β・skip_cutoff・grade_cutoffs・calibration.json のゲートの数字、札 R9 の根拠(再現の上で作った)、回帰の確かめ、見送りの割合の点検(P07)
- **先に要る物**: P01, P06(再現の側の枠の群の歪み), P120(本番の予想1 は出馬表の長い騎手名で成績を引き、再現は DB の短い名前で引く = 同じ形の食い違い。new_findings 3)
- **これを待つ物**: P07, P11
- **要る窓**: 作り直すなら元の訓練 2023-10-01〜2025-11-01 を読み直す(何度も読んだ窓、2025 は使い切り = P109)。取り置きの 2026-01〜09 は使わない
- **相談待ち**: phase311 の Q1(doc:phase311@2026-11-18 5 章、STATUS.md:45)。当日の偏りを予想に入れるのは H006 の前向きの記録の後(H006 の Forward 2026-10-10〜12-28、doc:model_freeze.json display の notes)
- **優先**: 待ち: P01 と一緒に phase311 の Q1 の中(A-3 は「当日の偏りの無い見送りの線と温度の作り直しを一緒に」、doc:phase311@2026-11-18 2 章)
- **根拠**: backtest_bets.py:104-145,256-284 code_today / optimize.py:109-156 code_today / features.py:250-263,334-354 code_today / backtest.py:132-136 code_today / cli.py:224,256-261,352,378-398,416 code_today / betting.py:14-26 code_today / model_v2.py:42,426-474 code_today / train_v2.py:82-85,219-245,286-287 code_today / config/betting_rules.json:14 code_today / config/calibration.json:4 code_today / config/model_v2.json:201-211 code_today / doc:archive/phase2_review.md@2026-10-02 l.60(本番で中立になることは仕様として記録)/ doc:audit_factor_coverage_2026-11-17@2026-11-17 l.66,408 / doc:phase311@2026-11-18 1(b)

### P03 予想1 の確率の校正が合っていない(calibration のゲート不合格、帯の見込み÷実際 1〜5 倍 0.517・20 倍以上 3.40)のに、その確率で判定の自信スコアと表示を出している

- **判定**: confirmed
- **今のコードの状態**: config/calibration.json の a1:general は gate_passed false(:5)、検証 2025-11-02〜2026-09-27(:11-14)で対数損失の市場との差 0.395(:24)、1〜5 倍の帯 ratio 0.517(:31、予測の合計 454.8 ÷ 勝ち 879 = 見込み÷実際)、20 倍以上 3.40(:47)、2026-10-02 の保存値 [code_today]。前の調べ M-decide-3 の「実際÷見込みが 0.517」は向きの書き違いで、正しくは見込み÷実際(人気馬を約半分に見る、の意味は合っている)。ゲートは参考で予想の経路に読み手が無い(cli.py:1141「参考。期待値は使わない方針」、gate_passed の他の読み手なし)。予想1 の 3着内は λ=1 の Harville(cli.py:398)。自信スコアは複勝確率の最大(recommend.py:218-222)。見送りの線は同じモデルの訓練の自信スコアの分位(backtest_bets.py:270-284)なので、確率の水準のずれそのものは線の位置でおおむね打ち消され、判定を動かすのは作った時と本番の分布の違い(P02・P07)のほう [code_today]
- **分類**: B+C
- **深刻度**: 中(表示・土台)、判定への直接の効きは小。数字は calibration.json:21-49 の検証の値(1〜5 倍 0.517・5〜20 倍 1.01・20 倍以上 3.40・対数損失 2.320 対 市場 1.925)。◎ と判定への影響は未測定
- **お金の経路**: 弱い。判定の線は分位なので水準のずれは薄まる。お金の経路には予想1 の確率の水準を直接使う所は見つけていない
- **影響**: 予想1 のタブの勝率・3着内率の数字、本命の記録の probs、p96・p107 の土台(予想1 の 3着内)、予想1 の確率を確率として読む研究。中央の画面の主は 11/14 から予想2 なので、主の欄で効くのは障害だけ
- **触るファイル**: config/calibration.json・config/betting_rules.json(β)、src/keiba_ai/probabilities.py(λ)。表示だけ直すなら新しい部品
- **触ると止まる物**: 凍結 main(model_freeze.json:8,10,18)→ 夜の一括と朝の予想、v3 の登録(betting_rules.json:26、probabilities.py:20)、T3 の基準(predict_modules.json:24-27,72-75)、pin_guard
- **別の版で横に作れるか**: できる。予想2 の phase312 と同じく、記録の予想1 の数字を表示の時だけ直す部品を新しいファイルで作れば、凍結に触れない。単調な直しなら勝率の最大の馬は変わらないので札 R9 は動かない
- **再検証**: β を替えるなら見送りの線・信頼度の線・回帰の確かめ。表示だけの直しなら、その直しの係数の当て直しの窓
- **先に要る物**: P04, P02
- **要る窓**: 作り直すなら訓練の窓を読み直す(P109)
- **相談待ち**: 11/06 の決定「予想1 の重みの直しは R4 の直接の候補」(doc:phase223_a1_judge_prep_design@2026-11-10 l.52)、phase311 Q1
- **優先**: 低: 主の欄は予想2 で、判定への効きは線の分位で薄まる。重みの直し(P04)と一緒に
- **根拠**: config/calibration.json:1-99 code_today / cli.py:398,1141 code_today / recommend.py:218-222 code_today / backtest_bets.py:270-284 code_today

### P04 予想1 の重みは手で決め最適化していない・3着内の λ は 1 のまま

- **判定**: confirmed
- **今のコードの状態**: model.py:21-32 の汎用の重み(近走 0.30・場 0.15・騎手 0.10・時計 0.20・当日の偏り 0.10・コース 0.15)は人手で、注記に「最適化は行っていない」。本番は general(cli.py:176-177)。当日の偏りの 0.10 は本番では常に中立(P02)なので効いているのは残りの 0.90。3着内の λ は予想1 で計算する回は 1(cli.py:398)、線と温度の再現も 1(backtest_bets.py:171,275) [code_today]。参考: 予想2 の学びの中で予想2 の履歴の上の予想1 に当てた λ は λ2 0.892・λ3 0.790(config/model_v2.json:207-210)で、1 から外れている(別の履歴の上の数字) [code_today]
- **分類**: B+C
- **深刻度**: 中。予想1 は市場に情報をほとんど足していない(市場との組み合わせで予想1 の係数 −0.004、doc:phase39_track_bias_live_design@2026-10-09 l.136)、本命の予想1 は市場に負けたまま(doc:audit_2026-10-27 l.24 E4)。重みと λ を当てたときの改善の大きさは未測定
- **お金の経路**: 入る(λ は買い目A と見送りの判定に入る)
- **影響**: 本命・「予想1 買い判定」・買い目A/B(λ は買い目と見送りに入る)・札 R9・予想2 の学びの比べる相手(P10)
- **触るファイル**: src/keiba_ai/model.py(重み)、config/calibration.json・src/keiba_ai/probabilities.py(λ)、config/betting_rules.json(線)
- **触ると止まる物**: model.py → 凍結 main(model_freeze.json:14)、v3 の登録(v3_forward_registration.json:17)、K1(h106_rebase_1.json:26)、T3(predict_modules.json:44-47)、pin_guard。λ → calibration.json・probabilities.py で凍結 main と v3
- **別の版で横に作れるか**: できる。新しい重みの表を新しいファイル(別の advisor)に置き、影の記録として R4 の登録の形で並べれば凍結に触れない(phase223 3 章 a・b の形)
- **再検証**: β・見送りの線・信頼度の線・calibration.json、札 R9、p96・p107・段 B の土台、予想2 の学びの比べ(P10。学び直すときだけ)
- **先に要る物**: P106, P109
- **これを待つ物**: P03, P14
- **要る窓**: 探索は 2021〜24 だけ(doc:phase223 l.34)。2021〜2023 は phase311 5b・5d などで何度も読んだ窓、2024-01〜03 は phase312 の門(P100)
- **相談待ち**: 11/06 の決定(重みの直しは R4 の直接の候補)。phase223 4 章 5「探索だけ先に始める」は、始めた記録を今日は見つけていない(前の調べと同じ)
- **優先**: 待ち: 11/06 の決定で R4 の候補。本命に入れるのは v3 の判定(2027-03-31 以降)の後で、門の読み(研究方針 15.7、P106)が未決
- **根拠**: model.py:21-32,46-63 code_today / cli.py:176-177,398 code_today / backtest_bets.py:170-186,275 code_today / config/model_v2.json:207-210 code_today / doc:phase223_a1_judge_prep_design@2026-11-10 l.3,34-35,51-52 / doc:audit_2026-11-03 l.84 / doc:phase39_track_bias_live_design l.136

### P06 予想1 の枠の群(内・中・外)が枠番と頭数の比で割られ、多頭数で「外」の群ができない疑い(本番は当日の偏りが中立なので再現の側だけに効く)

- **判定**: confirmed
- **今のコードの状態**: post_position_group は (枠番−1)÷(頭数−1) で内・中・外に分ける(features.py:106-116)。post_position は枠番 1〜8(結果のページは Num の 0 番目 parser.py:59-61、JRA-VAN は 1 桁 jvdata.py:218)なので、頭数 12 以上では「外」(比 2/3 以上 = 枠番 ≥ 1+2(頭数−1)/3)が作れず、16 頭立てなら枠 1〜6 が「内」、7〜8 が「中」になる [code_today]。本番の track_bias は常に中立(P02)なので本番の確率には効かない。効くのは線と温度の再現(backtest_bets・optimize)と研究のバイアスの検定(backtest.py:393-402 の post_position の族)だけ。H006 の参考の予想1 は予想2 の履歴で中立にしている(track_bias_check.py:362-388)ので効かない。予想2 は track_bias を使わない(model_v2.py:42)。テスト tests/test_backtest.py:313-335 は 2 頭立てで枠番 4 を置いて「外」を作っており、この取り違えの上で通っている(直すと落ちる) [code_today]。reports の grep では既知の記録は見つからない
- **分類**: A
- **深刻度**: 小。本番の確率・◎・判定には直接効かない。線と温度の再現の歪み(P02)を足す。大きさは未測定
- **お金の経路**: 入らない(本番では中立)
- **影響**: 線と温度の再現(β・見送りの線・信頼度の線の作り)、backtest.py の run_bias_filtered_backtest の枠の条件
- **触るファイル**: src/keiba_ai/features.py(post_position_group)、tests/test_backtest.py:313-335
- **触ると止まる物**: features.py → 凍結 main(model_freeze.json:17)→ 夜の一括・朝の予想、v3 の登録(v3_forward_registration.json:16)、K1(h106_rebase_1.json:24)、T3(predict_modules.json:32-35)、pin_guard。予想2 の 8 列の材料のファイルでもあるので学び直しの話になる
- **別の版で横に作れるか**: できる。研究で使うなら新しいファイルに馬番(か枠番の決め直し)で割る群の関数を置く。本番は中立なので本番の直しは要らない。作り直し(A-3・重みの直し)で予想2 と同じく track_bias を外せば問題ごと消える
- **再検証**: 線と温度を作り直すとき(P02)。run_bias_filtered_backtest の枠の結果を使った研究があれば読み直し(どの phase が使ったかは今日は確かめていない)
- **先に要る物**: P02
- **要る窓**: 要らない(コードの読みで成り立つ。群の分かれ方の件数は DB を読んでおらず数えていない)
- **優先**: 低: 本番に効かない。P02 の作り直しの中で一緒に
- **根拠**: features.py:106-116,256-263,348-354 code_today / parser.py:57-61,311-315 code_today / jvdata.py:207-219,248 code_today / backtest.py:393-402 code_today / track_bias_check.py:362-388 code_today / model_v2.py:42 code_today / tests/test_backtest.py:313-335 code_today

### P07 予想1 の見送りの 30% 分位の母集団に、いつも見送りになるレース(2歳・新馬・頭数 5 未満)が入っている

- **判定**: confirmed
- **今のコードの状態**: 見送りの線は訓練期間(DB の始めから 90 日を除く)の全レースの自信スコアの 30% 分位(backtest_bets.py:248,270-284、SKIP_QUANTILE recommend.py:32)。2歳・新馬・障害・頭数 5 未満を外していない(自信スコアが無いのは 3 頭未満だけ recommend.py:220)。判定では 2歳・新馬・頭数 5 未満が線より前に見送りになる(recommend.py:260-273、MIN_HEAD_COUNT recommend.py:34) [code_today]。設計の文は「訓練期間の自信スコアの下位 30%」(doc:phase3b_design l.143,171)で、実装は字面どおり。食い違うのは「30% を見送る」という読み方と本番の見送りの割合。前の調べの「記録は見当たらない」は誤り: 既に記録がある(下の severity)
- **分類**: C
- **深刻度**: 小〜中。検証の期間で見送り 46%、2歳・新馬の一律の見送りのため(doc:archive/phase3b_report@2026-10-02 l.61-63)。検証の期間でも能力差だけの見送りが 616/1625 = 37.9% で設計の 30% を超えていた、本番の中央の見送り 75〜78%、10 月の設計上の見込み ≈ 60% に対して実際 75%(doc:deep_dive_2026-10-28_logs/lenses/L2.json:73,89,304)。見送り 472/618 = 76%(doc:audit_2026-10-27_logs/audit_tests_data.md:99)。10/03〜11/15 の平地で見送り 333/439(doc:phase311@2026-11-18 1(b))。注(2026-11-20): 333 は比べの道具が今の決まりで作り直した判定の数で、記録の判定では 339/439(reports/drafts/a1_skip_reasons.md 3 章。差 6 は道具と記録が違う 10 レースの中)
- **お金の経路**: 入る(買い判定の札の出る・出ないの線)
- **影響**: 「予想1 買い判定」の札の出る割合、信頼度 S〜D の分かれ方(見送りは D に上書き)、買い目A の「買い+少額」の集計
- **触るファイル**: src/keiba_ai/backtest_bets.py(分位の母集団)→ config/betting_rules.json の作り直し
- **触ると止まる物**: betting_rules.json → 凍結 main(model_freeze.json:8)→ 夜の一括・朝の予想、v3 の登録(v3_forward_registration.json:26)、pin_guard。backtest_bets.py だけならどの固定にも無い
- **別の版で横に作れるか**: できる。母集団を「必ず見送るレースを除いた物」にした線を別の名前の基準ファイルに作り、影で並べる
- **再検証**: 信頼度の線、予想1 買い判定の札の割合、記録の判定の比べ
- **先に要る物**: P02, P01
- **要る窓**: 件数だけの点検なら結果を読まない(取り置きは使わない)。線を作り直すなら訓練の窓(P109)
- **相談待ち**: deep_dive 10/28 の問い(L2.json:565「見送り 75〜78% の理由を結果を読まない件数だけで 11/28 の前に数えてよいか」)への答えは、今日読んだ範囲では見つけていない
- **優先**: 低: A-3(線と温度の作り直し)の中で母集団も決め直す
- **根拠**: backtest_bets.py:248-295 code_today / recommend.py:32-35,218-292 code_today / config/betting_rules.json:2-8,16-17 code_today / doc:phase3b_design l.143,171 / doc:archive/phase3b_report l.61-63 / doc:deep_dive_2026-10-28_logs/lenses/L2.json:73,89,304,565 / doc:audit_2026-10-27_logs/audit_tests_data.md:99,113

### P09 同じ決まりで予想1 を作り直しても、記録の ◎ と 9 割(batch 417/456・auto 329/360)しか合わない(原因未調査)

- **判定**: cannot_tell
- **今のコードの状態**: 数字(◎ の一致 batch 417/456・最後の auto 329/360、判定の一致 平地 429/439)は phase311 1(b) にだけあり、作った道具 check_b*.py は別の会話の作業場所にあってリポジトリに無い(doc:phase311@2026-11-18 l.16)ので作り直せない。コードから絞れること: 「後から埋めた通過順」は原因になりにくい。通過順は脚質(pace_style)にだけ入り(features.py:363-365)、本番の汎用の重みに脚質は無い(model.py:25-32) [code_today]。残る候補(未確かめ): (1) 騎手名。本番の予想1 は出馬表の長い名前で成績を引き(cli.py:378-394,418-420)、DB は短い名前(jockey_names.py:3-5)なので、道具が DB の名前を使っていれば騎手の値が違う。(2) 予想の後の DB の中身の変化(取り込みの追加・直しで履歴や時計の基準が変わる)。(3) 取消の外し方と頭数(cli.py:208-214,314-376)
- **分類**: A
- **深刻度**: 小〜中(未測定)。記録を後から作り直して比べる確かめ(A-2・A-3 の比べ、回帰)の土台の揺れ。5d の道具には「今の決まりの腕が本番の build_feature_history と同じ材料を作る」テストがある(doc:phase311@2026-11-18 5d l.96)が、記録との一致の原因は調べていない
- **お金の経路**: 直接は入らない
- **影響**: 予想1 の記録の再現性、phase311 の比べの読み、将来の作り直しの前後比べ
- **触るファイル**: 直しではなく調べ(読むだけの道具を新しく作る)
- **触ると止まる物**: 新しい道具を作るだけなら何も止まらない
- **別の版で横に作れるか**: できる(読むだけの調べの道具)
- **再検証**: 原因が騎手名なら P120 の扱いの記録、DB の変化なら記録の版の印(P13)
- **先に要る物**: P120, P13
- **これを待つ物**: P105
- **要る窓**: 10/03 以降の記録は件数・一致だけ(結果は開けない、doc:phase311 5d l.89)
- **優先**: 低〜中: 予想1 を作り直す比べ(A-2 を選ぶ場合)の前には原因を知っておきたい
- **根拠**: doc:phase311_central_output_fix_design@2026-11-18 1(b)・l.16 / features.py:363-365 code_today / model.py:25-32 code_today / cli.py:208-214,314-394,418-420 code_today / jockey_names.py:1-31 code_today

### P14 予想1 は予想ページの「馬場の切り替え」で確率が動かない

- **判定**: confirmed
- **今のコードの状態**: 馬場の切り替えは main_win_probs(馬場) を呼び(cli.py:442-446,626-628)、予想1 では馬場は get_features の track_condition にだけ渡る(cli.py:391)。馬場で変わるのは馬場適性 track_condition_aptitude だけ(features.py:273-277)で、汎用の重みに無い(model.py:25-32。中距離の重み 0.07 は model.py:54 にあるが本番は general、cli.py:176-177)。時計の指数は過去の馬場で比べるので今日の馬場では動かない。よって予想1 の going_change は 0 になる(cli.py:659) [code_today]。10/12〜11/15 の 347 ページすべて going_change 0 [doc:memory weather-going-not-used.md@2026-11-15 l.14]
- **分類**: A+B
- **深刻度**: 小。中央の画面の主は 11/14 から予想2。予想1 の主の欄は障害だけ
- **お金の経路**: 入らない
- **影響**: 予想1 のタブの馬場のシナリオ(切り替えても数字が変わらない)
- **触るファイル**: 重みを足すなら src/keiba_ai/model.py。切り替えを予想1 のタブで出さないなら画面のコード(scripts/build_site.py などの描画側)
- **触ると止まる物**: model.py → 凍結 main・v3・K1・T3・pin_guard。画面のコードは今日の grep では登録の固定に入っていない(登録・fixed の json に build_site.py・site_day.py は 0 件)が、変える前に pin_guard check で確かめる
- **別の版で横に作れるか**: できる(画面側で予想1 の切り替えを出さないだけなら凍結に触れない)。画面に断りの文を足すのはユーザーの好みに反する(memory no-status-wording-on-screen)ので出す・出さないはユーザーに聞く
- **再検証**: 重みを足すなら β・線(P04 と同じ)。画面だけなら無し
- **先に要る物**: P04
- **優先**: 低
- **根拠**: cli.py:176-177,378-395,442-448,612-668 code_today / features.py:273-277 code_today / model.py:25-32,46-56 code_today / doc:memory weather-going-not-used.md@2026-11-15 l.14

### P15 予想1 の見送り(2歳・新馬・自信スコアが低い)に値段(オッズ)の軸が無い

- **判定**: confirmed
- **今のコードの状態**: 見送りの判断は 2歳・新馬・情報不足・頭数・自信スコアだけで(recommend.py:245-292)、値段は「確認できない」の欄に「オッズの妙味(期待値は使わない方針)」として置かれるだけ(recommend.py:258)。期待値は phase3b で外した方針(commit 011170f の題「EV廃止」) [code_today]。設計どおりで不具合ではない
- **分類**: C
- **深刻度**: 中(未測定)。参考: 市場の型では 2歳・新馬の見送りが回収率を守らない(2歳 80.7 対 非2歳 78.5、区間は重なる)[doc:deep_dive_2026-10-28_logs/lenses/L2.json:89,306]
- **お金の経路**: 入る(買い判定の札)
- **影響**: 「予想1 買い判定」の札、目安の買い(R9 を通じて)
- **触るファイル**: src/keiba_ai/recommend.py・config/betting_rules.json(直すなら)
- **触ると止まる物**: recommend.py → 凍結 main(model_freeze.json:19)・T3(predict_modules.json:80-83)、betting_rules.json → 凍結 main・v3
- **別の版で横に作れるか**: できる(値段の軸の札や影の判定を別の部品で)
- **再検証**: 判定の線・札の割合
- **先に要る物**: P76
- **相談待ち**: 11/10 の「買わない条件」3 案は保留(「目標は 100% 越え」→ 勝てる部分の候補を順に確かめる、memory no-buy-conditions-design)
- **優先**: 待ち: ユーザーが 11/10 に「買わない条件」の根拠に数えないと決め、3 案は保留
- **根拠**: recommend.py:245-292 code_today / git log 011170f / doc:memory no-buy-conditions-design.md@2026-11-10 l.14

### P16 凍結 main の見張り(model_freeze・check_freeze)が、本命の確率を決めるコードの一部(backtest.py の履歴の作り方・betting.py)を見ていない。T3 の基準の作り直しで予想1 の出力が凍結のまま変わりうる

- **判定**: confirmed
- **今のコードの状態**: 凍結 main のコードの一覧は model・model_v2・pace・features・probabilities・recommend・calibration・train_v2 だけ(model_freeze.json:13-22)で、本番の履歴の backtest.py・softmax の betting.py・cli.py・parser.py・storage.py などは無い。夜の一括(確認期間の主の記録)の check_freeze はこの一覧と回帰の記録のハッシュだけを見る(weekend_batch.py:55-63)。朝の予想は加えて T3 の基準と作業ツリーを見る(morning.py:114-133)が、コミット済みで基準を作り直した変更は通る。pin_guard は固定の元を同じコミットで直せば通す(pin_guard.py:8,224-225)。v3 の登録は betting.py・features.py・model.py・betting_rules.json を固定(改行をそろえたハッシュ、v3_forward_registration.json:15-17,26、pin_guard.py:222-223)するが backtest.py・cli.py は無い。K1 は features.py・model.py・nar_model.py だけ(h106_rebase_1.json:24-29) [code_today]。よって backtest.py を直して predict_modules.json を同じコミットで作り直すと、夜の一括も朝の予想も v3・K1 も止まらず、凍結の「この区分が変わったら確認期間は数え直し」(model_freeze.json:26)にも当たらない。歯止めは T3 の作り直しにユーザーの許可を取る決まりと、STATUS 4 章(凍結 main・display と cli.py、STATUS.md:33)だけ。T3 の作り直しの注は 11/01 に回帰の確かめの記述が無く 11/11 には有る(predict_modules.json:95-96)。一括の予想の取消の外し(results_rules、weekend_batch.py:87-89)はどの登録にも無い(json の grep で deep_dive のレンズ 1 件だけ) [code_today]。phase311 5c の「backtest.py・features.py・model.py は T3 の基準にも入る」は字面では正しいが、backtest.py が凍結 main の外であることを書いていない
- **分類**: A
- **深刻度**: 中。今のファイルは凍結と一致していて中身は変わっていない(features.py の sha256 が model_freeze.json:17 と同じ = components.json の確かめ)。効くのは今後、予想1 の履歴を直すとき(P01 の A-2)で、記録の一貫性の守り
- **お金の経路**: 間接(本命の記録と、それを読む札が凍結のまま中身だけ変わりうる)
- **影響**: 夜の一括の本命の記録(確認期間の主の指標)、朝の予想(T3)、本命の記録を土台にする前向きの記録
- **触るファイル**: reports/model_freeze.json の main に backtest.py・betting.py など予想の経路を足す、または scripts/weekend_batch.py の check_freeze で T3 の基準のずれも止める
- **触ると止まる物**: model_freeze.json → pin_guard の凍結 main の元(変えるのは freeze_models.py とユーザーの承認、pin_guard.py:185-186。freeze_models.py が今の形を作れない = P92)。weekend_batch.py は今日の grep では登録の固定に無い
- **別の版で横に作れるか**: できる。凍結のファイルに触らず、夜の点検(phase249)などに「T3 の基準の予想の経路のハッシュが前の確認の時と同じか」を見る別の確かめを新しく足せる
- **再検証**: 凍結の見張りを足したら、夜の一括と朝の予想が今のファイルで通ること(ハッシュの一致)
- **先に要る物**: P91, P92
- **これを待つ物**: P01, P13
- **相談待ち**: 無し(新しく聞く物は作らない)
- **優先**: 中: 予想1 の履歴に触る直し(P01 で A-2 を選ぶ場合)より前に穴を閉じておきたい。今すぐの中身の変化は無い
- **根拠**: reports/model_freeze.json:6-27 code_today / scripts/weekend_batch.py:44-63,87-89,140 code_today / scripts/oddscap/morning.py:114-133 code_today / scripts/oddscap/modules.py:63-136 code_today / config/predict_modules.json:3-96 code_today / scripts/pin_guard.py:8,184-239 code_today / reports/v3_forward_registration.json:5-29 code_today / reports/h106_rebase_1.json:24-29 code_today / STATUS.md:31-36 code_today / doc:phase311@2026-11-18 5c l.80

## B2 中央 予想1 の下流・記録の版

### P08 障害レース: 画面の主の欄も予想1、予想2 の行の中身も予想1 の計算(上がり好走のワイドの ◎ にも入りうる)。予想1 の取消の扱いの差が大きいのも障害(◎ が 9/17 替わる)

- **判定**: confirmed
- **今のコードの状態**: 障害は予想2 の計算に入らず、予想2 の行の中身も予想1 の数字のまま。cli.py:401-407 で障害なら v2_active=False になり、main_win_probs は a1_win_probs を使う(:442-446)。影の回の温度は betting_rules_v2.json の beta が null(:14)なので calibration.json a1:general の 6.054683…(cli.py:254-259、calibration.json:4)。本番の予想1 の温度も betting_rules.json:14 で同じ 6.054683…、λ は両方 1.0(cli.py:398)なので、予想2 の行の勝率・3着内率は予想1 の行と一致する。買い目A だけは予想2 の止めた規則(betting_rules_v2.json:24-27)で作り、判定は見送り・D に固定(cli.py:547,569-572)。model_kind='v2' で記録(cli.py:1041-1049、jra_live.py:308)。画面は main_pred が予想2 の行を主にする(site_base.py:268-272)ので、障害の主の欄(タブ名「予想2(印)」、build_site.py:1049-1050,1068-1070)の中身は予想1 の数字。上がり好走のワイドは 11/14 から model_kind='v2' の朝の行で ◎ を選ぶ(plan_up_wide.py:38,84-108)。障害を除く条件は無い(grep 0 件)ので、障害の ◎ は予想1 の ◎ と同じ馬。予想1 自身も障害を外していない。履歴は backtest.py:128-170 で、判定は recommend.py decide_skip(障害の分岐なし)。そのため障害でも「予想1 買い判定」の札が出る。前の調べとの違い: M-screen-3 の「温度は予想1 のタブと別になりうる」は、今日は 2 つのファイルの β が同じなので数字も同じ。凍結のファイルを変えない限り分かれない。
- **分類**: A+C
- **深刻度**: 中。障害は 10/03〜11/15 の 456 レースのうち 17。取消の扱いを馬ごとに替えると ◎ が 9/17 で替わる。札が出るのは 14/17(doc:phase311_central_output_fix_design@2026-11-18 1(b))。2021〜23 の障害 379 レースで ◎ の 3着内は +5.01pt [0.00, +9.97]、丸ごと外れるレースは 41〜47%(同 5d)。自動購入で障害が条件に入った件数・額は未測定。
- **お金の経路**: 入る。上がり好走のワイドの自動購入(arm のとき)で、障害の ◎ は予想1 の数字から選ばれる(plan_up_wide.py:90-107,234-236)。予想1 買い判定の札は自動購入に入らない
- **影響**: 障害レースの主の欄の ◎・印・数字と「予想1 買い判定」の札(一覧のカード・レース詳細・直前の画面)。予想2 の名で記録される行(目安の記録の top_v2、3 つの見方、phase267 の台帳の数え)に予想1 の数字が混ざる。上がり好走のワイドの自動購入の ◎(up_axis か up_wide3 かの選び)
- **直し方の案**: (1) A-J: 障害だけ主の欄の印と予想1 買い判定の札を控え、2 つ目のタブは残す(表示だけ)。(2) 主の欄は今のままにして「障害は予想1」と画面に出す(画面の断りの言葉は先に聞く決まり)。(3) plan_up_wide で障害を条件から外すか、障害は ◎ なし(札 3 頭の BOX だけ)にする。(4) 何もしない(A-3)
- **触るファイル**: 表示だけ(A-J)なら scripts/site_base.py(main_pred)か、scripts/build_site.py・site_race.py・site_day.py・site_soon.py の札のつなぎ。自動購入の障害なら scripts/plan_up_wide.py(select_races に障害の除外か、障害は ◎ なしの分岐)
- **触ると止まる物**: site_base・build_site・site_* は凍結 main にも T3 の基準にも v3・K1 の登録にも入っていない(model_freeze.json:13-22、predict_modules.json、各 registration の走査 code_today)。止まる物は無い。plan_up_wide.py も固定の外だが、phase267 の前向きの数え(台帳 6 章、11/14〜)の中身が途中で替わる。cli.py の障害の分岐を直すと T3 の基準(predict_modules.json:29)と「触ってはいけない物」(STATUS.md:33)に当たる
- **別の版で横に作れるか**: できる。画面は config(central_gauge.json の switch と同じ形の「障害の扱い」の始める日)で、その日からのレースだけ控える。cli.py と記録の行は変えない。自動購入は plan_up_wide に始める日つきの障害除外を足し、前の日は今のまま
- **再検証**: phase267 の月の report(障害の行を分けて数えるかの決め)、目安の記録・3 つの見方の 2027-04 の表で、障害の行を分けるか外すか。台帳 6 章に「障害は外した」の 1 行
- **先に要る物**: P01(障害は丸ごと外れるレースが 4 割を超え、予想1 の取消の扱いの差が一番大きい所)
- **これを待つ物**: P25(予想2 の ◎ の成績を数えるとき、障害の「予想2」の行を分けないと予想1 が混ざる)
- **要る窓**: 新しい窓は要らない。件数は 10/03〜11/15 の数え(phase311 1(b)、結果は読んでいない)が既にある。自動購入で障害が入った数は phase267 の月の report(月の始め)で見る。途中では見ない
- **相談待ち**: phase311 Q1(A-3/A-J/A-1/A-2)の答え待ち(reports/phase311_central_output_fix_design.md:57,75、STATUS.md:45)。自動購入で障害を扱うかは、既にある相談に入っていない
- **優先**: 待ち(画面の側は phase311 Q1 の A-J の答え待ち)。自動購入の障害は Q1 の外で、中〜低(障害は 6 週で 17 レースと少ないが、お金の経路)
- **根拠**: cli.py:241-262,398-416,442-446,547,569-572,1031-1049 code_today / betting_rules.json:14・betting_rules_v2.json:14,23-27・calibration.json:4 code_today / site_base.py:262-272 code_today / build_site.py:806-807,1017-1050,1065-1079 code_today / plan_up_wide.py:38,63-108,209-238(障害・jump の grep 0 件)code_today / backtest.py:128-172・recommend.py:245-267 code_today / doc:phase311_central_output_fix_design@2026-11-18 1(b)・2 章 A-3/A-J・5c:83・5d / doc:phase239・phase267 設計に障害の記述なし(grep 0 件)

### P10 予想2 の採用の比べる相手(model_v2 の学びの中の予想1)が本番の予想1 と別の作り

- **判定**: partly
- **今のコードの状態**: コードの事実は前の調べのとおり。採用の比べる相手 _A1 は、予想2 のデータセット(取消は頭数から外す・障害を外す・日ごとの更新)の上で β を当て直した予想1(train_v2.py:74-85,223,244)。τ・λ も予想1 用に当てている(:228-245、model_v2.json:207-211)。門は ①〜⑤(:272-279)。違う点が 2 つある。(a) これは設計で決めた形: phase4_model_design.md:100(R5「A1 も同じデータセット(日付単位の更新)で評価し直す」)と :161(必須B「A1 にも同じ λ 補正」)に書いてある。前の調べの「記録は見当たらない」は誤り。(b) 採用されなかった理由は ③ だけではない。④ grades_monotonic も false(model_v2.json:668)で、④ は予想2 だけで決まる。比べる相手を本番の予想1 に替えても adopted は false のまま。
- **分類**: C
- **深刻度**: 小。比べる相手の予想1 の対数損失は 2.2406(model_v2.json:428)、本番の予想1 は 2.3204(calibration.json:21。検証の期間が 2025-11-02〜2026-09-27 で、予想2 の 2026-01-04〜09-27 と違う)。① では比べる相手の方が強く、予想2 に厳しい側。③ を本番の予想1 で比べたらどうなるかは未測定。採用の結論(予想1 が本命のまま)には効かない(④ が false)
- **お金の経路**: 入らない
- **影響**: model_v2.json の採用の記録(adoption_checks)の読み方だけ。本番の予想・判定・画面・お金は動かない
- **直し方の案**: (1) 何もしない(設計どおり)。(2) 門の読み(研究方針 15.7)に、比べる相手の作りと ④ も false であることを 1 行足す
- **触るファイル**: 直すコードは無い。直すなら文書(STATUS・研究方針 15.7 の門の読みに「比べる相手は同じデータで当て直した予想1」と 1 行)
- **触ると止まる物**: train_v2.py・model_v2.json は凍結 main(model_freeze.json:11,21)と v3 の登録(v3_forward_registration.json:25)。学び直すと夜の一括・T3・v3 が止まる。文書だけなら止まる物は無い
- **別の版で横に作れるか**: できる。本番の予想1 と予想2 を、記録(predictions の a1:general と v2)で比べる 1 回だけの道具を別に作れる。ただし 10/03 からの記録は予想2 の確認期間(⑤ の本判定の窓)と前向きの登録に重なる
- **再検証**: 無し(採用の結論は ④ で決まっている)。2027-04 の本命の入れ替えの門で比べる相手をどう決めるかの材料
- **先に要る物**: なし
- **これを待つ物**: なし(P106 の門の読みを決めるときに、比べる相手を本番の予想1 にするかを書く材料)
- **要る窓**: 確かめに使う窓は予想2 の確認期間(2026-10-03〜)。STATUS.md:21 で「11/28 の --judge は行わない」と決めてあり、開けない
- **相談待ち**: 関係するのは「本命の入れ替えの門の読み(研究方針 15.7、phase271 Q5)」で、2027-04 までに聞く予定(pending_questions)
- **優先**: 低。設計どおりで、採用の結論にも効かない。2027-04 の門の設計のときに 1 行書けば足りる
- **根拠**: train_v2.py:74-85,201-292 code_today / model_v2.json:201-211,427-428,664-670 code_today / calibration.json:11-21 code_today / doc:phase4_model_design.md:63,100,161(R5・必須B)

### P11 札 R9(買われすぎの本命)の根拠の研究と本番の札が別の予想1 を読み、R9 → 目安 2 → 目安の買い(11/21 から)に予想1 の取消の扱いのずれが流れる

- **判定**: confirmed
- **今のコードの状態**: R9 の根拠の研究と本番の札は、別の作りの予想1 を読んでいる。研究(phase141・143 の H105)の予想1 は jra_model_probs = load_race_cases + calibration.json の β(phase116_payout_explore.py:282-310、phase141_buried_three.py:137、phase143_danger_add.py:121-122,228)。load_race_cases は、着順の空いた馬が 1 頭でもいればレースを丸ごと外す。履歴は 1 レースごとに更新するので、同じ日の前のレースが効く。馬場は確定の値(backtest_bets.py:105-145)。本番の R9 は画面が出す予想1 の行(row['a1']、build_site.py:771)の勝率の一意の最大を読む(site_fade.py:89-99,157-167,192)。β には依らない。R9 は R の合計に数える(site_fade.py:29,54-55,150-153、phase116:107-108)。そのため、R1〜R4 のどれか 1 つと R9 で fade になる。fade は目安 2 の数に入り(site_gauge.py:110-119,147-173、central_gauge.json の horse.tags に fade)、目安の買い は数が 0 の 1〜3 番人気を選ぶ(site_gauge_buy.py:36-51、gauge_buy.json の start 2026-11-21)。‼超危険馬は fade と checked(R2〜R4 が 2 つ以上)の両方を見る(site_super_danger.py:62-63)。checked なら R9 が無くても fade なので、R9 では動かない。札の言葉は「買われすぎの本命」(site_fade.py:35)で、予想1 の 1 位であることは画面に出ていない(new_findings 1)。
- **分類**: A+C
- **深刻度**: 中。R9 は直前の画面の 60.7% のレースで当たり、◎ が 1〜2 番人気の 59.5% とほぼ同じ(doc:deep_dive_2026-10-28:64)。予想1 の取消の扱いを馬ごとにすると、平地の ◎ が 14.8% のレースで替わる(doc:phase311@2026-11-18 1(b))。目安の買いがどれだけ替わるかは未測定。目安の買いは 11/21 から表示だけ
- **お金の経路**: 入らない。目安の買いは「買い」と書くが表示だけで、自動購入は site_gauge_buy を読まない(grep)。‼超危険馬も R9 では動かない
- **影響**: 消し候補「人気ほど来ない」、目安 2 の数、目安の買い 複勝(11/21〜)、それぞれの前向きの記録(data/central_gauge、評価の順番の gauge2・gauge_buy)。‼超危険馬と自動購入は動かない
- **直し方の案**: (1) 今のまま(A-3)、札の言葉だけ「予想1 で 1 位」と分かる形に(phase266 11 章の予定)。(2) R9 を予想2 の 1 位に替える(画面の ◎ とそろう。根拠の研究は予想1 なので、根拠とさらにずれる)。(3) R9 を消し候補の合計から外す(根拠 60.7% で選別になっていない)。(4) 予想1 を直すとき(A-2・2027-04)に根拠も作り直す
- **触るファイル**: scripts/site_fade.py(r9_flag・model_top・central)。根拠を作り直すなら scripts/phase116_payout_explore.py・phase141_buried_three.py・phase143_danger_add.py
- **触ると止まる物**: site_fade.py はどの固定(凍結・T3・v3・K1・pin_guard の登録)にも無い(registration の走査 code_today)。ただし plan_up_wide.py が site_fade を import する(up_good・l3f_rank_map、plan_up_wide.py:27,155-170)ので、ファイルを触ると自動購入の計画の部品も一緒に読み直される(P75)。目安と目安の買いの前向きの記録(台帳 6 章 phase266・279)の中身が途中で替わる
- **別の版で横に作れるか**: できる。R9 の出どころ(予想1/予想2/外す)を config の始める日で切り替え、前の日は今のまま。site_fade の中で、plan_up_wide が使う関数とは別の関数にする
- **再検証**: 目安 2・目安の買いの 2027-04 の表(gauge2・gauge_buy の行)は、始める日の前後を分ける。R9 の根拠(H105)を本番と同じ作りの予想1 で作り直すなら、何度目かの読みになる
- **先に要る物**: P01(予想1 の取消の扱い)、P02(研究の再現は当日の偏りあり・本番は中立)
- **これを待つ物**: なし。P76(R9 の出る割合)、P72(札の材料が予想1)とつながる
- **要る窓**: 根拠の作り直しは中央 2021〜23 なら何度目かの読み(phase311 5b・5d で読んだ)。10/03 からの記録は目安の前向きの登録と重なるので、件数だけ(結果を読まない)
- **相談待ち**: phase311 Q1(5c:81 に「R9 → 目安 2 → 目安の買いが途中から新旧で混ざる」とある)
- **優先**: 中。目安の買いが 11/21 から出る。ただ直し方は予想1 の取消の扱い(Q1)で決まるので、答えの前は札の言葉(new_findings 1)の相談が先
- **根拠**: phase116_payout_explore.py:282-310 code_today / phase141_buried_three.py:45,69,137・phase143_danger_add.py:121-122,148-149,228 code_today / backtest_bets.py:105-145 code_today / site_fade.py:25-35,54-55,89-99,150-196 code_today / site_gauge.py:110-119,147-173 code_today / config/central_gauge.json(horse.tags に fade)・config/gauge_buy.json(start 2026-11-21)code_today / site_gauge_buy.py:1-8,36-51 code_today / site_super_danger.py:55-74 code_today / site_gauge_buy の import は site_race・site_day・build_site・central_gauge だけ(grep)code_today / doc:deep_dive_2026-10-28:64 / doc:phase311@2026-11-18 1(b)・5c:81

### P12 phase311 5c(A-2 の影響の一覧)の記述に、今のコードと違う所が 3 点ある

- **判定**: partly
- **今のコードの状態**: (1) 成り立つ。model_v2.json の a1 の補正は metrics.calibration.a1(model_v2.json:201-211)で、本番が読むのは一番上の calibration(予想2 の τ・λ、:676-680)。metrics.calibration.a1 を読む物は src・scripts の grep に無い。それでも phase311:25 の A-2 の行は「config/model_v2.json の calibration.a1 の作り直し」を挙げている。作り直しても予想1 には効かず、凍結 main(model_freeze.json:11)と v3 の登録(v3_forward_registration.json:25)を壊すだけ。(2) 成り立つ。backtest.py は凍結 main の code_sha256 に無い(model_freeze.json:13-22)。夜の一括の check_freeze は凍結だけを見る(weekend_batch.py:55-63)ので、backtest.py だけを変えても夜の一括は止まらない。止まるのは T3 で、作業ツリーが汚れている間は morning.py:125-130、コミットの後は module_baseline_ok=0 で capture.py:113-114 の model_mismatch になる。phase311:80 の書き方は、backtest.py も凍結に入るように読める。(3) 半分。上がり好走の自動購入の馬の一覧と取消(plan_up_wide.py:63-76,220-236)と当日の出馬表(site_today_card.py:45-67)は is_primary=1 の行を読み、5c には無い。ただし A-2 で変わるのは勝率の値だけで、馬の集合・名前・取消の名前は変わらない(site_today_card.py:82-92 は名前だけを使う)。A-2 で jra_live の行が止まることも無い(P40)。だから A-2 の分け方では「変わらない」側で、「止まると買わない」は予想1 の記録が欠けたとき(jra_live が止まったとき)の依存。
- **分類**: C
- **深刻度**: 小。文書の直し。ユーザーが Q1 を決める材料(5c)なので、(1)(2) の誤りは A-2 の止まる物・作り直す物の見積もりを狂わせる
- **お金の経路**: 直接は入らない。(3) の依存は上がり好走のワイドの自動購入(予想1 の記録が欠けたレースは買わない)
- **影響**: phase311 5c と 2 章 A-2 の行(Q1 の判断材料)。コードと記録は動かない
- **直し方の案**: 5c に次の 3 行を足す。(a) model_v2.json の calibration.a1 は作り直さない(読み手が無い)。(b) backtest.py は T3 の基準だけで凍結 main ではない(夜の一括は止まらない)。(c) 自動購入の馬の一覧と当日の出馬表は is_primary の行を運ぶだけで、A-2 では変わらない
- **触るファイル**: reports/phase311_central_output_fix_design.md(2 章 A-2 の行、5c:79-83)
- **触ると止まる物**: 止まる物は無い(設計書は固定の外)。phase107 の fixed.json は自分の設計書 .md を固定するが、phase311 は入っていない(fixed.json の走査 code_today)
- **別の版で横に作れるか**: 設計書の版を上げる(v0.5)だけ。既存の行は消さず、直した行を足す
- **再検証**: 無し
- **先に要る物**: なし
- **これを待つ物**: P105(A-2 を選ぶかの判断は 5c の一覧を使う)
- **要る窓**: 要らない
- **相談待ち**: phase311 Q1(ユーザーが A-2 の影響の一覧を求めた、reports/phase311_central_output_fix_design.md:75)
- **優先**: 中。Q1 の答えの前に直すと判断材料が正しくなる。手間は小さい
- **根拠**: model_v2.json:201-211,676-680 code_today / grep metrics.calibration・["calibration"]["a1"](src・scripts で 0 件。nar_display.py:49・v3_forward.py:367 は別のファイルの一番上の calibration)code_today / model_freeze.json:6-22 code_today / v3_forward_registration.json:25 code_today / weekend_batch.py:44,55-63 code_today / oddscap/morning.py:114-130,182・oddscap/capture.py:101-120 code_today / plan_up_wide.py:63-76,209-238 code_today / site_today_card.py:45-99 code_today / doc:phase311@2026-11-18 2 章 :25・5c:79-83

### P13 予想の記録に、実際に使ったモデル・設定の版の印が無い/版の列が HEAD だけを指す(予想1・予想2・phase105・phase240、ページは版で分けずに足す)

- **判定**: confirmed
- **今のコードの状態**: record_prediction は、どの行にも model_hash=config/model_v2.json と rules_hash=config/betting_rules.json の先頭 16 桁を書く。code_commit は HEAD の短い番号だけ(tracking.py:26-44,84-91)。予想2 の行が実際に使う betting_rules_v2.json(cli.py:242,248)のハッシュは入らない。予想1 の重み(model.py)・履歴(backtest.py・features.py)のハッシュも入らない。predictions に作業ツリーの汚れの列は無い(:84-87)。T3 の morning_predictions には dirty・versions_json がある(oddscap/db.py:48)が、本番の行には無い。発走前の経路 jra_live → cli.predict_race → tracking は凍結も T3 の基準も作業ツリーも見ない(jra_live.py と src/keiba_ai の freeze の grep 0 件)。launcher が毎回別のプロセスで起こす(live_launcher.py:383-391)ので、作業ツリーの中身で予想と記録が作られる。気づけるのは毎時の pin_guard の警告だけ(live_launcher.py:964-972,1537)。STATUS.md:33 の「ハッシュが変わると predict が止まる」は、この経路では成り立たない。下流の記録も同じ: 3 つの見方は v2_kind(出どころ)と v2_at だけで、model_sha は自分の係数(site_three_views.py:477,513-515,544-547)。目安は config_sha だけ(site_gauge.py:304-309)。印の重なりは版を書かない(site_signals.py:406-432、site_race.py:279-280、site_nar.py:427-428)。late_odds.py は hashlib を使わない(grep 0 件)。成績・期待値のページは版の列を読まず、溜まった記録を全部足す(site_ev.py:135-142,341-350,406-421、site_*・build_site で rules_hash・model_hash・code_commit の grep 0 件)。
- **分類**: A
- **深刻度**: 中。今は予想1・予想2 とも凍結なので実害は無い(未測定)。予想1 を直す(A-2・2027-04)、予想2 を直す(phase312 B-2、phase297 B-1 は表示の側の変換)ときに、前向きの表(目安・3 つの見方・phase267・印の重なり・期待値の係数)を前後で分けられない
- **お金の経路**: 直接は入らない。上がり好走のワイドの記録(phase267)と自動購入の ◎ の前後も版で分けられない
- **影響**: predictions の行の版の見分け、v3 の H1 の入力(v3_forward.py:175-177 は is_primary の auto の行)、予想3・当日の出馬表の元、data/three_views・data/central_gauge・data/signals・data/late_odds の前向きの記録、成績・期待値・日別のページ
- **直し方の案**: (1) 横の版の記録(jra_live が別ファイルに書く。固定に触らない)。(2) predictions に versions_json・dirty の列を足す(storage.py が固定なので、v3・K1・T3 の固定の作り直しとレビューが要る)。(3) jra_live の頭で凍結と作業ツリーを照らし、合わなければ記録しないか印を付ける(止めると下流の運び手が欠ける、P40)。(4) STATUS.md:33 を「夜の一括と T3 が止まる。発走前の自動の予想は止まらない」に直す
- **触るファイル**: src/keiba_ai/tracking.py(書く値)、列を足すなら src/keiba_ai/storage.py(DB の構造)。横に置くなら scripts/jra_live.py(版の記録を別ファイルに)。下流の記録は scripts/site_signals.py・site_gauge.py・site_three_views.py・late_odds.py。STATUS.md:33 の言葉
- **触ると止まる物**: storage.py は v3 の登録・K1(h106_rebase_1.json・h106_registration.json)・T3 の基準(predict_modules.json)に入っている。触ると v3・K1・T3 が止まる(pin_guard でコミットも止まる)。DB の構造の変更は CLAUDE.md でレビュー必須。tracking.py・jra_live.py・site_signals.py・site_gauge.py・site_three_views.py・late_odds.py はどの固定にも無い(registration・fixed・freeze・predict_modules の走査 code_today)。phase242 の表の道具(late_drop_table.py)だけは固定
- **別の版で横に作れるか**: できる。predictions と storage.py は変えず、jra_live が記録のたびに別ファイル(例 data/pred_versions/<月>.jsonl)へ書く。中身は prediction_id と、model.py・features.py・backtest.py・betting.py・cli.py・model_v2.py・betting_rules(_v2).json・calibration.json・model_v2.json の sha と、git の汚れ。下流の記録は、新しく足す欄として版を書く(前の行はそのまま)
- **再検証**: 版の欄を足した日より前の行は、code_commit・model_hash と日付で分けるしかない(作業ツリーで動いた分は分けられない)。2027-04 の表で前後を分ける線を先に決める
- **先に要る物**: なし
- **これを待つ物**: P105(A-2)、P21・P28(予想2 の数字の直し)、P82(期待値の係数の混ざり)、P140(2027-04 の作り直し)。直しの前に版の印が要る
- **要る窓**: 要らない(仕組みの穴で、数えない)
- **相談待ち**: 既にある相談には無い
- **優先**: 中。予想1 か予想2 を直す前(A-2、phase312 B-2、phase310、2027-04)に入れないと、直しの前後を分けられない。今すぐの誤りは無い
- **根拠**: tracking.py:26-44,61-105 code_today / cli.py:242,248,1031-1049 code_today / jra_live.py:260-311(freeze・baseline・dirty の grep 0 件)code_today / src/keiba_ai の freeze の grep 0 件 code_today / live_launcher.py:383-391,964-972,1537 code_today / oddscap/db.py:48・morning.py:114-133 code_today / site_three_views.py:468-479,513-515,536-559 code_today / site_gauge.py:285-319 code_today / site_signals.py:406-432・site_race.py:277-280・site_nar.py:426-428 code_today / late_odds.py(hashlib・sha の grep 0 件)code_today / site_ev.py:135-142,341-350,406-421 code_today / v3_forward.py:170-182 code_today / STATUS.md:33 doc:STATUS@2026-11-17 / registration の走査(storage.py は v3・h106 に、tracking・jra_live はどこにも無い)code_today

### P40 予想1 の発走前の行が、札の人気・目安・予想3 のオッズ・当日の出馬表・直前の画面をまとめて運ぶ(運び手)。その行を作る jra_live の経路は凍結の変更で止まらない

- **判定**: partly
- **今のコードの状態**: 運び手が予想1 の行に集中しているのは成り立つ。印の重なりは予想1 の行が無いと空(site_signals.py:102-110)。目安 2 は「予想1 の予想が無く、札を作れない」(site_gauge.py:154-157)。直前の画面は予想1 が無いと出ない(site_soon.py:92-94)。札の記録の門は予想1 の pre・auto だけ(site_race.py:345,376,455,483,511)。予想3 のオッズは予想1 の行で、無ければ予想2 の行(site_yosou3.py:380-389)。当日の出馬表は is_primary の朝の行(site_today_card.py:45-67)。v3 の H1 は is_primary の auto の行(v3_forward.py:175-177)。自動購入の馬の一覧も is_primary(plan_up_wide.py:66)。その行を作る jra_live には凍結の照合が無い(grep 0 件、jra_live.py:260-311)。M-side-1 の「予想1 を変えても行は止まらず、新しい版の中身が混ざる」は正しい。一方、M-screen-8 の「凍結の照らしで朝の予想が止まると、これが全部同時に欠ける」(components の [screen] 予想1 の発走前の行にも同じ記述)は誤り。凍結で止まるのは T3(odds の DB の morning_predictions に書く、oddscap/morning.py:168-192)と夜の一括(batch の行)だけ。運び手が読む keiba.db の pre・auto の行は jra_live が書き続ける。運び手が一斉に欠けるのは jra_live 自体が止まったとき(サイトの不調・予算・403・launcher の停止、jra_live.py:466-509)。
- **分類**: C
- **深刻度**: 中。予想1 を直すと、札・目安・予想3 の人気の母集団と人気の時点が新しいレースから一斉に替わる(未測定)。予想3 に渡るオッズは中央値で発走 65 分前(360 レース。doc:phase311@2026-11-18 1(a))
- **お金の経路**: 一部入る。上がり好走のワイドの自動購入は is_primary の行が無いレースを飛ばす(買わない側。誤って買う側ではない)
- **影響**: 中央の札(印の重なり・来にくい人気薄・ハンデ増・調教片方・前走の相手)、目安 2・目安の買い、‼超危険馬、予想3・3 つの見方、当日の出馬表の 4 つの読み手、直前の画面、v3 の H1、上がり好走のワイドの馬の一覧
- **直し方の案**: (1) 今のまま、依存の地図だけ直す(components の誤った 1 行と 5c)。(2) 人気・馬の一覧の運び手を、予想と別の行に分ける(新しく足す欄、始める日つき)。(3) jra_live に凍結の照合を足す(合わないと行が止まり、運び手が一斉に欠ける。勧めない)
- **触るファイル**: 運び手を分けるなら scripts/jra_live.py(人気・馬の一覧を予想と別の行やファイルに)と各 site_*.py の読み口。照合を足すなら scripts/jra_live.py
- **触ると止まる物**: jra_live.py・site_signals.py・site_gauge.py・site_today_card.py・site_yosou3.py はどの固定にも無い。v3_forward.py は v3 の登録の固定の対象(v3_forward_registration.json)。H1 の読み口を変えると v3 が止まる。札の前向きの記録(11/14〜の 5 本、phase266・279・293)の母集団が途中で替わる
- **別の版で横に作れるか**: できる。jra_live が予想と別に、出馬表の馬の一覧とオッズ(時点つき)を 1 行書く。読み手は始める日から新しい行を読み、前の日は今のまま。v3 の H1 は登録の決まりどおり予想1 の行のまま
- **再検証**: 運び手を替えたら、各札の記録の門・人気の時点の前後を台帳に 1 行。予想3 の「オッズの時点」の門(phase268 の門 4)
- **先に要る物**: P13(運び手の行の版が分からない)
- **これを待つ物**: P105(A-2 で何が混ざるかの見積もり)
- **要る窓**: 要らない
- **相談待ち**: phase311 Q1(A-2 を選ぶときの影響として 5c に挙がっている)
- **優先**: 低〜中。直すのは予想1 か予想2 の作りを替えるときで、そのときに P13 と一緒にやる。それまでは依存の地図として 5c に置けば足りる
- **根拠**: site_signals.py:99-110 code_today / site_gauge.py:122-157 code_today / site_soon.py:90-99 code_today / site_race.py:345,376,455,483,511 code_today / site_yosou3.py:370-394 code_today / site_today_card.py:45-67 code_today / v3_forward.py:170-182 code_today / plan_up_wide.py:63-76 code_today / jra_live.py:260-311,466-509(freeze の grep 0 件)code_today / live_launcher.py:383-391 code_today / oddscap/morning.py:114-192(書くのは morning_predictions)code_today / weekend_batch.py:46,55-63 code_today / doc:phase311@2026-11-18 1(a)・5c:80-83

### P43 展開のシミュレーションの勝率は予想1、画面の印は予想2(同じ画面で別のモデル)

- **判定**: confirmed
- **今のコードの状態**: コードは前の調べのとおり。展開予想のページは jra_live の朝の回(replay=True、jra_live.py:491)で、本予想の prediction(adopted=false なので予想1)から書く(jra_live.py:306-310)。アニメーションのゴールはそのページの勝率(site_shape.py:337-356)。11/14 から画面の印は予想2(site_base.py:268-272)。前の調べと違う点: 文書に記載がある。phase266_central_screen_gauge_design.md:106(11/16)に「アニメーションのゴールの順は予想1 の勝率の順のまま」とある。障害はアニメーションが無いので、障害の主の欄の問題(P08)とは重ならない。
- **分類**: A
- **深刻度**: 小。表示だけ。ゴールの順と画面の ◎ がずれるレースの割合は未測定
- **お金の経路**: 入らない
- **影響**: レース詳細の展開のシミュレーション(1,000 回の勝つ割合を含む)
- **直し方の案**: (1) 今のまま(phase266:106 で受け入れ済み)。(2) 替えの日からのレースは予想2 の勝率で引く。(3) アニメーションに「予想1 の勝率」と出す(画面の断りの言葉はユーザーに先に聞く決まり)
- **触るファイル**: scripts/jra_live.py(write_replay に影の予想2 の勝率も入れる)か scripts/site_shape.py(anim_html の勝率を画面の主の行から差し替える)
- **触ると止まる物**: site_shape.py・jra_live.py は固定の外。cli.py に触る直しなら T3 の基準。race_sim.json などの展開の設定は固定の外。pace.py は凍結 main(触らない)
- **別の版で横に作れるか**: できる。site_shape.anim_html で、替えの日からのレースだけ勝率を予想2 の行に差し替える(ページの元のファイルは変えない)
- **再検証**: phase172 の実物の確認(1,000 回の 1 着の割合が表示の勝率に近いか)をやり直す
- **先に要る物**: なし
- **これを待つ物**: なし
- **要る窓**: 要らない
- **相談待ち**: 無し
- **優先**: 低。表示だけで、受け入れた形として phase266 に書いてある
- **根拠**: jra_live.py:305-311,479-491 code_today / site_shape.py:337-364 code_today / site_base.py:262-272 code_today / model_v2.json:177 code_today / doc:phase172_race_sim_design.md:13(勝率は表示中の本命の勝率)@2026-10-31 / doc:phase266_central_screen_gauge_design.md:106@2026-11-16

### P72 「予想1 買い判定」の札・成績・札の材料は予想1、画面の ◎ は予想2(判定の軸が 2 つ)

- **判定**: confirmed
- **今のコードの状態**: 画面の ◎ は予想2(site_base.py:268-272)。判定の札は予想1 の発走前の判定が買い・少額のときだけ「予想1 買い判定/少額」(site_race.py:94-98、site_base.py:283-286)。札は一覧のカード(site_day.py:283)、レース詳細の見出し(build_site.py:1030)、直前の画面(site_soon.py:171、site_day.py:84 の組み合わせ)に出る。site_day.py:84 と :279 は、目安の買い(gauge_buy_tag)を同じ所でつないでいる。おすすめは替えの後は出さない(site_base.py:275-280)。札の材料(R9 = 予想1 の 1 位)と成績・期待値のページ(site_ev.py:341-350)も予想1。これは 11/14 のユーザーの決め(「予想の軸がいくつかあって構わない」、phase266:105)で受け入れた形。
- **分類**: C
- **深刻度**: 小。表示の読み違いだけ。予想1 の取消の扱いを直すと、平地の札が出るレース 106 のうち 8 が見送りに、見送り 333 のうち 10 が買いに替わる(doc:phase311@2026-11-18 1(b))。画面の ◎ と札の ◎ がずれる割合は未測定
- **お金の経路**: 入らない(予想1 の判定は自動購入に入らない。doc:phase311 5c:83「自動投票の IPAT・期間の印・直前の急落は予想1 を読まない」)
- **影響**: 一覧のカード・レース詳細・直前の画面の「予想1 買い判定」の札。成績・期待値のページの ◎
- **直し方の案**: (1) 今のまま(11/14 の決め)。(2) A-1(札を外す。11/14 の決定の取り消し)。(3) 障害だけ控える(A-J、P08)
- **触るファイル**: scripts/site_race.py(a1_signal)、scripts/site_day.py:84,279,283、scripts/site_soon.py:171、scripts/build_site.py:1030
- **触ると止まる物**: どれも固定の外。site_day.py:84 は目安の買い(phase279、11/21 から)と同じ所でつないでいるので、外し方を誤ると 11/21 からの札も出なくなる
- **別の版で横に作れるか**: できる。config の始める日で、その日からのレースだけ札を外す(A-1)
- **再検証**: A-1 を選んだら台帳 6 章に「外した」の 1 行。目安の買いの札が残っているかを作り比べで確かめる
- **先に要る物**: なし
- **これを待つ物**: なし
- **要る窓**: 要らない
- **相談待ち**: phase311 Q1(A-1 が選択肢の 1 つ)
- **優先**: 低。ユーザーが受け入れた形で、外すかは Q1 の A-1 の答えしだい
- **根拠**: site_race.py:85-98 code_today / site_base.py:268-286 code_today / site_day.py:80-87,279,283 code_today / site_soon.py:171 code_today / build_site.py:1030,1049-1050 code_today / site_ev.py:341-350 code_today / doc:phase266_central_screen_gauge_design.md:88-90,105@2026-11-11・11/14 / doc:phase311@2026-11-18 2 章 A-1・1(b)

### P76 判定 S〜D は回収率を分けない・自信度は雑音の最大値・R9 は 6 割のレースで出る

- **判定**: confirmed
- **今のコードの状態**: 3 点とも文書の数字で、今日のコードは数字が出たときと同じ形のまま。判定の基準・自信スコア・R9 の決まりを変えたコミットは無く、betting_rules.json は凍結 main で一致している。判定 S〜D が回収率を分けないこと(地方 648R)は、ユーザーが 10/28 に「文言は足さない・基準も変えない」と決めて閉じた(phase94_trial_review.md:49)。自信スコアは ◎ の 3着内の見込み(cli.py:993 の表示)で、「雑音の最大値」(情報ゼロでも S 0.881)はその後の扱いの記録が無い。R9 が 60.7% のレースで当たる件は、研究の候補の一覧では外した(market_bias_catalog_2026-10-28.md:55)。ただし本番の消し候補 → 目安 2 → 目安の買いには残っている(site_fade.py:29,192、P11)。
- **分類**: C
- **深刻度**: 中。地方 648R の回収率は S 71.5・A 65.9・B 72.5・C 72.5・D 61.7%(doc:audit_2026-10-27:121)。本命を市場寄りに替えると S の 61% が馬単になる。情報ゼロのモデルでも S 0.881(doc:deep_dive_2026-10-28:63)。R9 は 60.7%、◎ が 1〜2 番人気は 59.5%(同 :64)。今の画面での影響は未測定
- **お金の経路**: 入らない(判定は自動購入に入らない、doc:phase311 5c:83)
- **影響**: 予想1 買い判定の札・信頼度の文字、地方の判定、目安の買い(R9 経由)、本命を替えるときの判定の意味
- **直し方の案**: (1) 今のまま(S〜D は閉じた)。(2) 本命を替える設計(2027-04)で、信頼度を市場土台の比に移す(10/28 の案)。(3) R9 を消し候補の合計から外す(P11)
- **触るファイル**: 判定の作りを替えるなら src/keiba_ai/recommend.py(decide_skip)・config/betting_rules.json。R9 なら scripts/site_fade.py
- **触ると止まる物**: recommend.py と betting_rules.json は凍結 main(model_freeze.json:8,19)で、夜の一括と T3 が止まる。recommend.py は T3 の基準にもある。betting_rules.json は v3 の登録(v3_forward_registration.json:26)にもあり、v3 も止まる。site_fade.py は固定の外
- **別の版で横に作れるか**: 判定は、市場土台の比で選ぶ別の判定を横に作れる(10/28 の案は v4 の look と D の設計の後)。R9 は P11 と同じく始める日つきで切り替えられる
- **再検証**: 判定を替えたら、見送りの線・信頼度の線・前向きの判定の記録。R9 なら目安 2・目安の買いの表
- **先に要る物**: P03(予想1 の確率の校正が合っていない上で、自信スコアを ◎ の 3着内の見込みから作る)
- **これを待つ物**: なし
- **要る窓**: 新しく数えるなら中央 2021〜23(何度目かの読み)。10/03 からの記録は前向きの登録と重なる
- **相談待ち**: S〜D はユーザーが決めて閉じた(10/28)。自信スコアと R9 の出る割合は、既にある相談に無い
- **優先**: 低。S〜D はユーザーが閉じた。自信スコアの意味の問題は本命を市場寄りに替えるとき(2027-04 以降)に効く。R9 は P11 で扱う
- **根拠**: doc:audit_2026-10-27.md:121 / doc:deep_dive_2026-10-28.md:63-64 / doc:phase94_trial_review.md:49(10/28 のユーザーの決め) / doc:market_bias_catalog_2026-10-28.md:55 / site_fade.py:29,89-99,192 code_today / cli.py:556-568,993 code_today / model_freeze.json:8,19 code_today

### P81 「発走の後に作った予想」の判定が予想1 の時刻だけで決まる

- **判定**: partly
- **今のコードの状態**: コードの事実は成り立つ。row['post_hoc'] は予想1 の表示の行(pre・auto)の時刻だけで決まる(build_site.py:806)。ただし、予想2 の発走前の行だけがあるレースは、今の記録の流れではできない。jra_live は本予想(予想1)を記録してから同じ呼び出しで影の予想2 を記録する(jra_live.py:307-308)。手の記録も同じ順(cli.py:1032,1044-1049)。jra_live は発走 5 分前を過ぎると記録しない(:301-302)ので、数秒後の影の行が発走をまたぐことも無い。下流の前向きの記録は、どれも自分で「今が発走前か」を照らしている(site_gauge.py:301-302、site_three_views.py:541-543、site_signals.py:418-419)。おすすめと予想1 買い判定は予想1 の行が要る(site_base.py:283-286)。前の調べの懸念の場面は、今は起きない。
- **分類**: A
- **深刻度**: 小。今の流れでは誤りの場面が起きない(未測定ではなく、作りの上で起きない)
- **お金の経路**: 入らない
- **影響**: 予想2 が本命になる(adopted が true、cli.py:1031)か、予想2 だけを記録する道ができたときの、画面の「発走後に作った」の印
- **直し方の案**: (1) 今のまま。(2) post_hoc を主の行(main_pred)の時刻で照らす
- **触るファイル**: scripts/build_site.py:806(main_pred の行の時刻で照らす)
- **触ると止まる物**: build_site.py は固定の外。止まる物は無い
- **別の版で横に作れるか**: できる(post_hoc を主の行の時刻で照らす関数を足し、替えの日からのレースに使う)
- **再検証**: 無し
- **先に要る物**: なし
- **これを待つ物**: なし
- **要る窓**: 要らない
- **相談待ち**: 無し
- **優先**: 低。予想2 を本命にする設計か、予想2 だけを記録する道を作るときに一緒に直せば足りる
- **根拠**: build_site.py:700-714,771,806-807 code_today / site_base.py:268-295 code_today / jra_live.py:294-311 code_today / cli.py:1020-1051 code_today / site_gauge.py:285-302・site_three_views.py:536-543・site_signals.py:406-419 code_today

## B3 中央 予想2(v2)と表示の補正

### P20 予想2(v2)の 3着内の見込みが人気帯で偏る(実際÷見込み 1 番人気 1.19・2〜3 番 1.18・4〜7 番 1.03・8 番以下 0.64、◎ 0.96)。画面は未補正

- **判定**: confirmed
- **今のコードの状態**: reports/phase312_logs/fit.json の「前」の 5 マス(実際÷見込み、3着内)= 1 番人気 1.1937・2〜3 番 1.1834・4〜7 番 1.0277・8 番以下 0.6359・◎ 0.9615 をファイルで確かめた(code_today)。config/model_v2.json:233-243 の検証の勝つ見込みの帯は 見込み÷実際 0.807・1.010・1.989(train_v2.py:148-158 で比が predicted/wins であることを確かめた。予想1(A1)は :433-443 で 0.621・1.047・2.839)= 同じ向き。画面の数字は記録の probs_json をそのまま出す(site_race.py:73-75・120、site_day.py:257-263、site_soon.py:104-112)。補正の部品は無い: scripts/site_*.py・build_site.py・src に phase312・popfix・wet_turf の参照なし(Grep)、git ls-files で phase312 は道具・テスト・logs・設計書だけ。前の調べの記述と食い違いなし。ただし E-audits-3 の深刻度「高」は ◎ の選び(P25)と混ぜた評価で、この問題そのものは表示の数字のずれ
- **分類**: B
- **深刻度**: 中。画面の数字が人気の帯で 2〜4 割ずれる(1 番人気は実際が見込みの 1.19 倍 [1.17,1.21]、8 番人気以下は 0.64 倍 [0.62,0.66]。doc:phase311_central_output_fix_design@2026-11-18 5b 章・fit.json)。◎ は 0.96 [0.94,0.98] で線の中 = ◎ の選びのずれは小さい。判定(予想1)・買い目・自動購入の ◎ には直しても直さなくても影響しない設計(doc:phase312_v2_popularity_fix_design@2026-11-18:28)。お金への直の影響: 無し(手で買う人の読み違いだけ、未測定)
- **お金の経路**: 入らない(phase312 は印・◎・記録・自動購入を変えない設計、phase312:28)
- **影響**: 中央の画面の予想2(v2)の数字 5 か所(MODEL PICK・全頭の一覧・予想1 タブの予想2 列・一覧カードの ◎・直前の画面の ◎)と一覧カードの荒れの札。記録・目安の top_v2・3 つの見方の A(順位だけ)・上がり好走の ◎ は記録を読むので画面の直しは届かない
- **直し方の案**: B-2(phase312: p' ∝ p^a・q^b、数字だけ直し ◎ はそのまま)/直さず画面に人気の帯のずれを書かない今のまま/B-4(画面の主を予想3 に替える、11/21〜23 の出方を見てから。phase311:44)
- **触るファイル**: 新しい表示の関数(phase312 設計 1 章では phase297 の scripts/site_wet_turf.py の shown_probs と 1 つにまとめる)と係数の写しの config、呼ぶ側の scripts/site_race.py・site_day.py・site_soon.py・build_site.py(5 か所)。cli.py・model_v2.py・config/model_v2.json は触らない
- **触ると止まる物**: 画面の側のファイルは凍結 main・T3 の基準 predict_modules.json・v3・K1・pin_guard のどれにも入っていない(部品の地図の「予想2 の数字を出す画面」は固定なし)。止まる物は無い。ただし直した dict を記録・札の材料・結果の状態(site_html.py:352)に渡すと phase266(top_v2)・phase277・phase297 の前向きの記録の前後が混ざる。台帳 6 章に表示の行と phase266・277・297 への追記が要る
- **別の版で横に作れるか**: できる。記録(probs_json)は変えず、画面に出す直前に掛ける関数を別ファイルで作り、始める日を config に持つ(2099-01-01 で戻せる)。印は記録の順から、数字だけ直した値から取る作りにする(今の印は渡された dict の並べ直しなので、そのまま渡すと ◎ が替わる)
- **再検証**: phase312 の門 1〜4(2024-01-01〜03-29、1 回だけ)、作り比べ(記録のハッシュが同じこと)、荒れの札の件数、台帳 6 章の 3 行。予想2・τ・λ・phase297 の温度・オッズの時点のどれかが替われば a・b・λ2'・λ3' の当て直し
- **先に要る物**: P29, P26, P100, P96, P28, P27
- **これを待つ物**: P21, P24, P30
- **要る窓**: 当てはめ 2021-01-01〜2023-12-31(開発の窓。phase311 5b と phase312 の fit で同じ量を 2 回読んだ)。門 2024-01-01〜03-29(何度目かの読み・1 回だけ・phase310 案 a の選ぶ年と取り合い = P100)。最近の予想2 の記録 11/14〜 で ◎ が最大でない割合(結果は読まない)
- **相談待ち**: STATUS.md:45「予想2 の直した数字を出す確かめに進むか」答え待ち。phase312:21・30・81-82 の 2 つ(◎ が最大でない 4 割の扱い・prompt_spec の 1 行)は門の前に聞く予定(pending_questions.json)
- **優先**: 待ち: 門は Fable の再レビュー(11/19 07:00 以降)とユーザーの答え(◎ が最大でない 4 割の扱い・prompt_spec の 1 行)の後で、画面は phase297 を作った後(11/22 以降)の順に決まっているため
- **根拠**: reports/phase312_logs/fit.json(前_3着内_*・前_◎) code_today / config/model_v2.json:177-183・233-243・433-443 code_today / src/keiba_ai/train_v2.py:148-158 code_today / scripts/site_race.py:73-75・113-121 code_today / scripts/site_day.py:253-263 code_today / scripts/site_soon.py:103-112 code_today / Grep(scripts・src に phase312 の表示の参照なし)・git ls-files code_today / doc:phase311_central_output_fix_design@2026-11-18(5b 章 63-73 行) / doc:phase312_v2_popularity_fix_design@2026-11-18(0 章 8 行・1 章 27-28 行・7 章)

### P21 phase312 の人気補正(a 0.188・b 1.013)で数字がほぼ市場になり、予想2 独自の情報がほぼ消える。◎ が直した 3着内の最大でないレース 40.7%、prompt_spec の「推定とオッズのズレ」が作りの上で小さくなる

- **判定**: confirmed
- **今のコードの状態**: fit.json の係数 a 0.187894・b 1.013039・λ2' 0.82674・λ3' 0.726113・市場だけ c 1.161751。3着内の対数損失(1 頭あたり)前 0.435351・後 0.414459・市場だけ 0.41636(後と市場の差 0.0019)。◎ が直した 3着内の最大でないレース 4,061/9,970 = 40.73%、芝・重不良 162/388 = 41.75%(code_today、ファイルで確かめた)。道具の hon_not_max は ◎ = 直す前の順(phase312_v2_popfix.py:246-252・150)。画面の印は保存されず、渡された dict を 3着内率で並べ直して作る(site_race.py:73-75・120、site_day.py:259-263、site_soon.py:110、結果の状態の ◎ も site_html.py:352 で同じ dict)= 直した dict をそのまま渡すと ◎ が替わる作り。見方の説明 site_trends.py:52-53「◎○▲△☆ は3着内率の順の1〜5位」は直した数字では 4 割のレースで成り立たない。prompt_spec STEP19(docs/prompt_spec.md:197-199)と判断の優先順位 1(:217)は「推定確率とオッズのズレ」。自動購入の ◎ は朝の最初の予想2 の行の win の一意の最大(plan_up_wide.py:84-107)で、画面の ◎(最新の行の top3 の最大)と物差しも時点も別(設計どおり)。地方は phase305 で既に同じ形(印は足し引きの前の順・表の並びは足し引きの後・注記あり、site_nar.py:549-558・816-818)= P60 の側。画面の部品は未実装
- **分類**: B+C
- **深刻度**: 中。表示だけ(phase312:28)。直すと予想2 独自の分は当てはめた窓の中でも対数損失で 1 頭あたり 0.0019 しか市場だけに勝たず(fit.json)、門 2(市場だけより良い)の区間が 0 をまたいで出せない恐れ(doc:phase312:53、門の窓 約 800 レース)。出すと 4 割のレースで ◎ より他の馬の 3着内率が高く出る。予想(数字の正しさ)は良くなる向き(人気の帯 0.93〜1.08、fit.json)、判定・買いは変わらない。お金: 入らない
- **お金の経路**: 入らない(印・◎・自動購入は記録を読む)
- **影響**: 画面の予想2 の 5 か所・荒れの札・印と数字の並び・見方の説明(site_trends.py:52-53)・prompt_spec STEP19 のズレの見え方・phase297 の「順は変わらない」(doc:phase297@2026-11-16:46)・台帳 6 章の phase266・277・297 の行の意味。記録の ◎(目安の top_v2・直近の振り返り・上がり好走の ◎・3 つの見方の A)と画面の数字の一番が別になる
- **直し方の案**: (1) 印は記録の順・数字は直した値(設計の案、4 割で食い違いを見本で見せる)/(2) 門 2 が外れたら出さない(設計の決め)/(3) 直す前の数字も並べる(prompt_spec の 1 行の答え次第)
- **触るファイル**: 表示の関数(新規)と呼ぶ側 5 か所(site_race.py・site_day.py・site_soon.py・build_site.py)、site_trends.py の説明、docs/prompt_spec.md の 1 行(ユーザーの答え次第)
- **触ると止まる物**: 止まる固定は無い(画面の側は凍結・T3・pin_guard の外)。記録・札の材料に直した値を渡すと phase266・267・277・297 の前向きの記録の前後が混ざる
- **別の版で横に作れるか**: できる。印は記録の順・数字は直した値、の 2 本立てを表示の関数の中で持つ。直す前の数字を並べて出す版(ズレを見る用)も横に作れる
- **再検証**: 門 1〜4、作り比べ(記録のハッシュ)、見本をユーザーに見せる、台帳 6 章の追記。phase297 の作りが替われば a・b・λ' の当て直し
- **先に要る物**: P20, P29
- **これを待つ物**: P24, P30
- **要る窓**: P20 と同じ(門 2024-01-01〜03-29 は 1 回だけ)。◎ が最大でない割合の最近の数えは 11/14〜 の記録で結果を読まない
- **相談待ち**: phase312:21・30・82(pending_questions.json: 40.7% の扱い・prompt_spec の 1 行)。STATUS.md:45
- **優先**: 待ち: ◎ が最大でない 4 割の扱いと prompt_spec の 1 行はユーザーの答え待ち(門の前に聞く予定)、門自体も Fable の再レビューの後
- **根拠**: reports/phase312_logs/fit.json(係数・対数損失・◎ が最大でない) code_today / scripts/phase312_v2_popfix.py:150・167-174・246-252 code_today / scripts/site_race.py:73-75・120 code_today / scripts/site_day.py:259-263 code_today / scripts/site_soon.py:104-112 code_today / scripts/site_html.py:348-352 code_today / scripts/site_trends.py:52-54 code_today / scripts/plan_up_wide.py:79-107 code_today / scripts/site_nar.py:549-558・816-818 code_today / docs/prompt_spec.md:197-199・217 code_today / doc:phase312_v2_popularity_fix_design@2026-11-18(1 章 21・27-30 行、2 章 34 行、5 章 53・55 行、7 章 81-82 行) / doc:phase297_wet_turf_discount_design@2026-11-16(1b 章 46 行)

### P22 予想2 の累積の状態(騎手・調教師の率・基準タイム・クラスの補正・予想1 由来の馬ごとの累積)に窓が無く、学び・研究・本番で列の分布が違う

- **判定**: confirmed
- **今のコードの状態**: model_v2.py:157-166 の騎手・調教師の [3着内, 出走]・global_top3・a1 = FeatureHistory()・par_times・class_offset は足し続けるだけで期日で切る処理が無い(update_race :353-359、update_day :309-317)。基準タイムは全件の中央値(:252-257)。予想1 由来の列(features.py)は jockey_score・recent_form・time_index・pace_style が直近 N 件の窓(:245・251・254・280)、track_score・course_aptitude・track_condition_aptitude は全件(:248・271・277)、時計の z の基準は (芝ダ, 距離, 馬場) の全期間の Welford(:337-346)。本番は keiba.db だけ(jra_live.py:442)で build_history(conn, before_date) が全レース(model_v2.py:398-413、cli.py:408)。学びの行 2024-03-30〜2025-12-28(model_v2.json:178-181)は DB の最初の日から 180 日の慣らし(model_v2.py:36・439、notes)なので履歴は約 0.5〜2.25 年。研究の道(db_window 2020-01〜、phase312_v2_popfix.py:32・73-85)の 2021〜23 の行は約 1〜4 年。本番は keiba.db の始まり 2023-10(doc:audit_factor_coverage_2026-11-17@2026-11-17:93)から約 3.1 年で毎週伸びる。標準化の平均と幅は学びで固定(model_v2.py:489-491)。前の調べの E-status_mem-15・E-designs-8 が引いた phase310:29 の「学び(1〜4 年分)と本番(7 年分)」は今の予想2 の本番の道の数字と合わない(keiba_jv.db 2020〜 の作り直しの道の話なら合う)= M-v2-3 の指摘が正しい。地方の予想(nar_v1)の時計の z も全期間(nar_model.py:182・324-329)、騎手は 300 騎乗の窓(:183-185)
- **分類**: B(+A: phase310:29 の文書の数字が今の予想2 と合わない)
- **深刻度**: 未測定(中の恐れ)。当てた τ(学びの OOF、0.5〜2.25 年)・phase297 の温度と phase312 の a・b(研究の道、1〜4 年)がどれも本番(約 3.1 年)と別の深さ。ただし予想2 の人気の帯のずれは研究の道(fit.json)と本番に近い検証 2026-01〜09(model_v2.json:233-243)で同じ向きなので、深さの違いだけで出ている物ではない。お金: 予想2 の ◎ を通して上がり好走のワイドに入りうる、大きさ未測定
- **お金の経路**: 間接に入りうる(予想2 の ◎ → 上がり好走のワイドの軸、plan_up_wide.py:84-107)。大きさ未測定
- **影響**: 予想2(v2)の 41 列の分布 → 数字・印・上がり好走のワイドの ◎・3 つの見方の A・展開の図とシミュレーション(cli.py:506-608 が build_history を使う)。地方の予想の時計の列
- **直し方の案**: phase310: 累積の状態を全段で 730 日の窓にそろえ、定数は対象日より前の値だけで作る。それまでは手を入れない
- **触るファイル**: src/keiba_ai/model_v2.py(HorseHistoryV2 に窓)、src/keiba_ai/features.py、src/keiba_ai/train_v2.py、config/model_v2.json と config/betting_rules_v2.json の作り直し
- **触ると止まる物**: 凍結 main(reports/model_freeze.json の model_v2.py ea43df…・features.py 3bc05a…・model_v2.json 606786…、今のファイルと一致を Get-FileHash で確かめた)→ 夜の一括と朝の予想が止まる。T3 の基準(config/predict_modules.json:32-33・48-49)。v3 の登録(v3_forward_registration.json:18・25)、K1(h106_registration.json:20)、地方 v4(nar_v4_registration.json:12 に model_v2.py)。pin_guard
- **別の版で横に作れるか**: できる(phase310 の作り直しとして別の型・別のファイルで横に作り、今の予想2 は凍結のまま)。今の予想2 の中に窓を入れる直しは学び直しになり横には置けない
- **再検証**: 係数・標準化・τ・λ2・λ3・betting_rules_v2.json・adoption_checks、phase297 の温度 1.0、phase312 の a・b・λ'、3 つの見方の説明の数字(phase275)、上がり好走の ◎、展開の表示(config/pace_accuracy.json)、v3 の比べる相手、phase266・267・277 の前向きの記録の前後
- **先に要る物**: P140, P109, P100, P101
- **これを待つ物**: P26
- **要る窓**: 大きさを測るのは列の分布だけで結果の窓は要らない。作り直しは phase310 の窓(案 a: 学ぶ 2021〜23・選ぶ 2024 / 案 b: 2025)で相談待ち
- **相談待ち**: phase310 の期間(案 a・b)と始める時期(phase310:3-4・50-53、pending_questions.json)
- **優先**: 低: 直すのは 2027-04 の作り直し(phase310)の中と決まっている。大きさは結果を読まずに数えられる(学びの頃と今の 41 列の分布の比べ、phase310 6 章の 2)
- **根拠**: src/keiba_ai/model_v2.py:36・157-174・252-257・309-317・353-359・398-413・439・489-491 code_today / src/keiba_ai/features.py:244-298・330-346 code_today / src/keiba_ai/cli.py:408・429-440 code_today / scripts/jra_live.py:442 code_today / config/model_v2.json:178-181 と notes code_today / scripts/phase312_v2_popfix.py:32・73-85 code_today / src/keiba_ai/nar_model.py:182-185・324-329 code_today / reports/model_freeze.json(main の code_sha256)と Get-FileHash code_today / doc:phase310_central_rebuild_design@2026-11-18(1 章 29 行) / doc:audit_factor_coverage_2026-11-17@2026-11-17(93 行)

### P23 予想2 の騎手名の鍵(phase265 で直した)に減量の印が入る疑い

- **判定**: partly
- **今のコードの状態**: phase265 のそろえは入っている: cli.py:418-427 で予想2 で計算する回だけ calc_entries で騎手名を「印 + 3 文字まで」に(jockey_names.py:14-31)。成績の表は名前が鍵(model_v2.py:228 の _rate、:354-357 の更新、予想1 由来の jockey_score は features.py:250・334-335)。DB の名前は騎乗ごとの結果のページの名前で減量の印を含む(jockey_names.py:3、doc:phase90_lore_misc_design 54 行「騎乗ごとの名前(結果のページの時点)」)。このため見習いの印が替わると同じ騎手の成績が別の鍵に分かれ、新しい鍵は件数が少なく全体の率に寄る(PRIOR_STRENGTH 20、model_v2.py:39・169-174)。見張り unmatched_jockeys(jockey_names.py:34-49)は名前が表に無いときだけ警告するので、新しい印で 1 回乗った後は警告が出ない。3 文字に切って別の騎手が同じ鍵になる恐れは DB の名前そのものの性質。どれも学びと本番で同じ扱いなので食い違いではなく、列が薄くなる問題。文書に記録は見当たらない(phase265 設計 66 行の「確認」は出馬表と DB の印の付き方の違いで、DB の中の分かれではない)。分かれる騎手・騎乗の数は数えていない = 仕組みは確かめた、大きさは確認できない
- **分類**: B
- **深刻度**: 小(未測定)。予想2 の jockey_top3 と予想1 由来の jockey_score。減量の印つきの騎乗の市場に対する差は 2 回調べて差を確認できず(doc:phase298_rookie_jockey_design@2026-11-16:47 の phase37 H1・phase90 H059)で、これは列の薄さの大きさとは別の問い。お金: 予想2 の ◎ を通して上がり好走のワイドに入りうるが未測定
- **お金の経路**: 間接に入りうる(予想2 の ◎)。未測定
- **影響**: 予想2 の騎手の列(jockey_top3・jockey_score・展開の騎手の癖)、予想1 の jockey_score(本命の確率)
- **触るファイル**: src/keiba_ai/jockey_names.py・cli.py(騎手を ID で引く)、src/keiba_ai/model_v2.py・features.py(鍵を ID に)、学び直し
- **触ると止まる物**: jockey_names.py と cli.py は T3 の基準(config/predict_modules.json:28-29・40-41)、cli.py は STATUS 4 章の触ってはいけない物。model_v2.py・features.py は凍結 main・v3・K1・地方 v4。本番の側だけ鍵を替えると学びと本番の食い違いを新しく作る
- **別の版で横に作れるか**: 今の予想2 の中では作れない(鍵を替えると学び直し)。phase310(騎手は ID で数える、phase310:30)で横に作る。大きさの数え(jockey_id ごとの印の違う名前の数と騎乗の数)は結果を読まずに別の道具でできる
- **再検証**: 予想2 を作り直すなら P22 と同じ全部。phase265 の見張りの数(11/14 の warning 0)の意味も替わる
- **先に要る物**: P120
- **要る窓**: 数えは名前と ID だけで結果の窓は要らない(DB を読む作業は要る)
- **優先**: 低: 大きさ未測定で、phase310 で ID に替える予定がある
- **根拠**: src/keiba_ai/cli.py:418-427 code_today / src/keiba_ai/jockey_names.py:1-49 code_today / src/keiba_ai/model_v2.py:39・169-174・228・354-357 code_today / src/keiba_ai/features.py:250・334-335 code_today / doc:phase265_jockey_name_fix_design@2026-11-11(9・24・66 行) / doc:phase90_lore_misc_design(54 行) / doc:phase310_central_rebuild_design@2026-11-18(1 章 30 行)

### P24 荒れ・大荒れの札の線が、表示の数字の直し(phase297・312、地方は phase305・313)で意味を替える

- **判定**: confirmed
- **今のコードの状態**: site_day.py:174-190 の線(◎ の 3着内率を小数 1 桁に丸めて 30.0% 以下 大荒れ・40.0% 以下 荒れ)は今のまま。中央はカードの ◎(予想2 の記録の 3着内の最大、site_day.py:253-263)で付く。地方はカードの top3 が画面に出す数字 shown(phase305 の足し引きの後、site_nar.py:1332)なので、11/18 から足し引きの数字で付いている。phase297・312 は表示の数字から作る決め(doc:phase297@2026-11-16 1 章 33 行・6 章 Q2「割り引いた数字」、doc:phase312@2026-11-18 1 章 27 行)で、どちらも未実装(config/wet_turf_discount.json・scripts/site_wet_turf.py は Test-Path で無し)。札は判定・買い目・集計に使わない(site_day.py:175-176)。台帳の登録なし
- **分類**: C
- **深刻度**: 小。表示だけ。今の予想2 の ◎ は実際÷見込み 0.96(fit.json)で線の尺度はおおむね合う。phase312 が入ると ◎ の数字がほぼ市場になり人気薄の ◎ のレースで札が増える、phase297 は芝・重不良(年 100〜140 レース、doc:phase297:65)で増える。件数は未測定。お金: 無し
- **お金の経路**: 入らない
- **影響**: 一覧のカードの荒れ・大荒れの札(中央・地方)。phase297・312 の記録の「札の前・後」の列
- **触るファイル**: scripts/site_day.py(線)か、札だけ直す前の数字から作るなら呼ぶ側(site_day.race_row・site_nar の card)
- **触ると止まる物**: 無し(凍結・T3・pin_guard の外、登録なし)
- **別の版で横に作れるか**: できる(線を config に出す/札の元の数字を選ぶだけ)
- **再検証**: phase297 の記録の荒れの札の前・後の counts、phase312 の記録の札の前・後
- **先に要る物**: P21, P28, P62, P61
- **要る窓**: 要らない(件数だけ)
- **優先**: 低: 表示だけで、表示の数字から作るのはユーザーの決め(11/16)。変えるならユーザーの決め
- **根拠**: scripts/site_day.py:174-199・250-263 code_today / scripts/site_nar.py:1332 code_today / Test-Path config/wet_turf_discount.json・scripts/site_wet_turf.py(False) code_today / doc:phase297_wet_turf_discount_design@2026-11-16(33・51・93 行) / doc:phase312_v2_popularity_fix_design@2026-11-18(27 行) / doc:phase305_nar_venue_shift_design@2026-11-17(37 行)

### P25 予想2 は採用の条件を満たさない(adopted=False・provisional)まま、画面の印と上がり好走のワイドの自動購入の ◎ に使われ、予想2 の ◎ での成績は数えていない

- **判定**: confirmed
- **今のコードの状態**: config/model_v2.json:177 adopted false・:682 provisional true・adoption_checks の ③(◎ の的中が予想1 以上)と ④(信頼度が単調)が false(:664-670 付近)。本番の cli.py:241 は adopted を見るので本命は予想1(A1)のまま、予想2 は adopted=True に替えた影として計算(jra_live.py:323-332、cli.py:1041、weekend_batch.py:140)。画面の印は 11/14 から予想2(STATUS.md:21)。上がり好走のワイドの ◎ は AXIS_V2_FROM 2026-11-14 から model_kind='v2' の朝の最初の行の win の一意の最大(plan_up_wide.py:38・79-107)、1 点 100 円(:34)・1 日 12 レースまで(:37)・札 5 頭まで(:36)。予想2 の ◎ の複勝率は 1 番人気より −14.1pt(384R、打ち切りの時点の記述)、予想1 も −17.4pt(doc:phase267_up_wide_axis_v2_design@2026-11-11:27)。◎ 流しの 100.7%(4 週間)は予想1 の ◎ で、予想2 の ◎ の過去の数えは無い(doc:phase267:14)。前向きの記録は 11/14 から(STATUS.md:20 の phase266・267)なので「予想2 の ◎ での成績は数えていない」は過去の数えの話で、今は途中で見ない記録として数えている。M-decide-10 の直前の急落(phase242)は予想2 と関係しない(config/late_drop.json は単勝 1 点・day_cap 100)
- **分類**: C
- **深刻度**: 中。お金の経路に入る(上がり好走のワイド: 1 点 100 円 × 最大 12 レース/日、arm と入金はユーザー)。予想1 と予想2 のどちらの ◎ が良いかは確認できない(−14.1pt 対 −17.4pt、どちらも打ち切りの時点の記述)。回収率の見込みは BOX 75% 前後(doc:phase267:27)で 100% 越えの根拠は無い
- **お金の経路**: 入る(上がり好走のワイドの ◎ = 自動購入の流しの軸)
- **影響**: 上がり好走のワイドの自動購入の買い目(plan_up_wide → data/ipat/plan)、phase239・267 の記録、画面の印
- **触るファイル**: 直すことは決まっていない。◎ の出どころを替えるなら scripts/plan_up_wide.py(AXIS_V2_FROM・axis_model)。採用の判定を替えるなら config/model_v2.json(凍結)
- **触ると止まる物**: plan_up_wide.py は固定の外だが、◎ の出どころを替えると phase267 の台帳の数え(11/14〜)の前後が混ざる。model_v2.json の adopted を替えると本命が予想2 に替わり(cli.py:241)、凍結 main(606786…)・v3・K1 が止まる
- **別の版で横に作れるか**: できる(予想1 の ◎ で同じ戦い方の影の数えを別の記録で持つ。買いは変えない)。新しい数えは R4 の外の記録として
- **再検証**: 替えれば phase267 の前向きの表の前後と phase239 の月の report
- **先に要る物**: P10, P08
- **要る窓**: 前向き 11/14〜(途中で見ない、月の始めに report)。過去の窓で予想2 の ◎ の流しを数える窓はほぼ残っていない(P109)
- **相談待ち**: 新しく聞くことは無い(phase267 でユーザーの決め済み)。2027-04 に目安の記録の ◎ の表
- **優先**: 中: お金に入るが、ユーザーの決め(11/11「q3 2」、BOX 75% と伝えた上)で、11/14 からの前向きの記録の月の始めの report を待つ段階。今直すことは無い
- **根拠**: config/model_v2.json:177・664-682 code_today / src/keiba_ai/cli.py:239-246 code_today / scripts/jra_live.py:322-332 code_today / scripts/plan_up_wide.py:30-40・79-107 code_today / config/late_drop.json:13-15 code_today / STATUS.md:20-21 code_today / doc:phase266_central_screen_gauge_design@2026-11-11(6 行) / doc:phase267_up_wide_axis_v2_design@2026-11-11(14・27・37 行)

### P26 予想2 の上に当てた温度・補正(phase297・312 など)が、本番と別の道(研究の道具で作った予想2)の上で当てられている

- **判定**: confirmed
- **今のコードの状態**: phase312 の当てはめは db_window(keiba_hist + keiba の写し、FIT_LOAD 2020-01-01〜、phase312_v2_popfix.py:32・73-85)→ build_dataset → phase286.v2_probs(phase286_going.py:248-253)で、馬場は races.track_condition = 確定(phase312_v2_popfix.py:81・142-145)、騎手名は DB の名前。本番は keiba.db だけ(jra_live.py:442)・build_history → features_for_race(cli.py:408・429-430)・発表/使った馬場(:448-453)・出馬表の名前を DB の形にそろえた写し(:420)。経路そのもの(build_dataset と build_history → features_for_race)は phase286 の突き合わせ(2023 の 20 レース、同じ写しの上)で全部一致(doc:phase286_going_design@2026-11-15:38・101)。本番の記録と手元で計算し直した勝つ見込みは 11/14・15 の平地 67 レースで 1 レースあたりの差の和の平均 0.0008、34 レースは 1e-6 以内(doc:phase297@2026-11-16:55)。残る違いは累積の深さ(研究 1〜4 年・本番 約 3.1 年、P22)・馬場の時点(確定 対 発表、P27)・オッズの時点と出どころ(当てはめは 0B41 の 60 分前、本番は 60〜90 分前)。門 4 はオッズの時点だけを見て、深さと馬場の違いは門の項目に無い(phase312:22-26)。前の調べの記述と食い違いなし(付け足し: 経路の差は既に一致を確かめてあり、残るのはデータの深さ・馬場・オッズ)
- **分類**: B
- **深刻度**: 中(当てた a・b・温度 1.0 が本番の数字にそのまま合うかは未確認)。ただし人気の帯のずれは本番に近い検証の窓 2026-01〜09(model_v2.json:233-243: 0.807・1.010・1.989)と研究の道 2021〜23(fit.json)で同じ向き。お金: 無し(表示だけ)
- **お金の経路**: 入らない
- **影響**: phase297 の温度・phase312 の a・b・λ'・3 つの見方の説明の数字(phase275)が本番の画面に掛かるときの正しさ
- **触るファイル**: 新しい 1 回だけの確かめの道具(結果を読まない: 11/14〜 の本番の記録の予想2 の数字と、同じレースを研究の道で作った数字の比べ)。phase312 の門の前の項目に足すなら設計書
- **触ると止まる物**: 無し(読むだけの道具)。fit.json は 1 回だけ(phase312_v2_popfix.py:302-304)なので、当て直すなら新しい出力の名前か新しい phase と台帳の開始の行
- **別の版で横に作れるか**: できる(本番の道で当て直す版を別の phase・別の出力に)
- **再検証**: 違いが大きければ phase297 の温度・phase312 の a・b・λ' の当て直しと門の作り直し
- **先に要る物**: P22, P27
- **これを待つ物**: P20, P21
- **要る窓**: 結果の窓は要らない(11/14〜 の本番の記録と同じレースの数字だけを比べる。取り置き 2026-01〜09 の外)
- **優先**: 中: phase312 を画面に入れる前に、結果も窓も使わずに安く比べられる
- **根拠**: scripts/phase312_v2_popfix.py:32-33・73-86・129-152 code_today / scripts/phase286_going.py:233-257 code_today / scripts/db_window.py:1-21 code_today / src/keiba_ai/cli.py:408・418-453 code_today / scripts/jra_live.py:442 code_today / config/model_v2.json:233-243 code_today / doc:phase286_going_design@2026-11-15(38・101 行) / doc:phase297_wet_turf_discount_design@2026-11-16(55 行) / doc:phase312_v2_popularity_fix_design@2026-11-18(22-26 行)

### P29 phase297(芝の重・不良の割り引き、温度 1.0)と phase312 の係数がつながり、phase312 の門は芝・重不良を数えない

- **判定**: confirmed
- **今のコードの状態**: 道具の race_inputs で芝 × 確定の馬場が重・不良のレースは p を 1/τ 乗して合計 1(phase297 の割り引き、温度 1.0)にしてから a・b を当てる(phase312_v2_popfix.py:41・129-152)。門は芝・重不良を数えない(:342 の `if not x["wet"]`)。phase297 の温度 1.0 は phase291 で A(2021〜2024-03)で当てた値(doc:phase297@2026-11-16:14・24)= phase312 の門の窓を含む(doc:phase312:10)。当てはめの窓の芝・重不良 388 レースの「後」は 1 番人気 0.864・2〜3 番 1.0114・4〜7 番 1.0862・8 番以下 1.0002・◎ 0.9329(fit.json)、1 番人気は線 0.85 の近く。fit.json の芝・重不良の「前」は割り引きの後の数字で、今の画面(割り引き無し)の数字ではない(:143-145・171)。phase297 の部品・設定は未作成(Test-Path)、作るのは 11/21 の後(STATUS.md:43)。当てはめは確定の馬場、本番の phase297 は発走前に取れた馬場(doc:phase297:29・56)。phase297 の前向きの中間(150 レース)で「外す」になると phase312 の芝・重不良の係数の前提が崩れる
- **分類**: B+C
- **深刻度**: 中。芝・重不良は年 100〜140 レース(doc:phase297:65)の画面の数字だけで、その群は当てはめた窓の表だけで決まる(doc:phase312:56)。お金: 無し
- **お金の経路**: 入らない
- **影響**: 芝・重不良の日の画面の予想2 の数字・荒れの札、phase297 と phase312 の記録の意味
- **触るファイル**: phase312 の設計書(2 段の順・芝・重不良の扱い)と表示の関数(phase297 の shown_probs と 1 つ)。当て直すなら新しい出力
- **触ると止まる物**: 無し(固定の外)。fit.json は 1 回だけなので順を替えるなら新しい当てはめと台帳の開始の行。phase297 の温度は途中で替えない決め(doc:phase297:28)
- **別の版で横に作れるか**: できる(芝・重不良には phase312 を掛けない版/phase297 を外して phase312 だけの版を別に当てて並べる)。ただし新しい当てはめも同じ開発の窓の読み
- **再検証**: phase297 の中間 150・最後 300 の判定で外すなら phase312 の芝・重不良の係数を当て直す。phase297 の記録の「直した後」は割り引きだけの値のまま残す(doc:phase312:34)
- **先に要る物**: P28, P27
- **これを待つ物**: P20, P21
- **要る窓**: 芝・重不良には門が無い(2024-01〜03 も phase297 の温度に使った窓)。前向きの phase297 の記録だけ(中間 150・最後 300、2029-11-30 まで)
- **優先**: 中: phase312 を画面に入れる前(11/22 以降)に 2 段の順を固定する必要がある。当てはめの後の決めでは「決め直さない」(fit.json、doc:phase312:80)
- **根拠**: scripts/phase312_v2_popfix.py:41・129-152・167-174・339-343 code_today / reports/phase312_logs/fit.json(芝・重不良の帯・決め) code_today / Test-Path config/wet_turf_discount.json(False) code_today / STATUS.md:43 code_today / doc:phase297_wet_turf_discount_design@2026-11-16(14・24・28・29・56・63・65 行) / doc:phase312_v2_popularity_fix_design@2026-11-18(10・16・22・34・56・80 行)

### P30 3 つの見方(phase277)の A は予想2 の記録の生の数字を読み、予想2 の人気の偏りが A の順位に入る。phase312 が入ると画面の順と食い違う

- **判定**: partly
- **今のコードの状態**: A は記録の予想2 の行の probs_json の top3 を直に読み(site_three_views.py:443-451・495)、レースの中の上位 3 頭の順位だけを使う(:505-510)。phase312 は 3 つの見方を変えない決め(doc:phase312:28)で、画面の部品も無いので、今は画面の数字と A の順位は同じ記録から来て食い違わない。人気の偏りが A に入るのは予想2 の見方そのもので、phase275 の評価も同じ凍結の予想2 の順位で行った物なので、それ自体は誤りではない(順位が市場とどれだけ違うかは未測定)。食い違いは phase312 が画面に入った後だけ(画面の数字の上位と札の「予想2 の上位 3 頭」が別になりうる。◎ が最大でない 40.7% から見込み)
- **分類**: C
- **深刻度**: 小。表示だけ。phase277 の前向きの記録は記録の予想2 のまま。お金: 無し
- **お金の経路**: 入らない
- **影響**: 「3 つの見方がそろう」札の説明と画面の数字の見え方(phase312 が入った後)
- **触るファイル**: A の入力は替えない。phase312 の見本の段で、札は直す前の予想2 の順と分かる言葉を画面に足すかを決める(scripts/site_race.py か site_three_views.py の表示の言葉)
- **触ると止まる物**: site_three_views.py の A の入力を替えると phase277 の前向きの記録(2027-04・10・2028-04)の前後が混ざり、説明の数字(phase275)の裏付けが無効。three_views.json の model_sha256・fn_sha の照らし(:477-480)
- **別の版で横に作れるか**: できる(記録を読むまま、画面の説明だけ足す)
- **再検証**: 替えなければ無し
- **先に要る物**: P21
- **要る窓**: 要らない
- **優先**: 低: phase312 が画面に入るときの見本で扱えば足りる
- **根拠**: scripts/site_three_views.py:443-451・458-515 code_today / doc:phase312_v2_popularity_fix_design@2026-11-18(28 行・7 章) / doc:phase297_wet_turf_discount_design@2026-11-16(44・50 行) / reports/phase312_logs/fit.json(◎ が最大でない 40.73%) code_today

### P31 予想2 の中止の馬のタイム・上がり 3F の扱い(10/27 の監査 O-7)

- **判定**: partly
- **今のコードの状態**: model_v2.py:338 は `dnf = t is None or pos is None`(git log -S でフェーズ4 の 9d96b6f から変わっていない。blame の 0848a71 は改行の入れ直し)。監査(doc:audit_2026-10-27:95、audit_tests_data.md:64)の「dnf = time is None」は今のコードと式が違い、着順の無い中止の馬は dnf になる(split_runners :94-103 で着順なし・オッズありは中止として残る)。残る問題は着順と時計の両方が入った遅い行(監査の数え: 速度 12 m/s 未満 keiba.db 11 行・hist 3 行、上がり 3F 45 秒超の非障害 550 行(うち最下位 391)、3F > 走破タイム 3 行、年 100 行前後)で、これらは実走として着差(:340-341)・時計の指数と基準タイム(:276・305-306・317)・dnf_rate5 に入る。上がりの順位の分母は着順に関係なく 3F のある全馬(:334・349)、最速の時計も全馬(:332-333)。DB を開いていないので、中止の行に時計・着順が入っているかは確認できない。学び(build_dataset は中止を 99、:448)と本番は同じ扱い
- **分類**: A
- **深刻度**: 小(年 100 行前後、soft_clip で時計の指数の効きは抑えられる。監査の詳細 doc:audit_tests_data@2026-10-27:108 は「中」)。予想・判定・お金への影響は未測定
- **お金の経路**: 間接に入りうる(予想2 の ◎)。未測定
- **影響**: 予想2 の margin_mean3・l3f_rank_mean3・fig 系・dnf_rate5、基準タイムと当日の馬場差
- **触るファイル**: src/keiba_ai/model_v2.py(dnf の条件に速度の妥当性か JV の異常区分)
- **触ると止まる物**: 凍結 main・T3・v3・K1・地方 v4(P22 と同じ)
- **別の版で横に作れるか**: 今の予想2 の中では作れない。phase310 で entries_jv.abnormal を使う(phase310:28)
- **再検証**: P22 と同じ全部(学び直し)
- **先に要る物**: P125, P140
- **要る窓**: 件数の数えは結果の窓不要(時計・3F の値だけ。ただし DB を読む作業)
- **優先**: 低: 件数が少なく、直すのは作り直しの中
- **根拠**: src/keiba_ai/model_v2.py:94-106・276・305-306・317・330-352・448 code_today / git log -S "dnf = t is None or pos is None" → 9d96b6f code_today / doc:audit_2026-10-27(95 行) / doc:audit_tests_data@2026-10-27(64・108 行) / doc:phase310_central_rebuild_design@2026-11-18(28 行)

## B4 中央 時点の食い違い・予想3・札

### P27 中央の学びは確定の馬場、本番は朝・発走前の発表・予報の馬場(朝と確定が違うのは 320 レース中 42)

- **判定**: partly
- **今のコードの状態**: 芯の主張は成り立つ。予想2(v2)の学び(build_dataset)は対象のレースを storage.get_race で読み、確定の馬場で features_for_race に渡す(model_v2.py:435,453 → :207-212)。本番は出馬表の発表・予報の馬場(parser.py:283-287。「予報 良」も使う)を normalize_going で正規化して渡す(cli.py:341-350,429-430,448)。今日の馬場が入るのは予想1 由来の track_condition_aptitude の 1 列だけ(features.py:273-277)。予想2 の係数は 0.0223(model_v2.json:648)。予想1(A1)の汎用の重みにこの列は無い(model.py:25-32)ので、予想1 は動かない。
前の調べの一部は誤り。「3 つの見方は結果の後は races の馬場に替わる」は成り立たない。発走の後は compute を呼ばず、発走前の最後の記録の札を出す(site_race.py:589-590、site_three_views.py:566-590)。発走前は keiba.db に当日の races の行が無い。そのため race_going は予想のページの going に落ちる(site_three_views.py:405-423)。そのページを書くのは jra_live の morning の回だけ(jra_live.py:309-310,491)なので、3 つの見方の C は一日中、朝の馬場で計算する(日中の発表の替わりを拾わない)。
phase297 の馬場の読み先(weather_live)は、まだ作っていない。
- **分類**: A+B
- **深刻度**: 小。根拠:
・予想2 で今日の馬場に依るのは 1 列だけで、係数は 0.0223(model_v2.json:648 code_today)。
・朝の発表と確定は 320 レース中 42(13%)で違い、ほぼ悪くなる側(doc:phase311_central_output_fix_design@2026-11-18 1(c))。
・道悪で予想2 に致命的な崩れは無い。D は +1.09pt [−0.97, +2.95]。最初のレースの馬場で代用した版の道悪は +0.26(doc:phase286_going_design@2026-11-15 5章 81・84行)。
・◎・判定・お金への量は未測定。
- **お金の経路**: 経路はある。予想2 の ◎ が上がり好走のワイドの自動購入の軸になる(部品の地図の plan_up_wide.py:79-108。今回は読んでいない)。量は未測定。
- **影響**: 予想2 の確率・印(中央の画面 11/14〜)。上がり好走のワイドの ◎(予想2 の朝の行、自動購入)。phase297 は温度を確定の馬場で当て、本番は発走前の発表で群を決める。phase312 の a・b は確定の馬場で当てた。3 つの見方の C は朝のページの馬場。予想1 は変わらない。
- **直し方の案**: (1) phase310 で今日の馬場の列を外す。(2) 発表の馬場で学び直す: 過去の朝の発表が無いので、今はできない。(3) 今のまま置き、量だけを着順を読まずに測る(発表の馬場と確定の馬場で予想2 を計算し、◎ の替わりを数える)。(4) 3 つの見方は weather_live か、発走前の行の going_info を読む。
- **触るファイル**: 本番の馬場の扱い: src/keiba_ai/cli.py・parser.py・scenario.py。学びの馬場か列を外す: src/keiba_ai/model_v2.py・train_v2.py・config/model_v2.json。3 つの見方の馬場: scripts/site_three_views.py(・jra_live.py の replay)
- **触ると止まる物**: ・cli.py・parser.py・scenario.py: T3 の基準(config/predict_modules.json)で止まる。parser.py は K1(h106_registration・h106_rebase_1)にも入っている。
・model_v2.py: 凍結 main(model_freeze.json:15)・T3・v3 の登録・K1・地方 v4(nar_v4_registration)で止まる。
・model_v2.json: 凍結 main で止まり、phase297 の温度と phase312 の a・b が無効になる。
・site_three_views.py は固定の外。ただし列の関数 phase275_three_views.py の fn_sha と three_views.json の model_sha256 は、本番で照らしている。
- **別の版で横に作れるか**: 作れる。phase310(欠陥を直した中央の予想、設計 v0.3、2027-04 の材料)で、今日の馬場の列を外した版を横に作る。3 つの見方は weather_live を読む版を別の config にし、記録の sha で分ければ横に並べられる。
- **再検証**: 予想2 を学び直すなら: 係数・τ・λ・betting_rules_v2・phase297 の温度・phase312 の a・b・荒れの札の線。3 つの見方の馬場を替えるなら C の係数の読み。
- **先に要る物**: なし(P140 の作り直しの中で直す)
- **これを待つ物**: なし(P28・P29・P26 の前提の 1 つ)
- **要る窓**: 発表の馬場は phase288 の data/weather_live(11/17〜、時刻つき)に前向きに貯まる。過去の朝の発表の窓は無い(phase311 (c) の 320 レースは scratchpad の道具で数えた)。量の確かめは着順を読まずにでき、結果の窓を使わない。
- **相談待ち**: phase297 は朝の初めの馬場を使う(ユーザー 11/16「使う」、doc:phase297_wet_turf_discount_design@2026-11-16 6章 3)。phase310 の期間・始める時期はユーザーの決め(doc:phase310)。
- **優先**: 低。1 列で係数が小さく、直す道(phase310)は 2027-04。phase297 の馬場の決めはユーザーが済ませている。
- **根拠**: model_v2.py:207-212,419-453 code_today / cli.py:338-350,429-430,448-453 code_today / parser.py:283-287 code_today / features.py:273-277 code_today / model.py:25-32 code_today / config/model_v2.json:648 code_today / site_three_views.py:405-423,566-590 code_today / site_race.py:578-597 code_today / jra_live.py:309-310,361-367,491 code_today / doc:phase311_central_output_fix_design@2026-11-18 1(c) / doc:phase286_going_design@2026-11-15 37・81・84行 / doc:audit_factor_coverage_2026-11-17 68行

### P28 芝の重・不良の日に予想2 の ◎ の見込みが甘い(phase297、11/21 の後に作る)

- **判定**: confirmed
- **今のコードの状態**: まだ作っていない。scripts/site_wet_turf.py と config/wet_turf_discount.json は無い(Test-Path が False)。git ls-files の phase297 は設計と history だけ。画面の予想2 は凍結の τ 1.086819 のまま(model_v2.json:203,677、cli.py:440 の apply_temperature)。設計は v1.4 で決めまで済み、作る前の向きの確かめも 11/16 夕に済んでいる(67 レースとも「記録 ^(1/τ)」が一番近い)。作るのは 11/21 の後。
- **分類**: B+C
- **深刻度**: 中。根拠:
・予想2 の ◎ の 3着内(実際 − 見込み)は、芝・重不良で −6.1pt(W 2014-06〜2019)と −6.2pt(A 2021〜2024-03)。6 群を見た後で選んだ群(doc:phase297_wet_turf_discount_design@2026-11-16 0章)。
・温度 1.0 の道悪の行の量は 0 を含む(+0.076 [−0.021, +0.177]、同 0章)。
・直した後も ◎ は約 3pt 高い(60.1 → 57.4、実際 53.9、同 3章)。
・芝・重不良は年に約 100〜140 レース(同 2章)。
・表示だけ。印・◎・記録・自動購入は変えない。手で買う判断には響きうる(同 3章)。
- **お金の経路**: 入らない(表示だけ)。自動購入の ◎ は DB の予想2 の記録を直に読むので、直しは届かない(doc:phase297 1b)。
- **影響**: 予想2 の数字 5 か所(全頭)。一覧のカードの荒れの札。台帳 phase266・277 への追記。phase312(割り引いた後の p で当てた)。
- **直し方の案**: phase297 v1.4 のとおり。温度 1.0、発走前に取れた馬場で決める、記録 ^(1/τ) で温度の前に戻す、全頭を直す、◎ に札は付けない。
- **触るファイル**: 新しく作る: scripts/site_wet_turf.py・config/wet_turf_discount.json・テスト 6 本。呼び出し 5 か所: scripts/build_site.py・site_race.py・site_day.py・site_soon.py。台帳 6 章に 3 行、config/eval_order.json に 1 行(doc:phase297 5章 4)。
- **触ると止まる物**: 設計どおりなら止まる物は無い。cli.py・model*.py・model_v2.json・凍結には触らず、固定の見張りに入る site_unwon.py・site_place_trial.py・phase104_odds_digest.py にも触らない(doc:phase297 5章)。予想2 の凍結(model_v2.json の τ・λ)が替われば、門 (ii) で直しが止まる設計。
- **別の版で横に作れるか**: もともと表示の層として横に作る設計(記録・印は変えない)。始める日 2099 で作り、作り比べをしてから日を入れる。
- **再検証**: phase312 の a・b・λ'(割り引いた後で当てた)。荒れ・大荒れの札の線の意味(P24)。phase297 の「順は変わらない」は phase312 の後は成り立たない。台帳 266・277 の追記。
- **先に要る物**: P121(当日の出馬表 phase282、11/21 から)・P131(11/21 に始まる物の重なり)。phase288 の weather_live の常駐(id なし)。
- **これを待つ物**: P29・P21・P24
- **要る窓**: 過去の窓は使い切り。A と W は読んだ。2016〜2019 は馬場の評価に使えない(doc:oos_ledger 570行)。確かめは前向きだけ: 中間 150 レース、最後 300 レース(2029-11-30 まで)(doc:phase297 2章)。
- **相談待ち**: 無し。6 章の 5 問は 11/16 に答えが出ている。始める日の eval_order の 1 行は作る段で書く。
- **優先**: 中。決めは済み。作るのは 11/21 の初日の確かめの後(当日の出馬表 phase282 と当日の馬場の記録 phase288 が入ってから)。
- **根拠**: Test-Path scripts/site_wet_turf.py・config/wet_turf_discount.json が False code_today / git ls-files(phase297 は設計と history だけ)code_today / config/model_v2.json:203-205,677-682 code_today / cli.py:440 code_today / probabilities.py:168-170 code_today / doc:phase297_wet_turf_discount_design@2026-11-16 0・1・1b・2・3・5・8章

### P32 予想2 が拾えていない場の特徴 4 つに手当てが無い(phase303)

- **判定**: confirmed
- **今のコードの状態**: phase303 の結果で、中央 6 範囲のうち「もう拾えている」のは東京の芝の前と京都の東西の 2 つ。まだ拾えていない 4 つの、半分にした量の候補は次のとおり(doc:phase303_venue_model_gap_design@2026-11-17 7章 51行)。
・札幌: 前 −0.8 / 後ろ +0.7
・中京: 外 −0.7 / 内 +0.7
・阪神の芝: 外 −1.0 / 内 +0.8
・阪神のダート: 外 +0.3 / 内 −0.7
ユーザー 11/17「1」は地方の 1 ポイント以上の 7 つ(doc:phase305_nar_venue_shift_design@2026-11-17 3行)。コードに中央の場の足し引きは無い。scripts/site_*.py で venue_shift を持つのは site_nar_venue.py だけ、config は nar_venue_shift.json だけ。
- **分類**: B
- **深刻度**: 小。量の候補は片側 0.3〜1.0pt(doc:phase303 51行)。中央だけで ◎ が替わる率は文書に無い(地方を含めた範囲で 0.2〜7%)。表示だけの予定。
- **お金の経路**: 入らない
- **影響**: 予想2 の画面の数字(中央 4 範囲の枠・位置)
- **直し方の案**: phase303 6章: 中央は phase297 と同じ所に重ねる案(決めていない)。または置く(ユーザーの選びのまま)。
- **触るファイル**: phase303 6章の案: phase297 と同じ表示の層(site_wet_turf に相当する関数)に重ねる。新しい config・台帳 6 章に 1 行・テスト。
- **触ると止まる物**: 表示の層だけなら固定に当たらない。予想2 の本体(model_v2.py・model_v2.json)で拾うなら、凍結 main・T3・v3・K1 で止まる。
- **別の版で横に作れるか**: 表示の層として横に作れる(phase305 と同じ形。版の sha が合わなければ止める)。
- **再検証**: phase312 の a・b(表示の層の掛ける順)と荒れの札。
- **先に要る物**: P28
- **これを待つ物**: なし
- **要る窓**: 中央 2021-01-01〜2024-03-29 は phase303 で読んだ(doc:phase303 2章 14行)。新しい過去の窓は無く、確かめは前向きだけ(P109)。
- **相談待ち**: 無し。11/17 にユーザーが地方の 7 つを選び、中央は扱っていない。
- **優先**: 待ち。ユーザーが地方だけを選び、中央の量は 1pt 前後(1 ポイント未満の札を出さない決め phase276 と同じ考え)。phase297 が入るのが先。
- **根拠**: doc:phase303_venue_model_gap_design@2026-11-17 1・2・6・7章 / doc:phase305_nar_venue_shift_design@2026-11-17 3行 / scripts/site_nar_venue.py:1-22 code_today / config に *venue* は nar_venue_shift.json だけ code_today

### P33 時計から作るペースと JRA-VAN のラップが食い違うコースがある(15 コースで一致 0.8 未満)

- **判定**: confirmed
- **今のコードの状態**: 実際のペースは「走破時計 − 上がり 3F」から前半を換算した値(pace.py:46-60)。これが race_pace_z(pace.py:191-192)から予想2 の過去走の pace_z(model_v2.py:291,351)とペースの見込み(pace_prob.py:17,229)に入る。races_jv のラップ(laps・first_3f・first_4f)は取り込み(jvdata.py・phase202_masters.py)にしか出てこず、予想・画面のコードは使っていない(grep)。点検の結果は 76 コース・12,629 レースで一致の中央値 0.84(0.65〜0.92)、0.8 未満は 15 コース。「今すぐの補正は不要」と読んだ(doc:phase311_central_output_fix_design@2026-11-18 1(d))。
- **分類**: B
- **深刻度**: 小(未測定)。予想・判定・お金への量は測っていない(doc:audit_factor_coverage_2026-11-17 提案 3 603行「未測定」)。
- **お金の経路**: 入りうる(予想2 の列 → 上がり好走のワイドの ◎)。量は未測定。
- **影響**: 予想2 の展開の列(PACE_FEATURES = pos3_pred・pos4_pred・pace_x_pos・lone_speed・course_style_adv・style_fit、pace.py:25)。ペースの見込み・向く馬・展開の図・シミュレーション。
- **直し方の案**: phase310 段 1(ラップの前半 3F・4F でペース × 位置を作る)。今は置く。
- **触るファイル**: src/keiba_ai/pace.py(raw_pace_value)か、ラップの物差しの新しい部品。src/keiba_ai/pace_prob.py・config/pace_prob.json。予想2 の学び直し。
- **触ると止まる物**: pace.py は凍結 main(model_freeze.json:16)・T3(predict_modules.json)・v3(v3_forward_registration)・K1(h106_registration・rebase_1)で止まる。pace_accuracy.json は凍結 display。予想2 の τ・λ と phase297・phase312 も当て直しになる。
- **別の版で横に作れるか**: 作れる。phase310 段 1(ラップのペース × 位置)として、pace.py を変えずに新しい部品で横に作る。
- **再検証**: 予想2 の係数・τ・λ。pace_prob の閾値と flow_favor の表(当てはめの道具は閾値が違えば止まる)。phase297・312。
- **先に要る物**: P140
- **これを待つ物**: なし
- **要る窓**: 一致の点検は着順を読まずに済んだ(2021〜24)。効果の確かめは phase310 の中(選ぶ年は P100・P101 の取り合い)。
- **優先**: 待ち(phase310 = 2027-04 の作り直しの材料)
- **根拠**: src/keiba_ai/pace.py:25,46-60,191-192 code_today / model_v2.py:291,351 code_today / pace_prob.py:17,143-144,229 code_today / grep first_3f|first_4f|laps(jvdata.py・phase202_masters.py だけ)code_today / doc:phase311_central_output_fix_design@2026-11-18 1(d) / doc:audit_factor_coverage_2026-11-17 596-607行

### P41 予想3 の当日は依存のファイルの sha を照らさず、site_race_level.py が学んだ時と違う

- **判定**: partly
- **今のコードの状態**: コードの守りの穴は確か。load_model は列の名前の並びだけを照らす(site_yosou3.py:58-76)。config/yosou3_model.json の deps_sha256 は 14 本あり、今のファイルと違うのは scripts/site_race_level.py だけ。記録の 6deff532… は 4b69900 の前の blob、今の 6230f3cf… は HEAD の blob と同じ(どちらも中身で計算した)。
4b69900(phase282)で替わったのは 2 つだけ。levels_for が当日の出馬表を site_today_card の card にして compute(cards=) に渡すようにしたことと、central の理由の文字。compute(site_race_level.py:190-193)は替わっていない。学ぶ側も compute(..., cards=cards) を呼ぶ(yosou3_features.py:397)ので、本番は学ぶ側の形に近づいた。
前の調べの「文書に記載なし」は誤り。phase282 の設計は「DEPS の sha は作ったときの記録で、実行時には確かめていない。書き換えない」と決めている(doc:phase282_today_card_design@2026-11-17 30行)。
記録には model_sha・feat_sha・config_sha が入る(site_yosou3.py:455-457)。ほかの依存(race_level.json・market_d.py・h014・phase214 など)は今は一致。
- **分類**: A
- **深刻度**: 小。表示だけで、予想・判定・買い目・自動投票には使わない(site_yosou3.py:12)。今の違いは計算の部分に無い。材料の再現は 986 頭で欠けの一致 100%・全部一致 99.6%(doc:phase268_central_yosou3_design@2026-11-11 105行。phase282 の前の確かめ)。
- **お金の経路**: 入らない
- **影響**: 予想3 のタブ、3 つの見方の B、data/yosou3 の記録(11/21〜)
- **直し方の案**: (1) 置く(phase282 の決め)。(2) 依存の sha を記録の行に足す。(3) compute など計算に効く関数だけの sha を別の設定で照らす。
- **触るファイル**: scripts/site_yosou3.py(照らしを足す)と、照らす値を置く新しい設定。config/yosou3_model.json は書き換えない。
- **触ると止まる物**: ・site_yosou3.py は固定の外(pin_guard の SOURCES に無い)。
・config/yosou3_model.json を書き直すと sha 26c355ba… が替わり、台帳 6 章 520 行の表示の行と食い違う。
・config/yosou3.json を替えると sha 2a11c42d… が替わる(同じ 520 行に記録)。
・共有の部品 h014_training_explore.py・phase214_sale_price.py を直すと、phase233 の登録(registration.json の modules)で止まる。
・今の依存の sha をそのまま照らす守りを入れると、site_race_level.py が既に違うので、11/21 から予想3 が全部出なくなる。
- **別の版で横に作れるか**: 作れる。関数単位の sha(3 つの見方の fn_sha と同じ形、site_three_views.py:479-480)を別の設定に置き、yosou3_model.json は触らない。または、今の依存の sha を記録の行に足すだけにする(照らさずに、版を後で分けられる)。
- **再検証**: なし(表示)。照らしを入れたら、11/14・15 の feat が同じになるかを作り比べで見る。
- **先に要る物**: P121
- **これを待つ物**: なし
- **要る窓**: 要らない。同じ入力で前と今の site_race_level.compute を比べるだけで、着順を読まない。
- **相談待ち**: 無し(phase282 の設計 30行で決めてある)
- **優先**: 低。phase282 で「書き換えない」と決めた範囲で、今の差は計算に無い。11/21 の前に要る作業は無い。
- **根拠**: site_yosou3.py:12,58-76,455-457 code_today / config/yosou3_model.json の deps_sha256 と今のファイルの sha256(14 本中 site_race_level.py だけ違う)code_today / 4b69900^:scripts/site_race_level.py の sha256 = 6deff532…、HEAD = 6230f3cf… code_today / git show 4b69900 -- scripts/site_race_level.py code_today / site_race_level.py:190-193,273 code_today / yosou3_features.py:32,386-397 code_today / doc:phase282_today_card_design@2026-11-17 18・29・30行 / doc:oos_ledger@2026-11-11 520行

### P42 予想3 に本番で渡るオッズの時点・出どころ(学び 0B41 T−60、本番は予想1 の発走前の記録のオッズ)

- **判定**: partly
- **今のコードの状態**: 学ぶときは 0B41 の、発走 60 分前以前で最新の中間オッズを使う。そこから 60 分前までの窓で、120 分より古ければ欠け(yosou3_features.py:47-49、doc:phase268 1.2 14行)。
当日は予想1 の発走前の行の odds_json(netkeiba)を使い、無ければ予想2 の行を使う。発走 − odds_as_of が 120 分を超えれば「オッズ待ち」(site_yosou3.py:380-389、config/yosou3.json:7)。下限は無いので、60 分より新しいオッズも通る。
時点の点検は済んでいる: 360 レースで中央値 65 分前、60〜90 分前 346・30〜60 分前 2・120 分以上 12 →「補正は要らない」(doc:phase311_central_output_fix_design@2026-11-18 1(a))。ただし数えたのは 10/12〜11/15 の予想1 の記録で、予想3 の始まり(11/21)より前。11/08 の 34 レースではオッズの古さが 61〜66 分(doc:phase268 105行)。
待ちの言葉は「発走の30分前ごろに出ます」(config/yosou3.json:15)で、実際に出る時点(約 60〜65 分前)と合わない。
出どころ(0B41 と netkeiba)の値が合うかは確認できない(DB を開いていない)。台帳は 2027-04 の表で「オッズの古さの帯ごとの校正」を見る予定(doc:oos_ledger@2026-11-11 520行)。
- **分類**: A+B
- **深刻度**: 小。時点は 346/360 が想定の内(doc:phase311 1(a))。出どころの違いの量は未測定。表示だけ。
- **お金の経路**: 入らない(予想・判定・買い目・自動投票に使わない、site_yosou3.py:12)
- **影響**: 予想3 の p_mkt・p・言葉(±5pt)、3 つの見方の B、data/yosou3 の記録
- **直し方の案**: (1) 置き、記録の古さの帯を 2027-04 の表で読む(台帳 520 の予定どおり)。(2) 待ちの言葉を実際の時点に合わせる(config の sha が替わる)。(3) 60 分より新しいオッズに印を付ける。
- **触るファイル**: scripts/site_yosou3.py(下限の門、odds の出どころの印)、config/yosou3.json(待ちの言葉、max_age_min)
- **触ると止まる物**: 固定の外。ただし config/yosou3.json を替えると sha 2a11c42d…(台帳 6 章 520 行に記録)と食い違い、台帳に 1 行が要る。記録の config_sha も替わる(版は分かれる)。
- **別の版で横に作れるか**: 門を替えずに、記録にある odds_at と post_time(site_yosou3.py:455)から古さの帯を数えるだけなら、何も替えずに済む。
- **再検証**: 門 4 の前提(60〜120 分前)。下限を入れるなら、言葉 ±5pt の出る件数。
- **先に要る物**: P40
- **これを待つ物**: なし
- **要る窓**: 前向きの data/yosou3(11/21〜。odds_at と post_time だけ読む)。出どころの比べには 0B41 の時系列(jv_odds 系の DB。取得中は開かない決め)が要る。
- **相談待ち**: 無し(2027-04 の半年の見直しで 1 回、doc:oos_ledger 520行)
- **優先**: 低。11/21〜23 の記録で、古さの分布を件数だけ見ればよい(結果は読まない)。
- **根拠**: scripts/yosou3_features.py:39-49 code_today / scripts/site_yosou3.py:9,380-389,455-457 code_today / config/yosou3.json:7,15 code_today / doc:phase268_central_yosou3_design@2026-11-11 14-16・51・105行 / doc:phase311_central_output_fix_design@2026-11-18 1(a) / doc:audit_factor_coverage_2026-11-17 67行 / doc:oos_ledger@2026-11-11 520行

### P44 高配当期待(phase179)の係数は確定オッズで当て、本番の入力は予想1 の約 1 時間前のオッズ

- **判定**: confirmed
- **今のコードの状態**: 係数は確定オッズと確定の配当で当てた。中央は 2020-01〜2022-12、確かめは 2023-01〜09(manbaken.json:29,37-50)。
境 cuts_live [0.4592, 0.7498] は、2026-10-01〜11-02 の 221R について、予想1 の発売中オッズで作った見込みの 50%・85% 点(manbaken.json:138-151)。site_manbaken.chance は cuts_live があればそれを使い(site_manbaken.py:111-113)、入力は予想1 の行の odds_json(site_soon.py:92-99,175)。
入力のずれは測って直してある。同じ 221R で見込みの平均は、予想の時点 44.4%・確定 30.7%。そこで境を発走前の分位に替えた(ユーザーの決定、doc:oos_ledger@2026-11-03 420行)。
残るのは 2 つ。境が予想1 の行の時点(約 1 時間前)に依ること。確率そのもの(% は画面に出さない)の校正を、発走前のオッズでは確かめていないこと。
- **分類**: C
- **深刻度**: 小。表示だけで、買い目・判定・集計には使わない(site_manbaken.py:9)。境を直した後の 221R は大 34・中 76・小 111(doc:oos_ledger 420行)。
- **お金の経路**: 入らない
- **影響**: 高配当期待の大・中・小(レース詳細、直前の画面の節)
- **直し方の案**: 今のまま(分位の境)。予想1 の行の時点が替わったときに --live で境を作り直す。
- **触るファイル**: config/manbaken.json・scripts/manbaken_fit.py(--live)・scripts/site_manbaken.py
- **触ると止まる物**: 固定の外(pin_guard の SOURCES に無い)。替えたら台帳 6 章に 1 行(399〜420 行の続き)。
- **別の版で横に作れるか**: 境を作り直すだけなら同じファイルの書き換えで済み、版は live_made_at・live_script_sha256 で分かる(manbaken.json:338-340)。
- **再検証**: 予想1 の発走前の行の時点か出どころが替われば、cuts_live を作り直す。
- **先に要る物**: P40
- **これを待つ物**: なし
- **要る窓**: 境の作り直しは発走前のオッズだけで済む(着順・配当を読まない)。発走前のオッズで確率の校正を確かめるなら、発走前のオッズ × 確定の 3連複の払戻の窓が要るが、今その前向きの記録は無い。
- **相談待ち**: 無し
- **優先**: 低
- **根拠**: config/manbaken.json:12-50,111-113,138-151,338-340 code_today / scripts/site_manbaken.py:1-9,99-115 code_today / scripts/site_soon.py:90-99,175 code_today / doc:oos_ledger@2026-11-03 399-403・418・420行

### P45 ‼超危険馬(phase293)は別々の窓・物差しの札の数字を足す

- **判定**: confirmed
- **今のコードの状態**: 設計どおり。札の数字を足し、合計が line −5 以下なら ★(super_danger.json:7-8、site_super_danger.py:55-83)。足す札と、数字の元の窓:
・ハンデ増の人気馬 −12: 2021〜24 の 140 頭(handicap_up.json:8)
・2014〜19年で来にくい −9: 2014〜19(site_fade.py:50)
・前走は弱い相手に勝っただけ −4: 2021〜24(race_level.json:23)
・調教が片方だけ −4: 2022〜24(train_kind.json:15)
・危険な人気馬 −2: 窓の書き無し(site_base.py:195)
物差しも「オッズの見込み」と「人気から見込まれる」が混ざる。重なりは数えない「目安」と、設計に書いてある(doc:phase293_super_danger_tag_design@2026-11-15 1章 25行)。
−12 と −9 は 1 つで線を越えるので、この 2 つは足し算ではなく 1 つの札の言い替えになる。ユーザーに 12・9 ポイントと伝えた上の決め(doc:phase293 3行)。欠けた札は 0 として足し、欠けは materials に残す(site_super_danger.py:8-9)。
- **分類**: C
- **深刻度**: 小。表示と件数だけの記録で、予想・判定・買い目・R4 には使わない(site_super_danger.py:13)。成績の表はまだ無い(doc:phase293 2章 32行)。
- **お金の経路**: 入らない。目安 2・目安の買いは元の札を読み、超危険馬は読まない(site_gauge.py:110-119)。
- **影響**: ‼超危険馬の札(11/21〜)と data/super_danger の記録
- **直し方の案**: 今のまま(目安)。元の札の表の後に成績の表を作る(別の設計)。
- **触るファイル**: config/super_danger.json(parts・line)・scripts/site_super_danger.py
- **触ると止まる物**: 固定の外。config の sha は記録の config_sha と台帳 6 章の行(562-563 行、doc)に入る。site_unwon.py(phase233 で固定)は触らない設計。
- **別の版で横に作れるか**: config の版で分かれる(記録に config_sha が入る)。重なりを数えた版を作るなら、別の設計で作る(phase293 2章 32行)。
- **再検証**: 元の札の表(phase238・252・255 の 600 頭、H116)が済んだ後の成績の表
- **先に要る物**: P40(人気の運び手)
- **これを待つ物**: なし
- **要る窓**: 前向きの data/super_danger(11/21〜)。過去の窓で重なりを数える案は、使える窓が残っていない(P109)。
- **相談待ち**: 無し
- **優先**: 待ち。元の札の表の後で、2027-04 の危険度の設計と窓を合わせる(doc:phase293 2章)。
- **根拠**: config/super_danger.json:5-12 code_today / scripts/site_super_danger.py:1-14,55-100 code_today / config/handicap_up.json:8・config/race_level.json:23・config/train_kind.json:15・scripts/site_fade.py:50・scripts/site_base.py:195 code_today / scripts/site_gauge.py:110-119(目安 2 は元の札を読み、超危険馬を読まない)code_today / doc:phase293_super_danger_tag_design@2026-11-15 1・2章

### P46 中央の市場土台のモデル D の影の記録が始まっていない

- **判定**: confirmed
- **今のコードの状態**: D のモデルを当日に計算・記録する道具は無い。archive 以外の src・scripts で market_d を読むのは、研究の道具(market_d_explore.py・phase275_three_views.py・phase275b)と、予想3 の市場の土台の部品(yosou3_model.py:20、yosou3.py:291)だけ(grep)。
config/market_d_model.json は探索(Stage 1)の設定で、train 2021-01〜2022-12・valid_a 2023・valid_b 2024(market_d_model.json:5,10-12)。結果は、2024 で D − M0 +0.0007(差を確認できない)、P-待機(doc:reports/README.md 128行)。
10/27 の監査は「D の影の記録を今から始める」と勧めた(doc:audit_2026-10-27 E4 24行)。しかし 11/06 の見直しで研究は 2027-04 まで 3 本に絞り、D はその中に入っていない(doc:review_2026-11-06 8行)。
- **分類**: B
- **深刻度**: 中(方向の影響)。今の予想・判定・お金への影響は無い(画面にも記録にも出ていない)。
- **お金の経路**: 入らない
- **影響**: 今は無し。2027-04 の作り直しと、能力 × 直前オッズの期待値モデルに、前向きの材料が無いまま進む。
- **直し方の案**: 2027-04 の作り直しのときに、市場の土台を発走前のオッズで学ぶ形で設計する(監査 E3)。
- **触るファイル**: 新しい影の記録の道具(scripts/ に新しく作る)と、登録(台帳・評価の順番の表)
- **触ると止まる物**: 新しく横に作るなら止まる物は無い。ただし src/keiba_ai/market_d.py を直すと、予想3 の市場の土台(yosou3_model.json の deps 70281170…)と 3 つの見方の当てはめが黙って替わる。D の CODE_FILES には model_v2.py・features.py が入っている(market_d_explore.py:69)。
- **別の版で横に作れるか**: 作れる(読むだけの影の記録を横に作る)
- **再検証**: なし
- **先に要る物**: P140・P109
- **これを待つ物**: なし
- **要る窓**: D は 2025 以降を読まない(market_d_model.json)。影の記録は前向きだけ。
- **相談待ち**: 11/06 の見直しの決め(研究は 3 本)。新しく聞くことは作らない。
- **優先**: 待ち。11/06 の決めがあり、始めるにはユーザーの決めの取り消しが要る。
- **根拠**: grep market_d(本番の道具 0 件、予想3 の部品だけ)code_today / config/market_d_model.json:5,10-12 code_today / scripts/market_d_explore.py:69 code_today / doc:reports/README.md 128行 / doc:audit_2026-10-27 24行(E4)/ doc:review_2026-11-06 8行 / doc:audit_factor_coverage_2026-11-17 15行

### P47 「予想で前」の根拠は phase111 で消えたのに、前向きの下書き・印に残る

- **判定**: partly
- **今のコードの状態**: 「予想で前」がコードに残っているのは確か。3 か所ある:
・消し候補: site_fade の R1「予想で前」が危険度 R' の和に入る(site_fade.py:25,29,31,180,191、phase116_payout_explore.py:53-54,90)。R' が 2 以上の 1〜3 番人気が消し候補になり(site_fade.py:54-55)、目安 2 の根拠の数に入り(site_gauge.py:112,118)、目安の買い 複勝(11/21〜、site_gauge_buy.py:1-7)の選びに効く。
・重賞特化(phase96): M4「予想で前 −0.7pt」がある(graded_special.py:84-86、doc:oos_ledger 156行)。
・印の重なり(phase105): 「予想で前」を単独では印にしない(site_signals.py:6)。ただし突き合わせの道具 signal_join には grp = 前 の行がある(signal_join.py:13,229,238)。
根拠の読み: phase111 の M1 で、予想で前(F)の条件付きの係数は中央 −0.09 [−0.74, +0.54](doc:phase111_front_signals_design@2026-10-25 6.5 98行)。ただし phase111 は「この結果で H056 などの判定・定義を変えない」と決めている(同 5章 82行)。
前の調べの「phase134 G3 で M2/R2 を抜いた版を主」は M2(前走逃げ勝ち)の話で、M4(予想で前)について決めた記録は見つからない(doc:phase134 11行)。phase91 は下書きのまま、主は D(doc:phase91 23行)。「印 +○ −○」のまとめは 11/17 の adb401e で外した(git show)。自動購入の計画は site_fade の up_good・l3f_rank_map だけを使い、R1 は入らない(plan_up_wide.py:27,164-170)。
- **分類**: B
- **深刻度**: 低〜中。R1 で生まれる消し候補の数(R1 を抜くと消える数)は未測定。phase96 の M4 は −0.7pt。
- **お金の経路**: 入る。買い判定の札「目安の買い 複勝」の選びに R1 が効く(11/21〜)。自動購入には入らない(plan_up_wide は up_good だけ)。
- **影響**: 消し候補の札(中央・地方とも R1 を使う、phase116_payout_explore.py:53-54)。目安 2・目安の買い(11/21〜)。phase96 の重賞特化の記録。phase105 の突き合わせ(phase272)。phase91 の下書き。
- **直し方の案**: (1) phase91 を登録の前に L(地方は L + N3)へ組み替える(監査 E8)。(2) 消し候補の R1 を抜いた版を横に記録する。(3) phase96 は評価のときに M4 を抜いた版も読む。
- **触るファイル**: scripts/site_fade.py・phase116_payout_explore.py(R1)、scripts/graded_special.py(M4)、scripts/signal_join.py、reports/phase91_front_forward_draft.md
- **触ると止まる物**: ・graded_special.py: phase96 と phase107 の fixed.json(pin_guard)で止まる。
・signal_join.py: phase272 の登録(pin_guard)で止まる。
・site_fade.py・phase116 は固定の外。ただし目安の買い(版 1)と data/central_gauge の記録の中身が途中で替わり、地方の消し候補も一緒に替わる。
・phase91 は登録の前なので、止まる物は無い。
- **別の版で横に作れるか**: 作れる。消し候補は、R1 を抜いた版を別の関数か config で横に並べて記録できる(目安の買いを版 2 にする)。phase96 は評価のときに「1 つ抜いた版」を読む(評価の道具の中で、固定の外)。phase91 は登録の前に主を L に組み替えられる(監査の案)。
- **再検証**: 目安 2・目安の買いの数え(評価の順番の gauge2・gauge_buy)。H105・H116 の根拠の数字。
- **先に要る物**: なし
- **これを待つ物**: なし
- **要る窓**: phase111 は中央 2021〜2024 と地方 2024〜2026-06 を使った(doc:oos_ledger 305行)。R1 を抜いた量を過去で測る窓は、ほぼ残っていない(P109)。前向き: data/central_gauge(11/21〜)。phase96 は 2027-03-31 以降に 1 回。
- **相談待ち**: 監査 E8 の案(phase91 を L に組み替える)は決まっていない。新しく聞くことは作らない。
- **優先**: 低。2027-03 の配分と 2027-04 の危険度の設計の材料。今すぐ変えると、登録の途中で中身が混ざる。
- **根拠**: scripts/site_fade.py:25-36,54-60,157-196 code_today / scripts/phase116_payout_explore.py:53-54,87-90 code_today / scripts/site_gauge.py:110-119 code_today / scripts/site_gauge_buy.py:1-7 code_today / scripts/graded_special.py:65-87 code_today / scripts/signal_join.py:13,229,238 code_today / scripts/site_signals.py:6 code_today / scripts/plan_up_wide.py:27,155-170 code_today / git show --stat adb401e code_today / reports/phase96_logs/fixed.json・phase107_logs/fixed.json に graded_special、phase272 registration に signal_join code_today / doc:phase111_front_signals_design@2026-10-25 5章 82行・6.5 95-108行 / doc:phase134_forward_guards_design 11行 / doc:phase91_front_forward_draft 23行 / doc:audit_2026-10-27 28行(E8)/ doc:oos_ledger 156・305行

## B5 地方の予想と判定

### P50 地方の予想(nar_v1)は市場に届かず、◎ の 3着内は 1 番人気より低い

- **判定**: confirmed
- **今のコードの状態**: config/nar_model.json:182-194 で検証(2026-01〜06・6,462R)の 1 着の対数損失はモデル 1.7206・市場 1.5292(差 0.1914)。:249-301 で 3着内の校正は pass false、一番低い群は ratio 0.7788。:303-309 で ◎ の 3着内 0.7029・1 番人気 0.7642(差 −0.0613、95% −0.0720〜−0.0508)。:352-354 によると、この値は学習+検証で当てはめ直す前のモデルの記録。scripts/nar_predict.py:107-115 は reports/nar_model_freeze.json と reports/phase28_logs/judge.json があるときだけ approved にするが、今日はどちらも無い(Test-Path False)ので model_status は常に provisional。画面の注記は site_nar.py:1064-1065・1152。前の調べの記述どおり。
- **分類**: B
- **深刻度**: 大。予想: ◎ の 3着内は 1 番人気より −6.1pt(config/nar_model.json:303-309 code_today)。判定: 判定 S〜D の回収率は S 71.5・A 65.9・B 72.5・C 72.5・D 61.7% で、回収率を分けていない(doc:phase94_trial_review@2026-10-28 5章6 が phase116 を引用)。お金: 自動購入には入らない(scripts/nar_bet/manual.py:9「買い目を作る買い方はまだつながない」code_today)。買い目A の回収率は 70.4% で、物差しは 89.2%(doc:deep_dive_2026-10-28 L7.json roi_impact)
- **お金の経路**: 自動購入には入らない。画面の判定の札「買い」と買い目A、phase183(R4 の候補。合格なら地方の買い目A の主が替わる)に入る
- **影響**: 地方の ◎・印・自信スコア・判定(買い・少額・見送り)・買い目A、phase183 の比べ、場の足し引き(phase305)と予定の phase313 の土台、回収率・的中率・期待値のページ
- **直し方の案**: (a) v5(決定済み・2027-04)。(b) 今の nar_v1 は変えず、注記のまま
- **触るファイル**: config/nar_model.json(当てはめ直し)か、地方 v5 の新しいファイル、scripts/train_nar.py。合わせて config/nar_top3_display.json と config/nar_betting_rules.json の新しい版(scripts/nar_top3_display_fit.py・scripts/nar_rules.py --from)
- **触ると止まる物**: 凍結 main・T3・v3 は関係しない(reports/model_freeze.json・config/predict_modules.json に地方の行は無い code_today)。nar_model.json を替えると phase305 の足し引きは守りで自動で止まる(site_nar_venue.py:212-214)。phase183 は止まらずに中身が替わる(P51)。nar_model.py を触ると K1 の固定(reports/h106_rebase_1.json:29)で pin_guard が止める。地方 v4 は config/nar_v4_model.json の別のファイル
- **別の版で横に作れるか**: できる。地方 v5 を別の json で作り、影で記録してから入れ替える形は決定済み(doc:review_2026-11-06@2026-11-06 14・118行)
- **再検証**: 表示の補正 g の作り直し、判定の基準の新しい版、phase305 の量と b、phase313、木の札・距離の札(features_json の列)、v4 の副。phase183 は look の後でないと入れ替えられない
- **先に要る物**: P55, P56(v5 で一緒に解く)
- **これを待つ物**: P54(量の根拠の窓)、B6 の P59・P61・P62(phase305・313 の土台)
- **要る窓**: 検証 2026-01〜06 は当てはめ直しで学習に入った。取り置き 2026-07〜09 は v5 の最終の検証に取っておく(review_2026-11-06:119)。前向きの記録は 2026-10-11 から
- **相談待ち**: 地方 v5 は 2027-04 に始める(決定済み、doc:review_2026-11-06@2026-11-06 118行)。新しく聞くことは無い
- **優先**: 待ち: 地方 v5 を 2027-04 に発走前オッズ 6 か月分で始めることは決定済み。phase183 の look(2027-01 中旬見込み)より前に替えると、R4 の候補の比べが混ざる
- **根拠**: config/nar_model.json:149-161,182-194,249-309,352-354 code_today; scripts/nar_predict.py:45-46,102-115 code_today(凍結の記録と判定のファイルは無い); scripts/site_nar.py:1064-1065,1152 code_today; scripts/nar_bet/manual.py:9 code_today; doc:review_2026-11-06@2026-11-06 14・118-119行; doc:deep_dive_2026-10-28@2026-10-28 L7.json

### P51 地方の表示の補正・経験則の補正・判定の基準・木の札が地方の予想の版を照らさず、phase183(R4 の候補 1 本目)の登録も上流(◎・判定・買い目A の出どころ)を固定していない。phase305 の守りは日付と版だけ。v4 の固定に nar_model.py が無い

- **判定**: confirmed
- **今のコードの状態**: (1) nar_display.load_rules(src/keiba_ai/nar_display.py:30-44)と load_top3_display(:55-63)は「from ≤ 開催日」の日付だけで版を選び、版に書いた model_sha256・top3_display_sha256 を照らさない。nar_lore_adj.load_rules(nar_lore_adj.py:22-29)も同じで、config/nar_lore_adj.json には model_sha256 も無い。(2) phase183 の登録(reports/phase183_logs/registration.json:15-18)が固定するのは site_place_trial.py・nar_place_trial.py の 2 本だけ。固定・登録の json 23 本を grep したところ、nar_display.py・site_nar.py・nar_model.json・nar_top3_display.json・nar_betting_rules.json・nar_lore_adj.*・nar_plan_trial.json・nar_adjacent_adj.json はどれにも入っていない。nar_model.py は K1(h106_registration.json:22・h106_rebase_1.json:29)にだけある。(3) 記録の行(site_place_trial.py:61-63)に版の列が無く、site_nar.py:457-458 は evaluate が返す rules_sha を渡さない。記録の ◎ は nd.marks の 1 頭目で、g と H044 の後の値(site_nar.py:83-84,452)。(4) look は changed_modules を書くだけで止めない(nar_place_trial.py:141-142)。2 本はコミットの時に pin_guard が止める(pin_guard.py:203-204、.githooks/pre-commit)。(5) phase305 の守り(site_nar_venue.py:212-220)は行の model_sha256 と表示の補正の from だけを見る。code_sha256、同じ from のままの g の中身、H044 は見ない。phase305 の登録の modules も site_nar_venue.py・nar_venue_shift.py の 2 本だけ。nar_venue_shift.gather は数えるたびに _load で今の g と H044 を掛け直す(nar_venue_shift.py:173-190)。(6) 木の札は列の名前だけを照らし(site_nar_value.py:141-142)、M0* は sha を照らす(:118)。距離の札は列を名前で引くだけ(site_nar_distgate.py:29)。v4 の MODULES(nar_v4_forward.py:50-51)に nar_model.py は無く、副の計算 :415-420 が nm.apply_tau・top3_from_win・honmei_index を使う。K1 の固定があるので、pin_guard で間接に止まる。(7) 今日は sha がそろっている: nar_model.json の sha 036961ee… が nar_betting_rules.json:18,40・nar_top3_display.json の model_sha256・phase305 の version.model_sha256 と同じ。g の iso の sha 6a968bfb… も nar_betting_rules.json:41 と同じ。固定の 4 本(site_place_trial・nar_place_trial・site_nar_venue・nar_venue_shift)の sha も登録と一致した。phase183 の登録の後(92b4036..HEAD)に上流の中身は変わっていない(nar_predict.py の通信の待ちの直し 6f5b0e7、改行の入れ直し 0848a71、site_nar の記録の失敗を数える直しだけ)
- **分類**: A+C
- **深刻度**: 中(潜在)。今は sha がそろっていて実害はなく、量は未測定。予想・判定: 上流を直すと、phase183 の ◎・判定(対象は買い・少額)・買い目A が記録の途中から黙って替わる。お金: R4 の候補の判断の材料が混ざる(自動購入には入らない)。phase183 の look(2027-01 中旬見込み)の前に予定された上流の変更は無い。v5 は 2027-04 で、phase305・313 は r["horses"] を変えない(doc:phase305_nar_venue_shift_design@2026-11-17 38行、doc:phase313_nar_going_record_shift_design@2026-11-18 4・19行)
- **お金の経路**: phase183(R4 の候補)の判断の材料に入る。自動購入には入らない
- **影響**: phase183 の記録(◎・判定・買い目A)、地方の判定・買い目A、印の重なりの記録の top3(site_signals.py:342)と phase272、的中率・期待値(site_nar.py:1405-1414)、回収率(:1441)、phase305 の前向きの読み(p0 を毎回作り直す)、木の札・距離の札
- **直し方の案**: (a) 横に版の記録と見張りの道具を作る(固定に触れない)。(b) nar_display の読み手で model_sha256 を照らす(合わない日は判定・g を無しにする)。(c) phase183 の look の後に、登録の範囲を上流まで広げる
- **触るファイル**: scripts/site_nar.py(記録の横に版を残す)、src/keiba_ai/nar_display.py(load_rules・load_top3_display で model_sha256 を照らす)、src/keiba_ai/nar_lore_adj.py・config/nar_lore_adj.json(版に model_sha256)。look で止めるなら scripts/nar_place_trial.py(固定の対象)
- **触ると止まる物**: site_place_trial.py・nar_place_trial.py を触ると phase183 の登録と合わず、pin_guard(pre-commit)が止める。変えるには設計の変更・ユーザーの承認・台帳の行が要る(registration.json:2)。site_nar_venue.py・nar_venue_shift.py は phase305 の登録で止まる。nar_model.py は K1 で止まり、rebase が要る。nar_display.py・site_nar.py・設定の json はどの固定にも無いので止まらない(だから黙って替わる)。凍結 main・T3・v3 には関係しない
- **別の版で横に作れるか**: できる。固定の 2 本は触らずに次の 2 つを足す。(1) 新しい見張りの道具: 92b4036 の時点の上流 9 ファイルの sha と今の sha を比べ、counts と夜の点検で知らせる。(2) site_nar.py から別の記録へ、race_id・built_at・model_sha256・code_sha256・使った基準の版の from・g の from・H044 の from を書く。phase183 の本体の記録と hash は変わらない。nar_predictions の model_sha256・code_sha256(nar_predict.py:60-61)を使えば、後から版で分けることもできる
- **再検証**: 守りを足すだけなら当て直しは要らない。照らしを入れたら、版の違う日に判定・g が「無し」に落ちる動きをテストで確かめる。phase183 の look の時に、上流の版が登録の時と同じかを 1 回確かめる
- **先に要る物**: なし
- **これを待つ物**: P50, P52, P53, P63, P64(上流を変える作業は、この守りか phase183 の look の後に)
- **要る窓**: 確かめに窓は要らない(コードと sha だけで済む)。影響を測るなら phase183 の記録を版で分けることになるが、look の前は途中で見ない
- **相談待ち**: 無し(phase306 設計 75 行に「今の予想の重み・◎・印・判定は変えない」の決めがある)
- **優先**: 中: look の前に予定された上流の変更は無いが、守りは安く、R4 の候補の比べを守れる。上流を変える作業(P50・P52・P53・P63・P64)より先に入れる
- **根拠**: src/keiba_ai/nar_display.py:30-63,150-189 code_today; src/keiba_ai/nar_lore_adj.py:22-29,78-108 code_today; config/nar_lore_adj.json code_today; config/nar_betting_rules.json:18,40-41 code_today; config/nar_top3_display.json(model_sha256・iso.sha256)code_today; reports/phase183_logs/registration.json:2,15-18 code_today; scripts/site_place_trial.py:61-63 code_today; scripts/site_nar.py:68-88,444-460 code_today; scripts/nar_place_trial.py:37,67-68,141-142 code_today; scripts/pin_guard.py:197-204 code_today; scripts/site_nar_venue.py:7-9,212-220 code_today; reports/phase305_logs/registration.json(modules 2 本)code_today; scripts/nar_venue_shift.py:173-190 code_today; scripts/site_nar_value.py:118,141-142 code_today; scripts/site_nar_distgate.py:29 code_today; scripts/nar_v4_forward.py:38,50-51,415-420 code_today; reports/h106_rebase_1.json:29 code_today; git log 92b4036..HEAD(上流の中身の変更なし)code_today; doc:phase306_nar_going_check_design@2026-11-17 75行(今の予想・◎・判定は変えない)

### P52 地方の買い目A の中で、3着内率は補正の後、組の確率は補正の前

- **判定**: confirmed
- **今のコードの状態**: nar_display.finish_probs(nar_display.py:136-147)では、top2・top3 に表示の値(g と H044 の後)を入れ、pair・triple は勝率から compute_finish_probabilities(λ2・λ3)で作る。recommend.build_plan_a(recommend.py:168-208)では、馬単・馬連は fp.pair を使う。複勝の軸(place_wide)の判定と相手の並び s は fp.top3(probabilities.py:41-45 の place_bet_probability)を使い、3連複の合計と hit_probability は triple を使う(recommend.py:135-148)。そのため同じ買い目A の中で、規則の判定は表示の 3着内率、推定的中率は Harville の組という 2 系統が混ざる。画面の注記は site_nar.py:1152「馬単・馬連・3連複の推定的中率は勝率から Harville」。phase68 の重大1 で決めた形のまま(doc:phase68_nar_display_parity_design 65行)
- **分類**: A+C
- **深刻度**: 中。前の調べの 8.8pt は合成の数値例(doc:deep_dive_2026-10-28 L7.json:53,69)。実測: 判定「買い」の見込みと実際の差は −2.8pt(before)・−6.3pt(trial)(doc:phase94_trial_review@2026-10-28:61)。お金: 自動購入には使わない。買い目A の推定的中率と、規則の選び(複勝の軸か 3連複か)に効く
- **お金の経路**: 画面の買い目A と phase183 の比べる相手。自動購入には入らない
- **影響**: 買い目A の券種の選び・推定的中率、phase183 の買い目A(比べる相手)、判定ごとの見込みと実際の表示
- **触るファイル**: src/keiba_ai/nar_display.py(finish_probs)。recommend.py は触らない
- **触ると止まる物**: recommend.py・probabilities.py は凍結 main の対象(reports/model_freeze.json:18-19)で、probabilities.py は T3 の基準にも入っている(config/predict_modules.json:72-73)。nar_display.py はどの固定にも無いので止まらないが、phase183 の買い目A が記録の途中から替わる
- **別の版で横に作れるか**: できる。finish_probs の別の版(組の確率と表示の 3着内率をそろえる)を影の計算として作り、phase183 の look の後の from で切り替える(nar_adjacent_adj・nar_plan_trial と同じ日付の版の形)
- **再検証**: 規則ごとの見込みと実際(phase94 と同じ表)、券種の割合。判定の基準は自信スコアが top3 なので変わらない。phase183 は look の後
- **先に要る物**: P51
- **これを待つ物**: なし
- **要る窓**: 開発期間 2024〜2026 上期は nar_v1 の当てはめの中なので、ずれを否定する材料にならない(L7.json:70)。前向きの記録は phase183 が使っている(途中で見ない)
- **相談待ち**: 近い相談待ちがある: 「地方の馬単の見込みの楽観の温度の当てはめ直しを、前向きの確かめとして設計するか」(doc:phase94_trial_review@2026-10-28:64、2026-10-28 から)
- **優先**: 待ち: phase183 の look の前に触ると、比べる相手(買い目A)が替わる。P63 と一緒に設計する
- **根拠**: src/keiba_ai/nar_display.py:136-147 code_today; src/keiba_ai/recommend.py:135-148,168-208 code_today; src/keiba_ai/probabilities.py:41-45 code_today; scripts/site_nar.py:1152 code_today; reports/model_freeze.json:18-19 code_today; doc:deep_dive_2026-10-28@2026-10-28 L7.json:53,64,69-70; doc:phase94_trial_review@2026-10-28:61

### P53 地方の判定の基準は暫定で、券種の閾値は中央の値のまま

- **判定**: partly
- **今のコードの状態**: 基準が暫定で、券種の閾値が中央の値のままなのは確かめた。config/nar_betting_rules.json:19-23,42-47 の注記に書いてある。scripts/nar_rules.py:29 で分位を作る期間 2024-01〜2025-12 は、nar_v1 の当てはめの期間。閾値 T_EXACTA 0.15・T_QUINELLA 0.20・T_PLACE_AXIS 0.60・T_TRIO_TOTAL 0.25(recommend.py:25-28)は凍結 main の recommend.py の定数で、地方もそのまま通す(nar_display.py:184)。経験則の補正 H044(10/23〜)は 10/16 版の基準に入っていない(nar_rules.py:40-58 は g だけを掛ける)。一方、M-decide-6 の「2 週間後に比べたかは確認できない」は成り立たない。10/27 に本番の分布で数えてあり、10/16 版で 10/16〜10/26 の 431R、見送り 34.1%(設計の線は 20% 未満か 40% 超)で範囲内のため、作り直しは要らないと決めた(doc:phase94_trial_review@2026-10-28 4章 29-40行)
- **分類**: C
- **深刻度**: 中。判定: 見送り 34.1%・S 25.3%・A 16.2%・B 16.9%・C 7.4%(doc:phase94_trial_review@2026-10-28:36)。判定は回収率を分けない(S〜D で 61.7〜72.5%、同 5章6)。券種の閾値: 馬単の見込みは −6.7pt(P63)。お金: 自動購入なし。phase183 の対象(買い・少額)を決める
- **お金の経路**: 判定の札「買い・少額」(画面)と phase183 の対象。自動購入には入らない
- **影響**: 地方の判定(買い・少額・見送り)と信頼度、phase183 の母集団、買い目A の券種の選び
- **触るファイル**: config/nar_betting_rules.json(新しい版を from で足す)、scripts/nar_rules.py。地方だけ券種の閾値を替えるなら、recommend.py ではなく nar_display.py に地方用の規則の関数を作る
- **触ると止まる物**: recommend.py の閾値を触ると凍結 main(reports/model_freeze.json:19)が崩れ、予想1 の凍結に触る(pin_guard の「凍結 main」)。nar_betting_rules.json の新しい版は固定に無いので止まらないが、phase183 の対象(registration.json:9-12 の verdicts 買い・少額)の母集団が途中から替わる
- **別の版で横に作れるか**: できる。基準は versions に from を付けて足す形で(nar_rules.py:9,81-83)、from を phase183 の look の後にすれば過去の日は替わらない。券種の閾値は nar_display 側に地方用の build_plan_a の写しを作れば、凍結に触れない
- **再検証**: phase183 の比べ(look の後)、判定ごとの見込みと実際、見送りの割合の確かめ(phase94 4 章と同じ数え方)
- **先に要る物**: P51, P50(基準は予想の分布で作るので、v5 で作り直す)
- **これを待つ物**: なし
- **要る窓**: 基準は 2024-01〜2025-12(当てはめの中)の予想の分布から作り、結果は読まない。確かめは前向きで行う(phase183 の記録は途中で見ない)
- **相談待ち**: 無し(10/28 ユーザー「基準も変えない」、doc:phase94_trial_review@2026-10-28:49)
- **優先**: 待ち: phase183 の look(2027-01 中旬見込み)の後に。分布は 10/27 に確かめ済みで急ぐ理由がない。v5 の時に作り直す
- **根拠**: config/nar_betting_rules.json:1-50 code_today; scripts/nar_rules.py:7-8,29-58,76-83 code_today; src/keiba_ai/recommend.py:25-28 code_today; src/keiba_ai/nar_display.py:180-184 code_today; reports/model_freeze.json:6,19 code_today; doc:phase94_trial_review@2026-10-28 29-40・49行

### P54 地方の予想の重みは 2026-06 まで当て直し済みで、過去の数えは窓の中

- **判定**: confirmed
- **今のコードの状態**: scripts/train_nar.py:6 は「学習・検証の後に学習+検証で当てはめ直して保存(2026-06-30 までしか読まない)」。config/nar_model.json:149-161 の periods は train 2024-01〜2025-12・valid 2026-01〜06、:352-354 の notes も同じ。phase303 の設計 15 行に「この期間は重みを当てた期間そのものなので、残りは小さめに出る」、52 行に「確かめは前向きだけ」とある。phase305(登録 from 2026-11-18)と phase313(v0.2、±0.3pt)の量は、この窓の中の残差の半分
- **分類**: B
- **深刻度**: 中(未測定)。量の根拠が当てはめの中にあり、残りは小さめ = 量は控えめ側に出る向き(doc:phase303_venue_model_gap_design@2026-11-17 15行)。お金: なし(表示の数字だけ、phase305 設計 4 行)
- **お金の経路**: 入らない(表示の数字だけ)
- **影響**: phase305・phase313 の量と b、phase303・306・308 の記述、画面の 3着内率の足し引き
- **触るファイル**: 直す物は無い(但し書きで扱う)。確かめるなら新しい窓で数える
- **触ると止まる物**: 読むだけなら止まる物は無い。取り置き 2026-07〜09 を使うと、v5 の最終の検証の窓が減る(review_2026-11-06:119)
- **別の版で横に作れるか**: 新しい版は要らない。確かめは前向きの記録(phase305 の counts・report、中間 3,000 頭)で、既に分けて行う形になっている
- **再検証**: phase305 の中間(3,000 頭、2027-02 中旬見込み)、phase313 の前向き
- **先に要る物**: P50(nar_v1 が替わると量が無効になる)
- **これを待つ物**: なし
- **要る窓**: 2024-01〜2026-06 は nar_v1 の当てはめの窓(使用済み)。取り置き 2026-07〜09 は v5 の最終に温存。確かめは 2026-11-18 からの前向きだけ(窓の取り合いは B6 の P103)
- **優先**: 低: 但し書きと、前向きで読む決めは済んでいる
- **根拠**: scripts/train_nar.py:6,35-37 code_today; config/nar_model.json:149-164,352-354 code_today; doc:phase303_venue_model_gap_design@2026-11-17 15・52行; doc:phase305_nar_venue_shift_design@2026-11-17 4・47行

### P55 地方の市場の項・木の札は確定オッズで学び、発走前のオッズで使う

- **判定**: partly
- **今のコードの状態**: 「地方の予想(nar_v1)の市場の項」の部分は成り立たない。nar_model.py:8 に「今回のレースのオッズは入力に使わない」とあり、市場の列は過去 3 走の人気とオッズの平均だけ(:237-241)。時点の食い違いは、nar_v1 の外の部品で成り立つ。M0* は確定の単勝で学んでおり(scripts/nar_market_base.py:561,567「確定の単勝オッズ(発走前の値ではない)」)、その M0* を土台にした木の札「人気のわりに来そう」は、発走 60 分前〜発走の出馬表の単勝で使う(site_nar_value.py:5-6,193-196)。v4 の M0・G4 と K1 も同じ(doc audit)。phase206 の設計は、校正は確定オッズで、後の見方は発走前の市場を主・確定を副にする形で扱っている(23・43・51行)
- **分類**: A+B
- **深刻度**: 中(未測定)。確定 ÷ 30 分前の中央値は、人気 1〜3 番 0.76・4〜8 番 1.48・9 番以下 3.26(地方 605R、doc:audit_2026-10-27@2026-10-27 23行 E3)。お金: なし(木の札は表示と記録だけ、site_nar_value.py:8。v4 は影の記録)
- **お金の経路**: 入らない
- **影響**: 木の札「人気のわりに来そう」の校正、v4 の主 D の読み、K1 の読み
- **触るファイル**: 地方 v5(新しいファイル)。今のファイルは触らない
- **触ると止まる物**: config/nar_market_base.json は phase193・205 の固定の対象(doc:phase206_nar_tree_display_design 37行)。v4 は reports/nar_v4_registration.json、K1 は reports/h106_rebase_1.json に固定されていて、どれも pin_guard が止める
- **別の版で横に作れるか**: できる。v5 を発走前の写しのオッズで 2027-04 に学ぶことは決定済み(doc:review_2026-11-06@2026-11-06 14・118行)
- **再検証**: v4 の look 1(12/28)の副「確定版 D − 発走前版 D」と M0 の 8 群の校正(audit_2026-10-27:23)、木の札の 600 頭の見方の副(phase206 設計 43 行)
- **先に要る物**: なし
- **これを待つ物**: P50(v5 で一緒に)
- **要る窓**: 地方の発走前のオッズの記録は 2026-10 から。2027-04 に約 6 か月分たまる(review_2026-11-06:14)。取り置き 2026-07〜09 は v5 の最終の検証
- **相談待ち**: 無し(v5 の開始は 2027-04 で決定済み)
- **優先**: 待ち: v5(2027-04)で解くことは決定済み。今の札と記録は副で読む形が登録済み
- **根拠**: src/keiba_ai/nar_model.py:8,237-241 code_today; scripts/nar_market_base.py:560-567 code_today; scripts/site_nar_value.py:1-10,193-196 code_today; doc:audit_2026-10-27@2026-10-27 12・23行; doc:audit_2026-11-03@2026-11-03 86行; doc:phase206_nar_tree_display_design 23・37・43・51行

### P56 地方 v4・K1 の市場の土台 M0 は段の重みで勝率が平ら・節が q の分位点(登録の対象)

- **判定**: confirmed
- **今のコードの状態**: nar_v4_forward.py:246-251 で、M0 には tm.market_cols(np.log(q), knots) を入れ、温度は掛けない。config/nar_v4_model.json の knots は 0.0033〜0.413 で q の尺度にあり、入力の log q(0 以下)と合わない(code_today)。nar_v4_forward.py:351-356 は、前の look の decision が「続ける」でなければ次の look を止める。:393 は除外が exclude_cap 0.2 を越えると「判定しない」。SPEC(:54)には「見切り(拘束しない)」と書いてある。いずれも登録の対象で、直さない決め
- **分類**: A+B+C
- **深刻度**: 中。登録の M0 の対数損失 1.5623 は、生の 1÷オッズの 1.5538 より悪い。実際 ÷ 見込みは 1 番人気 1.12・9 番以下 0.80(doc:audit_2026-11-03@2026-11-03 82行)。節の誤りは段の重みの約 1/6(同 83行)で、波の形で約 5%(doc:deep_dive_2026-10-28 L7.json:24)。お金・画面: なし(v4 は影の記録で α の外、nar_v4_forward.py:55)
- **お金の経路**: 入らない
- **影響**: v4 の Forward の主 D の読み(look 12/28・2/28・4/28)、K1 の look、phase142
- **触るファイル**: 直さない(登録の対象)。v5 で log q の節と温度にする
- **触ると止まる物**: nar_v4_forward.py と nar_v4_model.json は v4 の登録で pin_guard が止める。nar_v4_model.json は K1 にも固定されている(h106_rebase_1.json:39)
- **別の版で横に作れるか**: 済み。M0*(phase190、config/nar_market_base.json)を表示の土台にし、v4・K1 の look に副を足した(phase193・205)。残りは v5 で解く
- **再検証**: look の報告で副の結果を最初に書く(doc:audit_2026-11-03)。v4 の除外の割合は月の counts で見る(phase134 G4)
- **先に要る物**: なし
- **これを待つ物**: P50(v5 で一緒に)
- **要る窓**: v4 の Forward は 〜2027-04-27、look は 12/28・2/28・4/28(途中で見ない)
- **相談待ち**: 無し(phase134 G4 で実装は変えないと決定済み)
- **優先**: 待ち: 登録どおり。look 1(12/28)で副を読む。除外 20% の上限までの余裕は月の counts で見る
- **根拠**: scripts/nar_v4_forward.py:50-56,246-251,277-284,345-393 code_today; config/nar_v4_model.json(knots・tau 1.1359)code_today; reports/nar_v4_registration.json:5-16 code_today; doc:audit_2026-11-03@2026-11-03 82-83・90-98行; doc:deep_dive_2026-10-28@2026-10-28 53行・L7.json:24-25; doc:audit_2026-10-27@2026-10-27 66行

### P57 地方の取消・中止の扱い(発走直前の取消が中止として履歴に入るか、出馬表の後の取消が予想に残るか)

- **判定**: partly
- **今のコードの状態**: 学習と履歴の側は前の調べのとおり。nar_model.py:350-358 は単勝オッズと馬の ID がある馬だけを数える(オッズが無い = 発走前の取消として外す)。:414 は着順が無い馬を DNF_POSITION に、:98-101 は履歴で着順なし = 1.0・dnf = 1 にする(dnf_rate5、:230)。レースを丸ごと落とす決まりは無い。予想の側では、nar_predict.py:217 が出馬表の取消だけを外し、:405-414 の status は scratch_mismatch を数えるだけ。ただし前の調べに無い緩めがある。nar_pre.py:1-9,34-36 が発走 35〜15 分前に出馬表を取り直し、取消などで入力が変われば新しい行で予想し直す(1 日 80 ページまで)。そのことは画面にも出る(site_nar.py:264-267)。phase183 の清算は、◎ か買い目の馬が取消なら「取消・除外」で外す(site_place_trial.py:117-119)。オッズが付いた後に取り消された馬が entries にオッズつきで残る形があるか、何件あるかは確認できない
- **分類**: A
- **深刻度**: 小〜中。件数は確認できない(未測定)
- **お金の経路**: 入らない(phase183 の清算は取消を外す)
- **影響**: nar_v1 の dnf_rate5 などの履歴の特徴。取り直しの外(1 日 80 ページを越えた分、15 分前より後)のレースで、取消の馬に残る確率(◎・判定・買い目A)
- **触るファイル**: src/keiba_ai/nar_model.py(学習の側の取消と中止の見分け)、scripts/nar_pre.py(取り直しの上限)
- **触ると止まる物**: nar_model.py は K1 の固定(h106_rebase_1.json:29)で pin_guard が止め、nar_predict の code_sha256 も替わる。v4 の副もこのファイルの関数を使う。nar_pre.py は固定に無い
- **別の版で横に作れるか**: 学習の側は v5 の設計で、取消と中止の見分けの決まりを別に作れる。件数の確かめは読むだけの道具で横に作れる(status の scratch_mismatch を日ごとに数える)
- **再検証**: 学習の側を直すと nar_v1 の特徴が替わるので、g・判定の基準・phase305/313 の量・木の札の作り直しが要る
- **先に要る物**: なし(取消と中止の見分けは B10 の P125 と関係)
- **これを待つ物**: なし
- **要る窓**: 件数を数えるには DB を読む必要がある(今回は読んでいない)
- **優先**: 低: 件数が分からず、予想の側は 30 分前の取り直しが一部を拾う。まず件数を数える(読むだけ)
- **根拠**: src/keiba_ai/nar_model.py:98-101,230,349-358,414-417 code_today; scripts/nar_predict.py:217,405-414 code_today; scripts/nar_pre.py:1-9,34-36 code_today; scripts/site_nar.py:249-271 code_today; scripts/site_place_trial.py:117-119 code_today

### P58 地方の DB の ◎ と画面の ◎ がまれに違う

- **判定**: confirmed
- **今のコードの状態**: nar_predict.py:260-261 は、honmei_index(g の前の 3着内率で、同じ値なら勝率、nar_model.py:572-576)で top3_max を決めて DB に書く。画面は nar_display.py:85-87 で g の後に選び直し、nar_lore_adj.py:103-107 で H044 の後にまた選び直す。印の順(nd.marks、nar_display.py:150-158)も補正の後の値。top3_max を読む所は、scripts と src を grep した限り _load の後の site_nar.py の表示の側だけ。DB の horses_json を直接読む研究の道具だけが食い違う(doc:phase306_nar_going_check_design@2026-11-17 31行に既知)
- **分類**: A
- **深刻度**: 小。件数は未測定。画面・判定・phase183 の ◎ は補正の後でそろう
- **お金の経路**: 入らない
- **影響**: DB の top3_max を直接読む研究の道具
- **触るファイル**: 直すなら道具の側(nd.display_horses と lore_adj.apply を通す)。nar_predict.py は触らない
- **触ると止まる物**: nar_predict.py は CODE_FILES(:50)に入っていて、触ると予想の行の code_sha256 が替わる。UNIQUE の鍵(:65)にも入る
- **別の版で横に作れるか**: 新しい版は要らない。読む道具の側でそろえる
- **再検証**: なし
- **先に要る物**: なし
- **これを待つ物**: なし
- **優先**: 低: 既知で、画面と記録の主はそろっている
- **根拠**: scripts/nar_predict.py:50,65,260-269 code_today; src/keiba_ai/nar_model.py:572-576 code_today; src/keiba_ai/nar_display.py:75-88,150-158 code_today; src/keiba_ai/nar_lore_adj.py:100-108 code_today; doc:phase306_nar_going_check_design@2026-11-17 31行

### P63 地方の馬単の見込みが約 7pt 楽観

- **判定**: confirmed
- **今のコードの状態**: 馬単の規則を止めたお試しは 10/24〜10/28 だけで(config/nar_plan_trial.json:4、nar_display.py:95-104)、10/29 から馬単の規則は戻っている。組の確率は勝率から Harville λ で作り(nar_display.py:144、λ は model_lambdas :47-52)、λ2・λ3 は変えていない。温度を当てはめ直す設計は見つからない
- **分類**: B+C
- **深刻度**: 中。馬単の見込み 25% 以上の帯で、見込み 34.2 → 実際 27.5(−6.7pt)、trial では 34.6 → 28.0(−6.6pt)。判定「買い」は −2.8・−6.3pt(doc:phase94_trial_review@2026-10-28:59,61)。お金: 自動購入には入らない。画面の買い目A の馬単の規則(馬単確率 15% 以上、recommend.py:190)に効く
- **お金の経路**: 画面の買い目A と phase183 の比べる相手。自動購入には入らない
- **影響**: 地方の買い目A の馬単の規則の選びと推定的中率、phase183 の買い目A
- **触るファイル**: 組の確率の温度を別の設定(from の版)にして、nar_display.py の finish_probs で掛ける。nar_model.json の λ を替えると、過去の全日が作り直しで替わる(new_findings 1)
- **触ると止まる物**: recommend.py(T_EXACTA)は凍結 main の対象。nar_display.py と設定は固定に無いので止まらないが、phase183 の買い目A が途中で替わる
- **別の版で横に作れるか**: できる。nar_adjacent_adj.json と同じ from の版にして、phase183 の look の後の日から掛ける。入れるなら前向きの確かめとして別に設計する(phase94_trial_review:64)
- **再検証**: 規則ごとの見込みと実際、券種の割合、phase183(look の後)
- **先に要る物**: P51
- **これを待つ物**: なし(P52 と一緒に設計する)
- **要る窓**: 開発期間は当てはめの中(phase94 設計 12 行)。前向きの記録は phase183 が使っている
- **相談待ち**: 「地方の馬単の見込みの楽観(約 −7pt)の温度の当てはめ直しを、前向きの確かめとして設計するか」(doc:phase94_trial_review@2026-10-28:64、2026-10-28 から)
- **優先**: 待ち: 相談待ち(10/28 から)。phase183 の look の前には入れない
- **根拠**: config/nar_plan_trial.json:4 code_today; src/keiba_ai/nar_display.py:47-52,95-104,136-147 code_today; src/keiba_ai/recommend.py:25,185-192 code_today; doc:phase94_trial_review@2026-10-28 14・59-65・70行

### P64 地方の転入 × シルバーステート −2pt の補正(H044)は H088 に吸収されうる

- **判定**: confirmed
- **今のコードの状態**: config/nar_lore_adj.json には H044(d_top3 −0.02、from 2026-10-23)が 1 本だけある。nar_lore_adj.apply(nar_lore_adj.py:78-108)は 3着内率を −2pt し、勝率・連対率を同じ割合で縮めて ◎ を選び直す。画面には「補正済み」の札が出る(site_signals.py:339-340)。H088 は P-待機で、本番の補正には無い(hypothesis_status.md:97)。H044 と H088 の重なりは分けていない(doc:audit_2026-10-27 30行 E10)
- **分類**: B+C
- **深刻度**: 小。探索の値は 95% −3.60〜−0.32pt(nar_lore_adj.py:7)で、効果は前向きで確かめていない。当たるのは転入のシルバーステート産駒だけ。お金: 自動購入には入らないが、phase183 の ◎ には入りうる
- **お金の経路**: phase183 の ◎ に入りうる。自動購入には入らない
- **影響**: 該当馬の地方の画面の確率・◎・判定・買い目A、phase183 の ◎(H044 が ◎ を選び直す)
- **触るファイル**: config/nar_lore_adj.json(版を from で足す)
- **触ると止まる物**: 固定に無いので止まらないが、phase183 の ◎ と判定が途中で替わる。phase305 の守りは H044 の版を見ない
- **別の版で横に作れるか**: できる(versions に from を付けて足す)
- **再検証**: 2027-04 の危険度の設計で、シルバーステート固有の分を分けて数える
- **先に要る物**: P51
- **これを待つ物**: なし
- **要る窓**: phase84 の探索で使った窓。前向きは未登録
- **相談待ち**: H044 の前向きの事前登録は 2027-04 以降のブロックで相談する(hypothesis_status.md:55)。危険度の設計は 2027-04
- **優先**: 待ち: 2027-04 の危険度の設計で扱う(doc:audit_2026-10-27@2026-10-27 30行)
- **根拠**: config/nar_lore_adj.json code_today; src/keiba_ai/nar_lore_adj.py:1-8,78-108 code_today; scripts/site_signals.py:339-340 code_today; reports/hypothesis_status.md:55,97 code_today; doc:audit_2026-10-27@2026-10-27 30行

## B6 地方の表示の補正と窓

### P59 phase313(予定)の土台の食い違いと、phase305 の z1 とのずれ

- **判定**: partly
- **今のコードの状態**: phase313 の設計 v0.2 は e94eec4 でコミット済み(前の調べの「未コミット」は古い)。部品(scripts/site_nar_going.py・config/nar_going_shift.json・scripts/nar_going_shift.py・reports/phase313_logs)は無い(Glob 0 件 code_today)。主張①「当てる土台と使う土台が違う」は成り立つ。b は phase308 の評価の行の「地方の予想(nar_v1)+ 表示の補正の最新版」の 3着内率で当てる(doc:phase313@2026-11-18:14、doc:phase308@2026-11-18:31)。つまり段1 で、H044 も phase305 も入っていない。使うのは site_nar._load で display_horses → lore_adj.apply を通し(site_nar.py:83-84 code_today)、さらに phase305 の r["venue"] を通した後(段3)。ただしこれは新しい形ではない。phase305 も段1 で当てて段2 に掛けている(reports/phase303_logs/venue_gap.py:14-17 code_today、doc:phase305@2026-11-17:25)。違いは、phase313 の設計にこの断りが書かれていないこと。主張②「phase305 の z1 が画面と合わない」は仕組みとしては正しい。phase305 の道具の p1 は、登録の版で snv.attach し直した phase305 だけの足し引き後の値(nar_venue_shift.py:13,151,165,180-184 code_today)。phase313 が入ると、重なる馬で画面の数字と一致しなくなる。一方で phase305 の z0・z1 は設計どおり「phase305 の前・後」で定義されている(doc:phase305@2026-11-17:45)。phase313 は y・p0・p1 を動かさないので、phase305 の読みそのものは変わらない。言葉の上のずれにとどまる。
- **分類**: B+C
- **深刻度**: 小。数字は無く未測定。量の目標は ±0.30pt(doc:phase313@2026-11-18:13)。そこからの平均のずれは、重なる馬(phase305 の 7 つの側。37 日の試しで 178 レース・1,095 頭、doc:phase305@2026-11-17:71)と、H044(転入 × シルバーステート −2pt)の当たる馬だけで起きる二次の効果。予想・判定・お金には効かない(r["horses"] を変えない、doc:phase313@2026-11-18:4,19)。
- **お金の経路**: なし(表示だけ。◎・判定・買い目A・記録は r["horses"] から)
- **影響**: phase313 の b による平均の動き(±0.30pt の目標からのずれ)。phase305 の最後の読み(2027-11-30)の「z1 を見て量を相談」で、z1 を画面の数字と取り違えるおそれ。
- **触るファイル**: reports/phase313_nar_going_record_shift_design.md。2 章に、当てた土台(段1)と使う土台(段3)の違いを phase305 2 章と同じ形で書く。4 章に、phase305 の z1 は phase305 だけの後の値だと書く。土台をそろえるなら、作る予定の reports/phase313_logs/fit_shift.py で H044・phase305 を当ててから二分法にする。
- **触ると止まる物**: 設計書だけなら何も止まらない。phase305 の部品・設定・道具(site_nar_venue.py・nar_venue_shift.py・config/nar_venue_shift.json)に触ると、pin_guard の phase305(pin_guard.py:217-219)と counts・report の sha の守り(nar_venue_shift.py:104-116)で止まる。T3 の基準 config/predict_modules.json と凍結 main(reports/model_freeze.json)には地方・site_ のファイルが無い(grep 0 件 code_today)。
- **別の版で横に作れるか**: 作れる。phase313 は新しい部品と config で横に作る設計(doc:phase313@2026-11-18:19)。fit を段3 の上でやる形も、fit_shift.py の選択肢として並べられる。phase305 のファイルは変えずに済む。
- **再検証**: 土台を替えて当て直すなら config/nar_going_shift.json の b と見本。phase305 の最後の読みでは、z1 を「phase305 だけの後」として読む決めを先に書いておく。
- **先に要る物**: P54, P51
- **これを待つ物**: P61
- **要る窓**: 新しい窓は要らない。b は phase308 の評価の行 2024-10-01〜2026-06-30(23,425 レース。phase306・308 で使用済み。着順は読まない。doc:oos_ledger@2026-11-18:597,599)。形が合っているかは前向きの読みで見る(phase313 4 章)。
- **相談待ち**: phase313 の Fable のレビュー(11/19 07:00 の後、doc:phase313@2026-11-18:48-49)。ユーザーに新しく聞くことは無い。
- **優先**: 中。Fable のレビュー(11/19 07:00 の後)と register の前なら、設計書に文を足すだけで済む。登録の後に替えると登録のやり直しになる。
- **根拠**: doc:phase313_nar_going_record_shift_design@2026-11-18:13-15,19,28; doc:phase308_nar_going_elements_design@2026-11-18:31; reports/phase303_logs/venue_gap.py:14-17 code_today; reports/phase305_logs/fit_shift.py:5-9 code_today; scripts/nar_venue_shift.py:13,151,165,173-190 code_today; scripts/site_nar.py:83-84 code_today; git log e94eec4 code_today

### P60 地方の画面の数字の順と ◎・印の順が食い違うレースが出る

- **判定**: confirmed
- **今のコードの状態**: 印・◎ は nd.marks(r["horses"]) で、足し引きの前の値で決まる(site_nar.py:1092 code_today)。率だけを shown() で出す(1097-1110)。全頭の一覧の並びは shown の順(816)。注記は「◎ と印は、…を入れる前の順」(venue_note、549-558)で、レース詳細(862)と印のカード(1105)に出る(すべて code_today)。phase305 は今日掛かる状態。根拠は Get-FileHash での一致(code_today): config/nar_model.json の sha は config の model_sha256 036961ee… と同じ。nar_top3_display.json の版は from 2026-10-16 で display_from と同じ。登録の部品 af150cda…・道具 21bc29ff…・設定 f683abbb… も一致。phase313 が入ると全場で 1 レース約 6 頭に掛かる(doc:phase313@2026-11-18:29)。そのため食い違いの出るレースは、7 つの場・範囲からほぼ全部の地方のレースに広がる。広がった後の割合は未測定。
- **分類**: C(表示。ユーザーが決めた仕様)
- **深刻度**: 小。37 日の試し(10/16〜11/16)では、当たった 178 レースのうち ◎ が数字の一番でないのが 13、印 5 頭の順と数字の順が違うのが 52(doc:phase305@2026-11-17:71)。数えの期間では園田 820m が 84/540(16%)、ほかは 5〜12%(doc:phase305@2026-11-17:39、doc:oos_ledger@2026-11-18:587)。お金・記録には効かない。
- **お金の経路**: なし。◎・判定・買い目A・phase183 の記録は r["horses"] から(site_nar.py:444-460,1092 code_today)。scripts/nar_bet/*.py に top3・site_nar の参照は 0 件(code_today)。お金の経路は一覧のカードの率を読まない(doc:phase305@2026-11-17:73)。
- **影響**: 地方のレース詳細の全頭の一覧・印のカード・一覧のカードの ◎ の率・直前の画面(site_nar.py:816,1104-1110,1274,1332)。荒れ・大荒れの札も、◎ の画面の率を固定の線で切るので出方が替わる(site_day.py:174-190)。
- **触るファイル**: 直すなら scripts/site_nar.py(印の順を shown の順に替える)だが、ユーザーが決めた仕様に反する。仕様のままなら直しは要らない。phase313 で広がったときの注記の言葉は phase313 の見本で聞く。
- **触ると止まる物**: site_nar.py は、どの登録・固定・rebase の json にも、pin_guard にも、T3 の基準にも入っていない(grep 0 件 code_today)。ただし印の順を r["horses"] の側で替えると、phase183(R4 の候補)の ◎・判定・買い目A が記録の途中で替わる(site_nar.py:444-460)。また表示の失敗で後のレースの phase183 の記録が欠けうる(doc:phase305@2026-11-17:63)。
- **別の版で横に作れるか**: 作れる。印の順は替えずに、画面だけ別の欄に「数字の順」を出す形なら、site_nar.py の表示の関数の中だけで横に足せる。
- **再検証**: 印の順を替えるなら、phase183・105 の記録の母集団と荒れの札の割合。注記だけなら見本。
- **先に要る物**: P61, P62
- **要る窓**: 要らない(表示だけ)
- **相談待ち**: phase313 6 章 2「注記の言葉と始める日(見本の後)」(doc:phase313@2026-11-18:41、pending_questions.json:46,214)
- **優先**: 低。ユーザーが決めた仕様で、注記もある。phase313 の見本で広がりを見せてから、注記の言葉を聞く(既にある相談待ち)のが先。
- **根拠**: scripts/site_nar.py:549-558,816,862,1092-1110,1274,1332 code_today; scripts/site_day.py:174-190 code_today; Get-FileHash config/nar_model.json・site_nar_venue.py・nar_venue_shift.py・config/nar_venue_shift.json と config/nar_top3_display.json の from code_today; doc:phase305_nar_venue_shift_design@2026-11-17:39,71,73

### P61 地方の予想は当日の馬場を読まず、今日と同じ馬場での実績を織り込めていない(phase313 v0.2、量 ±0.3pt に決定、Fable のレビュー前)

- **判定**: confirmed
- **今のコードの状態**: 地方の予想(nar_v1)の列は FEATURES の 32 列(nar_model.py:41-53)。当日の馬場・天候の列は無い。features_for_race(205-276)が読むのは race の date・track_code・conditions・distance_m だけ。track_condition は update_day の時計の基準のキー(288)にだけ入り、time_z_mean3・time_z_best3・time_missing の 3 列を通して間接に効く(code_today)。画面の見方の文は「保留(未承認)…予測の一番低い群の3着内率が実際より高く」(site_nar.py:960-961 code_today)。phase313 は設計 v0.2(e94eec4 でコミット済み)で、部品は無い(Glob 0 件 code_today)。
- **分類**: B
- **深刻度**: 小〜中。phase308 の数字(doc:phase308@2026-11-18:104,106,119): 同じ馬場の実績の良い 1/3 と悪い 1/3 で、3着内の予想との差は +1.35pt(入れ替えの平均 +0.16、z 4.83)。市場との差は +0.58(z 2.18)で手掛かりどまり。馬場に固有の分は約 1.19pt。phase313 の足し引きは ±0.30pt(doc:phase313@2026-11-18:13)。材料を予想に足した phase306 では、◎ が替わるのは 3.2% のレースで、複勝の回収率は変わらなかった。朝 8:30 の予想の行の 79% は馬場が「−」(doc:memory weather-going-not-used@2026-11-17:18)。
- **お金の経路**: phase313 の道はなし(表示だけ)。予想そのものに入れれば ◎・判定・買い目A・phase183 に入るが、phase306 では回収率の差を確認できない(doc:phase308@2026-11-18:106)。
- **影響**: phase313 で直すなら、地方の画面の数字 4 か所(phase305 と同じ所)・荒れの札・注記。◎・印・判定・買い目A・記録は変えない(doc:phase313@2026-11-18:4)。
- **触るファイル**: phase313 の道で直す場合: 新しいファイル(scripts/site_nar_going.py・config/nar_going_shift.json・scripts/nar_going_shift.py・reports/phase313_logs/fit_shift.py・tests/test_site_nar_going.py)と、scripts/site_nar.py の shown()・venue_note・marks_card の分かれ道(1097-1105)・862 の注記。予想そのものに入れる場合: src/keiba_ai/nar_model.py と config/nar_model.json。
- **触ると止まる物**: phase313 の道では何も止まらない(site_nar.py は無登録。phase305 のファイルは触らない設計)。予想そのものの道では止まる物がある。nar_model.py は K1(H106)の固定の modules に入っている(reports/h106_registration.json:22 code_today)。nar_model.json を替えると、phase305 は model_sha256 の守りで掛からなくなる(site_nar_venue.py:212-214)。表示の補正・判定の基準は作り直しになり、phase183 の母集団も替わる。
- **別の版で横に作れるか**: 作れる。phase313 は横の部品で r["horses"] を変えず、from 2099 で差し込む形(doc:phase313@2026-11-18:19,37)。予想そのものに入れるのは、地方 v5(2027-04)の別の版で行う。
- **再検証**: 荒れの札の割合、phase305 の z1 の読み方(P59)、注記と見本、record_errors。予想そのものを替えるなら、g・判定の線・phase305 と phase313 の b をすべて作り直す。
- **先に要る物**: P59, P102, P126, P54, P51
- **これを待つ物**: P24, P60
- **要る窓**: b は phase308 の評価の行 2024-10-01〜2026-06-30(23,425 レース。phase306・308 で使用済み。着順は読まない。doc:oos_ledger@2026-11-18:597,599)。前向きの読みは始める日〜2027-11-30。中間は 30,000 頭(始めて約 4.5 か月)(doc:phase313@2026-11-18:29-31)。g_own は取り置き 2026-07〜09 を過去走として読むが、これは許された範囲(STATUS.md:34、chains の windows の行)。
- **相談待ち**: phase313 の Fable のレビュー(11/19 07:00 の後)。6 章 2「注記の言葉と始める日」(見本の後、doc:phase313@2026-11-18:41)。
- **優先**: 待ち。Fable のレビュー(11/19 07:00 の後)→ fit → 部品 → 見本 → ユーザーが始める日と注記の言葉を決める、の順。レビューの要約には P59・P102 と新しい指摘(r["venue"] の分かれ道)を足す。
- **根拠**: src/keiba_ai/nar_model.py:41-53,205-276,288 code_today; scripts/site_nar.py:960-961 code_today; Glob(site_nar_going.py ほか)0 件 code_today; doc:phase308_nar_going_elements_design@2026-11-18:104-106,118-119; doc:phase313_nar_going_record_shift_design@2026-11-18:4,13,29; doc:memory weather-going-not-used@2026-11-17:18

### P62 地方の場の特徴を予想が拾えていない(phase305、11/18 から表示)

- **判定**: confirmed
- **今のコードの状態**: config/nar_venue_shift.json:5 で from は 2026-11-18。規則は 7 つ(N01〜N04・N06・N08・N09)で b は 12 個(code_today)。今日掛かる状態(Get-FileHash code_today): nar_model.json の sha は config の model_sha256 と一致し、表示の補正の版の from 2026-10-16 は display_from と一致。登録の 3 つの sha も一致。counts.jsonl はまだ無い(reports/phase305_logs code_today)。◎・印・判定・買い目A・記録は元の数字(site_nar.py:444-460,1092)。そのため、予想が場の特徴を拾えていない点は判定とお金の側では手当てが無い。E-designs-13 の「解決済み・済み」は言い過ぎで、正しくは「表示の数字だけ一部対応」。中央の 4 つ(札幌・中京・阪神の芝とダート)と、1pt 未満の金沢・佐賀は入れていない(config・doc:phase303@2026-11-17:51)。守りには穴がある: nar_model.py のコードだけの変更、同じ from のままの g の中身の書き換え、H044 の変更では止まらない(site_nar_venue.py:49-56,212-220 code_today。P51 の範囲)。
- **分類**: B
- **深刻度**: 小〜中。園田 820m の外 − 内は、市場 +8.8・予想 +12.4(doc:phase303@2026-11-17:51)。量は側ごとに ±1.0〜3.8pt(doc:phase305@2026-11-17:8-16)。予想の数字で ◎ が一番でないレースは、園田 820m 16%・ほか 5〜12%(doc:oos_ledger@2026-11-18:587)。お金には効かない(表示だけ)。
- **お金の経路**: なし(表示だけ)
- **影響**: 地方のレース詳細・一覧・直前の画面の 3着内率・勝率・連対率と、注記・荒れの札。
- **触るファイル**: 今直す物は無い(前向きの読みを待つ)。中央の 4 つは P32 の範囲(phase297 と同じ所に重ねる案は未決)。
- **触ると止まる物**: site_nar_venue.py・nar_venue_shift.py・config/nar_venue_shift.json は、pin_guard の phase305(pin_guard.py:217-219)と登録の sha(nar_venue_shift.py:104-116)で止まる。戻すときは from を 2099-01-01 にし、登録を DONE へ移し、台帳に 1 行(doc:phase305@2026-11-17:79)。
- **別の版で横に作れるか**: phase305 はもともと横の部品(r["horses"] を変えない)。量を替えるなら新しい版を足すことになるが、register は版が 1 つの前提(nar_venue_shift.py:79-80)なので、登録の作り直しが要る。
- **再検証**: 地方の予想(nar_v1)か表示の補正を替えると、量と b の作り直しが要る。phase313 の「前」(phase305 の後の数字)も替わる。
- **先に要る物**: P51, P54
- **これを待つ物**: P61, P102
- **要る窓**: phase303 の窓は地方 2024-01-01〜2026-06-30(地方の予想の重みを当てた期間、doc:oos_ledger@2026-11-18:586)。前向きは 2026-11-18〜2027-11-30(中間 3,000 頭、config/notify_schedule.json:25 に 2027-02-15)。
- **相談待ち**: 相談待ちは無い。当たるレースが出た最初の朝に画面を見て、翌朝に counts(STATUS.md:27)。
- **優先**: 低。11/18 から本番で、決めた日に読む(中間 3,000 頭は見込み 2027-02-15、最後は 2027-11-30)。今直す物は無い。
- **根拠**: config/nar_venue_shift.json:5-15 code_today; Get-FileHash 4 ファイルと nar_top3_display.json の from code_today; scripts/site_nar_venue.py:31-56,190-258 code_today; scripts/site_nar.py:444-460,1092 code_today; doc:phase303_venue_model_gap_design@2026-11-17:51; doc:phase305_nar_venue_shift_design@2026-11-17:8-16,47-48,79; doc:oos_ledger@2026-11-18:587; STATUS.md:27,42

### P65 地方の内外の帯の図で「普通」の色が作り直しの回によって変わる(42 ページ)

- **判定**: confirmed
- **今のコードの状態**: 現象の根拠は 11/17 の作り比べの記録だけ(doc:phase305@2026-11-17:74、memory)。今日は再現していない。地方の図は site_nar.bias_figure(site_nar.py:751-779)から site_shape.bias_diagram(site_shape.py:90-165)を呼ぶ。中央も同じ部品を使う(build_site.py:1375)。図は phase305 の数字を読まない(focus は r["horses"] の top3、site_nar.py:771)ので、足し引きと無関係なのは確か。作り直しごとに変わりうる所を 2 つ見つけたが、どちらが 42 ページの原因かは未確認。①(言葉と色が一緒に変わる)site_shape.py:114 は帯の側を max(set(sides), key=sides.count) で決める。同数(例 中 2・有利 2)のときは集合の並びで決まり、文字列のハッシュはプロセスごとに変わる。そのため帯が「普通」↔「有利/不利」で入れ替わりうる。PYTHONHASHSEED を決めているのは、追跡されたファイルでは作り比べの道具 scripts/tools/split_compare.py:10,394 だけ。②(言葉は変わらず色だけ)芝・ダートの色(site_shape.py:64-66,103-104)は course_info(site_nar.py:728-748)が決める。順は当日の偏りの記録 → races の行 → 場と距離の多数なので、結果の取り込みの前後で変わりうる。
- **分類**: A(表示)
- **深刻度**: 小。1,550 ページ中 42 ページ(doc:phase305@2026-11-17:74)。図は既存の記録を並べるだけ(site_shape.py:98)で、お金・記録には効かない。
- **お金の経路**: なし
- **影響**: 地方と中央のレース詳細にある内外の帯の図の言葉と色。ページの作り比べ(全ページが前の版と同じか)の確かめも濁す。phase305 6 章の確かめと同じ形で、phase313 も同じ順を予定している(doc:phase313@2026-11-18:37)。
- **触るファイル**: ①なら scripts/site_shape.py:114(同数のときの決め方を固定の順にする)。②なら scripts/site_nar.py:728-748。
- **触ると止まる物**: site_shape.py は pin_guard・登録・凍結・T3 の基準のどれにも入っていない(grep 0 件 code_today、components の展開の行)。直すと中央のページの図も変わる(build_site.py:1375)。偏りの記録(H006・track_bias)は bias_diagram を通らない。
- **別の版で横に作れるか**: 関数の中の 1 行なので、横に作る必要は小さい。作るなら、同数の扱いを引数で選べる形にする。
- **再検証**: 地方と中央のレース詳細の図の見本。同じデータで 2 回、ハッシュの種を変えて作り、同じになるかを見る。
- **これを待つ物**: P61
- **要る窓**: 要らない
- **相談待ち**: なし(未相談)
- **優先**: 中。直しは小さく固定にも触らない。phase313 の差し込みの作り比べの前に直すと、比べがきれいになる。お金には効かない。
- **根拠**: scripts/site_shape.py:64-66,98,103-104,112-114,126-127 code_today; scripts/site_nar.py:728-748,751-779 code_today; scripts/build_site.py:1375 code_today; scripts/tools/split_compare.py:10,394 code_today; Grep PYTHONHASHSEED(split_compare.py の 1 件だけ)code_today; git log -S(6c0848c の図の追加から同じ書き方)code_today; doc:phase305_nar_venue_shift_design@2026-11-17:74

### P102 地方の前向きの読みの順: phase313 に「phase183 の look の前に開かない」が無く、評価の順番の表に phase305・313 の行が無い

- **判定**: partly
- **今のコードの状態**: ① phase305 の「phase183 の look の前に開かない」は、決めと道具の両方にある。設計 5 章(doc:phase305@2026-11-17:47)、台帳 587 の「重なり」、期日の表 config/notify_schedule.json:25「地方の本命の複勝の記録を見た後に」、道具 nar_venue_shift.py:39,375-376(look.json が無ければ中間を止める)(code_today)。② phase313 v0.2(e94eec4)の 4 章(doc:phase313@2026-11-18:24-32)には同じ決めが無い。ここは主張どおり。③ config/eval_order.json に 305・313 の文字が 0 件なのは事実(code_today)。しかし phase305 は「評価の順番の表には足さず、台帳 6 章の重なりに書く」と決めている(doc:phase305@2026-11-17:50)。表の注 A も、頭数で動く物は各設計と台帳の重なりに任せる形(eval_order.json:1062。ただし並べた phase に 305 は無い)。よって表に行が無いのは欠陥ではない。④ phase313 の「前」は phase305 の後の数字(doc:phase313@2026-11-18:28)。phase305 を戻す手順は from を 2099 にすること(doc:phase305@2026-11-17:79)。版は 1 つで、from ≤ 開催日の版を選ぶ(site_nar_venue.py:31-38)ので、戻した後に作り直すと過去の日にも phase305 が掛からなくなる。phase305 の道具は登録の版で数える(nar_venue_shift.py:173-184)。phase313 の設計は、どの版の phase305 で「前」を作るかを書いていない。今の config から作ると、phase305 を外した後に過去の「前」が替わる。⑤ K1 の保留(eval_order.json:1072「k1 まで 重・不良の断然人気の 3着内」)には、phase313 4 章の読み(側ごとで、馬場ごとに分けない)は当たらない。道悪の日だけの表を足すなら当たる。
- **分類**: C
- **深刻度**: 小〜中。phase183 は R4 の候補 1 本目(eval_order.json:769)。phase313 の中間は始めて約 4.5 か月(doc:phase313@2026-11-18:30)、phase183 の look は見込み 2027-01 中旬・期限 2027-04-30(eval_order.json:771-773)。12 月に始めれば中間は 2027-04 ごろで、look が遅れたときだけ重なる。
- **お金の経路**: 間接。phase183 の look は、地方の主の買い目を替える判断(R4)の材料で、その look の前提を守る順の話。
- **影響**: phase313 の中間・最後の読みと phase183 の look の順。phase313 の「前」が作り直しても同じになるか(counts の一覧のハッシュ)。
- **触るファイル**: reports/phase313_nar_going_record_shift_design.md 4 章に 2 点を書く。「phase183 の look の前に開かない」と、「前は phase305 の登録の版と止めた日で作る」。作るときは scripts/nar_going_shift.py に phase305 と同じ look.json の守りを入れ、config/notify_schedule.json に期日の行を足す。config/eval_order.json は、足さない決めに合わせるなら触らない。
- **触ると止まる物**: 設計書・notify_schedule.json・eval_order.json は、どの固定・登録にも入っていない(grep 0 件 code_today)。phase313 の「前」作りのために phase305 のファイルを書き換えると、pin_guard の phase305 で止まる(import だけなら止まらない)。
- **別の版で横に作れるか**: 作れる。phase313 の道具の中で phase305 の registration.json の版を読めばよく、phase305 のファイルは変えない。
- **再検証**: phase313 の register の前に 4 章を固める。登録の後に替えるなら、登録のやり直しと台帳 1 行。
- **先に要る物**: P62
- **これを待つ物**: P61
- **要る窓**: phase183 は 2026-11-02〜(2,000 レース、期限 2027-04-30)。phase305 は 2026-11-18〜2027-11-30。phase313 は始める日〜2027-11-30。K1 は 2026-10-30〜(最長 2028-04-29、eval_order.json:932)。
- **相談待ち**: phase313 の Fable のレビュー(11/19 07:00 の後)。新しく聞くことは無い。
- **優先**: 高。Fable のレビュー(11/19 07:00 の後)と register の前なら、設計書に 2 行足すだけ。登録の後は登録のやり直しになる。
- **根拠**: scripts/nar_venue_shift.py:39,173-184,375-376 code_today; scripts/site_nar_venue.py:31-38 code_today; config/eval_order.json:769-773,915,1060,1062,1072 と 305・313 の 0 件 code_today; config/notify_schedule.json:25 code_today; doc:phase305_nar_venue_shift_design@2026-11-17:47,50,79; doc:phase313_nar_going_record_shift_design@2026-11-18:24-32; doc:oos_ledger@2026-11-18:587

### P103 地方に phase305・313 を過去で別に確かめる窓が無い(取り置き 2026-07〜09 と取り合う)

- **判定**: confirmed
- **今のコードの状態**: scripts/db_window_nar.py:4,18,25-26 で、地方は 2026-06-30 より後を読まない(取り置き 2026-07〜09・Forward)(code_today)。取り置きは v5 の最終の検証 1 回用(eval_order.json:915 code_today、STATUS.md:34)で、台帳 228・232 でも未使用(doc)。phase303・305・306・308 が読んだのは 2024-01〜2026-06 と 2024-10〜2026-06(台帳 586・589-591・597-599)。どちらも地方の予想(nar_v1)の重みを当てた期間(doc:oos_ledger@2026-11-18:586)。過去ブロックは市場ごとに生涯 1 つ(research_policy 14.9 (f))で、台帳 2.5 にあるのは中央 2014-06〜2019-12 の 1 つだけ(台帳 198・210)。地方の行は無い。keiba_nar.db の走は 2023-10〜(doc:phase305@2026-11-17:30)。それより前の地方の結果が手元にあるかは確認できない(DB は開いていない)。phase305・313 の設計はどちらも前向きで読む形(doc:phase305@2026-11-17:43-50、doc:phase313@2026-11-18:24-32)。
- **分類**: B(検証の窓)
- **深刻度**: 小。今の設計は前向きで読むので、今は困らない。過去で別に確かめたくなったときの窓が無い、という制約。
- **お金の経路**: なし
- **影響**: phase305・313 の量の確かめは前向きだけになる(中間は 2027-02〜04 ごろ)。地方 v5 の検証の窓の配り方にも関わる。
- **触るファイル**: 直す物は無い。窓を作るなら、研究方針 14.9 の地方の過去ブロック(取得の前に登録)になり、新しい設計と台帳の行が要る。
- **触ると止まる物**: 取り置きを使うと、v5 の最終の検証が無くなる(eval_order.json:915)。db_window_nar.py の上限を替えると、地方の探索の守りが外れる。過去ブロックは市場ごとに生涯 1 つなので、phase305・313 に使うと v5 などで使えなくなる。
- **別の版で横に作れるか**: 窓は横に作れない(期間は増やせない)。取得の前の過去ブロックなら新しく作れるが、生涯 1 つ。
- **再検証**: なし
- **先に要る物**: P109, P54
- **要る窓**: 取り置き 2026-07〜09(v5 の最終の 1 回)。地方の過去ブロックは未登録(生涯 1 つ)。前向きは 2026-11-18〜。
- **相談待ち**: なし
- **優先**: 低。今の前向きで読む設計で足りる。地方 v5(2027-04)の設計で窓の配り方を決めるときに一緒に扱う。
- **根拠**: scripts/db_window_nar.py:4,18,25-26 code_today; config/eval_order.json:915 code_today; STATUS.md:34; doc:oos_ledger@2026-11-18:198,210,228,232,586,589-591,597-599; reports/research_policy.md:354-357(doc:research_policy@2026-10-30); doc:phase305_nar_venue_shift_design@2026-11-17:30,43-50

## B7 判定・買い目・自動購入・ページ

### P70 仕様(docs/prompt_spec.md)のメイン予想 B と「市場とのズレ」が判定・買い目に入っていない/見送りと券種の決まりが仕様の一部だけ

- **判定**: confirmed
- **今のコードの状態**: 仕様(docs/prompt_spec.md:7-9 目的=発走前オッズに対する価値、211-225 メインは B・優先 1 は「3着内確率と市場の確率のズレ」・3 系統とも自分と市場の確率を並べる、236-248 見送り 7 項目)に対し、実装は: 買い目A は期待値を使わない(recommend.py:4-6、10/02 の決め)。券種は 馬単・馬連・ワイド・複勝・3連複だけで単勝・3連単が無い(recommend.py:185-204)。買い目B(plan_b.py:1-5,15)は 3連単を含むがモデルの確率だけでオッズを使わない。CLI は「B・C: 次段階で実装予定」(cli.py:964)、穴・消しは「未検証」(cli.py:948-951)、確率の表は人気とオッズだけで市場の確率の列が無い(cli.py:975-982)。見送りは 2歳・新馬・情報不足(開催日・ID・頭数<5)・自信スコア<分位の線が見送り、過去走なし ≥50% は「少額」だけ、展開・馬場急変・オッズの妙味は「判定に使えなかった項目」(recommend.py:256-292)。予想2 は馬連・複勝ワイドを止め(betting_rules_v2.json:24-27)、11/14 からの画面の予想2 のタブは判定・買い目を出さない(build_site.py:1049-1050)。地方は券種の閾値が中央のまま(nar_betting_rules.json:22,45)。お金の経路(plan_up_wide・late_drop・ipat_auto・ipat_buy・ipat_period・nar_bet)は判定・買い目A を読まない(grep verdict|skip_|plan_a|decide_skip|recommend 0 件)。前の調べとの違い: 仕様の書き換えは 10/27 に「文書だけ・既存の判定・登録は変えない」と決めた意図した食い違い(direction_hearing_2026-10-27 l.58,66)。
- **分類**: A+C
- **深刻度**: 中(方向の食い違い)。お金: 直接の影響なし(お金の経路は判定を読まない、code_today)。判定の中身: 予想1 は市場の情報の 42%、自信度は「雑音の最大値」で情報ゼロのモデルでも S 0.881(doc:deep_dive_2026-10-28@2026-10-28 l.62-63)。見送りの理由が仕様より狭い分の件数は未測定
- **お金の経路**: 入らない(自動購入・目安の買い・買い目のどれも判定と買い目A を読まない。表示と記録だけ)
- **影響**: 予想1 の判定(買い・少額・見送り)・信頼度 S〜D・「予想1 買い判定」の札(phase279)・成績の by_verdict、買い目A・B(予想1 のタブ・地方の本線の買い目)、地方の判定と phase183 の対象(買い・少額)、CLI の出力
- **直し方の案**: (1) 仕様の側に「判定・買い目A は phase3b のまま(10/27 の決め)」と 1 行足して食い違いを文書で閉じる(凍結に触れない)。(2) 画面の層で市場の確率の列とズレを表示だけで出す(期待値のページ・予想3 に既にある物の延長)。(3) B を主にした判定は 2027-04 の作り直しの中で R4 として設計
- **触るファイル**: src/keiba_ai/recommend.py、src/keiba_ai/plan_b.py、src/keiba_ai/cli.py、config/betting_rules.json・betting_rules_v2.json・nar_betting_rules.json、scripts/build_site.py(画面に出すなら)、docs/prompt_spec.md(仕様を実装に寄せるなら)
- **触ると止まる物**: recommend.py → 凍結 main(reports/model_freeze.json:19)と T3(config/predict_modules.json:81)。plan_b.py → 凍結 display(model_freeze.json:39)と T3(predict_modules.json:69)。cli.py → T3(predict_modules.json:29)・STATUS 4 章の「触ってはいけない物」・回帰の確かめ(model_freeze.json:26)。betting_rules.json → 凍結 main(:8)と v3 の登録(v3_forward_registration.json:26)。betting_rules_v2.json → 凍結 main(:9)。nar_betting_rules.json・build_site.py は固定なし(固定の元の grep 0 件、code_today)
- **別の版で横に作れるか**: できる。前例は plan_b.py(凍結の recommend・probabilities を呼ぶだけで変えない、plan_b.py:3)。ただし plan_b.py 自体は今は凍結 display と T3 に入っているので、予想の経路(cli)に新しいファイルを足すと T3 の基準の作り直しが要る。凍結に触れない形は、画面の層(site_ev・予想3 のように発走前の記録とオッズを読む別の部品)で「B 相当の判定・市場の確率の列」を表示と記録だけで作ること
- **再検証**: 判定・券種を替えるなら: 見送りの線と信頼度の区切り(betting_rules の分位)、成績の by_verdict、「予想1 買い判定」の札の材料、地方の phase183 の対象と比べる相手、v3 の登録。R4(主の買い目の変更)の前向きの成績
- **先に要る物**: P140, P106, P15
- **要る窓**: 判定を変えて確かめるなら回収率の前向きの記録だけ。過去の窓は中央 2021〜2024-03 は何度も読み、2025 は使い切り、取り置き 2026-01〜09 は温存(P109)。phase310 の選ぶ年の取り合い(P100・P101)
- **相談待ち**: 予想2 の人気の補正(phase312)で「推定とオッズのズレ」が小さく見えるので直す前の数字も並べるか(reports/phase312_v2_popularity_fix_design.md:30、門の前に聞く予定)
- **優先**: 待ち: 10/27 に文書だけ変えて判定は変えないと決めてあり、判定を変えるのは主の買い目の変更(R4)で、作り直し(2027-04)と入れ替えの門の読み(P106)の後になるため
- **根拠**: docs/prompt_spec.md:7-9,197-248 code_today / src/keiba_ai/recommend.py:4-6,185-204,245-292 code_today / src/keiba_ai/cli.py:948-951,964,975-982 code_today / src/keiba_ai/plan_b.py:1-5,15 code_today / scripts/build_site.py:1049-1050 code_today / config/betting_rules_v2.json:24-27 code_today / config/nar_betting_rules.json:22,45 code_today / reports/model_freeze.json:8-9,19,39 code_today / config/predict_modules.json:29,69,81 code_today / grep(plan_up_wide・late_drop・ipat_*・nar_bet)verdict 等 0 件 code_today / doc:direction_hearing_2026-10-27@2026-10-27 l.58,66 / doc:deep_dive_2026-10-28@2026-10-28 l.62-63

### P71 中央と地方を合わせた 1 日の上限が無い(ユーザー保留)

- **判定**: confirmed
- **今のコードの状態**: 天井は中央 config/ipat.json:4 day_max 30,000 円、地方 config/nar_bet.json:4 day_max 30,000 円で別々(nar_bet.json:9 の注記に「中央とは別」)。中央は ipat_buy.refuse_reason が全戦略を合わせて日の印の上限で数え(ipat_buy.py:311、spent は intent の行の合計 :145-148)、直前の急落は自分の上限も持つ(late_drop.py:449-452,486-491、config/late_drop.json day_cap 100)。地方の守り guard.check は自分の台帳だけを数え(scripts/nar_bet/guard.py:261-289)、中央の台帳を読まない(nar_bet で ipat の import 0 件)。SPAT4 は戦い方をつながず(spat4.py:25)、選び方が仮(config/spat4_selectors.json:4 provisional true)の間は本番の門が閉じる(spat4.py:355-356)
- **分類**: C
- **深刻度**: 小(今)/中(地方の本番の前)。天井の合計は 60,000 円/日(両 config、code_today)。今の中央の実際の上限は上がり好走 1 日 12 レース 3,600 円(doc:oos_ledger 6 章 l.472)、急落は 100 円(config/late_drop.json)。地方は門が閉じていて買えない
- **お金の経路**: 入る(自動購入の上限)。ただし今は地方の本番の門が閉じている
- **影響**: 自動購入の全体の上限(中央 IPAT と地方 SPAT4・手の地方の投票)
- **直し方の案**: (1) 保留のまま地方の本番の前に聞く。(2) 合算するなら、地方の guard が中央の台帳の live の intent も足して数える(読むだけ)
- **触るファイル**: scripts/nar_bet/guard.py、scripts/ipat_buy.py(refuse_reason)、config/nar_bet.json・config/ipat.json、テスト test_ipat_buy・test_phase212_repo
- **触ると止まる物**: 固定の見張り・凍結・登録には入っていない(固定の元の grep 0 件、code_today)。テストで守りを固定している(doc:components decide「IPAT の守り」)
- **別の版で横に作れるか**: できる。両方の守りが呼ぶ「合算の上限」の小さな部品を横に作り、両方の台帳を読むだけにする。ただし呼ぶ側の 2 つの守りには 1 行ずつ足す必要がある
- **再検証**: 守りのテスト、OPERATIONS_LIVE 10 章の手順、arm の上限の説明
- **要る窓**: 無し(決めの問題)
- **相談待ち**: 中央と地方を合わせた 1 日の上限を持つか(11/14 ユーザー「保留」、STATUS.md:40・memory phase212-notify-bet.md:18)
- **優先**: 待ち: ユーザーが 11/14 に「保留」と答え、地方の自動投票を本番にする前にもう一度聞く決めのため
- **根拠**: config/ipat.json:2-4 code_today / config/nar_bet.json:2-4,9 code_today / scripts/ipat_buy.py:145-148,291-313 code_today / scripts/late_drop.py:432-458,486-491 code_today / scripts/nar_bet/guard.py:261-289 code_today / scripts/nar_bet/spat4.py:25,345-361 code_today / config/spat4_selectors.json:2,4 code_today / doc:STATUS@2026-11-17 l.40 / doc:memory phase212-notify-bet.md@2026-11-14 l.18

### P73 直前の急落(phase242)の説明文が古い(place が STOP を書くとある)

- **判定**: confirmed
- **今のコードの状態**: scripts/late_drop.py:515-516 の注記は「買えたか分からない → place が STOP を書いた。残りは送らない」のまま。place は不明(rc≠0)でも STOP を書かない(ipat_buy.py:381-385、phase243)。scripts 全体で IPAT の STOP を書くコードは 0 件(STOP.*write_text|touch の grep は banei・paddock・archive だけ)。late_drop.py は phase242 の実装 eee15e3(11/08 18:10)の後に一度も変わっておらず、phase243 の 4f64168(11/08 20:11)は tests/test_late_drop.py だけを直した(git log・show --stat)。動きはテスト test_decide_with_real_place_keeps_sending_after_unknown(test_late_drop.py:413-444)が「不明の後も送る」を固定し、手で置いた STOP の後だけ止まる(:404-410)。ipat_auto.py:659 は「旧: STOP を書いた」と直してある
- **分類**: A
- **深刻度**: 小: 文と動きの食い違いだけ。本番で送るのは 1 レース単勝 1 点(config/late_drop.json live.max_points_per_race 1)なので、:515 の break の有無は今の設定では結果を変えない
- **お金の経路**: 入る経路の中の注記だけ(動きは変わらない)
- **影響**: 直前の急落に乗る自動投票(既定 dry)の説明の読み違い
- **直し方の案**: 注記を「手で置いた STOP があれば残りは送らない(不明では止めない、phase243)」に直し、台帳 6 章に 1 行
- **触るファイル**: scripts/late_drop.py(注記 1 行)
- **触ると止まる物**: pin_guard・凍結・登録には入っていない(固定の元の grep 0 件)。印(arm)は config の sha だけを照らす(late_drop.py:447,671)ので止まらない。ただし台帳 6 章の開始の行が scripts/late_drop.py の sha256 3c70e08e… を書いている(oos_ledger.md l.475)ので、直したら台帳に 1 行が要る
- **別の版で横に作れるか**: 要らない(注記だけ)
- **再検証**: 無し。台帳に「注記だけの変更・動きは同じ」の 1 行
- **要る窓**: 無し
- **優先**: 低: 動きに影響がなく、次に late_drop.py を直すときに合わせて直せば足りるため
- **根拠**: scripts/late_drop.py:432-452,486-520 code_today / scripts/ipat_buy.py:381-385 code_today / scripts/ipat_auto.py:659 code_today / grep STOP の書き込み(scripts)IPAT 0 件 code_today / git log -- scripts/late_drop.py(eee15e3 のみ)・git show --stat 4f64168 code_today / tests/test_late_drop.py:396-444 code_today / config/late_drop.json(live) code_today / doc:oos_ledger.md@2026-11-08 l.475 / doc:phase243_ipat_no_stop_on_unknown_design@2026-11-08 l.50

### P74 自動購入は「買えたか分からない」でも止めない(phase243)・取消馬の返り方は未確認

- **判定**: confirmed
- **今のコードの状態**: コードの主張は今日も成り立つ。place は rc≠0 を status unknown にして止めず(ipat_buy.py:381-385)、同じ鍵は 1 日 1 回(:305-306)、不明も intent の額で上限に数える(:145-148,311)。送り手の取り残しも unknown を足すだけ(ipat_auto.py:658-669)。続けて失敗したときの止め(FAIL_LIMIT 2、ipat_auto.py:561,613-631)は手の buy・stat・history だけが使い(note_result の呼び元は :729・:763 だけ、fail_count は :746 だけ)、自動の送り手は見ない(設計どおり、phase243 設計 l.13,30)。取消は計画を書く係が最新の予想1 の scratched_json から除き(plan_up_wide.py:63-76,111-138)、条件を外れた行は drop する(:287-299)が、発走 30 分前の予想より後の取消は拾えない。IPATGO が取消馬の買い目を「断り」と「unknown」のどちらで返すか、「Ver6.00 が要る」の出所は確かめられない(cannot_tell の部分)。既にある実例: 11/08 の手の buy で保存した認証の誤りが rc 1 の unknown になり、買えていなかった(phase241 設計 l.51-52)
- **分類**: C
- **深刻度**: 中(お金が動く)。認証の誤りが続くと自動では計画の行ごとに 1 回ずつログインを試す。回数の上限は計画の行数(1 日 12 レース、流しは 1 レース最大 4 点、plan_up_wide.py:36-37)と、不明も数える日の上限(例: 3,600 円の印なら 36 回)だけ。IPAT の締め出しの回数は未確認(doc:phase243 設計 l.3,30)。取消馬の組が送られる頻度は未測定。上がり好走の BOX の回収率 75.4%(10,373 レース、doc:oos_ledger 6 章 l.472)
- **お金の経路**: 入る(中央の自動購入の全部の経路)
- **影響**: 上がり好走のワイドの自動購入(phase239・267)、直前の急落(既定 dry)、手の buy、期間の印(phase244、期間の中は手で止めるまで止まらない)
- **直し方の案**: (1) 最初の月に台帳の unknown の理由(note・rc)を見る(決めどおり)。(2) 係が送る前の回で取消を見直す(meta・最新の予想の scratched)。(3) 自動にも「続けて N 回 unknown なら止める」を戻す(phase243 の決めの取り直し、ユーザーの決め)
- **触るファイル**: scripts/plan_up_wide.py(送る前の取消の見直し)、scripts/ipat_auto.py(自動の続けての失敗の止めを入れるなら)、scripts/ipat_buy.py
- **触ると止まる物**: pin_guard・凍結・登録には入っていない(固定の元の grep 0 件、code_today)。テストで守りを固定(test_ipat_buy・test_ipat_auto・test_late_drop・test_plan_up_wide)。台帳 6 章の phase239・267 の行は買い方の規則を書いている(l.472・514)ので、買い方を変えるなら台帳に 1 行
- **別の版で横に作れるか**: 一部できる。取消の見直しは係(plan_up_wide)の側に足せば守り(ipat_buy)は変えない。続けての失敗の止めは送り手か守りに入れるしかなく、phase243 の決め(全部なくす)を変えることになる
- **再検証**: plan_up_wide report の分母(受け付けた額)と返還の数え、ipat_buy check の results_live の unknown、auto_<日>.json の today
- **要る窓**: 前向きの記録だけ(ユーザーが arm した本番の日の台帳)
- **相談待ち**: 最初の月に台帳の unknown を見て、出るなら送り手の前に係が止める形を考える(doc:phase239 設計 l.49、memory phase239-up-wide-plan.md:21)
- **優先**: 中: 最初の本番の月に台帳の unknown を見る決めがあり、コードの直しはその結果とユーザーの決め(phase243 の取り直し)しだいのため
- **根拠**: scripts/ipat_buy.py:145-163,291-313,330-388 code_today / scripts/ipat_auto.py:12,372-457,561,613-631,658-669,690-731,746,763 code_today / scripts/plan_up_wide.py:36-37,63-138,219-252,287-299 code_today / doc:phase243_ipat_no_stop_on_unknown_design@2026-11-08 l.3,13,30 / doc:phase241_ipat_saved_cred_design@2026-11-08 l.51-52 / doc:phase239_up_wide_plan_design@2026-11-08 l.15,49 / doc:memory phase186-ipat-buy.md@2026-11-08 l.21,23 / doc:oos_ledger.md l.472

### P75 自動購入の計画(plan_up_wide)が画面の札の部品(site_fade)を直に読む

- **判定**: confirmed
- **今のコードの状態**: plan_up_wide.py:27 が site_fade を import し、札「上がり好走」の馬番を site_fade.up_good・l3f_rank_map で選び(:163-172)、前走の探し方にも site_fade.p109.fin_band を使う(:155)。規則の本体は研究の道具 phase109_prev_decompose.py(UP_TOP=3 :37、fin_band :50、l3f_ranks :60)で、site_fade.py:81-119 はそれを呼ぶだけ。site_fade の import は phase109・114・116・141 を読み(site_fade.py:20-23)、その先で horse_aptitude・market_lore_check・nar_bias_check・phase83/86/87/88/97/110/111・track_bias_check・h003_content_check など十数本の研究の道具を読み込む(各ファイルの import 行)。site_fade.py も phase109 も pin_guard の一覧(pin_guard.py:184-230)と固定の元(registration・fixed・rebase・model_freeze・predict_modules)に無い(grep 0 件)。前の調べとの違い: テストはある。test_site_fade.py:110-114 が規則の値(1着・上がり3位 → True、2着・4位 → False など)を、test_plan_up_wide.py:99-102 が同じ関数であることを、test_market_d.py:275 が別の写し market_d.up_good と同じ答えを確かめる。台帳 6 章の phase239 の行は規則を `site_fade.up_good` で定義している(oos_ledger.md l.472、sha は書いていない)
- **分類**: A+C
- **深刻度**: 中(変えたときにだけ起きるが、お金に届く)。数の目安: 11/08 の dry で 36 レース中 3 レースが条件に入る(9 点)、11/07 は 6 レース(18 点)(doc:phase239 設計 l.57)。1 点 100 円・1 日 12 レースまで(3,600 円)、BOX の回収率 75.4%(doc:oos_ledger l.472)。規則の値の変更はテストで落ちるが、テストは走らせたときだけ効き、コミットは止めない。研究の道具の import が壊れると係は計画を書けず買わない(安全側)
- **お金の経路**: 入る(上がり好走のワイドの自動購入で買う組を決める)
- **影響**: 上がり好走のワイドの自動購入の買う組(up_wide3・up_axis)、phase239・267 の台帳の数え、画面の札「上がり好走」、市場土台 D の材料(market_d_model.json:58 が site_fade.up_good を出典にしている)
- **直し方の案**: (1) お金の側に規則の写し(例 market_d と同じ形)を置き、同じ答えのテストで画面と照らす。(2) site_fade.py と phase109_prev_decompose.py を固定の見張りに足す(画面の札の直しも止まるので重い)。(3) 今のまま、テストで規則の値を守る
- **触るファイル**: scripts/plan_up_wide.py、scripts/site_fade.py、scripts/phase109_prev_decompose.py(規則の本体)、テスト test_plan_up_wide・test_site_fade
- **触ると止まる物**: 止まる物は無い(pin_guard・凍結・T3・v3・K1・登録のどれにも無い、grep 0 件)。台帳 6 章 l.472 が規則を site_fade.up_good で定義しているので、規則の意味を変えるなら台帳に 1 行が要る。phase233 の登録は site_unwon.py などを固定するが site_fade は入っていない(reports/phase233_logs/registration.json)
- **別の版で横に作れるか**: できる。前例は market_d.py:254(site_fade.up_good と同じ規則の写し)と test_market_d.py:275(同じ答えのテスト)。お金の側に規則を写した小さな部品を置き、plan_up_wide はそれだけを import すれば、画面の部品と研究の道具を直しても買い目は替わらず、研究の道具の import の失敗にも巻き込まれない
- **再検証**: 同じ答えのテスト(画面の札と自動購入の馬番)、phase239・267 の report の数えが途中で切れないこと
- **要る窓**: 無し(コードのつながりの問題)
- **優先**: 中: お金に届くのに固定が無い一方、直しは止まる物が無く小さく(写しとテスト 1 本)、規則の意味を変えないので台帳の数えも続くため
- **根拠**: scripts/plan_up_wide.py:1-40,141-195,219-252 code_today / scripts/site_fade.py:1-30,81-119 code_today / scripts/phase109_prev_decompose.py:22-37,50,60 code_today / scripts/phase116_payout_explore.py:28-42・phase141_buried_three.py:30-40・phase114_nar_transfer.py:25-30 code_today / scripts/pin_guard.py:184-230 code_today / 固定の元の grep(site_fade・plan_up_wide・phase109_prev 等 0 件、recommend.py は model_freeze で当たる)code_today / tests/test_site_fade.py:110-114・tests/test_plan_up_wide.py:99-102・tests/test_market_d.py:275・src/keiba_ai/market_d.py:254-255 code_today / doc:oos_ledger.md@2026-11-08 l.472 / doc:phase239_up_wide_plan_design@2026-11-08 l.3,11,57

### P77 3着内を直接の目的にした学習が無く、勝率から 3着内への変換に頼る

- **判定**: partly
- **今のコードの状態**: 印・判定・買い目を決める 3 モデルについては成り立つ。予想1 は勝率から一般化 Harville で 3着内を作り λ2=λ3=1(cli.py:398、probabilities.py:4-7,56)。予想2 は λ2 0.857・λ3 0.720(model_v2.json:676-680 の calibration を cli.py:410-411 が読む)。地方は地方のモデルの λ で組を作り、3着内は補正と表示の g を重ねる(nar_display.py:5,50,144,175-176)。3着内の 0/1 を直接の目的にした学習はこの 3 つに無い。ただし予想3 は 3着内の 2 値を直接学ぶ(yosou3_model.py:3,46、表示だけ・11/21 から)、市場土台 D も 3着内の 0/1 を目的にする(yosou3_model.py:3 が market_d.market_cols を使う)ので「一度も無い」は言い過ぎ。地方の直接学ぶモデル(phase140)は上積みを確認できず止めた。中央の作り直し phase310(設計 v0.3、未実装)は 3着内の 2 値で作る案(phase310 設計 l.46)。前の調べの impact の「目安の買い 複勝」は外れ: site_gauge_buy.pick は人気・根拠の数・馬番だけを読み確率を読まない(site_gauge_buy.py:36-51)
- **分類**: B+C
- **深刻度**: 中。予想2 の 3着内の 実際÷見込み 1 番人気 1.19・2〜3 番 1.18・4〜7 番 1.03・8 番以下 0.64、◎ 0.96(doc:phase312_v2_popularity_fix_design@2026-11-18 l.8)。市場の q に λ=1 を当てると 1 番人気の 3着内を 9.4pt 高く見るが、予想1 自身の 3着内は楽観ではない(doc:deep_dive_2026-10-28@2026-10-28 l.63)。地方の直接学ぶ形は今回のデータからは上積みを確認できない(doc:phase140_history l.17)
- **お金の経路**: 判定(予想1 買い判定の札・見送り)に入る。自動購入には入らない(上がり好走の ◎ は勝率の最大、plan_up_wide.py:104-107)
- **影響**: 3着内率の表示(予想1・予想2・地方)、◎ の選び方(3着内の順)、自信スコア(複勝の的中確率の最大、recommend.py:218-222)→ 見送りと信頼度 →「予想1 買い判定」の札、買い目A の複勝の軸、地方の判定と phase183
- **直し方の案**: (1) phase310 で 3着内の 2 値の版を横に作り前向きに記録(設計 v0.3)。(2) 予想2 の画面の数字は phase312 で λ を当て直す(表示だけ)。(3) 予想1 の λ=1 は凍結のまま(研究方針どおり)
- **触るファイル**: src/keiba_ai/probabilities.py、src/keiba_ai/cli.py、config/model_v2.json・calibration.json・betting_rules*.json、地方は config/nar_model.json・nar_top3_display.json・src/keiba_ai/nar_display.py。別の版なら phase310 の新しいファイル
- **触ると止まる物**: probabilities.py → 凍結 main(model_freeze.json:18)・T3(predict_modules.json:73)・v3 の登録(v3_forward_registration.json:20)・K1(h106_registration.json:27・h106_rebase_1.json:34)。model_v2.json・calibration.json・betting_rules*.json → 凍結 main(model_freeze.json:8-11)。cli.py → T3。nar_display.py・地方の config は固定の外(grep 0 件)
- **別の版で横に作れるか**: できる。phase310(凍結のまま横で作る中央の作り直し、3着内の 2 値)と予想3 が前例。今の予想の 3着内の作り方は変えずに、横の版を前向きに記録して比べる
- **再検証**: 作り替えるなら λ・τ、見送りの線と信頼度の区切り、phase312 の a・b・λ2'・λ3'、表示の補正 g、phase183 の比べる相手、3着内率の記録
- **先に要る物**: P140, P106, P100, P101
- **要る窓**: phase310 の学ぶ・選ぶ年(中央 2021〜2024、または 2025)。2024-01〜03 は phase312 の門と取り合う(P100)、2025 は予想3 と同じ年(P101)、取り置き 2026-01〜09 は温存(P109)
- **相談待ち**: phase310 の期間を案 a(学ぶ 2021〜23・選ぶ 2024)と案 b(2025 も使う)のどちらにするか(pending_questions、doc:phase310 設計)
- **優先**: 待ち: 印・判定に入れるのは本命の入れ替え(R4)で、phase310 の期間の決め(案 a・b)と 2027-04 の作り直しの後になるため
- **根拠**: src/keiba_ai/cli.py:398-411,463 code_today / src/keiba_ai/probabilities.py:4-7,56,128-149 code_today / config/model_v2.json:201-212,676-680 code_today / src/keiba_ai/nar_display.py:5,50,136-144,175-176 code_today / scripts/yosou3_model.py:3,46,163 code_today / scripts/site_gauge_buy.py:36-51 code_today / src/keiba_ai/recommend.py:218-222 code_today / reports/model_freeze.json:18 code_today / config/predict_modules.json:73 code_today / reports/v3_forward_registration.json:20 code_today / reports/h106_registration.json:27 code_today / doc:audit_2026-10-27@2026-10-27 l.25(E5) / doc:deep_dive_2026-10-28@2026-10-28 l.63 / doc:phase140_history l.17 / doc:phase310_central_rebuild_design@2026-11-18 l.46 / doc:phase312_v2_popularity_fix_design@2026-11-18 l.8,14,70

### P80 発走の後に作り直すページの作り方(どの時点の値を出すか)がそろっていない

- **判定**: confirmed
- **今のコードの状態**: 発走の後に作り直すページで、部品ごとに出す値の時点が違う。記録から作る: 目安の買い(site_gauge_buy.shown、now ≥ 発走なら last_record の発走前の最後の行、site_gauge_buy.py:85-103)と「3 つの見方がそろう」札(site_three_views.after_post → recorded、site_three_views.py:566-590)。毎回計算し直す: 目安 2 つと人気順・外す候補(build_site.py:818 → site_race.central_gauge → site_gauge.central、発走の後の分かれが無い site_gauge.py:184-190、表示は row['gauge'] をそのまま site_race.py:710-726)、予想3(site_yosou3.compute、site_race.py:555-572。モデルは列の並びだけ照らし sha は記録に書くだけ site_yosou3.py:58-76,425)、‼超危険馬(site_super_danger.central、発走の後の分かれなし :86-100)、1時間の札(site_hour_move.central、:77-100)。目安の記録は発走前だけ書く(site_gauge.py:284-319)ので、10 分前の値を使う 1時間の札が記録の最後の行に入るかは発走前の最後の作り直しの時刻しだい。目安の買いは古い記録に今の config の決まりを当て直す(pick(… cfg)、site_gauge_buy.py:36-63)ので、gauge_buy.json を替えると終わったレースの札も替わる
- **分類**: C+A
- **深刻度**: 小(表示だけ)。食い違うレースの割合は未測定
- **お金の経路**: 入らない(目安の買いも表示だけ、自動購入と通知は読まない site_gauge_buy.py:7)
- **影響**: 発走の後のレース詳細と一覧のカード(予想2 のタブの目安・目安の買い・外す候補・予想3・‼超危険馬・3 つの見方)。記録(data/central_gauge・three_views・yosou3・super_danger)は発走前だけなので影響しない
- **直し方の案**: (1) 発走の後は目安・外す候補・予想3・‼超危険馬も発走前の最後の記録から作る。(2) 目安の買いの記録に決まりの版(config の sha)を入れ、発走の後はその版で作る。(3) 今のままで設計書に「発走の後は部品で時点が違う」と書く
- **触るファイル**: scripts/site_race.py、scripts/site_gauge.py、scripts/site_yosou3.py、scripts/site_super_danger.py、scripts/site_gauge_buy.py、scripts/build_site.py
- **触ると止まる物**: 止まる物は無い(site_*.py・build_site.py は pin_guard・凍結・T3・登録に無い、grep 0 件)。3 つの見方は本番で config の model_sha256 と fn_sha を照らすので、その係数と関数を替えると札が出なくなる。台帳 6 章の各行(phase266・268・279・293)の記録の決めは発走前の記録の側なので変わらない
- **別の版で横に作れるか**: できる。発走の後だけ記録の行から作る表示の関数を横に足し、発走前の計算と記録には触らない
- **再検証**: 無し(表示だけ)。11/21 の朝と夜の確かめで発走の後のページを見る
- **先に要る物**: P13
- **要る窓**: 無し(表示)
- **優先**: 低: 表示だけで記録とお金に届かず、11/21 に初めて動く部品の出方を見てからでも遅くないため
- **根拠**: scripts/site_gauge_buy.py:1-8,36-103 code_today / scripts/site_three_views.py:565-590 code_today / scripts/site_yosou3.py:58-76,355-395,425,446 code_today / scripts/site_race.py:534-572,710-765 code_today / scripts/site_gauge.py:184-190,284-319 code_today / scripts/site_super_danger.py:86-100,157-169 code_today / scripts/site_hour_move.py:1-9,77-100 code_today / scripts/build_site.py:806-823 code_today / doc:phase279_central_gauge_buy_design l.17

### P82 期待値・的中率のページの係数は、版を分けずに溜まった記録で毎回当て直す

- **判定**: confirmed
- **今のコードの状態**: 作り直しのたびに、的中率・期待値のページの帯の係数を全部の記録から当て直す。中央は結果の出たレースの「表示した発走前の予想」(予想1 の記録)を全期間足し(site_ev.jra_records、site_ev.py:406-421)、地方は site_nar.ev_material が post_hoc でない発走前の予想 × 正式の結果を足す(site_nar.py:1394-1429。数字は r['horses'] = 表示の補正と経験則の後)。係数 = 実際 ÷ 見込みの平均(頭数 ≥ min_n のとき、site_ev.py:135-142)を今日の見込みに掛ける(:153-175)。版・期間・モデルの sha で分ける所は無い(build_site.py:660-681 も全行を渡す)。phase311 の影響の一覧も「版を分けずに足す」と書いている
- **分類**: C
- **深刻度**: 小(表示だけ)。上流を直した後に新旧が混ざる量は未測定(今は予想1 が凍結のままなので中央は混ざっていない)
- **お金の経路**: 入らない
- **影響**: hit.html・ev.html(中央と地方の帯の係数・今日の期待値・過去の答え合わせ)
- **直し方の案**: (1) 記録に版の印を入れる(P13)→ 係数を版ごとに。(2) 上流を替えた日を config に書き、その日から係数を当て直す。(3) 今のまま
- **触るファイル**: scripts/site_ev.py、scripts/build_site.py、scripts/site_nar.py、config/ev_bands.json
- **触ると止まる物**: 止まる物は無い(どれも固定の外、grep 0 件)
- **別の版で横に作れるか**: できる。記録に版の印があれば、係数を版ごと(または切り替えの日から)に分けて当てる関数を横に足す。版の印が無い今は日付の切り替えで分けるしかない
- **再検証**: 無し(表示だけ)。予想1 を直す(phase311 A-2)・地方の表示の補正 g や経験則を替えるときに、係数を切り替えの日で分けるかを決める
- **先に要る物**: P13
- **要る窓**: 前向きの記録だけ
- **相談待ち**: phase311 の Q1(予想1 の取消・中止の扱いを A-3・A-J・A-1・A-2 のどれにするか)の答え待ち。A-2 なら新旧が混ざる
- **優先**: 低: 表示だけで、今は中央の上流が凍結のままのため。予想1 の直し(phase311 A-2)か地方の g の当て直しが決まったら中に上がる
- **根拠**: scripts/build_site.py:660-681 code_today / scripts/site_ev.py:1-11,116-175,406-421 code_today / scripts/site_nar.py:1394-1429 code_today / doc:phase311_central_output_fix_design@2026-11-18 l.81

## B8 固定・凍結・台帳の守り

### P90 台帳の開始の印の文字が説明の行に既にあり、7 つの固定の道具と v3 の受け入れの守りが部分一致で素通りする

- **判定**: confirmed
- **今のコードの状態**: 台帳は 603 行。7 つの印は、どれも手順や予約を説明する文の中に 1 回ずつ出ている(97 行 H113、158 行 phase107、291 行 v3 段2、336 行 H003・H009b、352 行 K1、465 行 phase233)。v3 の受け入れの印「phase104 指紋の不一致の受け入れ」も、159 行の登録のやり直しの説明に 1 回ある。道具はどれも「印の文字が台帳の全文に入っているか」だけを見る(forward_guard.py:133-134,164、k1_forward.py:498、h113_forward.py:597、phase233_unwon_fade.py:405、phase107_evaluate.py:137、v3_forward.py:472,504)。
素通りしない物もある。地方 v4 の印は「phase122 look {k}」に番号を入れて作るので、台帳 240 行の「look k」(文字の k のまま)には当たらない。phase183「phase183 look の開始」と phase210 の印も台帳に 0 回で、守りが効いている。
評価の順番の道具(eval_order.py check --run)は「出現数 > ledger_baseline」で補う。基準の数は 7 つとも 1 で、今の出現数と同じ(eval_order.json:130-131,290-291,317-318,433-434,656-657,682-683,946-947)。ただし 7 つの道具からは呼ばれない。scripts で eval_order を参照するのは build_site・nar_h028_29・signal_join・site_eval_order・site_phases だけ。
v3 の受け入れの印は、評価の順番の表に行が無い(grep 0)。config/eval_order.json と eval_order.py はどの固定にも入っていない。
- **分類**: A
- **深刻度**: 中。予想・判定・お金への直接の影響は無く、数字は未測定。効くのは「1 回だけの判定を開ける前に開始の行を書いた」という順の証拠。v3 段2 の判定が本命の入れ替え(R4、2027-04)に効くので間接の影響はある。
- **お金の経路**: 入らない(間接には、v3 の判定 → 本命の入れ替え R4)
- **影響**: v3 段2(2027-04-01 以降)と指紋の不一致の受け入れ、K1(勘①)の look、H113 の look、phase233 の look(3,000 頭)、H003・H009b の forward(2027-04-16 の後)、phase107 の評価(2027-05-07 以降)
- **直し方の案**: (1) 評価の順番の表に「phase104 指紋の不一致の受け入れ」の行を足す(v3 の --accept-digest の前に check を通す)。
(2) 評価の順番の道具の補いを、出現数ではなく「決まった形の開始の行(日付・印・道具の sha を含む)」に合う行の数にする。
(3) config/eval_order.json を pin_guard の SOURCES に入れ、基準の数の書き換えを見張る。
(4) 道具そのものは直さない(固定に入っているため)。
- **触るファイル**: config/eval_order.json(受け入れの印の行を足す)、scripts/eval_order.py(必要なら need の種類を足す)、scripts/pin_guard.py(eval_order.json を SOURCES に入れる場合)。7 つの道具は触らない。
- **触ると止まる物**: 7 つの道具を直すと、それぞれの判定が止まる。
- k1_forward.py: K1(rebase で戻せるが記録の作り直しが要る)
- h113_forward.py: H113(rebase で戻せる)と phase233(rebase が無く look が止まったまま)
- v3_forward.py: v3(rebase が無い。2027-04 に止まる)
- phase233_unwon_fade.py: phase233(rebase が無い)
- phase107_evaluate.py: phase107 の fixed.json に入っているので、平場の影の毎日の記録が止まる(補わない)
- forward_guard.py: SPECS の元なので、SPECS を変えなければ止まらない
- eval_order.json・eval_order.py: 固定の外なので止まる物は無い(テスト 6 本とページだけ)
- **別の版で横に作れるか**: できる。道具は変えずに外から確かめる(phase271 の決め)。
- 評価の順番の表に、受け入れの印の行を足す。
- 「開始の行に道具・設定の sha が入っている」ことを外の確かめとして足せる。前例は paddock/repro3b.py:314-327(最後の開始の行に sha が入り、その後に無効の行が無いことを確かめる)。
- これからの登録では、印の文字を説明文に書かない(doc:MEMORY ledger-mark-not-in-prose@2026-11-12)。
- **再検証**: 評価の順番のテスト 6 本と、評価の順番のページの作り直し。pin_guard に入れる場合は pin_guard のテストと全体のテスト。
- **先に要る物**: なし
- **これを待つ物**: P106(2027-04 の評価の開け方の前提の守り)。P102 と同じ評価の順番の表を直す。
- **要る窓**: 確かめに窓は要らない(コードと台帳の文字だけ)。守る対象の窓は次のとおり。
- v3 の Forward: 2026-10-31〜2027-03-31
- H003・H009b: 2026-10-17〜2027-04-16
- phase107: 2026-10-31〜2027-03-31
- K1・H113: 2026-10-30〜(最長 2028-04)
- phase233: 2026-11-08〜(期限 2027-12-31)
- **相談待ち**: 無し。11/12 に「道具は直さず phase271 の check で補う」と決まっている(doc:MEMORY ledger-mark-not-in-prose@2026-11-12、eval_order.py:14-16)。
- **優先**: 中。7 つのうち最初の判定は v3 段1 の 2027-04-01(台帳 291)なので、それまでに受け入れの印の行と、出現数で補う弱さ(new_findings 2)を直せばよい。地方 v4 の look(12/28)は今のままで守りが効く。
- **根拠**: oos_ledger.md の各印の出現数を数えた(97x1・158x1・159x1・291x1・336 に 2 つ・352x1・465x1、240 は「look k」) code_today。forward_guard.py:133-134,164 code_today。k1_forward.py:44,498 code_today。h113_forward.py:43,597 code_today。phase233_unwon_fade.py:40,405 code_today。phase107_evaluate.py:27,137 code_today。v3_forward.py:77-78,471-473,503-505 code_today。nar_v4_forward.py:49,360-361 code_today。nar_place_trial.py:38,127 code_today。eval_order.py:14-16,269-273 code_today。eval_order.json の ledger_mark・ledger_baseline の行 code_today。scripts で eval_order を参照する 6 ファイル(grep) code_today。doc:MEMORY ledger-mark-not-in-prose@2026-11-12

### P91 pin_guard は固定の元の json を同じコミットで書き換えれば、ログも承認の印も無しに通す

- **判定**: confirmed
- **今のコードの状態**: staged は、ステージの固定の元の新しい値とステージの中身が合えば、そのまま通す(pin_guard.py:288-293)。問題が 0 件ならログも書かずに 0 を返す(:299-300)。logs/pin_guard.log に残るのは KEIBA_PIN_OK で名指ししたときだけ(:301-316)。
これは設計どおりの動き(phase188 設計 2.3 の (a))で、tests/test_pin_guard.py:83-87 がこの通り方を確かめている。対象は rebase の無い元も含む全部(凍結 main・display、地方 v4、phase183・233・272・273・305、phase242 の表、v3、T3 の predict_modules.json、phase95・96・107 の fixed.json、段 B)。
外から照らす錨があるのは次の 3 つだけ。
- phase193 が v4 の登録の sha を照らす(phase193_v4_look_side.py:78-79)
- phase205 が K1 の登録の sha を照らす(phase205_k1_look_side.py:173-174)
- 95→96→107 の鎖(107 の hashes に phase96 の fixed.json が入る)
phase183 の verify はモジュールだけを見て、台帳の sha とは照らさない(nar_place_trial.py:67-68)。look は登録の sha を出力に書くだけ(:141)。
毎時の check(live_launcher.py:1527-1537)は作業ツリーを新しい値と比べるので、警告は出ない。git の履歴には変更が残る。model_freeze.json の変更を未コミットのまま置くと、T3 の朝の予想は止まる(oddscap/modules.py:112,131-136)。
- **分類**: A
- **深刻度**: 中。予想・判定・お金への数字は未測定。凍結 main(model_v2.json・betting_rules.json など)を固定の元と同じコミットで書き換えると、夜の一括・T3・確認期間の数え直しの決まりがフックの上では見えないまま通る。
- **お金の経路**: 間接に入る。凍結 main の設定・コードを固定の元と一緒に書き換えると、予想2 の ◎(上がり好走のワイドの自動購入)と予想1 の判定が、止まらずに替わる。
- **影響**: 凍結 main・display、v3・地方 v4・phase183・233・272・273・305 の 1 回きりの登録、phase95・96・107 の fixed.json、T3 の基準
- **直し方の案**: (1) (a) で通したときも logs/pin_guard.log に 1 行を残し、「固定の元を同じコミットで書き換えた」と出す。
(2) rebase の無い元(凍結 main・display、v3、v4、phase183・233・272・273・305、T3)は、固定の元を書き換えるコミットでも KEIBA_PIN_OK の名指しを求める。
(3) 台帳に登録の sha を書く決めのある物は、台帳の sha と固定の元の sha を照らす。
- **触るファイル**: scripts/pin_guard.py(staged の (a) の通り方)、tests/test_pin_guard.py
- **触ると止まる物**: pin_guard.py はどの固定にも入っていない(git grep 0)。止まる物は無いが、コミット前のフックと毎時の check で共有しているので、全体のテストが要る。(a) を狭めるときは、K1・H113 の rebase_N を同じコミットに入れる手順(phase188 設計 4 章)を壊さないよう、rebase のある元は今のまま残す。
- **別の版で横に作れるか**: 一部できる。判定は 1 か所なので、別の版を横に作るより、pin_guard.py の中で「rebase のある元かどうか」で分けるのが小さい。(a) で通したときもログに 1 行残すだけなら、今の通り方は変わらない。
- **再検証**: tests/test_pin_guard.py の全部(test_source_updated_in_same_commit_passes の意味が変わる)と全体のテスト。
- **先に要る物**: なし
- **これを待つ物**: P105(A-2 を選べば凍結を書き換える)、P16(凍結の範囲を広げる)
- **要る窓**: 要らない
- **相談待ち**: 無し。phase188 設計 2.3 の (a) は承認済み。狭めるのは設計の変更になり、凍結の守りに触るのでレビューが要る。
- **優先**: 中。phase311 の A-2(凍結を外して予想1 を今すぐ直す。Q1 の答え待ち)や P16 の凍結の範囲の直しで model_freeze.json を書き換える前に、記録が残る形にしておく。
- **根拠**: pin_guard.py:8-9,284-318 code_today。tests/test_pin_guard.py:83-87 code_today。phase193_v4_look_side.py:72-80 code_today。phase205_k1_look_side.py:167-175 code_today。nar_place_trial.py:67-68,123-149 code_today。live_launcher.py:1527-1537 code_today。oddscap/modules.py:112-136 code_today。.githooks/pre-commit code_today。doc:phase188_pin_guard_design@2026-11-03(2.3・4 章)

### P92 凍結を作り直す道具 freeze_models.py が今の model_freeze.json の形を作れず、承認の守りも無い

- **判定**: confirmed
- **今のコードの状態**: freeze_models.py は、display の config_sha256 に config/*.json のうち main の 4 本以外を全部入れる(:41,54)。今の config は 84 本(git ls-files)なので、display は 6 本から 80 本になる。code は plan_b・jockey_adj の 2 本。
scripts_sha256(H006 の track_bias_live.py・track_bias_check.py)と notes は作らない(:53-57)。前の記録は history に移る(:59-62)が、pin_guard の _freeze は最上位の main・display だけを読む(pin_guard.py:95-104)。そのため H006 の 2 本は見張りから外れる。track_bias_check.py には自分のハッシュの確かめが無い(grep 0)ので、H006 の事前登録を守っているのは pin_guard と T3 の未コミットの判定だけ。
守りは「未コミットの変更が無い」だけで(:37-38)、承認・台帳・確認期間の数え直しの確かめは無い。
今の model_freeze.json は frozen_at が 2026-10-04 で、notes と scripts_sha256 は 10/08〜09 に手で書き足した物(a489738・8a31e74)。つまりこの道具では今の形を作れない。
pin_guard の直し方の文は「変えるのは freeze_models.py」と案内している(pin_guard.py:185,187)。T3 の朝の予想は、main・display に載ったファイルに未コミットの変更があると始まらない(oddscap/modules.py:115-136)。display が 80 本になると、config のどれかの未コミットの変更で朝の予想が止まる。今は走らせていない。
- **分類**: A
- **深刻度**: 中(潜在)。道具を走らせたときだけ起きる。H006 の前向きの判定(2026-10-10〜12-28)の事前登録の固定が見張りから外れ、T3 とコミットが config の 80 本で止まるようになる。お金・予想への数字は未測定。
- **お金の経路**: 入らない(走らせたときの止まり方の問題)
- **影響**: 凍結 main・display、H006 の前向きの判定の事前登録、T3 の朝の予想、コミット前のフック
- **直し方の案**: (1) display の scripts_sha256・notes を引き継ぎ、display の config を明示の一覧にする。
(2) 理由・承認の日付・確認期間を数え直すかの引数を必須にし、台帳か設計書に 1 行を求める。
(3) 直す前は、pin_guard の直し方の文から「freeze_models.py」を外し、「手で直す + 承認」に替える。
- **触るファイル**: scripts/freeze_models.py
- **触ると止まる物**: freeze_models.py はどの固定にも入っていないので、直すだけなら止まる物は無い。走らせると model_freeze.json が替わり、凍結 main(夜の一括・確認期間)、display(H006)、T3 の未コミットの判定に効く。
- **別の版で横に作れるか**: できる。今の freeze_models.py は残し、新しい道具(例 freeze_models_v2.py)を横に置く。新しい道具は今の model_freeze.json の形(main・display の config・code・scripts・notes)をそのまま引き継ぎ、指定した区分と理由だけを更新する。pin_guard の直し方の文は新しい道具に向ける。
- **再検証**: 直すだけなら新しい道具のテスト 1 本。走らせたときは weekend_batch.check_freeze、T3 の基準、pin_guard のテスト(test_same_as_weekend_batch_freeze)。
- **先に要る物**: なし
- **これを待つ物**: P105(凍結を外して作り直す)、P16(凍結の範囲の直し)
- **要る窓**: 要らない。守る対象は H006 の Forward(2026-10-10〜12-28)の事前登録。
- **相談待ち**: phase311 の Q1(A-2 を選ぶなら凍結を作り直す)。出典は phase311 設計:57,75 と pending_questions。
- **優先**: 中。phase311 の Q1 で凍結を外す答え(A-2)が出たら、作り直しの前に要る。ほかの答えなら低。
- **根拠**: freeze_models.py:22-24,36-63 code_today。model_freeze.json:1-52 code_today。config/*.json は 84 本(git ls-files) code_today。git log -- reports/model_freeze.json(a489738・8a31e74・26f76b1) code_today。pin_guard.py:95-104,185-188 code_today。track_bias_check.py にハッシュの確かめが無い(grep 0) code_today。oddscap/modules.py:112-136 code_today。weekend_batch.py:55-63 code_today

### P93 pin_guard は Python の版と v3 の「登録に無いモジュール」を見ず、.python-version も無い

- **判定**: confirmed
- **今のコードの状態**: Python の版を比べる道具は 5 本ある。K1(k1_forward.py:354-355)、H113(h113_forward.py:402-403)、地方 v4(nar_v4_forward.py:147-148)、phase233(phase233_unwon_fade.py:169-170)、v3(v3_forward.py:157-165。python・spec・登録に無いモジュールも比べる)。
登録の python はどれも 3.12.10(h106_registration・h106_rebase_1・h113・nar_v4・phase233・v3)。pin_guard は modules と fixed_files しか読まず(pin_guard.py:124-145)、v3 の spec と追加のモジュールも見ない。テストも Python の食い違いを除いて比べている(tests/test_pin_guard.py:131-132,174-176)ので、意図して外した作り。
.python-version は無く、pyproject は requires-python >=3.11(:5)で版を縛らない。rebase が無いのは v4・v3・phase233(grep)。K1・H113 は rebase に Python の版を書いて続けられる(k1_forward.py:487)。今の .venv の Python の版は、読まない決めのため未確認。
- **分類**: A
- **深刻度**: 中(潜在)。.venv の作り直しや uv の更新で Python が替わると、5 本が同時に止まり、毎時の見張りには出ない。地方 v4 の look 1 は 2026-12-28 以降(doc:oos_ledger@240 行)、v3 段1 は 2027-04-01 以降(doc:oos_ledger@291 行)。v4・v3・phase233 は rebase が無いので、止まると設計の変更になる。数字は未測定。
- **お金の経路**: 入らない
- **影響**: K1(勘①)・H113・地方 v4・v3・phase233 の counts・look・run
- **直し方の案**: (1) pin_guard に Python の版の Source を足す(K1・H113 は最後の rebase の python、v4・v3・phase233 は登録の python)。
(2) v3 の「登録に無いモジュール」と spec は v3_forward の verify に任せ、毎時の check から v3_forward.verify を呼ぶ形も考えられる(DB は開かない部分だけ)。
(3) .python-version を置いて uv の選び方を固める。
- **触るファイル**: scripts/pin_guard.py(登録・rebase の python キーを platform.python_version() と比べる Source を足す。フックと毎時の check は .venv の Python で動く)、tests/test_pin_guard.py。リポジトリ直下に .python-version を置く案もある。
- **触ると止まる物**: pin_guard.py は固定の外。pyproject.toml の requires-python を絞ると uv.lock が変わり、K1・H113・地方 v4・v3 の fixed_files(uv.lock)が合わなくなるので触らない。.python-version は uv.lock を変えないが、uv が使う Python の選び方が変わるので、作る前に確かめる。
- **別の版で横に作れるか**: できる。pin_guard に「Python の版」の Source を 1 つ足す形で、今の Source は変えない。
- **再検証**: pin_guard のテスト(_no_python の除外を外すかどうか)と全体のテスト。
- **先に要る物**: なし
- **これを待つ物**: なし
- **要る窓**: 要らない
- **相談待ち**: 無し
- **優先**: 中。12/28 の地方 v4 の look 1 の前に、Python が替わったら毎時の警告に出る形にしておく。.venv を作り直す予定は文書に無い。
- **根拠**: pin_guard.py:124-145 code_today。tests/test_pin_guard.py:131-132,169-176 code_today。k1_forward.py:345-357,487 code_today。h113_forward.py:395-404 code_today。nar_v4_forward.py:144-149 code_today。phase233_unwon_fade.py:165-171 code_today。v3_forward.py:148-166 code_today。登録の "python": "3.12.10"(git grep) code_today。pyproject.toml:5 code_today。.python-version が無い(Test-Path) code_today

### P94 phase233 は rebase が無いのに、画面の札の部品と他の登録の道具を固定している

- **判定**: confirmed
- **今のコードの状態**: phase233 の登録には 7 本が固定されている(registration.json:6-14)。site_unwon.py(画面の札の部品)、phase233_unwon_fade.py、phase214_sale_price.py、h014_training_explore.py、training/jvdata.py、h113_forward.py、config/unwon_fade.json。
look は verify が外れると「rebase の仕組みは無い。設計の変更として相談」で止まる(:398-402)。
共有している所は次のとおり。
- 予想3: yosou3_features.py:30-31(h014_training_explore・phase214_sale_price)、site_yosou3.py:143-144(h014_training_explore・jvdata)、yosou3.py:41-42 の依存の一覧、yosou3_check.py:83
- training/jvdata.py: 坂路で11秒台の札(site_slope_fast.py:25)、調教が坂路だけ・ウッドだけの札(site_train_kind.py:26)、H014-T6 の固定するファイルの一覧(h014_t6_forward.py:41)
- h113_forward.py: H113 の登録(rebase あり)
今日はどれも登録の値と一致している(sha と最後のコミット ea90868 など)。記録(data/unwon_fade)は verify と関係なく書かれ、記録に入るのは config の sha だけ(site_unwon.py:100,282,326)。そのためコードを直しても記録は続き、look だけが止まる。
- **分類**: A
- **深刻度**: 中(潜在)。3,000 頭(登録の n_target)、期限 2027-12-31、look の見込み 2027-07(doc:MEMORY phase233-unwon-fade-tag)の記録を、判定できない状態にしうる。きっかけは画面の言葉の直し、予想3(11/21 から本番)の直し、H113 の道具の直し、調教の札の直しのどれでもよい。お金への数字は未測定。
- **お金の経路**: 入らない(札は表示だけ、判定は記述)
- **影響**: phase233(来にくい人気薄の札の前向きの確かめ)、予想3、H113、坂路で11秒台の札、調教が坂路だけの札
- **直し方の案**: (1) 共有の部品は直さず、写した新しいファイルで直す(予想3・調教の札の側)。
(2) どうしても直すなら、ユーザーの承認と台帳の行を置いて登録を作り直す(設計の変更)。
(3) 記録にコードの sha も入れる直しは site_unwon.py に触ることになるので、しない。
- **触るファイル**: 直す側は、共有の部品を新しい名前で写したファイルを作り、予想3・調教の札はそちらを読むようにする。phase233 に rebase を足すなら、固定に入っている scripts/phase233_unwon_fade.py を変えることになる。
- **触ると止まる物**: 7 本のどれに触っても phase233 の look が止まり、戻せない。h113_forward.py は H113 も止まる(rebase で戻せる)。phase214_sale_price.py・h014_training_explore.py は予想3 の依存の一覧(yosou3.py:41-42、1 回だけの run の照合)にも入っている。
- **別の版で横に作れるか**: できる。db_window_nar.py と同じ「写しを別の名前で置く」形。予想3・調教の札に直しが要るときは、共有の部品を写した新しいファイルを読む。phase233 の登録・道具は変えない。
- **再検証**: 写しに替えた側だけ(予想3 なら 1 回だけの run の照合と記録の版、札なら記録の版)。phase233 は何もしない。
- **先に要る物**: なし
- **これを待つ物**: P41(予想3 の依存のファイルの sha を照らす直し)
- **要る窓**: phase233 の前向き 2026-11-08〜(3,000 頭、期限 2027-12-31)
- **相談待ち**: 無し
- **優先**: 中。11/21 から予想3 が本番で動き、出方を見て直す見込みが高い。直す前に「共有の部品は写して直す」と決めておく。
- **根拠**: phase233_unwon_fade.py:28-43,398-406 code_today。reports/phase233_logs/registration.json:5-14 code_today。7 本の今の sha と最後のコミット code_today。site_yosou3.py:143-144 code_today。yosou3_features.py:30-31 code_today。yosou3.py:41-42 code_today。yosou3_check.py:83 code_today。site_slope_fast.py:25 code_today。site_train_kind.py:26 code_today。h014_t6_forward.py:41-44 code_today。site_unwon.py:10,100,282,309-329 code_today。doc:MEMORY phase233-unwon-fade-tag

### P95 平場の影(phase107)の固定に設計書の .md が入り、文書の追記で毎日の記録が書かれなくなる

- **判定**: partly
- **今のコードの状態**: phase107 の fixed.json の hashes は 5 本(shadow_special.py、phase107_evaluate.py、reports/phase107_shadow_special_design.md、graded_special.py、reports/phase96_logs/fixed.json)。shadow_special.fixed_ok はこの 5 本だけを改行を LF にそろえて比べる(:26-35)。合わなければ record_row は何も言わずに False を返し(:93-96)、呼ぶ側も例外にならない(site_race.py:285-289)。今日の 5 本は、LF の sha を計算してどれも一致した。
前の記述の訂正が 2 点ある。
① phase96 の計画書(reports/phase96_graded_special_plan.md)は phase96 の fixed.json の中の hashes にあり、影の記録の fixed_ok は phase96 の fixed.json のバイトしか見ない。計画書を直しても平場の影の記録は止まらない(止まるのは phase96 の評価とコミット、出るのは毎時の警告)。
② 10/31〜11/03 の 0 件の原因はコードの変更(graded_special.py の note ex、phase188 設計 1 章)で、文書の追記ではない。「固定のファイルを直すと黙って止まる」という型は同じだが、.md の経路はまだ起きていない。
見張りは、毎時の pin_guard の check(live_launcher.py:1527-1537)と、12〜21 時の「影の記録が 0 件」の警告(:1554)。コミットはフックが止める。
- **分類**: A
- **深刻度**: 小〜中。欠けは補わない決め(phase188 設計 2.1)。前の欠けは 10/31〜11/03 の 4 日分(doc:phase188_pin_guard_design@2026-11-03 の 5・64 行)。お金・予想への影響は無い。
- **お金の経路**: 入らない
- **影響**: phase107(H076)平場の影の毎日の記録と、2027-05-07 以降の評価
- **直し方の案**: (1) 固定に入っている .md は直さない決めを STATUS か CLAUDE の決めに 1 行置く。
(2) 毎時の警告に、固定に入っている .md の作業ツリーの変更を先に出す(pin_guard は既にパスを出している)。
(3) fixed.json から .md を外すのは登録の変更なので、勧めない。
- **触るファイル**: 運用で守る。reports/phase107_shadow_special_design.md と phase95・96 の計画書は作業ツリーで編集せず、今の状態は reports/phase107_history.md などの別のファイルに書く。固定から外すなら reports/phase107_logs/fixed.json を直すことになる。
- **触ると止まる物**: 設計書の .md を 1 バイトでも直すと、その時点から平場の影の毎日の記録が止まる(補わない)。fixed.json を直すと台帳 158 行の sha(e94c2ce8…)と食い違い、登録の変更(ユーザーの承認と台帳の行)になる。
- **別の版で横に作れるか**: できる(運用だけ)。設計書は凍った物として扱い、状態は history のファイルに書く。コードの変更は要らない。
- **再検証**: 運用だけなら無し。fixed.json を変えるなら、phase107 の評価の前提と pin_guard。
- **先に要る物**: なし
- **これを待つ物**: P132(文書の掃除で、固定に入っている .md に触れない)
- **要る窓**: phase107 の Forward 2026-10-31〜2027-03-31、評価は 2027-05-07 以降
- **相談待ち**: 無し
- **優先**: 中。P132 の「設計書の古い行の掃除」で触りやすいので、その前に「固定に入っている .md の一覧」(phase107 設計書、phase95・96 の計画書、phase163 設計書)を 1 行どこかに置く。
- **根拠**: reports/phase107_logs/fixed.json の hashes 5 本 code_today。5 本の LF の sha を計算して一致 code_today。shadow_special.py:26-35,93-96 code_today。site_race.py:285-289 code_today。graded_special.py:120-121 code_today。reports/phase96_logs/fixed.json の hashes code_today。live_launcher.py:1527-1537,1554 code_today。固定の .md は 4 本だけ(phase107・phase163・phase96・phase95、grep) code_today。doc:phase188_pin_guard_design@2026-11-03(1 章・2.1・64 行)

### P96 phase312 の門は当てはめの出力と道具を照らさない/H014-T6 には読み方が無い

- **判定**: confirmed
- **今のコードの状態**: phase312 の門(gate)が確かめるのは、--after-review の有無、gate.json がまだ無いこと、fit.json の「5 マスが線の中」の 3 つだけで、そのうえで fit.json の係数を読む(phase312_v2_popfix.py:328-337)。fit.json に書いた「道具の sha256」「model_v2.json の sha256」(:321)と今を照らさない。gate.json には自分の道具の sha を書くだけ(:350)。
その道具の sha は phase312_v2_popfix.py 自身だけを指す。市場の見込み q を作る部品(予想3 本体の yosou3_features、固定の外)、jvodds/db、phase286_going(凍結の予想2 の取り出し)、probabilities は記録にも入らない(:73-126,129-134)。
台帳 602 行は「門は Fable の再レビューの後に別の開始の行」と書いているが、gate() は台帳の印を見ない。
fit.json は git の管理下にあるが、名前に fixed・registration を含まないので pin_guard の自動の集め方の外(pin_guard.py:237-239)。
今日の道具の sha は c7e303d7…、model_v2.json は 60678632… で、fit.json と同じ(今はずれていない)。
H014-T6 の側: config/h014_t6_fixed.json は無く、台帳に「*_sha256=」の印は 0 件。pin_guard の既知の印の表は空(pin_guard.py:240-251)。登録すれば「未知の固定」として止まるが、読む Source が無い(tests/test_pin_guard.py:116-119 は止まることだけを確かめる)。
- **分類**: A
- **深刻度**: 小。門はまだ開けておらず、画面にも出ていない。11/21 以降に予想3 のために yosou3_features.py を直すと、門の q が当てはめの時と別の作りになり、そのことが記録にも残らない。数字は未測定。
- **お金の経路**: 入らない(変わるのは画面の予想2 の数字だけ。◎ は直す前の順のまま、phase312_v2_popfix.py:8)
- **影響**: 予想2(v2)の人気の補正(phase312)の門と、その後の画面の数字。H014-T6(未登録)。
- **直し方の案**: (1) 外の守り: fit.json と今の sha(道具・model_v2.json・yosou3_features・jvodds/db・phase286_going)を照らし、台帳の門の開始の行を確かめてから gate を呼ぶ。
(2) 当てはめの時の部品の sha は fit.json に無いので、git の 700032a の版との比べで代える。
(3) H014-T6 は登録のときに既知の印の表と Source を足す。
- **触るファイル**: 新しい守りの道具を横に置く(例 scripts/phase312_gate_guard.py。forward_guard と同じく外から包む形)。この道具が、fit.json の道具の sha、model_v2.json の sha、q を作る部品の sha、台帳の門の開始の行を確かめてから gate を呼ぶ。H014-T6 は登録のときに pin_guard.py の既知の印の表と Source を足す。
- **触ると止まる物**: phase312_v2_popfix.py と fit.json はどの固定にも入っていない。ただし phase312_v2_popfix.py に確かめを直接足すと、自分の sha が fit.json の「道具の sha256」と変わり、当てはめの時と同じ道具で門を開けた証拠が無くなる。
- **別の版で横に作れるか**: できる。外の守りの道具を横に置き、元の道具と fit.json は変えない。
- **再検証**: 守りを置いた後に、門を 1 回(2024-01-01〜03-29)。
- **先に要る物**: P29(phase297 の割り引きと係数がつながる)、P26
- **これを待つ物**: P21(phase312 を出すか)、P100(同じ 2024-01〜03 の窓)
- **要る窓**: 門の窓 2024-01-01〜2024-03-29(1 回だけ、まだ読んでいない)。P100 で phase310 案 a と取り合う。
- **相談待ち**: phase312 の門に進めてよいか(Fable の再レビューの後)。出典は STATUS.md:45、phase312 設計:3,48、pending_questions。
- **優先**: 中。門は Fable の再レビュー(11/19 07:00 以降)の後に開ける予定なので、それまでに外の守りを置くのが安い。H014-T6 の側は未登録なので低。
- **根拠**: phase312_v2_popfix.py:12-14,69-70,73-134,301-354 code_today。reports/phase312_logs/fit.json の道具の sha256・model_v2.json の sha256 と今の sha が一致 code_today。git log(700032a・e61903e) code_today。pin_guard.py:237-251 code_today。h014_t6_forward.py:8-10,34,74-89 code_today。config/h014_t6_fixed.json が無い code_today。台帳の _sha256= は 0 件 code_today。tests/test_pin_guard.py:116-119 code_today。doc:oos_ledger@2026-11-18 の 602 行(「門は Fable の再レビューの後に別の開始の行」)

### P104 中央の共通の読み込み(db_window.py)に期間の上限の守りが無い

- **判定**: confirmed
- **今のコードの状態**: db_window.load_window が確かめるのは、期間の形と start <= end(:39-46)、写した行が指定の期間の中か(:98-108)まで。end の上限は無い(:78-95)。地方の db_window_nar は 2026-06-30 より後で止まる(:18,25-26)。
db_window.py は次の固定に入っている。
- H003・H009b(forward_guard.py:46、LF)
- 段 B(stage_b_fixed.json:686)
- K1(h106_registration.json:7・h106_rebase_1.json:14、生のバイト)
- H014-T6 の固定するファイルの一覧(h014_t6_forward.py:43)
前向きの道具は同じ関数で Forward の期間を読む(h003_forward.py:88,173、h113_forward.py:203,333)。だから上限を関数全体に入れるのは誤り。
呼んでいる道具は約 50 本(grep)。今回読んだ守りは次の 3 つで、ほかの道具の守りは確かめていない。
- phase312: 自分の定数どうしを比べるだけ(:44-50)
- phase311_v2_band_check.py:46-49
- 予想3: yosou3_features.py:9,297(holdout の行で止まる)
- **分類**: A
- **深刻度**: 小(潜在)。新しい中央の道具が守りを書き忘れると、取り置き(2026-01〜09)や使い切りの 2025 年を読む。数字は未測定。
- **お金の経路**: 入らない
- **影響**: 中央の新しい研究の道具(phase310 の部品づくりなど)と、期間の汚れの管理
- **直し方の案**: (1) 中央の研究用の読み込みを別のファイルで置き、上限(例: 2024-12-31、案 b なら 2025-12-31)と取り置き・Forward の拒否を持たせる。
(2) 新しい道具は必ずそれを使うことを phase310 のテスト 3 で守る。
(3) db_window.py に上限を入れる案は、前向きの道具を壊すので採らない。
- **触るファイル**: 新しいファイル(例 scripts/db_window_jra_research.py。db_window_nar.py と同じく上限を越えたら WindowError)を作り、phase310 などの新しい道具はそれを使う。db_window.py は触らない。
- **触ると止まる物**: db_window.py を直すと、H003・H009b の Forward の判定、段 B、K1(rebase が要る)、H014-T6 の固定が止まる。
- **別の版で横に作れるか**: できる。前例は db_window_nar.py(db_window.py:12 と db_window_nar.py:3 に「db_window.py は固定なので別に置いた」とある)。
- **再検証**: phase310 のテスト 3(phase310 設計:93)。今ある道具は替えない。
- **先に要る物**: なし
- **これを待つ物**: P140(作り直し)、P100・P101(期間の決め)、P109
- **要る窓**: 守る窓: 中央 2025(使い切り、研究方針 15.6)、取り置き 2026-01〜09、Forward 2026-10-17 以降
- **相談待ち**: phase310 の期間(案 a・案 b)と始める時期(phase310 設計:3-4,50-53,69、pending_questions)
- **優先**: 低〜中。phase310 の部品づくりを始める前に置けば足りる(始める時期はユーザーの決め待ち)。
- **根拠**: scripts/db_window.py:1-21,39-46,78-108 code_today。scripts/db_window_nar.py:1-6,18,21-26 code_today。forward_guard.py:42-48 code_today。reports/h106_registration.json:7 と reports/h106_rebase_1.json:14 の db_window(git grep) code_today。reports/phase78_logs/stage_b_fixed.json:686 code_today。h014_t6_forward.py:41-44 code_today。h003_forward.py:88,96,173 code_today。h113_forward.py:203,333 code_today。phase312_v2_popfix.py:44-50 code_today。phase311_v2_band_check.py:116 code_today。yosou3_features.py:9,44,297 code_today。doc:phase310_central_rebuild_design@2026-11-18 の 93 行

### P110 騎手の札(phase281)が 2025 年の結果を読んだときのユーザーの決定の記録が台帳に無い

- **判定**: confirmed
- **今のコードの状態**: 台帳 546 行(phase281 の数え、2026-11-14)は、中央 2020-01-01〜2025-12-31 の芝・ダート 276,351 騎乗(keiba_jv.db、確定の人気)を読んだと書く。書かれているユーザーの言葉は、依頼(「特定の場所で鬼強いみたいな人いない?」など)と量の決めだけで、2025 年を使う決定の記録は無い。547 行(札を出す行)も全文を読んだが、2025 年の決定は無い。設計書 phase281_central_jockey_track_design.md:10 も窓を書くだけで、研究方針 15.6・R5 に触れない。台帳で phase281 が出る行は 546・547・574〜576 だけ。
研究方針との関係は次のとおり。
- R5(:368)は 2025-01〜2026-09 の「T−10 × 結果」の決まりで、確定の人気を使う phase281 に当たるかは文書の上では分からない。
- A6(:383)が自由に読めるとするのは 2020〜2024 年だけ。
- 15.6(:395-398、11/11)は「2025 年は使い切り」「別の用途に使うときは、改めてユーザーの決定と記録を置く」。
phase281 は 11/14 で、15.6 より後。決まりに反したかは判断せず、記録が無いことだけを確かめた。
- **分類**: 記録(研究方針との整合)
- **深刻度**: 小。予想・判定・お金に入らない(札は表示だけで記録も取らない、台帳 547 行)。2025 年の窓の使われ方の管理(phase310 案 b、phase268)に効く。
- **お金の経路**: 入らない
- **影響**: 中央 2025 年の窓の使われ方の記録
- **直し方の案**: (1) ユーザーに聞いたうえで、台帳に「phase281 の 2025 年の読み」の記録の行を 1 行足す。
(2) 研究方針 15.6 に「確定の人気 × 結果の記述は R5 の外か」を 1 行で明記する(ユーザーの決め)。
- **触るファイル**: reports/oos_ledger.md の末尾に 1 行(phase281 が 2025 年の確定の人気 × 結果を読んだこと、その時のユーザーの決定の有無)。決めの文が要るなら reports/research_policy.md の 15.6 に追記。
- **触ると止まる物**: 台帳に足しても、印の文字(開始の行の印・「*_sha256=」)を書かなければ、評価の順番の出現数と pin_guard の未知の印には影響しない。改行の混在に注意(doc:MEMORY ledger-append-line-endings)。
- **別の版で横に作れるか**: 追記だけで足りる(台帳は追記のみ、研究方針 R3)。
- **再検証**: 無し
- **先に要る物**: なし
- **これを待つ物**: P101(2025 年を phase310 案 b に使う決め)
- **要る窓**: 中央 2025(phase268 の 15.6 の例外と phase281 が読んだ)
- **相談待ち**: 騎手の札(phase281)が 2025 年の結果を読んだことについて、ユーザーの決定の日付と中身を台帳に記録するか(phase298:110、pending_questions、11/16 から)
- **優先**: 低。phase310 案 b(2025 年を選ぶ年に使う)を決める前に、2025 年の使われ方の一覧として記録しておけばよい。
- **根拠**: oos_ledger.md の 546・547 行は全文を読んだ、574〜576 行は phase281 の前後だけ code_today。phase281_central_jockey_track_design.md:10,46 code_today。research_policy.md:368,383,395-398 doc:research_policy@2026-11-11。phase298_rookie_jockey_design.md:110 doc:phase298@2026-11-16

### P132 文書の管理: 設計書の「今の状態」に古い行・監査と改修方針の案が未コミット・評価の順番の道具の小さな直し 2 つ

- **判定**: confirmed
- **今のコードの状態**: ① 設計書の古い行:
- phase306 設計:145 は「ユーザーの線 L・Ls と run の OK 待ち。run はまだ」のままで、:107(11/17 21:56 の run)と食い違う。
- phase308:146 の「残り: … counts から先はユーザーの OK の後」は、:144 で済んでいる。
- phase288:81 の「6 章の答え待ち」は、:82 で答えが出ている。
- phase289:61 の「ユーザーの答え待ち」は、:58・:62 で済んでいる。
- improvement_policy:3 は「案(6 章の決めを待つ)」のままだが、phase310:4・9 は先へ進んでいる。
- phase300:116 の問い 2 つは、phase302:56・61 で決まった。
- 追加: phase188 設計:32 は固定の check を「0:00 と起動のとき」と書くが、コードは毎時(live_launcher.py:1527-1529、11/03 の点検で毎時に替えた)。
② git status に未追跡の 2 本(reports/audit_factor_coverage_2026-11-17.md と reports/improvement_policy_2026-11-18.md)がある。phase310:5 も「どちらも未コミット」と書く。
③ 評価の順番の道具の小さな直し 2 つ:
- eval_order.py:284 の文に「済み扱いの行で済みにする」が残っている。H006 の 1 回目が決着すれば、済み扱いの行が無くても自動で「行わない」になる(:226-227)ので、要らない文。
- eval_order.json:911 で、v5_train の前提に done:h028_29 が無条件で入っている。一方 :914 の説明は「h028_29(使うなら)」。v5_train は道具が空(:912)なので今は開けられず、実害は無い。
- **分類**: 記録
- **深刻度**: 小。予想・判定・お金に入らない。会話の始めに「答え待ち」と読み違えるおそれがある。② は、作り直しの根拠の文書が履歴に残らない。
- **お金の経路**: 入らない
- **影響**: 会話の始めの読み、phase310・311 の根拠の文書、春の評価の順番の表(phase271)
- **直し方の案**: (1) 「今の状態」の古い行の後ろに、済んだことを 1 行足す(消さずに追記)。
(2) 2 本の文書はユーザーの決めでコミットする。
(3) eval_order.py:284 の文から「済み扱いの行で済みにする」を外す。v5_train は、地方 v5 の設計で h028_29 を使わないと決めたら JSON から外す。
- **触るファイル**: 各設計書の「今の状態」(phase306・308・288・289・300)、reports/improvement_policy_2026-11-18.md、reports/phase188_pin_guard_design.md、scripts/eval_order.py:284、config/eval_order.json:911。② はコミットするかどうか(ユーザーの決め)。
- **触ると止まる物**: 挙げた設計書は固定に入っていない(固定に入っている .md は phase107 設計書、phase95・96 の計画書、phase163 設計書だけ、grep)。eval_order.py・eval_order.json も固定の外。ただし固定に入っている .md に触ると、P95 のとおり平場の影の記録が止まる。
- **別の版で横に作れるか**: 文書の追記・直しで足りる(別の版は要らない)
- **再検証**: 評価の順番の道具を直すなら、そのテスト 6 本とページの作り直し。
- **先に要る物**: P95(固定に入っている .md を避ける)
- **これを待つ物**: なし
- **要る窓**: 要らない
- **相談待ち**: 改修方針の案の 6 章の (a)・(b)(improvement_policy:64-70、pending_questions)。phase306・308 のテストを tests/oneshot へ移すか(STATUS.md:44)。
- **優先**: 低。文書だけ。② の 2 本はユーザーの決め(改修方針の 6 章の (a)・(b))と一緒に扱う。
- **根拠**: phase306_nar_going_check_design.md:107,145 code_today。phase308_nar_going_elements_design.md:144,146 code_today。phase288_weather_live_design.md:81-82 code_today。phase289_nar_weather_live_design.md:58,61-62 code_today。improvement_policy_2026-11-18.md:3 code_today。phase310_central_rebuild_design.md:4-5,9 code_today。phase300_bancho_design.md:116 code_today。phase302_bancho_tag_design.md:56,61 code_today。phase188_pin_guard_design.md:32 code_today。live_launcher.py:1527-1529 code_today。git status(未追跡 2 本) code_today。eval_order.py:226-227,284 code_today。config/eval_order.json:909-914 code_today。phase271_eval_order_design.md:125 doc:phase271@2026-11-12

## B9 検証の窓・作り直しの流れ

### P100 中央 2024-01〜03 を phase312 の門と phase310 案 a の選ぶ年が取り合う

- **判定**: partly
- **今のコードの状態**: 窓が重なること自体は今日のコードと設計書で成り立つ。phase312 の門の窓は scripts/phase312_v2_popfix.py:33 で GATE_WINDOW 2024-01-01〜2024-03-29。:328-333 の gate は --after-review が無いと止まり、gate.json が既にあっても止まる。reports/phase312_logs にあるのは counts.json と fit.json だけで、gate.json は無い。reports/phase310_logs も無い(code_today)。phase310 案 a の選ぶ年は 2024-01〜12 で、門 3 は発走 10 分前の人気の帯で 0.80〜1.25(phase310:52,61)。phase310 の設計書は phase312 の窓に触れていない。
前の調べと違う所が 3 つある。
(1) 「同じ形の量」は一部だけ。phase312 は予想2 を発走 60 分前(門 4 は 90・120 分前)の人気で直した数字を見る。phase310 は別のモデル(木)を 10 分前の人気で見る。
(2) 両方の門の線は読む前に固定してある。
(3) この窓は既に phase275 で 2 回、phase286・291・303 ほかでも読まれている(phase312:10)。なので「独立の門が無くなる」は既に失われた独立性の話で、新しく失うのは phase310 案 a の門 3 がもう 1 回の読みになることだけ。
phase310 は 2027-04 の材料として置かれた(phase310:4)。phase312 の門は 11/19 以降に走りうるので、順は事実上 phase312 が先。
- **分類**: C(検証の窓の決まり)
- **深刻度**: 小〜中。予想・判定・お金への影響は無い。phase312 は表示の数字だけを直し、◎・印・記録・自動購入は変えない(phase312:28)。phase310 は裏の記録だけ(phase310:68)。門の窓は約 800 レース、芝・重不良を除く(phase312:53)。
- **お金の経路**: 入らない(phase312 は画面の数字、phase310 は裏の記録だけ)
- **影響**: phase312 の門(画面に出すか)と、phase310 案 a の門 3 の読み方(何度目かの読みの回数)
- **直し方の案**: (a) phase310 案 a の門 3 から 2024-01〜03 を外す。(b) 外さず、phase310 の結果の行に「phase312 の門の後の読み」と書く。(c) phase310 案 b を選んで重なりを無くす(P101 の代償あり)
- **触るファイル**: reports/phase310_central_rebuild_design.md の 3・4 章(2024-01〜03 の扱いを 1 行)。oos_ledger 6 章の phase312 の門の開始の行(後の用途を 1 句添える)
- **触ると止まる物**: 止まる物は無い(設計書と台帳の追記だけ)。scripts/phase312_v2_popfix.py は固定の外だが、fit.json と台帳 602 行が道具の sha256 c7e303d767d3… を持つ。道具を直すと、当てはめた道具と門の道具が別物になる
- **別の版で横に作れるか**: できる。道具は変えず、phase310 の設計書の v0.4 で門 3 の窓を 2024-04〜12 に切る版か、注記だけの版を書く
- **再検証**: phase310 案 a の門 3 の件数(2024-04〜12 に切ると減る)。phase310 の結果の行の「何度目かの読み」の書き方
- **先に要る物**: P21, P29, P96, P101
- **これを待つ物**: なし(phase312 の門そのものは止めない)
- **要る窓**: 中央 2024-01-01〜03-29(phase275 で 2 回・286・291・303 ほかで読み済み。phase311 5b・5d と phase312 の当てはめは写さずに残した、oos_ledger:598,602)。中央 2024-01〜12(phase310 案 a の選ぶ年)
- **相談待ち**: phase312 の門は Fable の再レビューの後。その前に「◎ が最大でない 40.7%」の扱いと prompt_spec の 1 行をユーザーに聞く(phase312:82)。phase310 3 章の期間はユーザーの決め(phase310:3,50)
- **優先**: 中 — phase312 の門は 11/19 07:00 の Fable の再レビューの後に走りうる。その前に phase310 側の扱いを設計書に 1 行書けば済み、安い
- **根拠**: scripts/phase312_v2_popfix.py:32-34,44-50,328-333 code_today / reports/phase312_logs の中身(counts.json・fit.json だけ) code_today / reports/phase310_logs は無い code_today / reports/phase312_v2_popularity_fix_design.md:10,22-28,53,82 doc:phase312@2026-11-18 / reports/phase310_central_rebuild_design.md:4,52,59-62,68 doc:phase310@2026-11-18 / reports/oos_ledger.md:598,602(どちらも「2024 年は写さない = phase312 の門の窓を残す」) doc:oos_ledger@2026-11-18

### P101 中央 2025 を phase310 案 b の選ぶ年にすると予想3 と同じ年・同じ型で選ぶ(R5 の状態もあいまい)

- **判定**: partly
- **今のコードの状態**: 予想3 の選ぶ年は scripts/yosou3_features.py:44 で SELECT 2025-01-01〜12-31、学ぶ期間は :43 で LEARN 2022-01〜2024-12。予想2 の学びは config/model_v2.json:178-181 で 2024-03-30〜2025-12-28(code_today)。phase310 は「型: 予想3 と同じ」(phase310:46)。
前の調べと違う所が 3 つある。
(1) 案 b は 2025 の結果の表だけを読み、オッズは読まない(phase310:53)。なので R5(T−10 × 結果、research_policy:368)には当たらない。当たるのは 15.6 の「先例にしない。別の用途は改めてユーザーの決定と記録」(:398)。
(2) R5 の状態。文言は「H114 の run が終わるまで(またはユーザーが取り下げるまで)」で、H114 は 10/31 に判定せず閉じた(hypothesis_status:122、oos_ledger:365)。R5 が外れたと書いた行は無い(phase204:15 も同じ指摘)。ただし 15.6(11/11)と phase268:19 は R5 を効いている物として例外を書き、「R5 のまま読まない」(:397)と明記している。実務の読みは「R5 は有効」で、あいまいさは文書の手入れの問題。
(3) 案 a でも 2024 年は予想3 の学ぶ期間に入る。なので予想3 と過去で比べられないのは、どちらの案でも同じで、案 b だけの損ではない。設計の「比べが 2 つ減る」は、段 0 と 4+m を 2025 年で比べない、という意味(phase310:53)。
2025 年は記述として既に読まれている(phase227 = 台帳 455・phase239 = 472・phase281 = 546。どれも確定の人気と払戻で、R5 の対象外)。改修方針の案(未コミット)は「2025 年と取り置きは読まない」(improvement_policy:43)で、案 b と食い違う。
- **分類**: C(検証の窓の決まり)
- **深刻度**: 小〜中。お金の経路には入らない(phase310 は裏の記録。R4 の候補にするかは別の決め、phase310:69)。案 b で 2025 年を使い切ると、次の用途で例外を取る余地が無くなる。新しい数字は無い(未測定)
- **お金の経路**: 入らない
- **影響**: phase310 の門 1・門 3、予想3 との比べ(どちらの案でも過去ではできない)、研究方針 15.6 と R5 の文書
- **直し方の案**: (a) 案 a のまま。(b) 案 b を選び、15.6 と同じ形の決定と台帳の行を置く。どちらでも、R5 の状態(有効)を研究方針に日付つきの 1 行で書く
- **触るファイル**: reports/phase310_central_rebuild_design.md 3 章。reports/research_policy.md 15.1 の R5 か 15.6 に、日付つきで R5 の状態を 1 行。案 b を選ぶなら oos_ledger 6 章に用途の行
- **触ると止まる物**: 止まる物は無い(文書だけ)。研究方針は決まりの文書なので、書き換えるならユーザーの決定
- **別の版で横に作れるか**: 設計書は変えずに、ユーザーが案 a か案 b を選ぶだけ。R5 の状態は追記 1 行で済む
- **再検証**: 案 b を選ぶ場合: 15.6 と同じ形の決定と台帳の用途の行が要る。門 3 は「出すだけの値」に下がる(phase310:53)
- **先に要る物**: P109
- **これを待つ物**: P100(案 b を選べば 2024-01〜03 の重なりは消える)
- **要る窓**: 中央 2025(予想3 の選ぶ年、予想2 の学びの期間、記述で台帳 455・472・546 が読んだ)
- **相談待ち**: phase310 3 章の期間はユーザーの決め(既定は案 a、phase310:3,50)
- **優先**: 低 — phase310 は 2027-04 の材料で急がない。R5 の 1 行は文書の手入れ
- **根拠**: scripts/yosou3_features.py:39-45 code_today / config/model_v2.json:177-185 code_today / reports/research_policy.md:17,368,395-398 doc:research_policy@2026-11-11 / reports/hypothesis_status.md:122 doc:hypothesis_status / reports/oos_ledger.md:365,455,472,546 doc:oos_ledger(今日読んだ行) / reports/phase268_central_yosou3_design.md:19 doc:phase268@2026-11-11 / reports/phase204_past_years_policy_check.md:15 doc:phase204@2026-11-03 / reports/phase310_central_rebuild_design.md:46,52-53 doc:phase310@2026-11-18 / reports/improvement_policy_2026-11-18.md:43 doc:improvement_policy@2026-11-18(未コミット)

### P105 phase311 A-2(凍結を外して予想1 を今すぐ直す)は前向きの記録 5 つ以上と取り合い、当て直す窓も決まっていない

- **判定**: confirmed
- **今のコードの状態**: A-2 の中身と響く所は phase311:25,79-84。固定のファイルを今日数えた(code_today)。
・features.py・model.py: reports/model_freeze.json の main、v3_forward_registration.json:16-17、h106_rebase_1.json:24,26 と h106_registration.json、config/predict_modules.json が固定する。
・betting_rules.json: model_freeze の main と v3(:26)。
・calibration.json: model_freeze の main だけ。
・model_v2.json(calibration.a1 を作り直す): model_freeze の main と v3(:25)。
・backtest.py: predict_modules.json だけ。
・地方 v4 は model_v2.py だけを固定するので A-2 の対象外。段 B・phase95/96/107 の fixed.json は上のどれも固定しないので、止まらずに新旧が混ざる側。
v3 の登録の sha は改行をそろえた値(v3_forward.py:102-104)。今日のファイルを CRLF→LF にして計算すると、features.py・model.py・betting_rules.json・model_v2.json の 4 つとも登録と一致する。止まる仕組みは weekend_batch.py:55-63 の check_freeze と oddscap/morning.py:114-119。
当て直す窓: 今の見送りの線と温度は betting_rules.json:9-11・calibration.json:7-13 で、学び 2023-10-01〜2025-11-01、確かめ 2025-11-02〜2026-09-27。同じ作り方で当て直すと、2025 年(使い切り)と取り置き 2026-01〜09 に掛かる。どの窓で当て直すかは設計書に書かれていない。予想1 の重みを決めた日とデータは確認できない(oos_ledger:68)。
数え: 止まる物は 4 つ(凍結 main・T3 の基準・v3・K1)。前向きの記録で数えると、v3・K1(止まる)と段 B・p96・p107(混ざる)で 5 つになり、「5 つ以上」は成り立つ。
- **分類**: A+C
- **深刻度**: 大(A-2 を選んだ場合)。凍結を外すと、夜の一括と朝の T3 が最初で止まる。新しいレースからの変わり方(phase311:12、10/03〜11/15 の 456 レース): 平地で札が出るレース 106 のうち 8 が見送りに、見送り 333 のうち 10 が買いに替わる。◎ が替わるのは 74/456(16.2%)。過去での比べ(2021〜2023、phase311:102-103): 平地の ◎ の 3着内率は +0.15pt [−0.42, +0.71] で差を確認できない。障害は +5.01pt [0.00, +9.97] で、良い向き
- **お金の経路**: 入る。予想1 の判定(買い・見送り)、買い目A/B、「予想1 買い判定」の札、R9 → 目安 2 → 目安の買い(11/21〜)。上がり好走のワイドの ◎ は予想2 なので平地は変わらないが、障害は予想2 も予想1 の計算なので動きうる(phase311:83)
- **影響**: 予想1 のタブ(◎・印・買い目A/B・判定・信頼度)、「予想1 買い判定」の札、障害の主の欄、v3 の判定、K1、段 B、p96、p107、騎手補正の前向きの確認、R9・目安 2・目安の買い、T3、成績と期待値のページ
- **直し方の案**: Q1 の 4 案(phase311:57): A-3(推し)、A-J、A-1、A-2。もう 1 つの道は、凍結の外に横に作った直した予想1 を影として記録すること
- **触るファイル**: src/keiba_ai/features.py・backtest.py・model.py・backtest_bets.py・optimize.py、config/betting_rules.json・calibration.json・model_v2.json(calibration.a1)、reports/model_freeze.json、config/predict_modules.json
- **触ると止まる物**: 凍結 main(夜の一括と朝の T3 が止まる)、T3 の基準 predict_modules.json、v3 の登録(判定の前に止まり、v3 の後に開ける p107・p277・r4_main・model_c・db_merge も開かない)、K1(h106_rebase_1)、pin_guard(コミットを止める)。features.py は予想2 の予想1 由来 8 列も作る(model_v2.py:162)
- **別の版で横に作れるか**: できる。凍結に触らず、features.py を写した別のモジュールと別の config で「直した予想1」を影として作り、前向きに記録する(phase310 と同じ形)。設計の推しは、A-3 として予想1 の重みの直しの設計にまとめること
- **再検証**: betting_rules.json の β と見送りの線、calibration.json、model_v2.json の calibration.a1、predict_modules.json、model_freeze.json、v3 登録の 3.2 の変更、K1 の rebase、R9 の根拠(H105)、目安 2、期待値のページの係数、p96・p107 の土台、段 B
- **先に要る物**: P01, P02, P12, P16
- **これを待つ物**: P106(予想1 の重みの直しを R4 の候補として作る中身)
- **要る窓**: 当て直す窓は決まっていない。元の窓(2023-10-01〜2025-11-01、確かめ 2025-11-02〜2026-09-27)は 2025 年と取り置きを含む。過去で比べた 2021〜2023 は何度目かの読み(oos_ledger:598)。採否は v3 の後に前向き(R4)で決める
- **相談待ち**: phase311 Q1 — ユーザーは A-2 の影響の一覧を求め、答えの前には変えない(phase311:75)
- **優先**: 待ち — Q1 の答え待ち。A-2 が選ばれない限り着手しない(設計の推しは A-3)
- **根拠**: reports/phase311_central_output_fix_design.md:12,22-25,75,79-84,102-103 doc:phase311@2026-11-18 / 固定の json を grep: model_freeze.json・v3_forward_registration.json(:16-17,25-26)・h106_rebase_1.json(:24,26)・h106_registration.json・config/predict_modules.json・nar_v4_registration.json(model_v2.py のみ) code_today / scripts/v3_forward.py:102-104 と、CRLF→LF の sha の今日の計算が登録と一致 code_today / scripts/weekend_batch.py:55-63 code_today / scripts/oddscap/morning.py:114-119 code_today / config/betting_rules.json:9-11 code_today / config/calibration.json:7-13 code_today / src/keiba_ai/model_v2.py:162 code_today / reports/oos_ledger.md:68 doc:oos_ledger@2026-10-26

### P106 2027-04 の評価の開け方と R4 の枠(年 4 本)の取り合い。研究方針 15.7 の「A1 の判定」の門の読み(phase271 Q5)が未決で本命の入れ替えを開けない

- **判定**: partly
- **今のコードの状態**: 本命の入れ替えが開けないことは今日のコードで確かめた。config/eval_order.json:689-702 の r4_main は、v3 の済みと「phase271 Q5 の答え」の行を必要とし、note は「入れ替えの門の読み方をまだ決めていない」。research_policy.md に「phase271 Q5 の答え」の行は 0 件で(grep)、:403 の「決めたら追記・それまで開けない」のまま。model_c(:714-729)は v3・h003・h009b の後(code_today)。
前の調べと違う所が 2 つある。
(1) 順番の表に phase297・310〜313 の文字は 0 件だが、これは手順どおりで不具合ではない。phase297 は実装のとき(11/21 の後)に 1 行足す決め(phase297:66,88)、phase312 は記録を始めるとき(phase312:29)、phase310 は記録の行を書くとき(phase310:67)に足す。
(2) 「R4 の枠の取り合い」は今は起きていない。研究方針は「候補は年に 4 本まで、k 本なら区間は両側 1 − 0.05 ÷ k」(:367)。今の候補は、登録済み 1 本(phase183)、決定済み 1 本(予想1 の重みの直し、review_2026-11-06:118)、未定 1 本(phase310、:69)で、4 本を越えない。phase183 は「年の上限 4 本で割った水準」98.75% に固定してある(oos_ledger:407)ので、4 本までは互いの区間を削らない。取り合いが起きるのは 5 本目から。
「年」が暦年か登録から 12 か月かは :367 から決められない(phase183 は 2026-11-01 の登録で、2027 年の候補と同じ年に数えるかは確認できない)。
- **分類**: C
- **深刻度**: 中。お金の判断の線(R4)を開ける順に効く。新しい数字は無い(未測定)。phase183 は 2,000 レース、2027-04-30 までに届かなければ判断しない(oos_ledger:407)
- **お金の経路**: 入る(R4 = お金の判断の線、本命の入れ替え)
- **影響**: 中央の本命の入れ替え(r4_main)、予想1 の重みの直し、phase310、phase183、評価の順番の表
- **直し方の案**: Q5 を 2027-04 までにユーザーに聞き、答えを研究方針に日付つきの 1 行で書く。R4 の「年」の定義を 1 行足す。297・310・312 の行は各設計の手順の時期に足す
- **触るファイル**: reports/research_policy.md 15.7 に Q5 の答えの 1 行(形は phase271:70)と、R4 の「年」の定義の 1 行。config/eval_order.json に 297・310・312 の行(各設計の時期に)
- **触ると止まる物**: Q5 の行を書くと、eval_order.py check r4_main が NG から外れる(緩める側、phase271:91)。eval_order.json は固定の外だが、ledger_baseline の数を変えると開始の確かめが崩れる
- **別の版で横に作れるか**: 決めの行を足すだけで、既存の行は変えない
- **再検証**: eval_order.py check、R4 の候補の区間の水準(k)、phase183 の 98.75% との整合
- **先に要る物**: P105, P109、v3 の判定(〜2027-03-31)
- **これを待つ物**: P140(作り直しの後の本命の入れ替え)
- **要る窓**: 中央の前向き 2027-04-01〜(v3 の後)。地方は phase183 の 2,000 レース
- **相談待ち**: phase271 Q5(2027-04 まで、phase271:91、research_policy:403)。phase310 を R4 の候補にするか(phase310:69)
- **優先**: 待ち — Q5 は 2027-04 までに聞く決め。R4 の「年」の定義の 1 行だけは、2 本目の候補を登録する前に
- **根拠**: config/eval_order.json:689-702,714-729 code_today / config/eval_order.json に phase297・31x の文字 0 件 code_today / reports/research_policy.md:367,403 と「phase271 Q5 の答え」0 件 code_today / reports/phase271_eval_order_design.md:43,70,91 doc:phase271@2026-11-12 / reports/oos_ledger.md:407 doc:oos_ledger@2026-11-01 / reports/review_2026-11-06.md:118 doc:review@2026-11-06 / reports/phase297_wet_turf_discount_design.md:66,88 doc:phase297@2026-11-16 / reports/phase312_v2_popularity_fix_design.md:29 doc:phase312@2026-11-18 / reports/phase310_central_rebuild_design.md:67-79 doc:phase310@2026-11-18

### P107 phase204 の窓の表が古い

- **判定**: confirmed
- **今のコードの状態**: reports/phase204_past_years_policy_check.md は 11/03 のまま(最後の更新は 8f9855e)。古くなった箇所は 3 つ(code_today)。
・:10 「2012〜2014-05 は払戻・オッズ未読」
・:11 「2014-06〜2019 を使ったのは H115・H116 の run」
・:22 「札は上限 12(A3)」
その後に台帳で読まれた古い年:
・phase214: 2014-06-07〜2019(oos_ledger:439)
・phase274 v1.1: 2012-01-05〜2019 の結果を M-a の市場の見込みで読んだ。「オッズの無い出走馬 0」とあるので確定オッズを読んでいる(:530-531)
・phase291: 2014-06〜2019 の評価と 2012〜2014-06 の過去走(:568)
・phase294: 2012〜2019(:570)
・phase296(:571)
・phase299(:582,584)
札の上限 12 は 11/07 に外れた(research_policy:380)。
- **分類**: A(文書と台帳の食い違い)
- **深刻度**: 小。予想・判定・お金への影響は無い。メモリに「phase204 の表は古い。使う前に台帳 6 章を grep」が既にある
- **お金の経路**: 入らない
- **影響**: 古い年を次に使う設計(窓の扱いの文書)
- **直し方の案**: phase204 の冒頭に「11/18 時点で古い。台帳 6 章が正」と 1 行書く。または、台帳から作る窓の表を新しく置く
- **触るファイル**: reports/phase204_past_years_policy_check.md、または台帳 6 章から作る新しい窓の表
- **触ると止まる物**: 止まる物は無い(文書だけ)
- **別の版で横に作れるか**: できる。phase204 は残し、日付つきの新しい窓の表を別のファイルにする
- **再検証**: 無い。phase204 の 3 章を根拠にした用途の行(phase294・296・299)は台帳の側が正
- **先に要る物**: なし
- **これを待つ物**: P108
- **要る窓**: 中央 2007〜2011、2012-01〜2014-06-06、2014-06-07〜2019-12-28
- **相談待ち**: なし
- **優先**: 低 — 古い年を次に使う設計の前に直せば足りる
- **根拠**: reports/phase204_past_years_policy_check.md:9-13,22,29 code_today / git log の最後の更新 8f9855e code_today / reports/oos_ledger.md:439,530,531,568,570,571,582,584 doc:oos_ledger@2026-11-16(今日読んだ行) / reports/research_policy.md:380 doc:research_policy@2026-11-13

### P108 phase294 の用途の縛り(2016〜2019 は馬場・血統・枠の評価に使えない)の後に、phase299 が 2014-06〜2019 で枠の特徴を評価した疑い

- **判定**: partly
- **今のコードの状態**: 時系列と、phase299 が枠を評価したことは確かめた。台帳 570 行(commit 1e7ba3f、11/16 11:57)は「以後、2016〜2019 は馬場・血統・枠に関わる評価の窓には使えない」。同じ日の 23:12 に phase299 の古い年の用途の行 582(2f81e3b)、23:47 に結果 584(9ec595b)が入り、2014-06-07〜2019-12-28 で中京全体と阪神の芝の内枠、阪神のダートの外枠、東京の外枠などを評価した。phase299 の設計 8 章(:115-118)に phase294 の縛りへの言及は無い(:6 は phase294 が半分ずつの期間で再現しなかった話だけ)。phase294 の設計:78 は「書く前に 6 章の phase214・274・291 の行を grep」と書いているが、phase299 は 570 行を参照していない。
前の調べの「重なりの列は『なし』」は誤読。台帳の見出しでは、この列は「重なる既存の登録」(oos_ledger:374,376)で、窓の用途の重なりを書く列ではない。
縛りの範囲は決められない。phase294 が物差し・縮める数・重みを当てた用途の評価だけを縛るのか、窓全体を縛るのか、台帳の文からは読めない。phase299 は「確認ではない(古い年も他の phase で使われた窓)」と書いている(584、phase299:118)。
- **分類**: A(文書の決まりの食い違い)
- **深刻度**: 小。中央の場の特徴は札にしない決め(phase301)なので、画面・判定・お金への影響は無い。phase297 の 0 章の W の列も 2016〜2019 を含む(chains の windows)
- **お金の経路**: 入らない
- **影響**: phase299 の古い年の読みの書き方、phase297 の 0 章の W の列、次に 2016〜2019 を使う設計
- **直し方の案**: 台帳に「570 行の縛りの範囲」と「phase299 の古い年の読みは縛りのある窓の記述」の追記を 1 行置く
- **触るファイル**: reports/oos_ledger.md(6 章に縛りの範囲を書く追記を 1 行)、reports/phase299_venue_profile_design.md 8 章(注記)
- **触ると止まる物**: 固定・凍結には触れない。台帳は追記のみ(CRLF が混ざっているので注意)
- **別の版で横に作れるか**: 追記 1 行で済む。既存の行は変えない
- **再検証**: phase299 の古い年の結果の書き方(「同じ向き 10」などを、縛りのある窓での読みと書く)、phase297 の 0 章の W の列
- **先に要る物**: P107
- **これを待つ物**: なし
- **要る窓**: 中央 2016-01-01〜2019-12-28(phase294 の物差し・縮める数・重みの当てはめに使った)
- **相談待ち**: なし
- **優先**: 低
- **根拠**: reports/oos_ledger.md:374,376,570,582,584 doc:oos_ledger@2026-11-16(今日読んだ行) / git log -S で 570 = 1e7ba3f 11:57、582 = 2f81e3b 23:12、584 = 9ec595b 23:47 code_today / reports/phase294_going_aptitude_ai_design.md:78,86 doc:phase294@2026-11-16 / reports/phase299_venue_profile_design.md:6,115-118,129 doc:phase299@2026-11-16

### P109 使える検証の窓がほとんど残っていない(中央 2021〜2024-03 は何度も読んだ、2025 は使い切り、取り置きは温存)

- **判定**: confirmed
- **今のコードの状態**: 作りの上の制約で、直す物ではない。取り置きは中央 2026-01〜09・地方 2026-07〜09(STATUS.md:34)。2025 年は使い切りで、新しい確認は前向きの記録と過去ブロックだけ(research_policy:17)。R5 は :368、15.6 は :395-398。使える窓が限られることは audit_factor_coverage:568 にある。
各設計も何度目かの読みと書いている: phase312 の門の窓(phase312:10)、phase311 の 5d(phase311:90,106)、phase310 案 a は門が良く見えすぎる(phase310:52)。
コードの守り(code_today): phase312_v2_popfix.py:44-50 の check_windows(当てはめと門が重ならない、門が予想2 の学びに入らない)、yosou3_features.py:45 の HI 2025-12-31。
未読で残る窓は、中央 2007〜2011 の条件戦だけ(phase204:29、延ばさない案)。窓を新しく足せるのは前向きの記録(R4)だけ。
- **分類**: 検証の決まり(A〜C の外)
- **深刻度**: 大(修正の採否の根拠に効く)。どの直しも、過去の窓では「確認」と呼べない(R2、research_policy:365)。採否は早くて 2027-04 以降(phase311:22)。新しい数字は無い
- **お金の経路**: 間接(お金の判断 R4 は前向きの成績でしか決められない)
- **影響**: phase297・310・311・312・313 の門と読み、2027-04 の作り直し
- **直し方の案**: 無い(前向きの記録で決める)。phase310 案 b はユーザーの決め(P101)
- **触るファイル**: 無い(作りの制約)。phase310 案 b や取り置きの転用はユーザーの決め
- **触ると止まる物**: 取り置きを開けると、地方 v5 の最終の検証と取り置きの意味が無くなる(STATUS:34)
- **別の版で横に作れるか**: 当てはまらない
- **再検証**: 各設計の結果の行に「何度目かの読み」「確認ではない」を書く(R2)
- **先に要る物**: なし
- **これを待つ物**: P100, P101, P105, P140
- **要る窓**: 全部(中央 2021〜2024-03 は何度も読み済み、2025 は使い切り、2014-06〜2019 は過去ブロックで使用済み、取り置きは温存、2007〜2011 の条件戦だけ未読)
- **相談待ち**: なし(phase310 3 章は P101 の側)
- **優先**: 待ち — 直す物ではなく、前向きの記録で決める
- **根拠**: STATUS.md:34 doc:STATUS@2026-11-17 / reports/research_policy.md:17,365,368,395-398 doc:research_policy@2026-11-11 / reports/audit_factor_coverage_2026-11-17.md:568 doc:audit@2026-11-17 / reports/phase312_v2_popularity_fix_design.md:10 doc:phase312@2026-11-18 / reports/phase311_central_output_fix_design.md:22,90,106 doc:phase311@2026-11-18 / reports/phase310_central_rebuild_design.md:52 doc:phase310@2026-11-18 / reports/phase204_past_years_policy_check.md:29 doc:phase204@2026-11-03 / scripts/phase312_v2_popfix.py:44-50 code_today / scripts/yosou3_features.py:45 code_today

### P133 研究の物差し: 市場の確率の作り方が 5 系統あり、H089 の分母が未校正

- **判定**: confirmed
- **今のコードの状態**: 主の分母は今日のコードで未校正のまま。scripts/phase116_payout_explore.py:329-333 の E1 は、主の win_ratio が p_win ÷ q、副の top3_ratio が p_top3 ÷ exp3。q は horse_aptitude.market(horse_aptitude.py:214-216)で (1/オッズ) ÷ 合計の生の正規化、exp3 は同じ関数で校正した値(:221-232)。phase116 はこの関数を :243 で呼ぶ(code_today)。なので未校正なのは主の分母だけで、副は校正済み。
帯ごとの人気の帯別の回収率(by_pop)は出力に既にある(:344,349,356)。「帯 × 人気帯で層別」の半分は既にあるが、分母は替えていない。
hypothesis_registry の H089 の 7 行(:201,204,205,391,394,402,518)に、出し直しの記録は無い(H089 は P-終了、:402)。
- **分類**: A+B(物差しの不一致)
- **深刻度**: 小〜中。今はお金の経路に入らない(H089 は P-終了。直前の画面の「割安」は 10/27 に外した = RESOLVED R03)。既にある数字: 中央の ≥1.6 の帯の複勝 64.7% 対 <0.7 の帯 84.2%、地方 63.9%(hypothesis_registry:204)
- **お金の経路**: 入らない(今、本番でこの物差しを読む所は確認できない)
- **影響**: H089 の読み、2027-04 の危険度の設計(H090)、帯の回収率の研究
- **直し方の案**: 分母を校正済みにそろえ、帯 × 人気帯で 1 回の記述を出す(α なし、audit E2)
- **触るファイル**: 新しい記述の道具(phase116 の道具は 1 回だけで閉じた)、hypothesis_registry.md に結果の行
- **触ると止まる物**: 止まる物は無い(研究の道具)。仮説台帳は追記のみ
- **別の版で横に作れるか**: できる。分母を ha.market の校正済みか M0* にした別の記述の道具を、新しい phase で作る
- **再検証**: H089 の読みと、2027-04 の危険度の材料
- **先に要る物**: なし
- **これを待つ物**: なし
- **要る窓**: 中央 2021〜2024・地方 2024-01〜2026-06(phase116 の窓、oos_ledger:318)の何度目かの読み
- **相談待ち**: なし(2027-04 の危険度の相談の中、hypothesis_registry:402)
- **優先**: 低 — 2027-04 の危険度の設計の材料として 1 回の記述で足りる
- **根拠**: scripts/phase116_payout_explore.py:168-176,243,329-358 code_today / scripts/horse_aptitude.py:210-232 code_today / reports/hypothesis_registry.md:201,204,205,391,394,402,518 doc:hypothesis_registry(今日読んだ行) / reports/audit_2026-10-27.md:22 doc:audit@2026-10-27 / reports/oos_ledger.md:318-319 doc:oos_ledger@2026-10-26 / reports/README.md:114 doc:README

### P140 印・買いを決める 3 モデルとも市場に届かない・1 次式・学習の窓が短い・能力と条件の材料の欠け・騎手調教師を馬の強さで直さない(作り直しは 2027-04 の決まった順)

- **判定**: confirmed
- **今のコードの状態**: 前の調べの主張はほぼ今日のコードで確かめた(code_today)。
・予想1: src/keiba_ai/model.py:21-32 は手で決めた 6 個の重みで、最適化していない。
・予想2: config/model_v2.json:177 adopted false、:682 provisional true、:178-181 学び 2024-03-30〜2025-12-28(約 1.75 年)。L2 の格子は (0.001, 0.01, 0.1, 1.0)(train_v2.py:42)で、best 0.001 は格子の端(:188-194)。
・地方の予想: 格子の最小は 0.001(train_nar.py:33)で、nar_model.json:139 の l2 0.001 も端。
・予想1 には L2 が無いので、「全モデルで端」は学ぶ 2 つのこと。
・1 着の対数損失: model_v2.json:225-228 で市場 1.9246・予想2 2.1079・一様 2.5998、:428 で予想1 2.2406。
・予想2 の係数(標準化後)で、過去走の市場の値 mkt_log_mean3 は 3 番目に大きい 0.278(:623)。
・recent_form と finish_mean5 は両方入っている(:139,156、model_v2.py:44,50)。mkt_missing と no_history の係数は同じ値(:650-651。phase28:76 で同じ列と記録済み)。
◎ の複勝率が 1 番人気より 予想1 −17.4pt・予想2 −14.1pt(384 レース)なのは research_policy:391。作り直しの順は 11/06 の決定と phase310(2027-04 の材料、phase310:4)。
- **分類**: B
- **深刻度**: 大(精度の土台)。ただし、どの道でも回収率 100% 越えの根拠は無い(improvement_policy:8、phase310:11)。数字は上のとおり
- **お金の経路**: 入る。中央の判定と買い目(予想1)、中央の画面の印と上がり好走のワイドの自動購入の ◎(予想2)、地方の ◎
- **影響**: 予想1・予想2・地方の予想の全部と、それを読む画面・札・判定・成績のページ
- **直し方の案**: phase310(木・3〜4 年の学び・段 Am で過去走の市場の 3 列を外す・段 1〜4)を 2027-04 の作り直しの材料にする。地方は v5(2027-04、発走前のオッズで学ぶ)
- **触るファイル**: 新しいファイル(phase310 の部品・config・data/phase310)。既存を直すなら features.py・model.py・model_v2.py・model_v2.json・nar_model.py
- **触ると止まる物**: 既存を直すと止まる: 凍結 main、T3 の基準、v3、K1、地方 v4(model_v2.py)、pin_guard
- **別の版で横に作れるか**: できる。phase310 v0.3 が横に作る設計(別ファイル・別の記録。凍結・本命・印・買い目・自動購入は変えない、phase310:10)。予想3 が先例
- **再検証**: 入れ替えるなら R4 の前向きの成績、見送りの線・温度・判定の基準、札の材料、期待値と成績のページ
- **先に要る物**: P105, P106, P109
- **これを待つ物**: なし
- **要る窓**: phase310 案 a 2021〜2024 / 案 b 2025、前向き 2027-04〜
- **相談待ち**: phase310 の期間・始める時期・R4 の候補にするか(phase310:3-4,69)。改修方針の案 6 章(未コミット、improvement_policy:64-68)
- **優先**: 待ち — 2027-04 の作り直しの決まった順(v3 の判定の後)
- **根拠**: src/keiba_ai/model.py:21-32 code_today / config/model_v2.json:139,156,177-194,225-228,428,623,650-651,682 code_today / src/keiba_ai/train_v2.py:42,213-216 code_today / scripts/train_nar.py:33 code_today / config/nar_model.json:139 code_today / src/keiba_ai/model_v2.py:44,50,162 code_today / reports/research_policy.md:391 doc:research_policy@2026-11-11 / reports/audit_factor_coverage_2026-11-17.md:23-32,59-61,108 doc:audit@2026-11-17 / reports/phase28_nar_model_design.md:76 doc:phase28 / reports/phase310_central_rebuild_design.md:4,10-11,18-31 doc:phase310@2026-11-18 / reports/improvement_policy_2026-11-18.md:8 doc:improvement_policy@2026-11-18(未コミット)

## B10 データの層・運用

### P120 騎手名・調教師名の書き方が keiba.db と keiba_jv.db で違う(2024 年の同じ馬で一致は騎手 5%・調教師 1%)。予想1 は出馬表の長い名前で騎手の成績を引く(phase265 の残り、意図して残す)

- **判定**: confirmed
- **今のコードの状態**: 予想1 の本番の経路は、出馬表の長い名前のまま騎手の成績を引く。a1_win_probs は kept_entries の jockey_name を渡す(cli.py:383)。calc_entries は v2_active のときだけ(cli.py:420)。引けなければ DEFAULT_SCORE(features.py:250-251)。本番の本命は予想1 で、model_v2.json:177 が adopted false → use_v2 False(cli.py:241)→ jra_live が a1:general を is_primary で記録する(jra_live.py:306-307)。予想2 は影の回で直っている(jra_live.py:323-330 で adopted=True → v2_active → calc_entries。R02)。線・温度を作った側は DB の名前で引いた(backtest_bets.py:105,119)。
前の調べに無かった点が 2 つある。
(1) 予想1 の回では、展開の隊列(cli.py:506 build_pace_view(calc_rows))・シナリオ(:523)・シミュレーション(:540)も出馬表の名前で騎手の癖を引く(pace.py:112-115,136、JOCKEY_WEIGHT 0.3)。その結果は次の順に流れる: 朝の予想1 の回の replay(jra_live.py:309-310)→ race_meta(build_site.py:571-584)→ gs.front_set(site_race.py:200,276)→ 印の重なりの grp(site_signals.py:134,156)→ R1「予想で前」(site_fade.py:180-191)。
(2) phase311 5d の道具は DB の名前で引く(phase311_a1_rule_compare.py:92)ので、5d の比べはこの食い違いを含まない。
DB の書き方: keiba.db は印 + 3 文字(jockey_names.py:3)、keiba_jv.db は 8 バイトの略称(jvdata.py:224)。名前で数える所: features.py:250,334-335、model_v2.py:228-229,354、pace.py:205-208、地方の調教師(nar_model.py:262-263,317-318)。地方の騎手は ID(nar_model.py:259-261)。地方の調教師名は、結果表(nar.py:131-138)と出馬表(nar.py:220-240)で同じ取り方(td.Trainer の a の文字)。ただ、値の書き方が同じかはコードからは分からない(cannot_tell)。今の名簿 horses_now を読むモデルは無い(grep: jvdata.py・phase202_masters.py だけ)。
- **分類**: A
- **深刻度**: 中(予想1 への大きさは未測定)。予想1 の ◎・判定の替わり方は数えていない(doc:memory jockey-name-mismatch@2026-11-11「本命モデル(A1)も同じ引き方だが、作り直しでの確かめはしていない」)。
数字があるのは予想2 の側だけ。
- 10/03〜11/08 に該当は 7 人・262 騎乗(doc:memory@2026-11-11)。
- 引けない扱いにすると、記録の予想2 の買い目と 369/370 一致(doc:phase264_v2_trio_long_design@2026-11-11:61)。
- 直しで日本ダービーのルメールの勝率が 3.3%→7.2%(予想2、doc:phase265@2026-11-11 8 章)。
重みは、予想1 の jockey_score が 0.10(model.py:28)、隊列の騎手の癖が 0.3(pace.py:18)。2 つの DB の名前の一致は、2024 年の同じ馬で騎手 5%・調教師 1%(doc:phase310_central_rebuild_design@2026-11-18:30)。今の 3 モデルは 2 つの DB を名前でつながないので、今は表に出ない。
- **お金の経路**: はい(買い判定の札): 予想1 の確率 → 「予想1 買い判定」の札、R9 → 目安 2 → 目安の買い 複勝(11/21 から、config/gauge_buy.json:4)。上がり好走のワイドの自動購入の軸は 11/14 から予想2(plan_up_wide.py:38)なので、平地では直接は入らない(障害は P08)。
- **影響**: 予想1 の ◎・判定・信頼度・本命の記録(is_primary の行)、障害の主の欄。予想1 の回の展開の図・隊列 → R1・印の重なりの grp(phase105 の記録)・前に行く人気馬の札。R9 → 目安 2 → 目安の買い。一本化(2027-05)と phase310 では名前の鍵が替わる。
- **直し方の案**: 案イ: 予想1 の回も calc_entries を通す(T3 の基準の作り直し・回帰・凍結の数え直し)。または phase310 で騎手を ID で数える(作り直しの中で)。
- **触るファイル**: src/keiba_ai/cli.py(案イ: 予想1 の回も calc_entries を通す)。ID で数える形にするなら features.py・model_v2.py・pace.py(phase310 の横の作り)
- **触ると止まる物**: cli.py を直すと、次が止まるか替わる。
- T3 の基準: config/predict_modules.json に keiba_ai.cli・keiba_ai.jockey_names があり、許可つきの作り直しが要る。
- STATUS 4 章の触ってはいけない物。
- 凍結 main の決まり「cli.py の変更時は regression_snapshot で本命の出力の一致」(model_freeze.json:26)。予想1 の出力が変わるので一致しない。
- 前向きの記録の土台が途中で替わる: phase95・78 段 B・v3 の副・phase105 の grp。
features.py・pace.py に触ると、凍結 main(model_freeze.json:16-17)が止まる。features.py は v3 の登録・K1(h106_rebase_1.json)にも入る。
jra_live は凍結を見ない(grep 0 件)ので、止まらずに新しい中身で流れ続ける。
- **別の版で横に作れるか**: cli.py に触らずに済む形は無い(名前を渡すのは predict_race の中)。予想1 を直した版を影の行として横に記録すれば、本命の行は変えずに作れる。phase310 は騎手を ID で数える横の作り(設計だけ)。
- **再検証**: 予想1 の線・温度(betting_rules.json・calibration.json)は DB の名前で当てたもの。本番を直すと作った側に近づくが、確かめは要る。ほかに要る物: regression_before.json の作り直し、T3 の基準の作り直し、記録の前後を分ける行(data_notes)、phase105 の grp・R1 の記録、R9 → 目安の数え。
- **先に要る物**: P105, P106
- **これを待つ物**: P09(原因の候補、未確認), P12, P140
- **要る窓**: 予想1 を直したときの効き目を見るには中央の過去の窓が要るが、使える窓がほとんど無い(P109)。名前の一致を数えるだけなら、結果を読まない 1 回で済む。
- **相談待ち**: phase311 Q1(doc:phase311_central_output_fix_design@2026-11-18:57,75)。phase265 の案ア(11/11 決定済み)。
- **優先**: 待ち: 11/11 にユーザー「おすすめで」(案ア)で意図して残した。phase311 Q1 の答えと、2027-04 の本命の作り直しに束ねる。
- **根拠**: cli.py:241,383,420,506,523,540 code_today / features.py:250-251 code_today / jockey_names.py:1-31 code_today / jra_live.py:306-310,323-330 code_today / config/model_v2.json:177 code_today / backtest_bets.py:105,119 code_today / pace.py:18,112-115,136,205-208 code_today / build_site.py:571-584 code_today / site_race.py:200,276 code_today / graded_special.py:45-52 code_today / site_signals.py:134,156 code_today / site_fade.py:180-191 code_today / phase311_a1_rule_compare.py:86-94 code_today / nar_model.py:259-263 code_today / nar.py:131-138,220-240 code_today / doc:phase265_jockey_name_fix_design@2026-11-11 2.1・8 章 / doc:phase264@2026-11-11:61 / doc:phase310@2026-11-18:30 / doc:memory jockey-name-mismatch@2026-11-11

### P121 当日の中央の出馬表が keiba.db に無かった(phase282 で 11/17 実装、11/21 が初日)

- **判定**: resolved
- **今のコードの状態**: コードは直っている。本番で動くのは 11/21 が初めて。
4 つの読み手は保存した card を読む: site_handicap.py:91-94(stc.card。無い馬は keiba.db・JV)、site_race_level.py:264-276(stc.saved と card_sha)、site_three_views.py:335-343、site_yosou3.py:248-256。
card の元は 3 つ: (a) races_<D>.json、(b) keiba.db の predictions の is_primary=1 の一番早い行(site_today_card.py:45-67)、(c) jra_live の meta(jra_live.py:341-358)。そろったとき、または 9:00 を過ぎたら 1 回だけ保存する(site_today_card.py:149-167)。古い card_rows を呼ぶのは、過去の日の確かめの道具 yosou3_check.py:108 だけ。
前の調べの「T3 の朝の予想が止まると 4 つとも出ない」は成り立たない。
- (b) を書くのは jra_live(jra_live.py:307、flag auto)。T3 は keiba_odds.db にしか書かない(oddscap/morning.py:3)。
- jra_morning は T3 を待つが、T3 が理由を付けて出さなければすぐ、そうでなくても 30 分で先へ進む(live_launcher.py:388,451-478)。
- jra_live に凍結・T3 の基準の確かめは無い(grep 0 件)。凍結が変わっても card の元は止まらない。
残る弱み: jra_live の朝の版が 9:00 までに全レースそろわないと、そろった分で 1 回保存し、後から来た予想は拾わない(設計どおり、ユーザー 11/14「b」)。
- **分類**: A
- **深刻度**: 中(直す前)。11/14 は前走の相手の札が 503 頭すべて unknown、11/15 は 3 つの見方の札が 0 頭、ハンデ増の札は 11/08・14 とも今回の斤量なし(doc:phase282_today_card_design@2026-11-17:5)。直した後は本番で未測定(初日 11/21)。11/14 の突き合わせは 516 頭とも DB と同じ(コミット 4b69900 の本文)。
- **お金の経路**: いいえ(札と予想3 だけ。予想3 は印・自動購入に使わない)
- **影響**: 前走の相手の札 2 つ(phase255)、予想3(phase268)、3 つの見方の札(phase277)、ハンデ増の札(phase238)→ ‼超危険馬(phase293)の材料。phase255 の 11/14・15 の記録は補わない。
- **触るファイル**: 済み: scripts/site_today_card.py と 4 つの読み手
- **触ると止まる物**: なし(pin_guard の Source に無い。台帳 6 章に 1 行)。戻すときは各 config の start を 2099-01-01 にする(STATUS:41)。
- **別の版で横に作れるか**: 既に別の部品(site_today_card.py)として横に作った形。
- **再検証**: 11/21 の朝に見る: card_2026-11-21.json のそろい、levels と feat の card_sha、ハンデの札の w_now、‼超危険馬の materials(doc:phase282@2026-11-17:39)。
- **先に要る物**: P40
- **これを待つ物**: P131, P30, P41, P45
- **要る窓**: 11/21(土)の本番の朝と夜。過去の窓は要らない。
- **相談待ち**: なし(確かめの日は決まっている)
- **優先**: 待ち: 直しは済み。11/21 の朝の確かめだけ。
- **根拠**: site_today_card.py:1-11,45-67,149-167 code_today / site_handicap.py:87-94 code_today / site_race_level.py:237-276 code_today / site_three_views.py:335-343 code_today / site_yosou3.py:248-256 code_today / yosou3_check.py:108 code_today / jra_live.py:296,307,341-358 code_today / oddscap/morning.py:1-3 code_today / live_launcher.py:388,451-478 code_today / grep(jra_live.py に freeze・predict_modules なし)code_today / doc:phase282@2026-11-17:5,15,39

### P122 中央の通過順位が全頭空のレース(毎開催日 2〜7)

- **判定**: confirmed
- **今のコードの状態**: 当日の結果ページは通過の列が空になる(passing_fill.py:3)。
- 夜の一括(17:30〜23:00、live_launcher.py:396)が、予想の記録の後に表 Corner_Num から埋める(weekend_batch.py:219-224、passing_fill.py:70-90)。
- 表が無いレースと、着順のある馬に 1 頭でも値を作れない馬がいるレースは埋めない(passing_fill.py:5-6,48-54)。
- 前の開催日の空のレースは、次の一括で取り直す(weekend_batch.py:200-216。2026-10-03 から、passing_fill.py:26)。新潟 芝1000m は対象外(:32-35)。
前の調べの「表示だけ」は狭すぎる。予想2 の展開の列は予想のたびに keiba.db から履歴を作り直す(cli.py:408,589。weekend_batch.py:72-73「翌週以降の履歴に要る」)ので、そこにも入る。逆に予想3 は同じレースなら keiba_jv.db の行を先に使う(site_yosou3.py:109)ので、JV の週次の取り込みの後はほぼ当たらない。
当たるのは「次の一括の取り直しより前の朝の予想」で、前の開催日に走った馬だけ。
- **分類**: A(データの遅れ)
- **深刻度**: 小。毎開催日 2〜7 レース(11/14 は 5)。10/12〜11/08 の分は 1 週間以内に全部埋まった(doc:memory passing-fill-skips@2026-11-14)。予想・判定への影響は未測定。
- **お金の経路**: いいえ
- **影響**: 結果の後の 4 角の図、当日の前残り(phase254)、次の予想2 の展開の列(該当の馬だけ)
- **触るファイル**: scripts/weekend_batch.py か、新しい取り直しの道具(地方の phase262 と同じ形)
- **触ると止まる物**: weekend_batch.py・passing_fill.py は固定の外(登録のファイル名に一致なし)。netkeiba への取得が増えるので、外部アクセスの方針(間隔・1 日の上限)の確認が要る。
- **別の版で横に作れるか**: 取り直しだけの新しい道具として横に作れる(parser.py・cli.py は変えない。phase60 と同じ形)。
- **再検証**: なし(埋まった後の値は学びと同じ)
- **要る窓**: 不要
- **優先**: 低: 1 週間以内に埋まり、主に表示に効く(メモ「急がない」)
- **根拠**: passing_fill.py:3-6,26,32-55,70-90 code_today / weekend_batch.py:71-77,200-229 code_today / live_launcher.py:396 code_today / site_yosou3.py:91-113 code_today / cli.py:408,589 code_today / doc:memory passing-fill-skips@2026-11-14 / doc:audit_factor_coverage_2026-11-17@2026-11-17:179(keiba.db の通過順 99%)

### P123 中央の天候の値の食い違い(phase290 で直し、毎日 00:30 の直し直し)

- **判定**: resolved
- **今のコードの状態**: weather_fix.py が、keiba.db の races.weather(中央・2026-10-24 以降)を keiba_jv.db の値に、食い違う所だけ直す(weather_fix.py:7-14,39-46,53-60)。夜の一括の取り直しでアイコンの値に戻るので、毎日 00:30 に直し直す(タスク keiba-weather-fix)。
根本(取り直しで上書きされること)は残る。取り直しの夜から 00:30 まで、また JV の週次の取り込み(月 21:00)より前の週末のレースは、アイコンの値のまま。
races.weather を読む予想・札は無い(src で weather を使うのは jvdata・parser・replay・storage だけ)。画面の天候は data/weather_live から出す(site_weather.py:4-7)。タスクが毎晩動いているか(data の記録)は読んでいない。
- **分類**: A(データ)
- **深刻度**: 小。公式と 6 割しか合わない(doc:README@2026-11-15:284)。11/15 に 73 レースを直した(同)。予想・札・前向きの記録は天候を使わない(doc:phase290_weather_fix_design@2026-11-15:18)。
- **お金の経路**: いいえ
- **影響**: keiba.db の races.weather を読む研究(phase286・306 など)と、races を丸ごとハッシュする新しい固定(D7)
- **触るファイル**: scripts/weather_fix.py(済み)。根本を直すなら結果の取り込み(parser.py か cli.py)
- **触ると止まる物**: weather_fix.py は固定の外。parser.py は T3 の基準・K1(h106_rebase_1.json)。cli.py は T3 と STATUS 4 章。
- **別の版で横に作れるか**: 今の形が既に横の直し(取り込みは変えていない)。
- **再検証**: なし。11/22・23 の朝に status を見る(週の取り直しの後の直し直し)。
- **要る窓**: 不要
- **相談待ち**: なし
- **優先**: 低: 直しは済み、確かめの日を待つだけ
- **根拠**: weather_fix.py:1-14,37-60 code_today / grep(src の \bweather\b は 5 ファイル)code_today / site_weather.py:1-10 code_today / doc:phase290@2026-11-15:7-8,14,18 / doc:README@2026-11-15:284

### P124 天気・当日の馬場が予想にほぼ入っていない

- **判定**: confirmed
- **今のコードの状態**: - 予想1: 重み general に馬場の列が無い(model.py:25-32)。
- 予想2: 予想1 由来の track_condition_aptitude の 1 列だけ(model_v2.py:43-45,210、係数 0.0223 は config/model_v2.json:648)。
- 時計の基準(time_index)は過去の走の馬場で分けるだけで、今日の馬場は入らない(features.py:337-346)。
- 地方の予想: 今日の馬場を読まない。nar_model.py:288 は学びの側の時計の鍵で、予想の材料(:255-265)に馬場は無い。
- 天候はどのモデルも読まない(grep)。当日の天候・馬場は画面だけ(config/weather_display.json:3 の start 2026-11-21)。
監査の表 :147 は「nar.py:288」と書くが、正しくは nar_model.py:288。
- **分類**: B
- **深刻度**: 中(大きさは未確定)。
- 予想1 は、予想ページの馬場の切り替えで 347 ページすべて変化 0(doc:audit_factor_coverage@2026-11-17:147)。
- 中央の道悪で、予想2 の ◎ の見込みが甘い向き(doc:phase286、P28)。
- 地方は、同じ馬場での実績をオッズがおおむね織り込み、予想は織り込めていない(doc:STATUS@2026-11-17:44、phase308)。
- 地方の崩れ D +1.58pt [−0.12, +2.97](doc:phase306@2026-11-17 12 章)。
- **お金の経路**: 今は替わらない。直すときは、予想1・予想2 の確率 → 買い判定の札・目安の買い・上がり好走のワイドの ◎ に入りうる(phase297・313 は表示だけの設計)。
- **影響**: 予想1・予想2・地方の予想の確率、荒れの札、目安
- **触るファイル**: 中央は phase297(表示の数字の割り引き、横の部品)、地方は phase313(site_nar の表示の足し引き)。モデルに入れるなら features.py・model.py・model_v2.py・nar_model.py。
- **触ると止まる物**: features.py・model.py・model_v2.py は凍結 main。features.py は v3・K1 にも入る。nar_model.py は K1(h106_rebase_1.json)。表示の横の部品(phase297・313)は固定の外だが、phase305 の登録の部品・道具に触ると止まる(pin_guard の phase305)。
- **別の版で横に作れるか**: できる。phase297・313 は r["horses"] と印を変えない、表示の足し引きとして横に作る設計。
- **再検証**: 荒れの札の線(P24)、phase312 の係数(P29)、phase305 の z1(P59)
- **先に要る物**: P27
- **これを待つ物**: P28, P61, P29
- **要る窓**: 中央は過去の窓の残りが少ない(P109)。地方は取り置き 2026-07〜09 と取り合う(P103)。
- **相談待ち**: phase313 の注記の言葉と始める日(見本の後、doc:phase313_nar_going_record_shift_design@2026-11-18:41)
- **優先**: 待ち: 中央は phase297(11/21 の後に作る)、地方は phase313(Fable のレビュー 11/19 07:00 の後)
- **根拠**: model.py:25-32 code_today / model_v2.py:43-45,210,364 code_today / config/model_v2.json:648 code_today / features.py:273-277,337-346 code_today / nar_model.py:255-265,284-292 code_today / config/weather_display.json:3 code_today / doc:audit_factor_coverage@2026-11-17:147 / doc:phase306@2026-11-17 12 章 / doc:STATUS@2026-11-17:43-44

### P125 取消と中止の見分けが 5 か所で別々に書かれている

- **判定**: confirmed
- **今のコードの状態**: 前の調べの「5 か所」より多い。
同じ決まり(着順なし・オッズなし = 取消、着順なし・オッズあり = 中止)を別々に書く所:
- results_rules.py:19-22、model_v2.py:94-103
- site_race_level.py:133、site_yosou3.py:111-113、phase311_a1_rule_compare.py:49-51
- nar_model.py:354(地方はオッズの有無だけ)
JV の印で書く所:
- jvdata.py:238-239、yosou3_features.py:51-52
- site_handicap.py:25、site_race_level.py:29、site_unwon.py:41、phase214・phase294
ほかの扱い:
- 予想1 の履歴は、着順の空いた馬が 1 頭でもいるレースを丸ごと外す(backtest.py:142、backtest_bets.py:110)。
- 発走前はオッズ表示の印で外す(odds.py:72,178、cli.py:317-320。JRA が元なら外さない cli.py:303-307)。地方の出馬表は Cancel の class と語(nar.py:191,212)。
今の約束では、予想1 以外は同じ答えになる(jvdata.py:236-258 は JV の abnormal を results_rules の約束に写す)。失格は中止の側(jvdata.py:239,247)。results_rules は phase135 で凍結の外の物だけ寄せた(results_rules.py:1-5)。
- **分類**: A(定義の写し)
- **深刻度**: 中。本番の食い違いは予想1 の件(= P01)。予想1 の取消の扱いを替えると ◎ が 74/456(16.2%)替わり、障害は 9/17(doc:phase311_central_output_fix_design@2026-11-18 1(b))。他の写しどうしの食い違いは、コードを読んだ限り今は無い。
- **お金の経路**: 予想1 の件だけ「はい」(買い判定の札)。他の写しは札と表示だけ。
- **影響**: 予想1(P01)、予想3、前走の相手の札、ハンデの札、来にくい人気薄の札、地方の予想(P57)、研究の物差し
- **触るファイル**: results_rules.py に寄せる(固定の外の物から)。予想1 の件は backtest.py(P01)。
- **触ると止まる物**: - model_v2.py: 凍結 main。
- backtest.py: T3 の基準。
- jvdata.py: phase233 の登録(reports/phase233_logs/registration.json、rebase なし)。site_unwon.py も phase233 の登録の部品。
- nar_model.py: K1。
- yosou3_features.py・site_yosou3.py: 予想3 の版。
- results_rules.py・site_handicap.py・site_race_level.py: 固定の外。ただし phase255 などの記録の部品なので、途中で答えが替わらないことを確かめる。
- **別の版で横に作れるか**: 振る舞いを変えずに共通の関数を横に足し、テストで同じ答えを見張る形(phase135 と同じ)。
- **再検証**: 振る舞いを変えなければ要らない。予想1 を直すなら P01 の当て直し。
- **先に要る物**: P01
- **これを待つ物**: P57, P127, P128
- **要る窓**: 寄せるだけなら要らない(同じ答えのテストで済む)。
- **相談待ち**: phase311 Q1(予想1 の取消・中止の扱い)
- **優先**: 低(寄せるだけ)。予想1 の件は P01 の優先に従う。
- **根拠**: results_rules.py:1-28 code_today / model_v2.py:94-103 code_today / backtest.py:140-143 code_today / backtest_bets.py:110 code_today / nar_model.py:350-356 code_today / yosou3_features.py:51-52 code_today / site_yosou3.py:91-113 code_today / site_race_level.py:29,133 code_today / site_handicap.py:25 code_today / jvdata.py:236-258 code_today / nar.py:191-213 code_today / odds.py:72,175-179 code_today / cli.py:303-320 code_today / doc:phase311@2026-11-18 1(b)

### P126 地方の通過順・馬場の欠け 12%・朝の馬場「−」79%、含水率の表の止まり、確定オッズ O1 を取り込みで捨てる

- **判定**: partly
- **今のコードの状態**: - 地方の通過順: 表 Corner_Num から作る。見出しがコーナーでない・記載が無いと全頭 None、一部だけの値は作らない(nar.py:83-94)。
- 馬場が空の走は、時計の鍵が別の群になる(nar_model.py:288)。
- 朝の予想の行の馬場は出馬表の値(nar_predict.py:214-215,228)で、地方の予想の計算には入らない。phase313 は phase289 の発走前の記録を使い、無ければ動かさない(doc:phase313@2026-11-18:9)。
- 含水率の表 data/jra_baba/baba.csv: 最終更新は 2026-10-03(ファイルの日付だけ見た)。scripts(archive 以外)と src に読み手・書き手は無い(grep 0 件)。
- O1 は前の調べの言い方より狭い。keiba_jv.db の取り込みは O1 を捨てる(jvdata.py:489-494 → skip_O1)。一方、過去の取り込み(scripts/jvhist/load.py:7,30,63-65)は確定の O1 を odds_final に残し、確定の単勝・人気は SE に入る(jvdata.py:231)。捨てているのは keiba_jv.db の複勝などの確定オッズ。
- 「馬場の欠け 12%」は文書どうしが食い違う。監査:86 は 12%、phase306 設計:99 は評価の群で「欠け 0」、同:10 は「不良 12%」。取り違えの疑いがあり、DB を開かないので確かめられない。
- **分類**: A+B
- **深刻度**: 小〜中(未測定)。
- 地方の通過順の欠け 12%(地方 88%、doc:audit_factor_coverage@2026-11-17:179)。
- 朝の馬場「−」は 1,839 行中 1,453(doc:phase306_history@2026-11-17:7)。
- 馬場の欠け 12% は確かめられない。
予想・判定への大きさは未測定。
- **お金の経路**: 間接。通過順の欠けは地方の予想の front(中立になる)に入り、◎・判定に効きうる(量は未測定)。朝の馬場・含水率・O1 は入らない。
- **影響**: 地方の予想の front と時計の z、phase313 の群(発走前の馬場が無いレースは動かさない)、研究の材料
- **触るファイル**: 通過順を埋め直すなら src/keiba_ai/nar.py と取り直しの道具。O1 は jvdata.py の load_record。含水率は取る道具(新しく)。
- **触ると止まる物**: nar.py は K1(h106_rebase_1.json)と地方 v4 の登録(nar_v4_registration.json)。jvdata.py は phase233 の登録。地方のデータを埋め直すと nar_model.json の当て直しになり、phase305 の model_sha256 の守りで止まり、phase183 の母集団が替わる。含水率の取得は外部アクセスの方針の確認が要る(CLAUDE.md 4)。
- **別の版で横に作れるか**: 埋めた値を別の表・別の DB に置き、今の keiba_nar.db を変えない形なら横に作れる。O1 も keiba_jv.db とは別の表に取り込める。
- **再検証**: 地方の予想の当て直し(nar_model.json)、表示の補正 g・判定の基準・木の札・phase305・313 の量
- **これを待つ物**: P61, P59
- **要る窓**: 地方の開発の窓 2023-10〜2026-06 は使用済み。取り置き 2026-07〜09 は v5 の最終の検証に取ってある(P103)。
- **相談待ち**: phase313 の注記の言葉と始める日(見本の後)
- **優先**: 低: 今の予想は朝の馬場・含水率・O1 を読まない。通過順は地方の作り直し(v5、2027-04)の材料。
- **根拠**: nar.py:83-94 code_today / nar_model.py:255-265,288 code_today / nar_predict.py:209-230 code_today / jvdata.py:231,489-494 code_today / scripts/jvhist/load.py:7,27-31,63-65 code_today / grep(jra_baba・baba.csv の読み手なし)code_today / doc:audit_factor_coverage@2026-11-17:86,148,179,511,526 / doc:phase306_nar_going_check_design@2026-11-17:10,99 / doc:phase306_history@2026-11-17:7 / doc:phase313@2026-11-18:9

### P127 JRA 公式のオッズが元のとき、取消の印の馬を確率から外さない(要確認)

- **判定**: confirmed
- **今のコードの状態**: JRA 公式のオッズが元のときは、取消の印の馬を確率から外さない(cli.py:303-307 は知らせるだけ。:317-320 は元が JRA の物を除外の集合に入れない)。これは設計どおり(jra_odds.py:9「表示は未確認のため外さない」、cli.py:305「設計 6.2 仕様」)で、仕様との食い違いではない。
JRA を先に試すのは既定の fetch_best_odds だけ(cli.py:274-278、odds_fetcher.py:228)。
- 本番の jra_live は netkeiba だけ(jra_live.py:272-276)。
- 夜の一括・T3 の朝・回帰はオッズを取らない(weekend_batch.py:141、oddscap/morning.py:156,162、regression_snapshot.py:49)。
当たるのは手の predict(cli.py:1336-1349)と、その影の記録(cli.py:1044-1046 は同じ snapshot を渡す)。手の予想を記録すると is_primary=1 の行になる(cli.py:1032)ので、当日の出馬表の元(site_today_card.py:51 の一番早い行)にもなりうる。
- **分類**: A(設計どおりの既知の制限)
- **深刻度**: 小。本番の自動の経路では起きない。手の予想では取消の馬が勝率に残り、他の馬の勝率が薄まる(件数は未測定)。
- **お金の経路**: いいえ(手の予想だけ。自動購入と札の材料は jra_live の行)
- **影響**: 手で走らせる予想の勝率・買い目・記録
- **触るファイル**: src/keiba_ai/cli.py:319(除外の条件)。または jra_odds.py の取消の読み(表示の形を確かめてから)
- **触ると止まる物**: cli.py は T3 の基準・STATUS 4 章・凍結 main の回帰の決まりに当たる。jra_odds.py・odds_fetcher.py は T3 の基準の一覧に無い。
- **別の版で横に作れるか**: 手の predict の入口で netkeiba を先にする引数を足せば、predict_race の中は変えずに済む(ただし触るのは同じ cli.py)。
- **再検証**: なし(本番の記録は替わらない)
- **先に要る物**: P125
- **要る窓**: 不要。JRA の取消の表示を確かめるには、取消のある開催日に公式の表示を 1 回見る(外部アクセス)。
- **優先**: 低: 本番の経路に無い
- **根拠**: cli.py:266-320,1031-1049,1336-1349 code_today / jra_odds.py:1-10 code_today / odds_fetcher.py:228 code_today / jra_live.py:272-276 code_today / weekend_batch.py:141 code_today / oddscap/morning.py:155-162 code_today / config/predict_modules.json(modules)code_today

### P128 オッズ表示の取消の印に「中止」を含む(要確認)

- **判定**: confirmed
- **今のコードの状態**: odds.py:72 の _SCRATCH_MARKERS が「中止」を含み、parse_odds_text(:175-179)で取消と同じ is_scratched になる。使うのは netkeiba のオッズ表(odds.py:228)と手の --odds(:340)。netkeiba が元なら確率から外す(cli.py:317-320,370-373)。
取消と中止を分ける約束(results_rules.py:19-22、model_v2.py:94-99)と言葉が違う。
発走前のオッズのセルに「中止」が出るかはコードからは分からない。本番の jra_live は確定オッズの予想を記録しない(jra_live.py:303-304)ので、発走後の「中止」の表示が記録に入る道は見当たらない。
- **分類**: A(言葉の不一致)
- **深刻度**: 小。本番の影響は見込めない(件数は未測定)。
- **お金の経路**: いいえ(見込み)。理論上は、netkeiba の行で「中止」と読まれた馬が確率から外れる。
- **影響**: 発走前の取消の除外、事後検証モードの手の予想
- **触るファイル**: src/keiba_ai/odds.py:72
- **触ると止まる物**: odds.py は T3 の基準に入る(config/predict_modules.json に keiba_ai.odds)ので、許可つきの作り直しが要る。凍結 main・登録のファイル名には無い。
- **別の版で横に作れるか**: odds.py の 1 行の定数なので、横に作るのは難しい。直さずに、results_rules の約束の側に「オッズ表示の中止は取消に数える」と書く手はある。
- **再検証**: T3 の基準の作り直しだけ
- **先に要る物**: P125
- **要る窓**: 不要
- **優先**: 低
- **根拠**: odds.py:71-73,175-179,228,340 code_today / cli.py:317-320,370-373 code_today / results_rules.py:19-22 code_today / jra_live.py:303-304 code_today / config/predict_modules.json code_today

### P130 夜の点検で test_phase154_reads_api が負荷のときだけ落ちる

- **判定**: confirmed
- **今のコードの状態**: 閲覧サーバーは、本文を読む前に断る経路がいくつもある。
- Host が違えば send_error(421)(site_server.py:186-190)。
- Content-Type・Origin・Sec-Fetch-Site で 415・403(:230-240 → :268-271)。
- 送り手の数で 429(:272-276)、長さで 413/400(:279-284)、POST の 404(:264-266)。
本文を読むのは :286 の _read_body だけ。直しは入っていない(最後のコミットは 06e763d、phase261)。
- **分類**: A(テスト・サーバー)
- **深刻度**: 小。11/13・14 の夜の点検で 2 晩続けて 1 回落ち、やり直しで通った(doc:memory night-check-flaky-reads-api@2026-11-14)。
- **お金の経路**: いいえ
- **影響**: 夜の点検の判定(flaky として残る)、閲覧サーバーの断り方
- **触るファイル**: scripts/site_server.py(断る前に MAX_BODY 以下の本文を読み捨てる)か、tests/test_phase154_reads_api.py(10053 のときにやり直す)
- **触ると止まる物**: 固定の外(pin_guard の Source にも、登録のファイル名にも無い)。サーバーの変更は 8765 の起こし直しまで反映されず、止めるのはユーザーの確認の後(doc:memory site-deploy-paths)。
- **別の版で横に作れるか**: テストの側だけ直せば、サーバーに触らずに済む。
- **再検証**: 夜の点検を数晩見る
- **要る窓**: 不要
- **優先**: 低
- **根拠**: site_server.py:10-11,37,186-199,230-290 code_today / git log scripts/site_server.py(06e763d)code_today / doc:memory night-check-flaky-reads-api@2026-11-14

### P131 11/21 に初めて本番で動く経路が一度に重なる(予想3・目安の買い・初ブリンカー・超危険馬・当日の出馬表・天候の画面・ばんえいの結果)

- **判定**: confirmed
- **今のコードの状態**: start が 2026-11-21 の設定が 7 つある: config/yosou3.json:4、gauge_buy.json:4、first_blinker.json:4、super_danger.json:5、weather_display.json:3、weather_live.json:3、banei_result_live.json:3。
three_views.json:4 は 11/15 だが、当日の出馬表(phase282、設定の日付なし)がそろうのは 11/21 が初めて。
11/15〜18 に始めた物も重なる(central_jockey_track 11/15、nar_kochi_kouryu 11/16、nar_bancho 11/17、nar_venue_shift from 11/18)。
つながり:
- 当日の出馬表 → 予想3・3 つの見方・前走の相手・ハンデ → ‼超危険馬。
- 目安の買いは R9 → 目安 2(予想1 の発走前の行)。
- **分類**: 運用(A〜C の外)
- **深刻度**: 中。1 つが壊れたとき、原因を分けにくい(数字は無い)。
- **お金の経路**: はい(目安の買い 複勝は買い判定の札。自動購入には入らない)
- **影響**: 中央の画面全般、予想3・‼超危険馬・目安の買いの記録、天候の画面、ばんえいの画面
- **触るファイル**: 戻すときは各 config の start を 2099-01-01 にし、台帳に 1 行
- **触ると止まる物**: start を変えると、その記録の数え始めが替わる(台帳に 1 行)。この 7 つの config が登録の固定に入っているかは確かめていない(phase305 の設定は pin_guard の対象)。
- **別の版で横に作れるか**: 始める日を 1 つずつ別の日にずらせば分けられる。
- **再検証**: 各設計書にある、11/21 の朝・夜・翌朝の確かめ
- **先に要る物**: P121, P42, P11
- **要る窓**: 11/21〜23 の本番
- **相談待ち**: 予想3 を画面の主にするか(phase311 B-4、11/23 以降に聞く)
- **優先**: 高: 期日が 3 日後。11/21 の朝に見る順を決めておく(直す物は無い)。
- **根拠**: config/yosou3.json:4・gauge_buy.json:4・first_blinker.json:4・super_danger.json:5・weather_display.json:3・weather_live.json:3・banei_result_live.json:3・three_views.json:4・central_jockey_track.json:4・nar_kochi_kouryu.json:4・nar_bancho.json:2・nar_venue_shift.json:5 code_today / site_today_card.py code_today / doc:STATUS@2026-11-17:28,41

## 確かめの中で新しく見つかった問題

### N-B1-1 当日の偏りの効き方が、古い設計書では向きが逆に書かれている

- 分類 A・深刻度 小(研究の読みの前提。本番の予想は変わらない)
- phase43 設計 l.235 と phase55 設計 l.34 は「本番の A1 は同じ日の先のレースの track_bias を使う」と書くが、コードでは本番が常に中立(当日を丸ごと外す)。逆に archive/phase70 設計 l.23 は線と温度と同じ逐次の経路(optimize.build_training_rows)の上で「track_bias(過去は常に中立)」と書くが、その経路は 1 レースごとに更新するので、枠番が DB に入っている限り再現の側では効く(DB の枠番の入り方は今日は読んでいない)。phase43 の予想1 の比べ、phase55 の材料の群の比べ、M005 の手の重みの比べの読みの前提に効きうる。phase55 l.34 は「要確認」としていて、確かめた記録は今日の grep では見つけていない
- 根拠: cli.py:224,352 code_today / backtest.py:132-136 code_today / optimize.py:109-156 code_today / backtest_bets.py:104-145 code_today / doc:phase43_h010_jockey_condition_design l.235 / doc:phase55_feature_group_comparison_design l.34,127 / doc:archive/phase70_manual_weights_design l.8,23

### N-B1-2 model_v2.json の calibration.a1 は、予想1 の本番の決まりで作られておらず、本番の予想1 も読まない

- 分類 A・深刻度 小(設計書の作業の範囲の誤り。予想には効かない)
- phase311 2 章の A-2 は「config/model_v2.json の calibration.a1 の作り直し」を挙げ、前の調べも「丸ごと外す履歴で作られている」とした。実際は、予想2 の学びの中で、予想2 の日ごとに更新・馬ごと・障害を外した履歴の上の予想1 に当てた値(比べる相手の補正)で、本番の予想1 で計算する回は λ=1 で β は betting_rules.json から取る。src・scripts に calibration.a1 の読み手は無い。A-2 で model_v2.json に触ると凍結 main(model_freeze.json:11)と v3 の登録(v3_forward_registration.json:25)を余計に止めるので、作業の一覧から外せる。P12(phase311 5c の記述の違い 3 点)と重なるかもしれない
- 根拠: model_v2.py:426-474 code_today / train_v2.py:74-85,219-245 code_today / config/model_v2.json:201-211 code_today / cli.py:256-261,398 code_today / doc:phase311_central_output_fix_design@2026-11-18 2 章 A-2(l.25)

### N-B1-3 線と温度の再現は DB の短い騎手名で騎手の成績が効き、本番の予想1 は出馬表の長い名前で多くの騎手が中立になりうる(P02 と同じ形の食い違い)

- 分類 A+C・深刻度 未測定(判定の線と信頼度の位置がずれる向き。確率の順位も、騎手の値が中立になる分だけ変わりうる)
- 本番の予想1 で計算する回は出馬表の名前のまま騎手の成績を引く(phase265 で直したのは予想2 で計算する回だけ)。DB の名前は「印 + 3 文字まで」なので、3 文字を超える名前の騎手は成績が見つからず 0.5 になる。一方、見送りの線と温度を作った再現(load_race_cases・build_training_rows)は DB の名前で引くので騎手の成績(重み 0.10)が効いていた。本番の点数の広がりが再現より狭くなる向きで、本番の見送り 75〜78% が設計の見込み約 60% より多い理由の候補の 1 つ(P02 の当日の偏りと同じ向き。大きさは未測定で、原因の確かめではない)。P120 の予想1 側の帰結で、P120 は「意図して残す」とされているが、線と温度との食い違いとしての記録は今日の grep では見つけていない
- 根拠: cli.py:378-394,418-420 code_today / jockey_names.py:1-31 code_today / backtest_bets.py:118-123 code_today / optimize.py:109-124 code_today / features.py:250-251 code_today / doc:deep_dive_2026-10-28_logs/lenses/L2.json:304 / doc:memory jockey-name-mismatch(phase265)

### N-B2-1 札「買われすぎの本命」(R9)が予想1 の 1 位であることを画面で示す予定が入っていない

- 分類 A・深刻度 小(表示の言葉だけ。お金の経路には入らない。札の言葉はユーザーに先に聞く決まり、memory site-plain-wording・phone-tags-short)
- phase266 の設計 11 章(分かっている弱み)は「札の材料は予想1 のまま。画面の ◎(予想2)とずれることがある → 札の説明に『前の予想で 1 位』と書く」と決めている。今日のコードでは、R9 の画面の言葉は「買われすぎの本命」(site_fade.py:35)だけ。scripts の中に「前の予想で」「予想1 で 1 位」に当たる言葉は無い(grep で 0 件。出たのは「発走前の予想で」の別の文だけ)。11/14 から画面の ◎ は予想2 なので、札の「本命」が画面の ◎ と別の馬を指すと、そのまま読み違える。11/21 からは、この札が目安の買い 複勝の選びにも入る(P11)。
- 根拠: doc:phase266_central_screen_gauge_design.md:89@2026-11-11 / site_fade.py:31-35 code_today / scripts で「前の予想で 1 位」「買われすぎ」を grep(site_fade.py:35 だけ)code_today / reports で「前の予想で 1 位」を grep(phase266:89 だけ)code_today

### N-B2-2 部品の地図(components の [screen] 予想1 の発走前の行)の「凍結のハッシュが変わると…札の人気・予想3 のオッズ・当日の出馬表も一緒に欠ける」は誤り

- 分類 C(依存の見積もりの誤り)・深刻度 小(文書・地図の直し。コードの動きは変わらない)
- 凍結で止まるのは夜の一括(batch の行、weekend_batch.py:55-63)と T3 だけ。T3 が書くのは odds の DB の morning_predictions で、keiba.db の predictions ではない(oddscap/morning.py:168-192)。札の人気・予想3 のオッズ・当日の出馬表・v3 の H1 が読むのは、jra_live が書く pre・auto の行(site_signals.py:106、site_yosou3.py:383、site_today_card.py:51、v3_forward.py:176)。jra_live には凍結の照合が無いので、凍結が合わなくても運び手は欠けず、新しい中身で流れ続ける。A-2 の影響を見積もるとき、「欠ける」と「混ざる」を取り違える恐れがある(P40・P12・P105 の材料)。
- 根拠: oddscap/morning.py:114-192 code_today / weekend_batch.py:44-63 code_today / jra_live.py:260-311(freeze の grep 0 件)code_today / site_signals.py:102-110・site_yosou3.py:380-389・site_today_card.py:45-67・v3_forward.py:170-182 code_today / 作業場所 components.json の [screen]「予想1(A1)の発走前の予想の行」の if_changed

### N-B2-3 予想の記録の DB の構造を直すと v3・K1・T3 が止まる(P13 の直し方の制約)

- 分類 A(記録の仕様の穴の直し方の制約)・深刻度 小(直し方の選びに効くだけ)
- predictions に版の列を足すと src/keiba_ai/storage.py に触る。storage.py は v3 の登録、K1(h106_rebase_1.json・h106_registration.json)、T3 の基準(predict_modules.json)の固定の対象。触ると 3 つとも止まり、DB の構造の変更として CLAUDE.md でレビュー必須になる。一方 tracking.py・jra_live.py はどの固定にも無い。版の印は、jra_live が別ファイルに書く形(横の版)なら、何も止めずに入れられる。前の調べ(M-a1-12・M-decide-7)の「model_kind か版の列を分ける設計が要る」は、この制約を書いていない。
- 根拠: reports の registration・rebase・fixed の json の走査(storage.py は v3_forward_registration.json・h106_rebase_1.json・h106_registration.json にあり、tracking.py・jra_live.py はどこにも無い)code_today / config/predict_modules.json(keiba_ai.storage → src/keiba_ai/storage.py)code_today / CLAUDE.md レビューの節(DB の構造はレビュー必須)

### N-B3-1 結果のページの「見方」の説明が、11/14 の画面の替えの後も「本命の予想は A1、v2 は比較用(確認期間で採用を判定中)」のまま

- 分類 A・深刻度 小(表示の言葉だけ。予想・判定・お金に影響なし)
- site_trends.py の guide_cards_html(結果のページの「見方」、build_site.py:1709 で出す)の「3着内率と印」の文が、予想2 が中央の画面の印になった 11/14(phase266)の後も「v2 は比較用」「確認期間で採用を判定中」と書いている。phase266 の設計は変える物に「見方の文」を挙げていた(72 行)が、site_trends.py は phase251 の分割(06c0ba2)の後に変わっていない。日のページの見出しは new で分けて切り替え済み(build_site.py:912-917)なので、残ったのは見方の説明だけ。「調べの状態の断りを画面に書かない」という決め(11/14)とも合わない。同じ段落の「◎○▲△☆ は3着内率の順の1〜5位」は phase312 が入ると 4 割のレースで成り立たなくなる(P21)
- 根拠: scripts/site_trends.py:52-54 code_today / git log -- scripts/site_trends.py(06c0ba2 だけ) code_today / scripts/build_site.py:912-917・1709 code_today / doc:phase266_central_screen_gauge_design@2026-11-11(34・72 行)

### N-B4-1 3 つの見方の B は、予想3 のモデルの sha を照らさない

- 分類 A・深刻度 小(表示と記録だけ)
- site_three_views.compute が照らすのは、自分の係数の sha(model_sha256)と列の関数の sha(fn_sha)だけ。予想3 のモデルと材料の sha は記録に残すが(y3_model_sha・y3_feat_sha)、照らさない。P41 と合わせると、予想3 のモデルや依存の部品が替わったとき、札「3 つの見方がそろう」の B は黙って替わる。記録には残るので、後から版を分けることはできる。
- 根拠: scripts/site_three_views.py:474-480,513-514,546 code_today / config/three_views.json:4-6 code_today

### N-B4-2 3 つの見方の C の馬場は、発走前ずっと朝のページの馬場

- 分類 A・深刻度 小(1 列。量は未測定)
- 発走前は keiba.db に当日の races の行が無く、race_going は予想のページの going に落ちる。そのページ(viz/predict_<rid>.html)を書くのは jra_live の morning の回だけ。そのため日中に馬場の発表が稍重→重と替わっても、C の馬場の列は朝の値のまま。予報の値のこともある。発走の後は compute を呼ばず、記録の札を出す。そのため前の調べの「結果の後は races の馬場に替わる」は、画面の札には当たらない。
- 根拠: scripts/site_three_views.py:405-423 code_today / scripts/jra_live.py:309-310,361-367,491 code_today / scripts/site_race.py:589-591 code_today / scripts/site_three_views.py:566-590 code_today

### N-B5-1 地方の判定・買い目A の組の確率の λ2・λ3 は今の nar_model.json を読み、予想の行の版を照らさない。サイトを作るたびに過去の全日を作り直すので、地方の予想を当て直すと過去の判定・買い目A・成績が黙って替わる

- 分類 A・深刻度 中(潜在。今は実害なし)
- nar_display.evaluate は model_lambdas() で今の config/nar_model.json の calibration を読む。日付の版も、行の model_sha256 との照らしも無い。site_nar._build_nar はサイトを作るたびに nar_predictions の全日の行で judgement と stats_record を呼び直す。そのため nar_model.json を当て直す(例えば v5 を同じパスに置く)と、過去の日の判定・買い目A・的中/外れ・回収率と的中率のページが黙って替わる。phase68 の重大3 は「入力は予想の行と基準の版だけで、結果の後に作り直しても同じ買い目」と決めたが、λ はその外にある。さらに、読めないときや鍵が無いときは λ = 1.0 に黙って落ちる。phase183 の記録は T−10 で jsonl に書いた物なので替わらない。今は nar_model.json が 10/05 から変わっていないので実害は無い。P51 の仲間だが、日付の版が無いぶん g や基準より弱い
- 根拠: src/keiba_ai/nar_display.py:47-52,171-176 code_today; scripts/site_nar.py:1349-1373(全行で stats_record と record_place_trial)code_today; doc:phase68_nar_display_parity_design 67行(重大3)

### N-B5-2 H044 の当たりは DB を読めないと黙って外れ、◎ と判定がその回だけ替わる

- 分類 A・深刻度 小
- nar_lore_adj.load_sire_jra_first は keiba_extra.db の読みに失敗すると空の dict を返し(sqlite3.Error を受けて return)、keiba_hist.db・keiba.db が無ければ飛ばす。そのため、その回のサイトの作りでは H044 が誰にも当たらず、◎ の選び直しも判定も補正なしになる。失敗は数えも記録もしない(record_errors に入らない)。_CACHE はプロセスの中だけ。phase183 の T−10 の行が、たまたまその回の作りで書かれると、◎ と判定が補正なしの値で記録される。当たるのは転入のシルバーステート産駒だけで、量は小さい
- 根拠: src/keiba_ai/nar_lore_adj.py:32-54,57-64 code_today; scripts/site_nar.py:84,444-460 code_today

### N-B6-1 phase313 の「shown() だけを直す」では、馬場だけが当たるレースで「3着内率が最大」「同率」の言葉と注記が足し引きの前のまま残る

- 分類 A(設計と画面の言葉の食い違いの芽)・深刻度 小(表示の言葉。お金・記録には効かない)
- 印のカードは、「3着内率が最大」「同率」の言葉と注記を r.get("venue")(phase305)があるかどうかで分けている(site_nar.py:1097-1105)。レース詳細の注記も venue_note(r) で、r["venue"] の規則の種類だけを見る(site_nar.py:549-558,862)。phase313 の設計 v0.2 は、新しい r["going"] を付けて「site_nar.shown() だけを直す」としている(doc:phase313@2026-11-18:19-20)。テスト 5 本(同:36)にもこの分かれ道は無い。設計どおりに作ると、phase305 の当たらないレースで馬場だけが当たったとき、画面の数字は動くのに ◎ に「3着内率が最大」が付き、注記も「◎ = 3着内率が最大の馬」のまま残る。phase313 は全場で 1 レース約 6 頭に掛かる(同:29)ので、当たるのはほぼ全部のレース。◎ が数字の一番でなくなる割合は未測定。表示だけで、お金・記録には効かない。直すなら設計 3 章に「marks_card の分かれ道と venue_note・862 の注記も r["going"] を見る」を足し、テストを 1 本足す。Fable のレビューの要約に入れるのが安い。
- 根拠: scripts/site_nar.py:549-558,862,1097-1105 code_today; doc:phase313_nar_going_record_shift_design@2026-11-18:19-21,29,36

### N-B6-2 内外の帯の図は、同数のときの帯の決め方がプロセスごとに変わりうる。中央のレース詳細も同じ部品(P65 の原因の候補と範囲)

- 分類 A(表示)・深刻度 小(表示だけ。お金・記録には効かない)
- site_shape.py:114 は、帯の側を max(set(sides), key=sides.count) で決めている。同数のときは集合の並びで決まり、文字列のハッシュは Python のプロセスごとに変わる。そのため作り直しのたびに、帯の言葉と色が「普通」↔「有利/不利」で入れ替わりうる。中央のレース詳細も同じ関数を使う(build_site.py:1375)ので、P65 の「地方 42 ページ」より範囲が広い可能性がある。作り比べの道具 split_compare.py は子のプロセスを PYTHONHASHSEED=0 で動かす(:10,394)ので、その道具の比べではこの揺れが見えない。本番の作り直しで種を決めている所は、リポジトリの追跡されたファイルには無い(タスクの設定は見ていない)。もう 1 つの候補は芝・ダートの色の決め方(site_nar.py:728-748。結果の取り込みの前後で変わりうる)。走らせていないので、どちらが 42 ページの原因かは確認できない。
- 根拠: scripts/site_shape.py:112-114,126-127 code_today; scripts/build_site.py:1375 code_today; scripts/site_nar.py:728-748,778 code_today; scripts/tools/split_compare.py:10,394 code_today; Grep PYTHONHASHSEED code_today

### N-B7-1 phase243 の後も「不明なら STOP で止まる」と書いた文書が残っている

- 分類 A・深刻度 小(文書だけ。動きは変わらない)
- place は 11/08 の phase243 から不明(rc≠0)でも STOP を書かないのに、phase239 の設計書の 4 章の表(l.40「unknown なら STOP で他の戦略も止まる」)と 5 章(l.49「rc ≠ 0 → STOP で全部止まる」)、メモリ phase239-up-wide-plan.md:21「(→ STOP)」が古いまま。phase243 のコミットは phase239 設計書を 2 行だけ直したが、この 2 か所は残った。late_drop.py:516 の注記(P73)と同じ食い違いの文書の側。取消馬の組が unknown で返ったときの影響の見積もり(全部止まる)が今の動き(止まらず上限に数えて次を送る)と逆になる
- 根拠: reports/phase239_up_wide_plan_design.md:40,49 code_today / git show --stat 4f64168(phase239 設計書 2 行の変更)code_today / scripts/ipat_buy.py:381-385 code_today / doc:memory phase239-up-wide-plan.md@2026-11-08 l.21

### N-B7-2 IPATGO の Ver6.00 の扱いが文書で食い違う(2027-01 に自動購入が止まるかが分からない)

- 分類 A・深刻度 小〜中(本当に Ver6.00 が要るなら 2027-01 から中央の自動購入が全部止まる。今は未測定)
- phase218 の設計書は「IPATGO は Ver6.00(それより前は 2027-01 から動かない)」と事実として書き、メモリ phase186-ipat-buy.md:21 は「JRA-VAN のページの最新は Ver5.10(2025/1/18)、Ver6.00 が要るの出所は未確認、入っている ipatgo.exe の日付は 2025-01-13」としている。どちらが正しいかで、2027-01 から中央の自動購入と手の buy の全部が動かなくなるかが変わる。版は ipat_buy.py check(ログインなしで version を呼ぶ)で分かるとメモリにあるが、確かめた記録は見つからない(この係では走らせない)
- 根拠: doc:phase218_ipat_auto_design l.68 / doc:memory phase186-ipat-buy.md@2026-11-05 l.18,21 / scripts/ipat_buy.py:10(check の使い方)code_today

### N-B8-1 pin_guard の H003・H009b の見張りは、HEAD とステージを比べるときも作業ツリーの forward_guard.py の SPECS を読む

- 分類 A・深刻度 小〜中。H003・H009b の判定(2027-04-16 の後)の守り。SPECS を手で書き換える場合だけ起きる。数字は未測定。
- _forward_guard は渡された View(HEAD かステージ)を使わず、作業ツリーの scripts/forward_guard.py を import して SPECS を読む(pin_guard.py:156-171。:10 の説明にも書いてある)。そのため staged では、HEAD 側とステージ側の固定の値が同じ作業ツリーの SPECS になる。
こうすると素通りできる。
1. h003_forward.py などの固定の対象をステージで変える。
2. forward_guard.py の SPECS を作業ツリーだけで書き換え、コミットしない。
3. staged は通り、ログも残らない。
4. 毎時の check も作業ツリーどうしなので一致する。
5. forward_guard.check の未コミットの確かめは SPECS に書いたパスだけで、forward_guard.py 自身を含まない(forward_guard.py:141-144)。そのため判定の run の守りも通り、guard_*.json に HEAD が残るだけ。
P91 よりもう一段弱く、固定の元の変更がコミットにすら入らない。
- 根拠: scripts/pin_guard.py:10,156-171,287-293 code_today。scripts/forward_guard.py:137-166 code_today

### N-B8-2 評価の順番の補い(eval_order check --run)も印の出現数で数えるので、手順を書き写した行が台帳に 1 本増えると、開始の行なしで通る

- 分類 A・深刻度 小。P90 の補いの弱さで、効くのは 2027-03 以降の look・run。数字は未測定。
- eval_order.py:269-273 は「台帳の中の印の出現数 > ledger_baseline」で開始の行が足されたと読む。今の 7 つの印は、どれも「look の前に『…の開始の行』を書く」という手順の文の中に出ている(台帳 97・158・291・336・352・465 行)。台帳には、直しや注の行で同じ手順を書き写す習い(例: 574〜576 行の「1 つ上と同じ」)がある。注の行で印の文字をもう 1 回書くと、出現数が 2 になり、本物の開始の行が無くても check --run が通る。基準の数を持つ config/eval_order.json も固定の外。
強い形の前例はある。paddock/repro3b.py:314-327 は、最後の開始の行に道具・設定の sha が入っていることと、その後に無効の行が無いことを確かめる。
- 根拠: scripts/eval_order.py:14-16,269-273 code_today。config/eval_order.json の ledger_baseline(7 つが 1) code_today。oos_ledger.md の 97・158・291・336・352・465 行の文脈 code_today。scripts/paddock/repro3b.py:314-327 code_today

### N-B10-1 phase311 5d の比べの道具は DB の騎手名で引き、本番の予想1 と別物

- 分類 A(測り方と本番の食い違い)・深刻度 小
- phase311_a1_rule_compare.py は keiba.db の entries の jockey_name(印 + 3 文字)で予想1 の履歴を作り、採点する。本番の予想1 は出馬表の長い名前で引き、ルメール・Ｃデムーロなど 4 文字以上の騎手は既定値になる。5d の「今の決まり」の腕は、この食い違いを含まない。2 つの腕の差(取消の扱いの効き目)は同じ名前の上なので向きは保たれるが、「今の本番の姿」の数字としては読めない。phase311 1(b) で記録と ◎ が 91% しか合わない件(P09)の原因の候補にもなるが、1(b) の道具はリポジトリに無いので確かめられない。
- 根拠: scripts/phase311_a1_rule_compare.py:1-17,86-94 code_today / cli.py:383,420 code_today / doc:phase311_central_output_fix_design@2026-11-18:12,16,97

### N-B10-2 予想1 の回の展開の隊列も出馬表の騎手名で引き、R1「予想で前」と印の重なりの grp に流れる

- 分類 A・深刻度 小〜中(未測定)
- phase265 は予想2 の回だけ名前をそろえた。朝の本命(予想1)の回では、build_pace_view・シナリオ・シミュレーションに出馬表の名前のまま渡る。pace.py の騎手の位置取りの癖(重み 0.3)は、4 文字以上の騎手では 0 になる。その回の replay が画面の展開の馬になり、次の順に流れる: build_site.race_meta → graded_special.front_set → site_signals の grp → 消し候補の R1「予想で前」、印の重なりの記録(phase105)の grp。前の調べは「展開の図」までしか書いていない。
- 根拠: cli.py:420,506,523,540 code_today / pace.py:18,111-115,136 code_today / jra_live.py:309-310 code_today / build_site.py:571-584 code_today / site_race.py:200,276 code_today / graded_special.py:45-52 code_today / site_signals.py:99-156 code_today / site_fade.py:178-192 code_today / doc:phase265@2026-11-11 8 章(画面の展開の図は A1 の回の物)

### N-B10-3 当日の出馬表の hid に馬番の文字列が入りうる

- 分類 A・深刻度 小(頻度は確かめられない)
- site_today_card は、probs_json のキーを hid とする。predict_race のキーは horse_id が無ければ馬番の文字列になる(出馬表の馬名の a が無い行)。その馬は card の hid が「7」のような馬番になり、flat_hids・yosou3_rows・three_views_rows・weights が弾かずに馬の ID として渡す。過去走が引けず、新馬と同じ材料になる。horse_id が欠ける頻度はコードからは分からない。
- 根拠: cli.py:362-364 code_today / parser.py:477 code_today / site_today_card.py:82-92,184-211 code_today

## 抜けの点検で見つかった問題

### C-1 中央の目安の買い 複勝(phase279、11/21 から)と目安 2(phase266)。P11 の続き

- 分類 C+A・深刻度 中。表示と記録だけで、自動購入と通知はこの部品を読まない(site_gauge_buy.py:7 code_today)。全部欠ける日の頻度は未測定
- 札の材料が「確認できない」の馬を「当たり無し」と数え、来にくい根拠 0 個として目安の買いに選ぶ。新しいのは 2 点。
(1) 材料が日ごと全部欠ける場面がある。当日の出馬表(phase282)がそろわないと、前走の相手の札が全頭 unknown になる。調教の守りが unknown の日や、graded の索引が読めず site_fade.central が None を返す日も同じ。そういう日ほど、その日の目安の買いが黙って増える。
(2) 倒れる向きが逆。予想3・3 つの見方・‼超危険馬の欠けは「出さない」か「欠けを記録に残す」側に倒れるのに、目安の買いだけ「出す」側に倒れる。
目安の記録(data/central_gauge)には当たりの True/False と数しか残らず、目安の記録だけでは unknown と当たり無しを分けられない。札ごとの記録(前走の相手・調教の guard と why、1 時間の state)と突き合わせれば、多くは分けられる。
- なぜ大事か: 11/21 から「買い」の言葉で画面に出る。11/21 は当日の出馬表の本番の初日でもあり、そろわなかった日に目安の買いが増えても気づく手がない。2027-04 の目安の成績の表でも、11/14・15 のような全頭 unknown の日を目安の記録だけでは外せない。phase279 の 18 行は「材料がまだ届いていない札も当たり無し、この札だけ別の扱いにしない」という決めで、日ごと全部欠ける場面と倒れる向きの逆は書かれていない。
- 根拠: scripts/site_gauge.py:110-119(各札を bool(show) で数えるので、欠けは False)code_today
scripts/site_gauge.py:147-173(ok の条件は予想1 の行と人気だけで、札の材料は見ない)code_today
scripts/site_gauge.py:304-309(記録は hits・count だけ)code_today
scripts/site_gauge_buy.py:37-52(count == 0 の 1〜3 番人気を選ぶ)code_today
scripts/site_race_level.py:326-330(unknown のとき show は False)code_today
scripts/site_fade.py:157-161(sig か gidx が無ければ None)code_today
札ごとの記録に欠けが残る所: site_race_level.py:35・site_train_kind.py:36(guard・why)、site_hour_move.py:78-92(state missing)code_today
対照: site_super_danger.py:9-10(欠けを materials に残す)code_today
doc:phase279_central_gauge_buy_design@2026-11-14 18行
doc:phase282_today_card_design@2026-11-17 29行(11/14・15 は前走の相手が全頭 unknown)

### C-2 初ブリンカーの札(phase287、11/21 から)

- 分類 A・深刻度 小(表示だけ。件数は未測定)
- 走に数えない異常区分が {"取消","競走除外"} だけで、「発走除外」が抜けている。
- JV-Data は取消・発走除外・競走除外を別の文字で持つ。ほかの所(jvdata.py の scratched、jvhist の規則)は 3 つとも走に数えない。
- 元の phase35 の定義も「単勝オッズのある走 = 取消・除外を除く」。
- このため、中央の前の出走が発走除外だけ(着用なし)の馬は、定義では「確かめられない」なのに初ブリンカーと出る。
- 取消・中止の見分けを別々に書いている 5 か所(P125)に続く 6 つ目。
- 写しの馬を異常区分なしで足す(site_blinker.py:140)のは設計で受け入れた形(設計 31 行)なので、ここには入れない。
- なぜ大事か: 11/21 から画面に出る。件数は少ないはずだが未測定。定義の食い違いが設計書(10 行も「取消・競走除外」)とコードの両方にある。
- 根拠: scripts/site_blinker.py:26,34-44 code_today
src/keiba_ai/jvdata.py:30,238-239 code_today
scripts/jvhist/rules.py:85,94 code_today
scripts/phase151_blinker_t10.py:73 code_today
doc:phase287_first_blinker_design@2026-11-15 10行

### C-3 地方の 30 分前の取り直し(nar_pre)の 1 日 80 ページの上限と、その下流

- 分類 A・深刻度 小〜中(未測定)
- 既に書いてある 2 つは除く。v4・K1 の標本が減ることは chains の行に、出馬表が上限のレースは複勝オッズも取らないことは phase235 の 9 行にある。新しいのは次の 3 つ。
(1) 上限は刻みの途中で当たりうる。そのとき、その刻みで既に取った出馬表のレースが、予想し直しも journal も無しで落ちる(take の例外が parsed の処理の前に抜ける)。
(2) 終了コード 14 で launcher がその日の nar_pre を止めるので、後のレースには発走 60 分前より後の出馬表が無くなる。地方の札と印の重なりの人気は、この出馬表だけから作る。だから後のレースは人気が確認できず、札も記録も欠ける。
(3) phase289 の発走前の馬場は「35〜15 分前の出馬表か前のレースの結果ページ」なので、後のレースは結果ページだけになる。phase313(予定)の掛ける馬と数える馬は「発走前の馬場の記録があるレース」なので、これにつられて減る。
欠けは発走時刻の遅いレースに偏る。
- なぜ大事か: 上限に当たる日があるかは未測定。当たると、表示・札の記録・phase313 の母集団が、遅いレースだけ黙って欠ける。phase313 は Fable のレビューと register の前なので、母集団の決めに 1 行入れるなら今が安い。
- 根拠: scripts/nar_pre.py:36,119-135,179-180 code_today
scripts/live_launcher.py:143-153(nar_pre の rc 14 はその日の停止)code_today
scripts/site_signals.py:33,170-185,205-208 code_today
scripts/weather_live_nar.py:9 code_today
scripts/nar_v4_forward.py:169-174,208-211 code_today
doc:phase289_nar_weather_live_design@2026-11-15 N7(27行)
doc:phase313_nar_going_record_shift_design@2026-11-18 25行
doc:phase235_nar_place_odds_design@2026-11-08 9行

### C-4 11/14 からの札の前向きの記録(phase246・252・255・266・279・293)の版

- 分類 A・深刻度 小(今まで実害なし)
- 数えと report の道具(train_kind.py・race_level_tag.py・central_gauge.py・super_danger.py)が自動で照らすのは、config の sha と記録のファイルの sha だけ。記録を作る画面の部品(site_train_kind・site_race_level・site_gauge・site_handicap・site_super_danger)の版は見ない。pin_guard の SOURCES にも、この 6 本は無い(phase242 の表の道具だけ)。
数えの途中で中身が替わったのは 4b69900(11/17、phase282)の site_race_level・site_handicap の 1 回だけ。これは台帳 6 章に 1 行を書いて手で扱った(phase255 の開始の行は部品の sha を台帳に持つ)。site_fade(11/16 の 3 回)と site_gauge(11/14 の 2 回)の変更は、git show で見ると言葉と画面だけで、記録の中身は変えていない。P13(予想の記録・phase105・phase240)と P94(phase233)の外。
- なぜ大事か: 300・600 頭の中間・最後の report は途中で見ない決めなので、部品が黙って替わっても表を開くまで気づけない。11/21 の後は、予想3・3 つの見方・目安の買いの出方を見て部品を直す見込みが高い。
- 根拠: scripts/train_kind.py:247-248 code_today
scripts/race_level_tag.py:31,377 code_today
scripts/central_gauge.py:75-82 code_today
scripts/super_danger.py:43-54 code_today
scripts/pin_guard.py:184-225 code_today
git show 4b69900・7711896・d1e9039・0404665・97b62fa・1bf9867 code_today
doc:phase282_today_card_design@2026-11-17 29行

## 判定への疑い(抜けの点検から)

- **P121**: 「resolved」は早い。(根拠: - phase282 は 11/17 の実装で、site_today_card は今日の日付でしか card を作らない(site_today_card.py:150-155 code_today)。中央の開催は 11/21 が初日なので、本番ではまだ一度も動いていない(STATUS.md:28、4b69900 の文「11/21 から本番」)。
- 同じ確かめで B10 が「hid に馬番の文字列が入りうる」を見つけている。
- card がそろわない日には、目安の買いが出る側に倒れる(missing の 1 件目)。
- 「待ち(初日の確かめ)」が妥当。)
- **P09**: 「cannot_tell(原因未調査)」のままだが、同じ確かめで原因の候補が出ている。(根拠: - 候補: 再現の道具は DB の騎手名を読み、本番の予想1 は出馬表の長い名前を読む(B1・B10、P120)。
- phase311_a1_rule_compare.py:92 は jockey_name を DB から読む(code_today)。
- 本番の側は、一括(weekend_batch.py:141)も自動(jra_live.py:268-276)も cli.predict_race を通る(code_today)。名前の元が同じなので、一致の割合が batch 417/456 と auto 329/360 でそろう(どちらも 91.4%)ことと矛盾しない。
- ただし 1(b) の 91% を出した道具は git に無い。scripts の phase311 は a1_rule_compare と v2_band_check の 2 本だけ。だから騎手名の出どころは確かめられない。
- P120 と結んで「候補あり・未確認」とするのが妥当。)
- **P123**: 「resolved」より「毎晩の直し直しで保つ」が正確。(根拠: - 天候の値は、夜の結果の取り直しで netkeiba の値に戻り、00:30 の直しで JRA-VAN の値にする繰り返し(config/notify_schedule.json:17-18 に「21 日の夜の取り直しで元に戻った」)。
- 元の食い違いは毎晩起きたまま。
- 予想は天候を読まないので、影響は小さい。)
- **P131**: 「直す物は無い」は言い過ぎ。(根拠: - 11/21 に初めて動く物の中に、決めておく物がある。
- 1 つは、当日の出馬表がそろわない日に目安の買いが出る側に倒れること(site_gauge.py:147-173 code_today、missing の 1 件目)。
- もう 1 つは、初ブリンカーの写しが 1 日欠けると、次の月曜 21:00 の週次まで後の開催日も全頭出ないのに、通知に出ないこと(site_blinker.py:131-134 code_today。notes の見張りの件)。)

## 無効化の連鎖(全部)

- **中央 I01** 上流: 予想1(A1)の履歴の決まり(着順の空いた馬が 1 頭でもいるレースを丸ごと外す)を本番の build_feature_history だけ直す → 下流: config/betting_rules.json の beta 6.0547・skip_cutoff 0.4437・grade_cutoffs 4 つ、config/calibration.json の a1:general β → 予想1 の勝率・見送り・信頼度 S〜D。無効になる物: β と、見送り・信頼度の分位(訓練 2023-10-01〜2025-11-01 の自信スコアの 30% 点と 5 分位)。どちらも丸ごと外す決まりで作った得点の広がりの上で当てた値なので、本番だけ直すと逆向きの食い違いになる。calibration は gate_passed false(1〜5 倍の帯で見込み÷実際 0.517)のまま。再検証: 3 か所を同じ決まりにした新しい版で、β と分位を当て直す(新しい phase・台帳の開始の行・凍結の作り直しはユーザーの承認)。phase311 5d は履歴だけを比べた物で、線と温度の作り直しは測っていない。起点: P01・P03・P07・P09・phase311 A-2。[code_today] src/keiba_ai/backtest.py:142-143、src/keiba_ai/backtest_bets.py:104-111・256-287、src/keiba_ai/optimize.py:93、src/keiba_ai/cli.py:254-262、config/betting_rules.json(beta・train_period)、config/calibration.json(a1:general の gate_passed false・bands 1-5 ratio 0.517)
- **中央 I02** 上流: 当日の偏り(track_bias、同じ日の前のレースの枠の勝率)の扱いをそろえる(再現を中立にする、または本番に当日を入れる) → 下流: I01 と同じ β・見送り・信頼度の線、R9 の根拠(H105)。無効になる物: 線と温度は、当日の偏りが効いた得点で当てた値。本番は当日を読まないので、全馬が常に 0.5(中立)になる。ずれの大きさは測っていない。再検証: I01 と同じ版で当て直す。予想2 は変わらない。起点: P02。[code_today] src/keiba_ai/features.py:256-263・348-354、backtest_bets.py:118-145、backtest.py:132-136、cli.py:352・416、model_v2.py:43-46・207-212
- **中央 I03** 上流: post_position_group(枠番 ÷ 頭数で内・中・外に分ける)を直す → 下流: 再現の track_bias → β・線、R9 の根拠。無効になる物: 再現の当日の偏りが、内と中の 2 群に寄っている。本番は中立なので本番の確率には効かない。直すと features.py が変わる。再検証: I01・I02 と同じ版で直す。features.py の sha が変わるので、凍結 main・T3・v3・K1 が止まる。起点: P06。[code_today] src/keiba_ai/features.py:106-116、scripts/jra_live.py:350
- **中央 I04** 上流: 予想1 の確率・判定を替える(I01〜I03 の直し、phase311 A-2) → 下流: 「予想1 買い判定」の札(a1_signal)、成績・日別のページ、期待値・的中率のページの帯の係数。無効になる物: 成績の数え(版で分けない)と、site_ev の係数。係数はページを作り直すたびに全部の記録で 実際÷見込み を当て直すので、新旧が混ざった値になる。再検証: 版の印(束 F2)を先に入れ、直した日で分けて数え直す。係数は直した後の記録だけで当て直す。起点: P13・P76・P82・phase311 A-2。[code_today] scripts/site_base.py:275-286、scripts/site_race.py:94-98、scripts/site_ev.py:116-142・341-350、src/keiba_ai/tracking.py:84-91
- **中央 I05** 上流: 予想1 の勝率の一意の最大(◎)が替わる直し → 下流: 札 R9「買われすぎの本命」→ 人気ほど来ない(R の合計 2 以上)→ 目安 2 の数 → 目安の買い 複勝(11/21 から)、data/central_gauge、評価の順番の gauge2(2026-11-14〜)・gauge_buy(2026-11-21〜、開けるのは 2027-05)。無効になる物: H105 の根拠は、再現の A1(load_race_cases と calibration の β)の勝率の最大で作った数字。本番の予想1 とは別物なので、本番の札の当たりの見込みとしてはそのまま使えない。予想1 を直すと根拠も作り直しになり、gauge2・gauge_buy の窓の中で前後が混ざる。‼超危険馬には届かない(足すのは fade かつ checked = R2〜R4 のうち 2 つ以上。MIN_R が 2 なので、R9 によらず fade が真になる)。再検証: R9 の根拠を、直した予想1 の再現で作り直す。gauge2・gauge_buy は直した日で分ける(版の印が先)か、数える窓の終わりの後に直す。起点: P11・P01・P76。[code_today] scripts/site_fade.py:25-26・48・54-60・89-99・163-194、scripts/site_gauge.py:110-119・147-173、scripts/site_gauge_buy.py:36-51、config/gauge_buy.json(start 2026-11-21)、config/central_gauge.json(horse.tags)、scripts/phase116_payout_explore.py:282-298・309-310、config/eval_order.json:353-407、scripts/site_super_danger.py:62-65
- **中央 I06** 上流: 予想1 の発走前の行(jra_live の auto、a1:general)の作り方・時点・有無を替える(取消の扱い、記録を止める、is_primary の種類を替える) → 下流: 札の人気(site_signals の info.pop)→ 来にくい人気薄・ハンデ増・前走の相手・調教片方・人気ほど来ない・危険な人気馬・目安 2・‼超危険馬。あわせて、目安のオッズ、予想3 の市場の列、直前の画面(抜けた馬・高配当期待・危ない人気馬)、v3 Forward の H1、上がり好走の計画の馬の一覧。無効になる物: 札の前向きの表の母集団と人気の時点(phase233 の 3,000 頭、252・255 の 300・600 頭、gauge2・gauge_buy)、予想3 の門 4 の前提、v3 の主の量の入力。どれも止まらずに中身が変わる。再検証: 運び手(オッズ・馬の一覧・時点)を予想の中身から切り離し、版の印を付けてから中身を替える。替えた日を台帳と各記録に 1 行。起点: P40・P62・phase311 A-2。[code_today] scripts/site_signals.py:99-110・156、scripts/site_gauge.py:122-131・154-157、scripts/site_yosou3.py:380-394、scripts/site_base.py:157-179、scripts/site_soon.py:90-112・155-175、scripts/v3_forward.py:49・175-177、scripts/plan_up_wide.py:63-76、scripts/jra_live.py:260-311(freeze・pin_guard の grep 0 件)
- **中央 I07** 上流: 予想1 の朝の最初の行(is_primary=1)の probs_json の馬の集合・名前の書き方、または jra_live の meta の形を替える → 下流: 当日の中央の出馬表 card(11/21 から本番)→ 予想3・3 つの見方・前走の相手の札(levels)・ハンデ増。無効になる物: 名前を 1 対 1 で合わせられない馬は hid が付かない。予想3 は、オッズのある馬が 1 頭でも対応できなければ、そのレースを出さない。再検証: 予想1 の行の作り方を替える前と後で、card のそろい方(missing の数)を数える。起点: P121・P40・P01。[code_today] scripts/site_today_card.py:1-11・45-67、scripts/site_yosou3.py:395-406、scripts/site_race_level.py:237-276
- **中央 I08** 上流: features.py(FeatureHistory の材料の定義・更新)を直す → 下流: 予想2(v2)の予想1 由来の 8 列 → 予想2 の係数・標準化・τ 1.0868・λ2 0.857・λ3 0.720・betting_rules_v2.json・採用の門(adopted false・provisional)→ phase297 の温度 1.0 の直し方 → phase312 の a・b・λ2'・λ3' → 画面の 5 か所・荒れの札。あわせて、3 つの見方の A と上がり好走のワイドの ◎。無効になる物: 予想2 の学び直しが要り、その上に当てた温度・補正・札の説明の数字はすべて当て直しになる。backtest.py だけの直しなら予想2 は変わらない(予想2 は自分の履歴を馬ごとに更新し、着順の無い馬だけを飛ばす)。再検証: 予想2 を作り直す版(phase310 か v2 の学び直し)で、τ・λ → phase297 の写し → phase312 の当てはめ → 門 の順に作り直す。凍結 main・T3・v3・K1 の固定も作り直す。起点: P22・P10・phase311 A-2。[code_today] src/keiba_ai/model_v2.py:43-46・154-166・207-212・245-246・319-367、config/model_v2.json(calibration.v2・adopted false・provisional true)、reports/model_freeze.json:15・17、cli.py:436-440
- **中央 I09** 上流: config/model_v2.json の τ・λ2・λ3 が替わる(予想2 の学び直し) → 下流: phase297(芝の重・不良の割り引き、11/21 の後に作る)の直し方と前向きの記録(中間 150・最後 300 レース)。無効になる物: 割り引きは、記録の勝つ見込みを 1/τ 乗して温度の前に戻し、温度 1.0 で作り直す方式。τ・λ が写しと違えば直さずに止まる設計(門 (ii))。前向きの主の量は前後が混ざる。温度 1.0 は phase291 の A(2021-01〜2024-03-29)で当てた値を当て直さずに使っている。再検証: 予想2 を替えるなら、新しい phase と台帳の新しい開始の行。phase297 の記録は版で分ける。起点: P28・P29・P22。[doc:phase297_wet_turf_discount_design@2026-11-16(config/wet_turf_discount.json と scripts/site_wet_turf.py がまだ無いことは code_today)] reports/phase297_wet_turf_discount_design.md:28・46・54・62-63・88、src/keiba_ai/cli.py:440
- **中央 I10** 上流: phase297 の温度・直す範囲・割り引きと補正の順・馬場の出どころを替える → 下流: phase312 の a 0.188・b 1.013・λ2' 0.827・λ3' 0.726、市場だけの c・λ2m・λ3m、門(2024-01-01〜03-29、芝・重不良は数えない)。無効になる物: 係数は、芝・重不良では割り引いた後の p で当てた値。割り引きを替えると係数のすべてと、門で芝・重不良を数えない理由も無効になる。門は 1 回だけなので、やり直すなら新しい phase。再検証: phase297 を先に確定させ、phase312 は当てはめ(fit)からやり直す。起点: P29・P26。[code_today] scripts/phase312_v2_popfix.py:32-35・73-86・129-152、reports/phase312_logs/fit.json、doc:phase312_v2_popularity_fix_design@2026-11-18(1 章・7 章)
- **中央 I11** 上流: 馬場の出どころをそろえる(学び・当てはめは確定の馬場、本番は当日の発走前の発表) → 下流: phase297 の『直すレース』の群、phase312 の芝・重不良の係数、予想2 の track_condition_aptitude(1 列)、予想1 の時計の z の鍵。無効になる物: 朝の発表と確定の馬場が違うのは 320 レース中 42(13%、ほぼ悪くなる側)。割り引きと補正は確定の重・不良で当てたので、本番の『発表で重・不良』の群とずれる。再検証: phase297 の前向きの副(確定と発表の食い違いの件数)で数える。当て直すなら、発表の馬場で学ぶ新しい版。起点: P27・P124。[code_today + doc:phase311_central_output_fix_design@2026-11-18(1 章 (c))] scripts/phase312_v2_popfix.py:81・142-143、src/keiba_ai/cli.py:338-350、src/keiba_ai/features.py:273-277・338、reports/phase297_wet_turf_discount_design.md:56-57
- **中央 I12** 上流: phase312(予想2 の画面の数字を人気で直す。表示だけ)を画面に入れる → 下流: 画面の 5 か所(MODEL PICK・全頭の一覧の予想2・予想1 のタブの予想2 の列・一覧のカードの ◎・直前の画面の ◎)、一覧のカードの荒れ・大荒れの札、説明のページ、docs/prompt_spec.md の物差し。無効になる物: (1) phase297 の『順は変わらない』は、人気で直すと成り立たない。(2) ◎ が直した 3着内の最大でないレースが 40.7%(芝・重不良 41.8%)あり、印(予想2 の記録の順)と数字の順が割れる。(3) 印は表示の dict を 3着内率で並べ直して作るので、直した dict をそのまま渡すと ◎ が替わる。すると記録の ◎(目安の top_v2・直近の振り返り・上がり好走の ◎・3 つの見方の A)と画面が割れる。(4) 説明のページの『◎○▲△☆ は3着内率の順』が崩れる。『本命の予想は A1、v2 は比較用』は 11/14 から既に古い。(5) prompt_spec STEP19 と判断の優先順位 1『市場の確率とのズレ』は、数字がほぼ市場になるので画面では作りの上で小さく見える。(6) 荒れ 40%・大荒れ 30% の線は表示の数字から作るので、意味が替わる(台帳の登録なし)。再検証: 門(2024-01〜03)の後に、印を記録の順に固定するテスト(直した dict で印が替わったら落ちる)を入れる。説明の文を直す。40.7% の扱いと prompt_spec の 1 行はユーザーに聞いてから。起点: P21・P24・P30・P70。[code_today + doc:phase312_v2_popularity_fix_design@2026-11-18] scripts/site_race.py:73-75・113-121、scripts/site_day.py:174-190・250-263、scripts/site_soon.py:103-112、scripts/site_trends.py:52-54、docs/prompt_spec.md:197・215-217、reports/phase312_v2_popularity_fix_design.md:27-34・81、reports/phase297_wet_turf_discount_design.md:46
- **中央 I13** 上流: 予想2 の記録を替える(学び直し・◎ の選び直し B-3・画面の主を予想3 にする B-4)、または予想1 の確率を替える(障害レース) → 下流: 上がり好走のワイドの自動購入(phase239・267)の ◎ 流しと BOX の買い目(お金)、phase267 の台帳の数え。無効になる物: ◎ は朝の最初の予想2 の行の win の一意の最大で、画面の ◎(最後の版の 3着内の最大)とは時点も量も違う。phase239 の根拠(予想1 の ◎ で 4 週間 100.7%)は予想1 の ◎ で数えた物。障害レースでは予想2 の行の中身が予想1 の計算(β 6.05・λ 1.0)で、plan_up_wide は障害を除かないので、予想1 を直すと障害の ◎ が動く。phase297・312 は DB を直さないので届かない。再検証: 予想2・予想1 の版を替えた日で phase267 の数えを分ける。障害を除くかはユーザーの決め(お金)。起点: P08・P25・phase311 B-3・B-4。[code_today] scripts/plan_up_wide.py:30-38・63-108(障害の除外の grep 0 件)、src/keiba_ai/cli.py:239-262・398-407・446、scripts/jra_live.py:314-332、config/betting_rules_v2.json(beta null)
- **中央 I14** 上流: 予想3 の材料の部品(site_race_level.py・config/race_level.json・h014・phase214・model_v2.class_bucket・market_d)を替える → 下流: 予想3 の木(lv_s・lv_k・調教・セリ・クラスの列)→ 予想3 のタブ・3 つの見方の B・data/yosou3(2026-11-21〜)・2027-04 の予想3 の表。無効になる物: 学んだ材料と当日の材料の一致。site_race_level.py は 11/17 の 4b69900 で変わり、yosou3_model.json の deps_sha256(6deff532…)と今の sha(6230f3cf…)が違う。当日は列の並びだけを照らし、依存の sha は照らさない。ほかの依存(h014・phase214・model_v2.py・yosou3_features.py)の sha は今も同じ。再検証: 4b69900 の差が compute に届かないこと(変わったのは levels_for の出馬表の元と理由の文字、という記述)を 11/21 の前にコードで確かめ、設計に 1 行書く。当日に deps の sha を照らす守りを足すか決める。起点: P41。[code_today] config/yosou3_model.json の deps_sha256、Get-FileHash(scripts/site_race_level.py = 6230f3cf9514…)、git show --stat 4b69900、scripts/site_yosou3.py:58-76、scripts/yosou3_features.py:30-33、reports/phase233_logs/registration.json:9-10
- **中央 I15** 上流: 予想1 の発走前の行のオッズの時点・出どころ(jra_live の 30〜10 分前の版、netkeiba の odds_as_of)を替える → 下流: 予想3 の市場の列(logq・人気)→ p・p_mkt・言葉(±5pt)→ 3 つの見方の B、2027-04 の予想3 の表。無効になる物: 予想3 は 0B41 の発走 60 分前以前のオッズ(60 分の窓、120 分より古ければ欠け)で学び、本番は予想1 の行の odds_as_of が 120 分以内なら使う。今の本番は中央値 65 分前(360 レース中 346 が 60〜90 分前)で想定の中にあるが、運び手を替えると門 4 の前提が崩れる。再検証: 運び手を替える前と後で odds_as_of の分布を数える(結果は読まない)。起点: P42・P40。[code_today + doc:phase311_central_output_fix_design@2026-11-18(1 章 (a))] scripts/yosou3_features.py:47-49、scripts/site_yosou3.py:380-389、config/yosou3.json(max_age_min 120・start 2026-11-21)、scripts/jra_live.py:6・43-44
- **中央 I16** 上流: 予想1 の発走前の行のオッズ(時点・有無)を替える → 下流: 高配当期待の大・中・小(直前の画面ほか)。無効になる物: 係数は確定オッズ・確定の配当で当てた(2020〜2022、2023-01〜09)。本番の境 cuts_live(0.4592・0.7498)は、2026-10-01〜11-02 の予想1 の発売中オッズの 50%・85% 点。オッズの時点を替えると境の意味が替わる。再検証: 時点を替えたら、cuts_live を新しい時点のオッズで作り直す(結果は読まない)。起点: P44・P40。[code_today] config/manbaken.json:29・39-47・138-151、scripts/site_soon.py:99・175
- **中央 I17** 上流: 足す札(ハンデ増・人気ほど来ない かつ 2014〜19 の形・前走は弱い相手に勝っただけ・調教が片方だけ・危険な人気馬)のどれかの定義・窓・人気の元を替える → 下流: ‼超危険馬(11/21 から、合計 −5 以下)と data/super_danger。無効になる物: 足す数字(−12・−9・−4・−4・−2)は、札ごとに別の窓・別の物差しで測った値の写しで、重なりを数えていない目安。札を 1 つ作り直すだけで、線 −5 の意味が替わる。人気はどの札も予想1 の行のオッズから取る。再検証: 札を作り直したら parts の数字を写し直し、config の版を替えて、記録の前後を分ける。起点: P45。[code_today] scripts/site_super_danger.py:1-14・55-100、config/super_danger.json
- **中央 I18** 上流: 前走の相手のその後の札の入力を替える(人気の元 = 予想1 の行、当日の出馬表 card、keiba_jv.db の週次の更新) → 下流: 前走の相手の札 2 つ(11/14 から数える、300・600 頭)、‼超危険馬と目安 2 の weak_win、予想3 の lv_s・lv_k。無効になる物: 線(edges)は 2021〜24 の中央で、0B41 の T−10 の単勝の人気で当てた値。本番の人気は予想1 の発走前の行(30〜10 分前の版の netkeiba のオッズ)。人気の時点や元を替えると、1〜3 番人気・4〜7 番人気の区切りの母集団が替わる。再検証: 運び手を替えるなら、counts で区切りごとの頭数を前後で比べる。起点: P40・P121。[code_today + doc:phase253_race_level_design(12 行)] scripts/site_race_level.py:7・54-60・237-276・299-336、config/race_level.json(edges・count_from 2026-11-14)、reports/phase253_race_level_design.md:12
- **中央 I19** 上流: 予想1 の本番の出力を決めるのに凍結 main に入っていないコード(backtest.py・betting.py・backtest_bets.py・optimize.py・cli.py・tracking.py・jra_live.py)を替える → 下流: 予想1 の記録を土台にする前向きの記録(p96・p107・段 B・騎手補正の確認・v3 の H1・札の記録・目安)と成績。無効になる物: 凍結の見張り(check_freeze)を素通りするので、夜の一括は止まらずに中身だけが替わる。T3 の基準は backtest.py・betting.py を見るので、止まるのは朝の T3 だけ。jra_live の発走前の経路には照合が無い。再検証: 予想1 を直す前に見張りの範囲を広げる(凍結の区分を替えるのはユーザーの承認とレビューが必須。区分が替わると確認期間を数え直すかもユーザーが決める)。起点: P16・P93。[code_today] reports/model_freeze.json:6-26、scripts/weekend_batch.py:55-63、scripts/oddscap/morning.py:114-132、config/predict_modules.json:8-13(tracking・jra_live の grep 0 件)、scripts/jra_live.py(freeze の grep 0 件)
- **中央 I20** 上流: 凍結を外して予想1 を今すぐ直す(phase311 A-2: features.py・model.py・betting_rules.json・calibration.json を替える) → 下流: 夜の一括(結果の取り込み・一括の予想・通過順の補填)、朝の T3、v3 Forward(2027-04-01 の判定)、K1(H106)の counts・look、予想2 の材料(features.py に触れたとき)。無効になる物: v3 は登録で features.py・model.py・betting.py・model_v2.py・betting_rules.json ほかを固定しているので、判定の前に止まる。K1 は features.py・model.py・model_v2.py・storage.py を固定しているので rebase が要る。凍結 main が替わると確認期間の数え直し。夜の一括が止まると結果の取り込みも止まる。再検証: v3 の判定と研究方針 15.7 の門の読み(phase271 Q5)の後に、R4 の候補として。止まる物を作り直す手順を設計に書いてから。起点: phase311 A-2(Q1 答え待ち)・P105・P106。[code_today] reports/v3_forward_registration.json:15-26、reports/h106_rebase_1.json:24-36、reports/model_freeze.json:26(rule)、scripts/weekend_batch.py:55-63、config/eval_order.json:689-702(r4_main は Q5 の答えまで開けない)
- **中央 I21** 上流: 予想2 を作り直す(model_v2.py・config/model_v2.json・train_v2.py) → 下流: v3 Forward の比べる相手(θ = v3 − v2)と登録、K1・地方 v4・予想3(class_bucket)・T3、3 つの見方の A と札「3 つの見方がそろう」、p277(2026-11-15〜、2027-04・10・2028-04)。無効になる物: v3 の判定の意味、K1 の固定、予想3 の依存の sha(model_v2.py)。3 つの見方の説明の『2022〜24 年は…1〜2 割多く』は、凍結の予想2 と今の予想3 の上の数字。3 つの見方の記録は config_sha と予想2 の時刻だけで、予想2 のハッシュを持たない。再検証: v3 の判定(2027-04)の後に作り直す。それまでは横の版(phase310)で進める。p277 は版で分ける。起点: P25・P22・P140・P30。[code_today] reports/model_freeze.json:11・15・21、reports/v3_forward_registration.json:18・25、reports/h106_rebase_1.json:27、scripts/yosou3_features.py:33、config/three_views.json(note・start)、scripts/site_three_views.py:443-451・495-515
- **中央 I22** 上流: 中央 2024-01-01〜2024-03-29 を読む(phase312 の門) → 下流: phase310 案 a の選ぶ年 2024-01〜12(門 1〜3、人気の帯の 実際÷見込み)。無効になる物: 同じ 3 か月を、同じ形の量で読むことになり、後から読む方は結果を知った後の読みになる。2024-01〜03 は既に phase275・286・291・303 で読んだ窓。再検証: 先に読む方を台帳に書き、後の方は結果の行に『何度目かの読み』と書く。phase310 は案 b か別の年を選ぶ。起点: P100・P109。[code_today + doc:phase310_central_rebuild_design@2026-11-18] scripts/phase312_v2_popfix.py:32-33・45-49、reports/phase310_central_rebuild_design.md:52-53、reports/phase312_v2_popularity_fix_design.md:10
- **中央 I23** 上流: 中央 2025 を phase310 案 b の選ぶ年にする → 下流: 予想3 の選ぶ年(SELECT 2025-01-01〜12-31、同じ型の木と 8 本からの選び)。無効になる物: 研究方針 15.6 の『2025 を別の用途に使うときは改めてユーザーの決定と記録』に当たり、2025 を使い切る。2025 は予想1 の β の訓練(〜2025-11-01)と予想2 の学び(2024-03-30〜2025-12-28)にも入っている。再検証: ユーザーの決定と台帳の行。起点: P101・P109。[code_today + doc:phase310_central_rebuild_design@2026-11-18] scripts/yosou3_features.py:39-45、config/betting_rules.json(train_period)、config/model_v2.json(train_period)、reports/phase310_central_rebuild_design.md:53
- **中央 I24** 上流: phase312 の当てはめ(fit.json)と門(gate)の間に、予想2(model_v2.json)・道具・係数が替わる → 下流: phase312 の門の判定 → 画面に出すか。無効になる物: fit は model_v2.json と道具の sha を書くが、門はそれを照らさずに fit.json の係数を読む(見るのは当てはめの後の決めだけ)。間に何かが替わっても門は通り、別の条件で作った係数を確かめたことになる。再検証: 門の前に、fit.json の model_v2.json と道具の sha を今のファイルと照らす守りを足す(門は 1 回だけ)。起点: P96。[code_today] scripts/phase312_v2_popfix.py:312-321・328-350、reports/phase312_logs/gate.json はまだ無い(Test-Path)
- **中央 I25** 上流: 騎手名の鍵を替える(予想1 は出馬表の長い名前、線は DB の名前、予想2 は印 + 3 文字にそろえる)、または元の DB を keiba_jv.db にする → 下流: 予想1 の jockey_score と β・線、予想2 の騎手・調教師の 3着内率と係数・τ・λ、phase312 の a・b。無効になる物: 予想1 は、線を作った側(DB の名前)と本番(出馬表の名前)で引ける騎手が違うまま(phase265 で意図して残した)。鍵をそろえると線と β の作り直し。予想2 の鍵を替えると予想2 の学び直しから。再検証: I01 の版と同じときに直す。予想2 の側は束 F4。起点: P120・P23。[code_today] src/keiba_ai/features.py:250-251・334-335、src/keiba_ai/cli.py:378-395・418-430、src/keiba_ai/backtest_bets.py:119、src/keiba_ai/model_v2.py:228・354-357
- **中央 I26** 上流: 予想2 の累積の状態(騎手・調教師の率・基準タイム・クラスの補正・予想1 由来の累積)に窓を入れる、または元の DB を替える → 下流: 予想2 の係数・τ・λ・betting_rules_v2、phase297 の温度の前提、phase312 の a・b。無効になる物: 本番は keiba.db の最初から足し続ける(深さが伸び続ける)。一方 phase312 の当てはめは db_window の写し(2020-01-01〜)の上の予想2 で作った p。同じ係数が本番の p に合うかは確かめていない。再検証: 本番の道の予想2(記録の行)で a・b の当たりを前向きに見る(phase312 の記録)。作り直すなら束 F4。起点: P22・P26。[code_today] src/keiba_ai/model_v2.py:157-166・310-317・354-359、scripts/phase312_v2_popfix.py:32-33・73-85、src/keiba_ai/cli.py:408
- **中央 I27** 上流: 地方の予想(nar_v1)・表示の補正 g・経験則の補正 H044・phase305 の場の足し引きのどれかを替える → 下流: phase313(設計 v0.2、量 ±0.3pt)の b(側ごとの定数 2 つ)・『前』の数字・z0/z1、phase183 の look。無効になる物: phase313 の b は、表示の補正の後の 3着内率で平均の動きが ±0.30pt になるように決めた値で、phase305 と重なる馬には logit で足す。上流が替わると、b と前向きの『前』が替わる。phase305 の守りが照らすのは予想の版(model_sha256)と表示の補正の版(display_from)だけで、H044 は照らさない。再検証: phase313 の記録に上流の版の印を付ける。phase183 の look(1 月中旬)の前に phase313 の結果を開かない。起点: P59・P61・P51・P102。[code_today + doc:phase313_nar_going_record_shift_design@2026-11-18] scripts/site_nar_venue.py:7-9・192-218、reports/phase313_nar_going_record_shift_design.md:14-15・20-22・28-31
- **中央 I28** 上流: 札の定義・材料(levels・調教の取得)・予想3 のモデルを替える → 下流: 発走の後に作り直すページ(目安の買い・外す候補・3 つの見方の札)。無効になる物: 目安の買いは記録の発走前の最後の行から作り、ほかの札は毎回計算し直す。上流を替えると、終わったレースのページで目安の買いとほかの札の数が食い違う。再検証: 発走の後のページは、すべて記録の発走前の最後の行から作るようにそろえる(作り方の決め)。起点: P80・P88。[code_today] scripts/site_gauge_buy.py:66-103
- **地方・お金・記録 I01** 上流: 地方の予想(nar_v1)の重み config/nar_model.json を当て直す・差し替える → 下流: 表示の補正 g(config/nar_top3_display.json の 10-16 版)→ 画面の 3着内率・◎(top3_max)・印。無効になる物: g の写像。今の予想の 3着内率に当てた等調写像なので、新しい予想には向きも幅も合わない。再検証: 新しい予想の窓の外の予測で g を作り直し、新しい from の版として足す(同じ from の書き換えはしない)。両方の四半期で基準を満たすかを phase73 と同じ形で確かめる。起点: P51(A+C)・P50(B)・地方 v5 の置き換え(2027-04 以降)。[code_today] src/keiba_ai/nar_display.py:55-63(from だけで選ぶ)/config/nar_top3_display.json versions[0] の model_sha256 036961ee…(今の nar_model.json と同じ値)/git log: 中身を最後に変えたのは e98a279(2026-10-15)
- **地方・お金・記録 I02** 上流: nar_model.json か g を替える → 下流: 地方の判定の基準(config/nar_betting_rules.json 10-16 版: 見送りの線 0.6155・等級の線 4 つ)→ 判定(買い・少額・見送り)・信頼度・「買い」の札・成績の判定ごとの表。無効になる物: 見送りの線と等級の線。g を掛けた自信スコアの 30% 分位と 80/60/40/20% 分位で作った値。再検証: 新しい予想と新しい g で nar_rules.py --from <新しい日> を回し、新しい版を足す。分位を取る窓は当てはめの外にする(使える窓は G3 の取り合いを参照)。起点: P51(A+C)・P53(C)・P54(B)。[code_today] src/keiba_ai/nar_display.py:30-44 / scripts/nar_rules.py:29-58,76-78 / config/nar_betting_rules.json:26-46 / config/nar_top3_display.json versions[0].iso.sha256 = 6a968bfb…
- **地方・お金・記録 I03** 上流: nar_model.json の calibration(λ2・λ3)が替わる(当て直し) → 下流: 買い目A の組の確率(馬単・馬連・3連複)と、それで選ぶ買い目A → 成績のページの判定ごとの的中・見込み、カードの状態。どれも過去の日の作り直しの値。無効になる物: 過去の日の画面の買い目A と成績(発走前に決めた物と同じ、という phase68 の重大 3 の前提)。再検証: λ を行の model_sha256 で版ごとに引く。または過去の日の買い目A を記録から出す。起点: P51(A)・P52(A)。[code_today] src/keiba_ai/nar_display.py:47-52,136-147,175-176 / scripts/site_nar.py:77-84,1360-1373,1432-1463 / scripts/site_place_trial.py:59-60
- **地方・お金・記録 I04** 上流: 次のどれかを直す: g・判定の基準・経験則の補正 H044・nar_display.py・site_nar.py の ◎ と判定の渡し方・nar_model.json → 下流: phase183(地方の ◎ の複勝 1 点 vs 買い目A。2,000R、R4 の候補 1 本目)。無効になる物: 2,000R の母集団と比べの前提。同じ規則で決めた ◎・「買い・少額」の対象・買い目A であることが崩れる。再検証: 直すのは phase183 の look の後にする。待てない場合はユーザーの決めで「設計の変更」とし、台帳 6 章に 1 行足して新しい start で数え直す。起点: P51(A+C)。[code_today] reports/phase183_logs/registration.json の modules(2 本)/ scripts/pin_guard.py:203-204 / scripts/site_place_trial.py:47-73 / scripts/site_nar.py:444-460 / scripts/nar_place_trial.py:37,67-68,123-150 / config/eval_order.json の p183 行 / 固定の記録 15 本と model_freeze.json に nar_model.json・nar_top3_display.json・nar_betting_rules.json・nar_lore_adj.json・nar_display.py・site_nar.py の名前は 0 件
- **地方・お金・記録 I05** 上流: 経験則の補正 H044(config/nar_lore_adj.json)を外す・量を変える → 下流: (a) ◎(top3_max を選び直す)・判定・買い目A(勝率も同じ倍率で動く)→ phase183。(b) 印の重なり(phase105)の地方の印 H044 → phase272 の突き合わせ a の地方 H044 の族(p105_a、2027-04-01〜)。無効になる物: phase183 の ◎ の腕の一部。p105_a の地方 H044 の行の数え(外した日から印が出なくなる)。再検証: 外すのは p105_a と phase183 の look の後にする。先に外すなら、族を外した日で切る決めを台帳に足す。起点: P64(B)・P51(A)。[code_today] src/keiba_ai/nar_lore_adj.py:78-108 / config/nar_lore_adj.json:5-8 / scripts/site_nar.py:83-84 / scripts/site_signals.py:339-340 / scripts/signal_join.py:57,61 / reports/phase272_logs/registration.json
- **地方・お金・記録 I06** 上流: nar_model.json を当て直す(nar_predictions の新しい行の model_sha256 が替わる) → 下流: phase305 の場の特徴の足し引き(画面)とその前向きの読み、予定の phase313。無効になる物: phase305 の b。phase303 の窓の予想の数字に当てた値なので、新しい予想には合わない。前向きの読みは中間(3,000 頭)に届く前に止まりうる。再検証: 当て直す日を phase305 の最後の読みの日とするかを先に決める。続けるなら、新しい予想で b を作り直して新しい登録にする。起点: 地方 v5 の置き換え・P50(B)。[code_today] scripts/site_nar_venue.py:7-9,190-221 / scripts/nar_venue_shift.py:173-190 / reports/phase305_logs/registration.json(model_sha256 036961ee…・final 2027-11-30)/ doc:oos_ledger 6 章 587 行@2026-11-17
- **地方・お金・記録 I07** 上流: g の版の中身を同じ from のまま書き換える。または H044 を変える → 下流: phase305 の前向きの読みの p0・p1・z0(過去の日の分も)・月ごとの list_hash。予定の phase313 の「前」。無効になる物: phase305 の中間・最後の読みの土台。再検証: g は必ず新しい from の版で足す。H044 の版を守りに入れるなら、部品を直すことになり登録と合わずに止まるので、新しい版の登録として扱う。起点: P51(A)・P64(B)。[code_today] scripts/site_nar_venue.py:49-56,215-220 / scripts/nar_venue_shift.py:10-14,173-190,208-210 / scripts/site_nar.py:83-84
- **地方・お金・記録 I08** 上流: src/keiba_ai/nar_model.py のコードを直す(特徴の定義、取消・中止の扱い P57 など) → 下流: nar_predictions の新しい行、phase305 と予定の phase313、木の札「人気のわりに来そう」(phase206)と data/nar_value、距離の札(phase227)、K1(H106)、地方 v4 の副。無効になる物: (a) phase305・313 の b の前提(同じ特徴の予想)。(b) 木の入力の意味(当てはめは 2024-01〜2025-06)。(c) K1 の固定。(d) v4 の副の数え(3着内・◎)。再検証: コードを直すなら nar_model.json の当て直しと I01〜I06 の作り直しを 1 回にまとめる。K1 の rebase の一致を先に確かめる。起点: P57(A)・P51(A)。[code_today] scripts/nar_predict.py:50,65,118-123 / scripts/site_nar_venue.py:212 / scripts/site_nar_value.py:137-142 / scripts/site_nar_distgate.py:21-29 / reports/h106_rebase_1.json modules(nar_model.py を含む)/ scripts/k1_forward.py:467-490 / scripts/nar_v4_forward.py:38,415-420 / reports/nar_v4_registration.json modules(nar_model.py なし)
- **地方・お金・記録 I09** 上流: src/keiba_ai/model_v2.py の ConditionalLogit を直す → 下流: 地方の予想(nar_v1)の予測と、その記録の版。無効になる物: nar_predictions の code_sha256 で版を見分けること。再検証: CODE_FILES に model_v2.py を足すのは、地方の行の UNIQUE が替わる変更になる。v5 のときに一緒に行う。起点: P51(A)。[code_today] scripts/nar_predict.py:39,50,118-123 / reports/model_freeze.json main.code_sha256.model_v2.py / reports/nar_v4_registration.json modules
- **地方・お金・記録 I10** 上流: 地方の予想(nar_v1)の朝の行が failed か止まりになる(予想・取得の不調、当て直しの失敗) → 下流: nar_pre の 35〜15 分前の取り直し → nar_shutuba の写し → v4・K1・phase273(H028・H029)の標本。無効になる物: v4・K1・H028/H029 の対象のレースの数。再検証: 地方の予想を替える日は、nar_pre の journal と v4・K1 の counts の除外の内訳を翌日に見る。起点: P50(B)・地方 v5。[code_today] scripts/nar_pre.py:34-36,72-81 / scripts/nar_v4_forward.py:161-163
- **地方・お金・記録 I11** 上流: 市場の土台 M0*(config/nar_market_base.json・scripts/nar_market_base.py)を直す(P56) → 下流: 木の札(phase206)と data/nar_value の記録、phase193・205・273 の look の副。無効になる物: 木の札が出るか(sha が違えば札も記録も止まる)、3 本の登録。再検証: M0* の新しい版は v5 で作る。phase273 の look(2027-01-16〜)・v4 の look(〜2027-04-28)・K1 の look(最長 2028-04)の後か、新しい登録で。起点: P56(B)・P55(B)。[code_today] scripts/site_nar_value.py:3-5,109-126 / reports/phase193_logs/registration.json・phase205_logs/registration.json・phase273_logs/registration.json / scripts/pin_guard.py:205-213
- **地方・お金・記録 I12** 上流: 確定オッズで学んだ市場の項(v4 の M0、木の M0*)をそのまま使い続ける。または発走前のオッズで学び直す → 下流: v4 の主 D(M0 と v4 の対数損失の差)と木の札。無効になる物: 発走前のオッズで使ったときの校正と、「市場より良い」という読み。再検証: v5 の設計で、発走前のオッズ(2026-10〜)を市場にして学ぶ(phase295 3 章・eval_order v5_train)。起点: P55(B)・P56(B)。[doc:audit_2026-10-27@2026-10-27] scripts/nar_v4_forward.py:246-262(使い方は code_today)/ doc:audit_2026-10-27 E3・audit_2026-11-03 6.2(前の調べの引用で、今日は読んでいない)/ config/eval_order.json の v5_train 行
- **地方・お金・記録 I13** 上流: phase305 の足し引き(11/18 から)と予定の phase313 で、画面の数字が動く → 下流: 一覧のカードの ◎ の 3着内率と荒れ・大荒れの札、レース詳細の全頭の一覧・印のカード・直前の画面。◎ と印の並びは元の数字のまま。無効になる物: 荒れ・大荒れの札の線(30.0%・40.0%)の意味と、画面の数字の順と印の順の一致。再検証: phase313 の見本で、数字の順と印の順の食い違いの割合と荒れの札の出る割合を、足し引きの前後で数える。起点: P60(C)・P24(C)。[code_today] scripts/site_nar.py:537-546,818,1320-1335 / scripts/site_day.py:174-190,199 / doc:oos_ledger 6 章 587 行@2026-11-17
- **地方・お金・記録 I14** 上流: phase305 を中間(3,000 頭)で外す、または戻す(from 2099) → 下流: 予定の phase313 の「前」(phase305 の後の数字)・z0・b の土台。無効になる物: phase313 の前向きの読みの「前」。phase305 と重なる馬では、途中から中身が替わる。再検証: phase313 の守りに phase305 の版(config/nar_venue_shift.json の sha か from)を足す。または「前」を phase305 の前の数字で定義し直す(設計 v0.3)。起点: P59(A+C)。[doc:phase313_nar_going_record_shift_design@2026-11-18] reports/phase313_nar_going_record_shift_design.md:15,22,28 / scripts/site_nar_venue.py:31-38(戻し方は from を見るだけ。code_today)
- **地方・お金・記録 I15** 上流: phase313 の b を当てる土台(phase308 の評価の行 = nar_v1 + g)と、使う土台(H044・phase305 の後)が違う → 下流: 画面の平均の動き ±0.30pt(量はユーザーの決め)。無効になる物: ±0.30pt という量の約束。重なる馬と H044 の馬では、ずれの大きさを測っていない。再検証: fit の前に、使う土台(_load の後・phase305 の後)で平均の動きを数える。または設計に差を明記する。起点: P59(A+C)。[doc:phase313_nar_going_record_shift_design@2026-11-18] reports/phase313_nar_going_record_shift_design.md:13-15 / doc:phase305_nar_venue_shift_design 25 行(phase305 も H044 の後に掛かると明記)
- **地方・お金・記録 I16** 上流: 予定の phase313 の前向きの読みの開け方 → 下流: phase183 の look、phase305 の中間、評価の順番の表(phase271 の check)。無効になる物: 地方の前向きの記録の「途中で見ない」順。再検証: phase313 の設計 v0.3 に門を足す。評価の順番の表に行を足す。起点: P102(A)。[code_today] scripts/nar_venue_shift.py:372-376 / config/eval_order.json に phase305・phase313 の文字 0 件 / reports/phase313_nar_going_record_shift_design.md:24-32(doc)
- **地方・お金・記録 I17** 上流: phase183 が 2027-04-30 までに 2,000R に届かない → 下流: phase305 の中間(3,000 頭)の読み。無効になる物: phase305 の中間を開く門。開かないまま最後(2027-11-30)まで行く。再検証: phase183 の counts の eta が期限を越えそうなら、phase305 の中間の門の扱い(期限の後に開く)をユーザーに聞き、台帳に 1 行。起点: P102(C)・phase183 の件数。[code_today] scripts/nar_place_trial.py:36,123-137 / scripts/nar_venue_shift.py:372-376
- **地方・お金・記録 I18** 上流: g・H044・判定の基準の版を、日付で分けて足す → 下流: 地方の期待値・的中率のページの帯の係数と、今日の期待値。無効になる物: 帯の係数(実際 ÷ 見込み)。再検証: 係数を版の from で分ける。または版が替わった日から数え直す。起点: P82(A)。[code_today] scripts/site_nar.py:1394-1429 / scripts/site_ev.py:94-105,135-142
- **地方・お金・記録 I19** 上流: 地方の券種の閾値・組の確率の作り・馬単の温度を直す(P52・P53・P63) → 下流: 地方の買い目A → phase183 の比べの主の腕。成績のページ。無効になる物: phase183 の買い目A の腕、成績の判定ごとの表。再検証: 地方だけの値を nar_display の側に別に持つ。phase183 の look の後に、新しい版として始める。起点: P52(A)・P53(C)・P63(C)。[code_today] src/keiba_ai/recommend.py:25-28,168 / src/keiba_ai/nar_display.py:18-20,136-147,184 / reports/model_freeze.json main.code_sha256.recommend.py
- **地方・お金・記録 I20** 上流: 予想2(v2)を作り直す、◎ の選び方を替える(phase310・phase311 の B)、model_v2.json の adopted を替える → 下流: 上がり好走のワイドの ◎ 流し(お金)と、phase239・267 の数え(plan_up_wide report)。無効になる物: phase239 の ◎ 流しの回収率の数え(予想1 の ◎ の期間と予想2 の ◎ の期間が混ざる)と、予想2 の ◎ で買う組。再検証: report を axis_model(と予想2 の版)で分ける。◎ の元を替える日を台帳に書き、その日で数えを切る。起点: P25(C)・P13(A)。[code_today] scripts/plan_up_wide.py:38,79-108,314-321,333-395
- **地方・お金・記録 I21** 上流: 予想1(A1)の発走前の行の作り方(取消の扱い P01)や、is_primary の替わり → 下流: 自動購入の計画の馬の一覧(horses_of)→ 計画に入るレース。無効になる物: どのレースを計画に入れるか(no_numbers の数)。再検証: 予想1 の行の作り方を替えた日は、up_wide の件数のファイルの no_numbers・no_axis を前の週と比べる。起点: P01(A)・P40(A)。[code_today] scripts/plan_up_wide.py:63-76,111-138,220-238
- **地方・お金・記録 I22** 上流: 画面の札の部品 site_fade.py(up_good・l3f_rank_map・p109.fin_band)を直す → 下流: 上がり好走のワイドの買い目(お金)。無効になる物: phase239 の札の定義と、その数え。再検証: site_fade の買いに効く関数を固定の見張りに入れる。または計画の側に写しを持ち、テストで照らす。起点: P75(A+C)。[code_today] scripts/plan_up_wide.py:27,141-172 / 固定の記録の grep で site_fade は 0 件
- **地方・お金・記録 I23** 上流: plan_up_wide の MAX_RACES・MAX_TAGGED・AMOUNT・戦い方を変える → 下流: 期間の印(ipat_period)の封の上限 CAP_MAX 4,800 円と、「期間の戦い方でない行」の断り。無効になる物: 期間の印の上限の根拠、封の条件。再検証: 係を変えるときは写しを同じコミットで直し、照らすテストを 1 本足す。起点: P71(C)。[code_today] scripts/ipat_period.py:29-31,52 / scripts/plan_up_wide.py:30-37
- **地方・お金・記録 I24** 上流: 直前の急落(phase242)を本番にする。手で買う → 下流: 上がり好走のワイドの送り(同じ日の上限)と phase239 の数え。無効になる物: phase239 の refused・not_sent と回収率の分母。再検証: 本番にする前に、戦い方ごとの上限を持つか(合算の上限の決めと一緒に)をユーザーに聞く。起点: P71(C)。[code_today] scripts/ipat_buy.py:132-148,309-312 / scripts/late_drop.py:10-11,442-449
- **地方・お金・記録 I25** 上流: config/late_drop.json か late_drop.py の選び方(drop 2/3・max_t10_odds・valid の窓)を変える → 下流: phase242 の dry の決めの記録 → 表(20・50 点、late_drop_table)。無効になる物: 20・50 点の表。再検証: 決めの行に config の sha を足してから変える。または変えた日を count_from にし直す。起点: P13(A)・P73(A)。[code_today] scripts/late_drop.py:61-62,447,671 / scripts/late_drop_table.py:11,45-52,167-169 / reports/phase242_logs/table_registration.json
- **地方・お金・記録 I26** 上流: 開催日の日中に、係の条件か ◎ の元を変える → 下流: 送り手(ipat_auto run)。無効になる物: その日の、印の後に足した買い目。再検証: 変えるのは開催日の前日までにする。起点: P25(C)・P75(C)。[code_today] scripts/ipat_auto.py:53-56,404-410 / scripts/plan_up_wide.py:84-87
- **地方・お金・記録 I27** 上流: 地方の予想・判定・買い目A(nar_v1・nar_betting_rules)を替える → 下流: 地方の自動投票(phase212: SPAT4 の自動・手買い)。無効になる物: 今は無し。戦い方がつながっていない。再検証: つなぐときは、phase183 の look の結論と合算の上限の決めを先にする。起点: P71(C)。[code_today] scripts/nar_bet/spat4.py:25,737 / scripts/nar_bet/manual.py:1-11 / config/nar_bet.json:2-9 / scripts で spat4.place・manual の呼び出しの grep 0 件
- **地方・お金・記録 I28** 上流: 予想1・予想2 の版を替える(phase311 A-2・phase310 など) → 下流: 中央の予想の記録の版の列 → 版で分ける集計(phase105・240・目安・期待値・成績)。無効になる物: 記録の版の列での見分け。再検証: model_kind ごとの版を書く列を足す(DB の構造なので reviewer 必須)。起点: P13(A)。[code_today] src/keiba_ai/tracking.py:61-103
- **地方・お金・記録 I29** 上流: keiba_ai/nar.py・nar_shutuba_extra.py・banei_odds.py の読み取り(人気の正規表現)、時刻表(LABELS・LATE)、config/banei_sold.json を変える → 下流: ばんえいの発走前の記録(phase208、banei_odds.db の snap_win)→ phase245 の counts と report(50・100 頭)、ばんえいの画面、phase210 の副(10 分前の単勝)。無効になる物: phase245 の有効なレースの数え・群・帯(新旧が混ざる)。再検証: phase245 の report の前に、config・banei_sold.py・banei_odds.py の sha を登録して照らす。起点: ばんえい phase245(新規・P なし、A)。[code_today] scripts/banei_odds.py:8,33,41-44,48-63,129,139 / scripts/banei_sold.py:6-7,23-27,95-131(sha の grep 0 件)/ config/banei_sold.json / doc:phase245_banei_sold_design 26 行(sha は台帳の開始の行に書く)
- **地方・お金・記録 I30** 上流: keiba_nar.db の帯広の行(取り込みの直し、地方の欠けの埋め直し P126)、D:\keiba_banei\banei_db.db の通過の読み(banei_db_fetch.py)、水分の読み → 下流: phase210 の確かめ look 1(930R、2027-03 下旬)・look 2(1,800R、2027-09)。無効になる物: 確かめを走らせられるか(止まる)。2026-10 以降の行だけに効く読み方の変更は検出されない。再検証: 帯広に触る直しは look 2 の後にする。または phase210 の設計の変更として台帳に。起点: P126(A)・ばんえい phase210(新規・P なし)。[code_today] scripts/phase210_banei_style.py:207-218,221-226,344-369 / doc:phase210_banei_passing_design 42・63 行
- **地方・お金・記録 I31** 上流: ばんえいの当日の結果の取得(phase304、11/21 から)を足す。地方の取得の枠の値を変える → 下流: 地方の 1 日 200 ページの枠: 当日の偏りの記録(H028 の元、窓は〜2027-01-15)と取り直し 40。無効になる物: 上限に当たった日の、平地の後のレースの偏りの記録(標本が減る)。再検証: 11/21 の夜と翌朝に budget_<日>.json と偏りの行の数を見る(banei_result_check)。起点: P131(C)・ばんえい phase304(新規・P なし)。[code_today] scripts/banei_result_live.py:7-9,35-39 / scripts/nar_bias_live.py:44,172-173,246,394-403 / doc:phase304_banei_result_live_design(v1.2)18・26・32 行
- **地方・お金・記録 I32** 上流: site_nar.race_result(地方の結果・払戻の読み、速報と正式の選び方)を直す → 下流: ばんえいのページの結果と払戻(phase304 の速報も同じ道)、地方の成績・期待値。無効になる物: 画面の結果の表示。phase183 と phase245 は正式の entries・payouts だけを読むので替わらない。再検証: 直すときは、ばんえいのページも見本で見る。起点: ばんえい phase304(新規・P なし)。[code_today] scripts/site_banei.py:231-256 / scripts/site_place_trial.py:106-130 / scripts/banei_sold.py:6
- **地方・お金・記録 I33** 上流: 評価の順番の表(config/eval_order.json)の行が足りない、または frozen の印が実際と違う → 下流: phase271 の check(評価の前に順を確かめる)。無効になる物: 「途中で見ない」順の機械の守り。再検証: 行を足し、frozen の言葉を実際の固定に合わせる(phase271 の道具で)。起点: P102(A)・P132(A)。[code_today] config/eval_order.json の rows(39 行の id の一覧)/ reports/phase183_logs/registration.json

## 順の制約(全部)

- F6 の見張りの範囲を広げる(P92 の freeze_models.py → P16 の main に backtest.py・betting.py・backtest_bets.py・optimize.py) → F1 の予想1 の直しの実装: 今の見張りは backtest.py・backtest_bets.py・optimize.py の変更を通してしまい、記録が止まらずに混ざる(I19)
- F2 の版の印(予想の種類ごとの版を記録の外の jsonl に) → F1・F4 の中身の直しと、phase311 B-3・B-4: 記録の model_hash・rules_hash では予想1・予想2 の版を分けられない(tracking.py:84-91)。目安・成績・期待値・3 つの見方の前後を分ける手段が無くなる(I04・I05・I21)
- 11/21〜23 の初日の確かめ(予想3・目安の買い・超危険馬・当日の出馬表・天候の画面・ばんえいの結果) → F2 の運び手の作り替え、F3 の phase297 の作り、F7 の site_fade の分け: 初日の経路はどれも予想1 の発走前の行と当日の出馬表の card を読む(I06・I07)。同時に替えると、どの直しで出方が変わったか切り分けられない
- P96 の守り(門の前に fit.json の model_v2.json・道具の sha を今のファイルと照らす) → phase312 の門の run(Fable の再レビューの後): 門は 1 回だけで、今は fit との一致を照らさない(phase312_v2_popfix.py:328-350、I24)
- ユーザーの答え(◎ が最大でない 40.7% の扱い・prompt_spec の 1 行) → phase312 の門: 設計 7 章の決め。数字がほぼ市場になると、印と数字が割れ、prompt_spec のズレも見えにくくなる(I12)
- phase297 の作りと始める日(11/22 以降) → phase312 の表示の部品と画面: phase312 の p は phase297 の割り引きの後の値で、表示の関数も 1 つ(phase312 設計 4 章、I10)
- phase312 の門(2024-01〜03)を読む順と、台帳の行 → phase310 案 a の選ぶ年(2024)を読む: 同じ窓を同じ形の量で読むので、後の方は後付けの読みになる(I22)
- v3 の判定(2027-04-01)と phase271 Q5(研究方針 15.7) → F1 を本番に入れる(A-2・R4)、F4 で予想2 を置き換える: v3 の登録は features.py・model.py・betting.py・model_v2.py・betting_rules.json を固定していて、r4_main は Q5 まで開けない(I20・I21)
- phase311 Q1 の答え → F1・F5 の設計: A-3・A-J・A-1・A-2 のどれを選ぶかで、直す範囲と止まる物が決まる
- F4 の予想2 の作り直し(もし行うなら) → F3 の係数の当て直し(phase297 の τ・λ の写し → phase312 の fit → 門): 予想2 の τ・λ と p の上に当てた値なので、上から順に当て直す必要がある(I08〜I10)
- 予想3 の依存の確かめ(4b69900 の差が compute に届かないこと) → 予想3 の始まり(11/21)。遅くとも 2027-04 の予想3 の表の前: site_race_level.py の sha が deps と違い、当日は照らさない(I14)
- 評価の順番の表に phase305・313 の行と『phase183 の look の前に開かない』を書く、Fable のレビュー → phase313 を始める日: 地方の前向きの読みの順が表に無い(P102)。上流が替わると b と『前』が替わる(I27)
- phase183 の look(1 月中旬) → phase313 の前向きの結果を開く: 同じ地方の ◎ と表示の数字を読むので、読みの順を固定する(P102)
- gauge2・gauge_buy の記録に版の印を入れる、または数える窓の終わり → 予想1 の ◎ が替わる直し: R9 → 目安 2 → 目安の買い が予想1 の勝率の最大を読む。窓の途中で替えると前後が混ざる(I05)
- phase313 の設計 v0.3(phase305 の版と H044 の守り、phase183 の look の前に中間を開かない門、評価の順番の表の行、使う土台での量の確かめ) → Fable のレビュー → fit → register: 登録の後に守りを足すと、部品が登録と合わず止まる。I14〜I16
- phase183 の look(2,000R、見込み 2027-01 中旬、期限 2027-04-30) → 地方の判定・買い目A・◎ を動かす直し(P52・P53・P63・P64、nar_display・nar_betting_rules・nar_top3_display・nar_lore_adj・site_nar)。ユーザーが「設計の変更」と決めた場合を除く: phase183 の登録は記録の 2 本しか固定せず、行に版が無い。途中で直すと 2,000R が新旧で混ざり、後から分けられない(I04)
- phase183 の look → phase305 の中間の読み(コードの門)と phase313 の中間(設計に足す): 地方の前向きの記録を途中で見ない順(I16)
- phase183 の counts の eta が 2027-04-30 に間に合うかの確かめ → phase305 の中間の門の扱いの決め: 届かなければ look.json が書かれず、phase305 の中間は開かないまま(I17)
- v4 の look 3(2027-04-28)と phase183 の look → 地方の予想(nar_v1)の当て直し・v5 の置き換え: 評価の順番の表の v5_train は v4 の終わりの後。当て直すと g・基準・λ が無効になり、phase183 も混ざる(I01〜I04)
- phase305 の最後の読みを、当て直しの日で切るかの決め → nar_model.json の差し替え: 行の model_sha256 の守りで、足し引きと数えがその日から止まる(I06)
- nar_model.json の当て直し → g の作り直し → 判定の基準の作り直し(nar_rules --from)→ λ の版の扱い → H044 の要否 → phase305・313 の b の作り直しと新しい登録: 下流ほど上流の出力の分布で当てている(I01・I02・I03・I06)
- K1 の rebase の作り直しの記録が一致するかの確かめ → nar_model.py のコードの直しのコミット: pin_guard が止める。rebase は記録の sha が完全一致したときだけ通る(I08)
- phase273 の look(2027-01-16〜)、v4 の look(〜2027-04-28)、K1 の look(最長 2028-04) → 市場の土台 M0*(nar_market_base)の作り直し: 3 本の登録が M0* を固定し、木の札は sha が違うと止まる(I11)
- phase272 の突き合わせ a(p105_a、2027-04-01〜) → H044 を外す・量を変える: 地方 H044 の族の印は lore_adj から作られ、phase272 の登録はそれを固定していない(I05)
- plan_up_wide の report を ◎ の元(axis_model)で分ける直し → 予想2 の作り直しや ◎ の選び直しを、自動購入に入れる: 分けないと phase239・267 の数えが新旧で混ざる(I20)
- ipat_period の写しの値を同じコミットで直す → plan_up_wide の MAX_RACES・MAX_TAGGED・AMOUNT・戦い方の変更: 期間の印の上限と封の条件が、係と合わなくなる(I23)
- 直前の急落の決めの行に版を足す(か、50 点の表を作る) → late_drop の選び方や config の変更: 表の登録は表の道具だけを固定し、決めの行に版が無い(I25)
- 中央と地方を合わせた 1 日の上限の決め(ユーザー保留) → 直前の急落の本番、地方の自動投票の本番(phase212 の arm): 1 日の上限が戦い方を問わず共有され、ワイドの数えに断りが混ざる(I24・I27)
- phase245 の登録(sha)と、それを照らす report の直し → phase245 の 50 頭の report(11 月末〜12 月上旬)と、banei_odds.py の読み取り・時刻表・config/banei_sold.json の変更: 守りが無く、途中の変更で数えが混ざる(I29)
- phase210 の look 2(2027-09) → 帯広の過去の行や通過の読みの直し: TRAIN のスコアのハッシュが替わると、confirm が止まる(I30)
- 11/21(土)の夜と 11/22 の朝の初日の確かめ(banei_result_check、nar_bias の要約と枠) → nar_bias_live・site_nar.race_result・地方の取得の枠の変更: 11/21 に初めて本番で動く経路が重なり、枠を分け合う(I31・I32、P131)

