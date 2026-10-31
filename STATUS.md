# STATUS(作業の入口。これだけ読めば始められる)

- 更新: 2026-10-26(整理)。**3KB 前後に保つ**。結果の要約は書かない。phase の結論は `reports/README.md`、仮説の今の状態は `reports/hypothesis_status.md`(台帳から自動生成)、期日は ai-docs の issue のマイルストーン。
- 本体 `C:\Users\kudou\競馬AI`(`code` ブランチ)。ai-docs は文書の鏡(`main` は文書、`code` はコードの写し)。本体を直してから同期する。

## 0. 目指す形(2026-10-27 決定。`reports/direction_hearing_2026-10-27.md`)

- 発走の直前に、市場の確率を土台にして「どこが割安か・どの人気馬が危ないか」を材料と参考の買い目で示す道具。中央・地方とも毎開催日に数レース。最終の判断はユーザー。
- 物差しは発走前のオッズで計った回収率(Stage 3)。対数損失・的中率は補助。凍結・Forward・台帳は変えない。
- 進める順: E 目的の文書(済)→ B 購入の記録(phase126 実装済み。記録 `data/bets/`。**合言葉は phase148 で外した**。phase149 で攻撃への守り: 送り主ごとに 2 秒・1 日 300 行・全体 1,000 行、他サイト・Host・日付のパスを断る、精算で発走後の記録を late_server)→ A 回収率の週次の参考表示(phase127 済。印ごとは 2027-03 まで出さない)→ C 直前の 1 画面(phase128 済、`soon.html`)→ D 中央の市場土台の影(11/28 以降)。新しい探索は、直前の画面に出す形で試せる物を優先する。
- **10/28 の決め(`reports/roi_issues_2026-10-28.md`)**: 道具は市場の平均に寄せ(「土台」= 人気帯の市場の回収率、「人気の型」は物差しの行)、研究は 0B41 のさかのぼり(中央 2021〜2023、D の前、phase146、reviewer 必須)→ Stage 3 の 1 本に絞る。信頼度の呼び名は変えない。3着内 pt だけの新しい探索は止める。**表示は phase145 で済み(10/28)**: 「A1 が強気」を外し「土台」、地方の週の表に物差し(1 番人気の複勝)。中央の物差しの列は 11/28 の A1 の判定の後に相談。
- **10/28 午後の深掘り(`reports/deep_dive_2026-10-28.md`、実装なし・ユーザーの判断待ち)**: 期日のある芽は 4 つ。
  - 10/31 より前: ai-docs への送付の範囲と mybets.html
  - 12/28 より前: nar_pre の DAY_STOP と、v4 の M0 の節の読み方
  - backup
  
  phase146 は設計の前に、T(発走予定 − 10 分)・Forward の経路・読み方を固定する。この分析で窓の T−10 × 払戻を一部見たので、`_logs/computations.txt` を試した本数に数える。
  - ユーザーの回答(同日): viz/site の生成ページは git の追跡から外した(8ea6eb3)。既に送った物は残す。窓を見た件は oos_ledger 2.4 に記入した。
  - phase147(nar_pre の通信の不調、d22fa2d)は、10/28 22:06 の launcher の再起動(pid 24360)から有効。閲覧サーバーは 22:07 に入れ替えた(phase148)。
  - 行わないと決めた物(ユーザー): ai-docs への送付の許可リスト、D: への backup、mybets.html の合言葉(/api/bets の合言葉も phase148 で外した)。
- **10/28 夜の穴狙い特化のアイデア(`reports/longshot_ideas_2026-10-28.md`、実装なし・ユーザーの判断待ち)**: 本命は案1(複勝の 1 頭集中の裾で他の馬の複勝)と案2(前走の相手のその後)。5 章の 6 つの決めが未回答。続きの市場の歪みの洗い出し `reports/market_bias_catalog_2026-10-28.md`(買う側の高は 4 本。H103 は当てはまる群が市場どおりと判明)。**phase146 の枠は #1・#2 の 2 本(ユーザーの決定 10/28)**。下調べ `reports/phase146_prep_2026-10-28.md` の後、**#1 は閉じた**(2020 年の T−10 で f≥0.85 が年 1 件)。**#2 は残す: 主は 3着内の実際 ÷ T−10 の見込み、T−30 の窓は 5 分を主・10 分を副、r≥1.5 主・≥1.3 副**(ユーザーの決定 10/28 夜、phase146 の設計で固定。oos_ledger 2.4 に件数だけの行を記入済み)。**取得中の `keiba_jv_odds.db` は読み取り専用でも開かない**(10/28 16:31 に調査の読みで backfill が落ち、18:03 に再開)。

- **10/29 未明のヒアリング(`reports/hearing_2026-10-29.md`)**: 振り切る。カチカチは回収率狙い(当たる確率 2〜3 割の帯)・まず地方、万馬券は当面は遊びの表示。**phase150 H106(勘 K1)を 10/29 に登録、10/30 から記録**(設計 `reports/phase150_k1_forward_design.md`、途中で見ない、重・不良の候補 600 頭の月末で終わり・最長 2028-04-29)。**会話の始めに、終わった月が `reports/phase150_logs/records_manifest.json` に無ければ `uv run python scripts/k1_forward.py counts` → oos_ledger 5 章に 1 行 → コミット(ユーザーは覚えていられないので Claude が行う。遅れても後から追いつける)**。
  - **10/29 の 2 回目のヒアリング(`reports/hearing_2026-10-29b.md`、実装なし)**: K1 は馬単で買う・2〜3 割は配当の手応え・月 1 万円・地方はレース数が多いから・読みは 5〜6R(後半は見返せる)。演繹: 手応え(馬単)と確かめ(仮想の複勝の多点)は分ける、目 = H028 の量、道具の形は「抜けた馬 → 2 着候補の馬単」。**ユーザーの決定(10/29 夜)**: 案は 1 → 3 → 2 → 4 の順で進める(5 は中央の枠と相談)、良馬場でも 2 着の選び方は同じ(ハナの上位)、買うのはまれで即PAT、最高額を除いた併記は不要、地方 2026-07〜09 は温存、海外・重勝・ゾロ目はやらない、H103 の注記は出さない。**案 1 = phase156 は 10/29 に済み**(`reports/phase156_report.md`: 抜けた馬 → 2〜4 番人気の馬単の土台 77.3%、抜けた馬の複勝 95.3%、月 1 万円の馬単は半年で −13,500 円・要る元手 21,000〜27,000 円、複勝 100 点/月なら SD 2.2% で半年で 89% と 100% を見分けられる。v1.1: 裏 2〜4 番人気 → 抜けた馬は 65.9%、マルチ 71.6% で表より悪い)。**案 3 = phase157 も 10/29 に済み**(`reports/phase157_standout_soon_design.md`: 土台の表に S1 の行(地方 馬単 77.3%・複勝 95.3%、中央 88.6%・96.1%)、直前の画面に「抜けた馬(単勝 1.5 倍未満)のレース」の節とカードの 1 行。次の build_site から反映、サーバーの入れ替えは不要)。**案 2 = phase158 も 10/29 に実装**(`reports/phase158_paper_wallet_design.md`: 記録に wallet(仮想 / 実際)、フォームの切り替え、mybets に財布ごとの表と「確かめ」の節(仮想の複勝・ワイドの回収率・SE・要る点数の目安)。カードは次の build_site から、受け口は 10/29 15:35 の閲覧サーバーの再起動で有効)。**案 4 = phase159 も 10/29 に実装**(`reports/phase159_review_tags_design.md`: 結果の後のレース詳細に「見返し」のカード(見た形・持ったまま)、`/api/review`、`data/reads/review.jsonl`、mybets に「見返しのタグ」。「前走 持ったまま」の表示はタグが貯まってから)。案 1〜4 は全部済み。**案 5 = phase160 H113(中央の「固い」: 初出走馬が 1/4 以上の未勝利戦の既走の T−10 人気 1〜3 の複勝、Forward・Stage 3・α なし)は 10/29 に設計 v1.1(reviewer 4 件の反映後)と部品まで済み**(`reports/phase160_fresh_maiden_forward_design.md`、`scripts/h113_forward.py`)。**10/29 18:22 に登録済み**(`reports/h113_registration.json`、2026-10-30〜印 250 頭の月末・最長 2028-04-29、ユーザーの決定「登録する」)。入力の 0B41 の週次は Windows のタスク `keiba_jv_odds_weekly`(火 22:00、0B42 の weekly も続けて。OPERATIONS_LIVE 7 章)。**会話の始めに `uv run python scripts/h113_forward.py counts`(終わった月が `reports/phase160_logs/records_manifest.json` に無ければ。火 22:00〜24:00 は避ける)→ 台帳に 1 行 → コミット**。印は 2〜4 月に集中し、秋の counts は 0 でよい。
  - 10/29 午前: **phase153** K2 笹川(H111)は勘より前の期間で差を確認できず P-終了、K3 横山和生・岩田望来の複勝(H112)は 2021〜2023 の窓では市場どおり(複勝 83.6%)で P-待機・期限 2027-03-31(`reports/phase153_report.md`、10/29 ユーザーの確認で確定)。**phase154 読みのボタン**は 10/29 に実装(`reports/phase154_reads_button_design.md`・`phase154_history.md`。レース詳細の購入の記録の下に「読み」のカード、記録 `data/reads/`、毎時の bets_settle で答え合わせ、mybets.html#reads。閲覧サーバーは 10/29 11:32 に入れ替え済み、ユーザーの許可)。
- **10/30 の行き詰まりの総点検(`reports/impasse_review_2026-10-30.md`、実装なし・ユーザーの判断待ち)**: 答え(今の材料は市場の平均の内側)は出ている。H113 は見込みでも検出力 23〜58% で行動が未定。「新しい確認は Forward だけ」の文が、0B41 の 2025・2026 の春と未取得の中央 2014-06〜2019 を塞ぐ。**ユーザーの決定(10/30)**: 1 別の判定 → **phase162 H114**(設計 v1.1 reviewer 済み・`scripts/h114_retro.py`。α は A = H016 の予約 0.025 を移した(10/30)。0B42 の取得が終わったら counts → ユーザーの確認 → 台帳に開始の行 → run 1 回)、2 0B41 の下限を 2019・2015 の各 1 レースで試す(0B42 の後)、3 H113 の α・行動を台帳に追記(済み)、4 C2 は記述と表示の土台に限る(済み)、5 H110 P-待機(済み)。
- **10/30 夕の 3 つの課題(① Forward だけ・② 期間が長い・③ 中央の望みが薄い)への決め → phase163**(`reports/phase163_past_block_design.md` v1.1、reviewer 5 件の反映済み): 方針を「結果を誰も読んでいない期間(Forward か、取得前に登録した過去ブロック)」に改めた(research_policy 0 章・1 章・7 章・14.3・**14.9**)。過去ブロック「中央 2014-06-07〜2019-12-28」に H115(S1 の複勝の床 + R ≤ 1)・H116(H090 の束の中央版 R2〜R4)を α 0.025 ずつで登録する案。経路は JV-Link 蓄積系 RACE(範囲つき、`docs/scraping_design.md` 9.2)。**順序(設計 5 章)**: 0B42 の終了 → probe_floor → option の試し(2012-01)→ dev 2021〜24 の取得と R の一致のテスト → 登録(承認)→ 本番の取得 → counts → run。H113 は変えず放置(ゼロコスト)。登録の前にブロックの期間の物は取らない。**部品は 10/30 に実装済み(設計 4 章の一覧、`scripts/jvhist/`・`h115_s1_floor.py`・`h116_danger_retro.py`・`h116_dev_effect.py`)**。次に動かす物(各 1 回・承認つき): `uv run python scripts/jvodds/probe_floor.py`(2019・2015)→ `scripts/jvhist/fetch.py trial` → `fetch.py dev` → `scripts/jvhist/match_check.py` → `scripts/h116_dev_effect.py` → v1.2 → `retro_common.register()` → `fetch.py main`。

## 1. いま動いている物

- **phase162(10/30〜)地方の出馬表のオッズの遅れの試し**: `scripts/nar_odds_probe.py run` を 10/30 09:2x にアプリのターミナルで起動(30 組で終わり、最長 3 開催日。止まったら同じコマンドで続き)。終わったら `report` → 設計 2 章の判定(`reports/phase162_nar_odds_lag_design.md`)。`logs/odds_probe.stop` があれば制限の疑いで止まった印。

- 予想の本命: A1(影で v2)。自動運用は `scripts/live_launcher.py` 常駐(OPERATIONS_LIVE.md)。10/28 23:38 の Claude アプリの更新で会話から起こした常駐が止まり、10/29 00:25 にタスクから起動し直した(会話からはタスクで起こす。OPERATIONS_LIVE 2 章)。
- 地方の補正: 転入 × シルバーステート −2pt(phase84)。隣の馬番の組 ×1.10(phase93)は **10/29 から外した**(倍率 1.0 の版、10/24〜28 の版は履歴。ユーザーの決定 10/28)。**お試し: 10/24〜10/28 は馬単の規則を止める**(`config/nar_plan_trial.json`、10/29 から自動で戻る。ユーザーの決定 10/28: 戻す。見込みの楽観はモデル側の問題として扱い、延長しない)。
- 前向きの記録(途中で見ない): 調教の取得の試行(〜11/20)、印の重なり phase105(`data/signals/`)、平場の影 phase107(`data/shadow_special/`)、H028・H029、重賞 H066・H068・H076、H003・H009b、v3 Forward、track_bias、H106(phase150)。`data/signals/`・`data/shadow_special/` は手元だけ(.gitignore)で**消さない**。
- サイトの表示だけ(記録・成績なし): 印 +n −m(phase105)、消し候補 R=n(phase117、phase144 で R8・R9 を足した)、上がり好走(phase144)、重賞の 0-0-0-N(phase120)、地方の逃げ候補 3 頭以上の注意(phase125)、直前のカードの「複勝の傾き」(phase164、H110 の印、中央の T3 の T−10、10/31 から)。重賞は `keiba_graded.db`。灰色の棚(P-有望・P-待機)の一覧は `reports/gray_shelf_2026-10-30.md`。
- **phase122 地方 v4 の Forward(H096、2026-10-28〜2027-04-27、途中で見ない)**: 登録 `reports/nar_v4_registration.json`(対象の modules・fixed_files・config/nar_v4_model.json・uv.lock を変えると止まる)。look は 12/28・2/28・4/28 以降に各 1 回(`nar_v4_forward.py look --k N`、先に台帳に「phase122 look N の開始の行」)。月 1 回 `counts` で件数だけ。α の外の採用の判断。設計 `reports/phase122_nar_v4_design.md`。運用のコード・本命は変えない。
- サイトの改善案帳(2026-10-27 夜、claude.ai の artifact「KEIBA LAB 改善案帳」44 案・モック 14 枚)。**phase129**(判定の色の段・スマホの「次」ボタン・レース詳細の 3 行サマリ、表示だけ)は 10/28 実装済み `reports/phase129_site_glance_design.md`。下ナビの「あと n 分」は次の開催日に実物で確認。残りの案は改善案帳から選ぶ。
- 引き継ぎ前の点検(10/27 夜)`reports/handoff_review_2026-10-27.md`: 設計は反映済み(phase130 v3・131 v4・phase94 の材料)。**phase132 は live_launcher の再起動(10/27 06:27 起動のまま)で有効**。
- **未了(10/27 22:10)**: live_launcher は 22:06 に新しいコードで起動し直した(21:10 に DNS の失敗で古いコードが全体を止めていた。phase132 ならその日だけの停止)。古いログは `build_site_until_20261027.log` に退避。閲覧サーバーも 22:10 にユーザーの許可で止めて新しいコードで起こし直した。issue #45 はユーザーが閉じた。監査の表示の残りは済み: 合成量 S は phase136 で地方のレース詳細だけ、ハナの見込みは phase137(`keiba_ai/hana.py`、`config/hana_model.json`、中央・地方の隊列の欄に上位 3 頭。逃げ候補の頭数は替えていない)。
- 10/27 夜の修正: phase134(H003・H009b の Forward の守り `forward_guard.py`、`market_lore_check.py` の登録後の変更の記録、R-5 の読み方、v4 の除外 15% で相談)、phase135(確定・取消・人気の判定を `keiba_ai/results_rules.py` に)。
- 研究: research_policy v3。台帳 `reports/hypothesis_registry.md`、期間 `reports/oos_ledger.md`、ローダー `scripts/db_window.load_window`。
- **10/28 夜の自主の探索(phase140〜143、結果は各 history)**: 140 地方の3着内の直接学習は dev で止めた(07〜09 は未使用のまま)。141 H103(前走上がり上位の好走)はモデルも取りこぼす、H104 休み明け 2 走目は地方、H105 モデルも 1 位の人気馬は中央で次に進む条件を満たす。142 v4 の比に割安の根拠なし。143 H104・H105 は危険度の束に足す候補。優先度は 10/28 朝にユーザーが確定。**phase144 で表示に組み込み済み**(消し候補の R に地方 R8 休み明け 2 走目・中央 R9 モデルも 1 位の人気馬、H103 は「上がり好走」の印と直前の画面の行。次の build_site から自動で反映)。中央 D の群 GC は H103 と同じ定義。
- **10/28 の調教の探索(済)**: phase138 H101(OP 以上の調教の時計)P-不安定、phase139 H102(重賞の消しに坂路の条件)P-待機・表示に足さない・表示の規則も変えない。坂路 2003〜2018 は `keiba_training_hist.db`(1.7GB、試行の DB とは別)。

## 2. 触ってはいけない物(凍結・取り置き・固定)

- `reports/model_freeze.json` の main・display 区分のコードと config。ハッシュが変わると predict が止まる。
- `src/keiba_ai/cli.py`(T3 のオッズ記録の基準)。
- 期間 2026-01〜09 は取り置き(v3 の参考の評価で使用済み)。過去走として読む以外に使わない。例外は H114(phase162)の run 1 回だけ(2025 の使い切りも同じ。10/30 ユーザーの決定、oos_ledger の phase162 の行)。
- 事前登録・台帳・oos_ledger の既存の行(追記のみ)。
- `reports/v3_forward_registration.json` の modules と fixed_files。変えると段1・段2 が止まる。
- 固定のハッシュに入るファイル: phase95・96 の graded_* と両計画書、phase78 段 B のコード、H003・H009b の Forward。

## 3. 次に動く日(各 1 回。詳細は issue のマイルストーンと各設計書)

- **回収率に効く物(手を割く)**: **0B41 段 1・R1・phase146 は 10/29 に済み**(phase146 は #2・#3・#4 とも切る、Stage 3 の候補は空。#3・#4 は今夜の指示で足した。`reports/phase146_report.md`)。**D(phase131 v6.1)の探索も 10/29 に済み**: 群は G3・G2、2024 の改善 +0.0007 [−0.0026, +0.0041] で登録の条件を満たさず P-待機(`reports/phase131_history.md`)。**10/29 ユーザーの確認「良い」で確定**: H015 の改訂・H107 は P-終了、H108・D は P-待機、14.8 も確定。0B41 からの Stage 3 の候補は今は無い。**ブリンカーの見直し(phase151、H109)も 10/29 に済み**: 初ブリンカーの勝ちは T−10 の見込みどおり(印 ÷ 対照 1.03 [0.83, 1.24])で P-終了(`reports/phase151_report.md`)。**文献・ネットの横断調査(`reports/lit_survey_2026-10-29.md`、10/29)で候補 C1〜C6。C1 = phase152 H110(単勝 → 複勝の公正価格、Dr. Z 型)は 10/29 に済み: v1.1 は検出力不足で run せず、v1.2(50 倍未満)で印 643 頭の複勝 91.4% [77.0, 107.4]・印 ÷ 対照 1.19 [0.98, 1.46] → P-終了(`reports/phase152_report.md`)。帯ごとの回収率は単調(76→91%)だが 100% に届かず、ずれは単勝の側。C2 = 0B42(馬連の時系列)の取り込みは **phase155**(`reports/phase155_jv_0b42_design.md` v1.1、reviewer 5 件の反映後)。段 0 で 2020-01-05 まで取れた。**段 1 は 10/31 04:27 に完了(23,605/23,607R、台帳 2.3 に件数の行)。R1 も 10/31 に済み(一致 99.84%、`reports/phase155_logs/r1.json`、台帳に結果の行)**。段 2 の weekly は火 22:00 のタスク(OPERATIONS_LIVE 7 章)。次は C2 の設計(**10/30 の決定: C2 は記述と表示の土台に限り、比で組を選ぶ Stage 3 の候補にはしない**。phase155 設計 1 章の追記)。** 次は 12/28 の v4 look 1。
- **日が来たら実行するだけの物**(どう出ても回収率の判断は変わらない。途中は見ない。登録・実行日はそのまま): A1 の判定、H006・track_bias、v3、段 B、H003・H009b、H066〜H076、phase105・107。

- ~~10/29: 地方の見直し~~ **10/28 に全部済み**(`reports/phase94_trial_review.md` 5・6 章: 連番の補正は 10/29 から外す、馬単のお試しは戻す、`--run` 1 回、基準・λ は変えない、phase80 1.3 の地方の値は設計 6.4。判定の色の文言はユーザーの判断で出さない)。
- 11/21〜: 調教 `trial_report.py` → 事前登録の準備(phase76)。`provision_desc.py`(先に台帳に記入)。
- 11/28〜: A1 の判定 `confirm_report.py --judge`(v3 の切り替えは判断しない)。その後に phase80 の中央の値、phase89 の再点検。
- 12/29〜: `track_bias_check --forward`。
- 2027-01-15〜: H028・H029 の分析を設計で固定してから。
- 2027-03: α の配分(issue #47)。3/31〜 phase78 段 B `--evaluate`、`phase95_evaluate.py`、共通の見直し。
- 2027-04-01〜: v3 の Forward(手順は phase104 設計。途中で見ない)。
- 2027-05-07〜: H003・H009b の Forward は **`scripts/forward_guard.py h003`・`h009b` 経由**(先に台帳に開始の行。直接 `--forward` した結果は判定に使えない。phase134)、その後 phase96・107 の評価(H003 の結果ごとの読み方は oos_ledger の phase134 G3 の行)。
- 2027-07-31 まで: H035 の保留の見直し。
- 凍結の解除のとき: 中央へ連番の補正(phase93。組の確率の校正に限る。ワイド・馬連・3連複の回収率では中立 H065・H094)、phase94 4 章の点検。前走が障害 × 芝 +2pt(phase101)は候補から外した(主は −0.7pt、+2.2 は結果を見た後の層。`reports/audit_2026-10-27.md` E9)。
- 横断の監査(2026-10-27、`reports/audit_2026-10-27.md`)の承認済みの進め方: 表示・文書の修正(済)→ **phase130 JRA-VAN 0B41 時系列オッズの取り込み(実装済み。段 1 は 10/29 に 23,605/23,607R で完了(2R は 0B41 にデータなし)、DB `keiba_jv_odds.db`。R1 も 10/29 に済み(`reports/phase130_history.md`)。**段 3 = 発走時刻 RA は試し(10/27 19:21)で過去分が取れず、運用分だけ weekly に足す(phase131 の Forward の主の T と δ の記録)。phase131 の開発の T は v6.1 で予定の発走 − 10 分(`reports/phase146_logs/post_times.json`)、Forward の主は RA の発走時刻 − 10 分**)→ R1 の品質の試験(済)→ phase131 中央の市場土台 D(設計 v5、開発 2021〜2024。取り置きは読まない。影は事後計算。段 1 の後)。段 2 の毎週の予約(火 22:00)は R1 の後に登録の前に確認。**phase132 運用の守り(実装済み、live_launcher の再起動で有効)・phase133 研究方針 v4(research_policy 14 章、`reports/ledger_summary.md`)は済み**。

## 4. 作業の種類ごとに読む文書(これ以外は必要になってから)

| 作業 | 読む物 |
|---|---|
| 予想を出す・運用する | `使い方.md`、`OPERATIONS_LIVE.md` |
| 予想の出力・買い目・見送りを変える | `docs/prompt_spec.md`、該当の設計書の決定の節 |
| 研究を始める | `research_policy.md` 0章、`hypothesis_status.md`、必要なら台帳と `oos_ledger.md` |
| データ取得 | `docs/scraping_design.md`、オッズは phase48 の 1〜6 章、地方は phase14 |
| 予想サイト | `scripts/build_site.py` の該当関数、phase20 |
| 経緯・過去の結果 | `reports/README.md` → その phase の設計書 |
