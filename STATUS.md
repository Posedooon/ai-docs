# STATUS(作業の入口。これだけ読めば始められる)

- 更新 2026-11-12(22 KB から縮めた。前の全文は `reports/status_archive/2026-11-12.md`)。**3KB 前後に保つ**。結果の要約・経緯は書かない(phase の結論 `reports/README.md`、仮説 `reports/hypothesis_status.md`、旧版の全文 `reports/status_archive/`、期日 `config/notify_schedule.json`)。各 phase の今の状態は設計書の末尾「今の状態」。
- 本体 `code` ブランチ。ai-docs は文書の鏡(本体を直してから同期)。

## 0. 方針

- 目指す形: 発走の直前に、市場の確率を土台にして割安な馬と危ない人気馬を示す道具。物差しは発走前のオッズの回収率。11/06 に重心を「危ない人気馬を外す・複勝に寄せる」側に置くと決めた(`reports/review_2026-11-06.md` 10 章に決定 18 件)。
- 研究方針 v5「記録第一」(research_policy 15 章): 新しい物は自由に試し、終わりに oos_ledger 6 章へ 1 行。検定は本命の入れ替えと主の買い目の変更だけ(R4)。既存の登録は途中で見ない。表示だけの物は校正が合えば出す。

## 1. 会話の始めに確かめる(コマンドはどれも `uv run python scripts/…`)

- 1 回だけの評価の前に `eval_order.py check <id>`(phase271。開ける順番の表は `config/eval_order.json`、一覧は `eval_order.py status`)。
- 調教の取得の試行: `data/raw/jravan/daily/status.json`(〜11/21。止まっていたら伝える)。ログの最後の行のハッシュを週 1 回 `reports/phase50_logs/log_head.txt` へ(次は 11/18 ごろ)。
- K1(H106): 終わった月が `reports/phase150_logs/records_manifest.json` に無ければ `k1_forward.py counts`(月末の 3 日後から)→ oos_ledger 5 章に 1 行 → コミット。look の前に `phase205_k1_look_side.py check` と audit_2026-11-03 10 章の相談。
- H113: 同じく `reports/phase160_logs/records_manifest.json` を見て `h113_forward.py counts`(火 22:00〜24:00 と 0B41 のタスクの実行中は避ける)→ 台帳 → コミット。
- 地方の ◎ の複勝(phase183、R4): `nar_place_trial.py counts`。抜けの率が低い・changed_modules があれば伝える。2,000 に届いたら台帳に開始の行 → コミット → `look`(1 回)。
- 月の始め: `phase233_unwon_fade.py counts`(来にくい人気薄の札。件数だけ。記録の欠けが 5% を超える月があれば伝える。札の馬が 3,000 頭に届いたら台帳に開始の行 → コミット → `look`(1 回))・`central_gauge.py counts`(phase266 の目安、11/14〜。件数だけ。no_a1_pre が多ければ札の記録が途切れている。成績の表は 2027-04 の半年の見直しで 1 回、未勝利戦は除く)・`plan_up_wide.py report`(phase239)。
- 月の始め: `nar_h028_29.py counts`(phase273、地方の当日の偏り・オッズの動き。件数だけ。記録の欠けが 15% を越えた・発走時刻なしが出た・偏りの記録の定義の版が 2 種類以上なら伝える)。2027-01-16 以降に `freeze` を 1 回(結果は読まない)、look は 3 月の相談で水準を決めた後。
- パドック(phase201 段 3b、タスク keiba_paddock_3b、毎晩、12 月中ごろまで): `logs/paddock/nightly3b.log` の最後の晩と `data/paddock/FETCH_STOP` を見る(印があれば理由を伝える。消すのはユーザー)。止めるときは `data/paddock/STOP`。
- 中央の開催日の後(件数と欠けだけ。`data/late_odds/status.json`・`data/late_drop/status.json`・`data/hour_move/status.json` が stopped なら理由を伝える):
  - `late_odds.py counts`(phase240): 大きく売れた馬が 10 頭を超えたら `report`(10 頭・20 頭のときだけ動く)→ 表をユーザーに見せる。
  - `late_drop.py counts`(phase242): 選んだ点が券種ごとに結果つき 20 点に届く前に、表の道具を作る(台帳 6 章の行)。
  - `hour_move.py counts`(phase246): 札の馬(結果つき)が 100・300 頭に届いたら `report` → 表をユーザーに見せる。
  - `train_kind.py counts`(phase252): unknown の割合が 5% を超えたら理由を伝える。札の馬が 300 頭で `report`(中間。外すか続けるかの読みだけを見せ、表は開かない)、600 頭で `report`(最後)→ 表をユーザーに見せる。
  - `race_level_tag.py counts`(phase255、札 2 つ): unknown の割合と、`data/race_level/levels_<日>.json` が開催日にできているか。JRA-VAN の週次の更新(月 21:00)の後に `check`(レベルの不一致が 2% を超えたら理由を伝える)。札ごとに 300・600 頭で `report`(中間は読みだけ見せる)→ 表をユーザーに見せる。
  - `yosou3_records.py counts`(phase268、11/21〜): feat_guard の日 = 守りで出せなかった日、age_band が 90-120 に寄っていないか。成績の表は 2027-04 に 1 回(look 前の札の馬と未勝利戦は除く)。
- ばんえいの開催日の後(発売中の 14〜21 時は避ける): `banei_sold.py counts`(phase245、11/09〜。件数だけ)。売れた馬(結果つき)が 50・100 頭に届いたら `report` → 表をユーザーに見せる。

## 2. いま動いている物

- 自動運用 `scripts/live_launcher.py`(Windows のタスク。OPERATIONS_LIVE.md)。閲覧は Funnel → 8765。週次のタスク: 0B41・0B42 火 22:00、中央の RACE と DIFN 月 21:00(`config/jvlink_schedule.json`)。通知 `keiba-notify` 毎時。夜の点検 `keiba-night-check` 毎晩 21:00(テスト + pin_guard、落ちたら通知 N12、phase249)。タスクの全体図は review_2026-11-06 5 章。
- 朝のまとめ(7:30)に「期間で動いている取得」(`config/notify_running.json`、phase257)。**期間の取得を始める・終えるときは、その一覧に 1 行足す・消す**。
- 前向きの記録(途中で見ない): H106・H113・H096(v4)・v3・H003・H009b・H006・H028・H029・H066〜H076・phase105・107・track_bias・phase183・phase206・phase210。地図は review_2026-11-06 9 章。`data/signals/`・`data/shadow_special/`・`data/place_trial/`・`data/nar_value/` は消さない。
- 予想の本命は A1(影で v2)。確認期間は 11/08 で打ち切り(事前登録の修正 3、phase259。**11/28 の `--judge` は行わない**)。凍結は続ける(A1 は裏で動かす)。**中央の画面は 11/14 のレースから印が予想2**(phase266。切り替えは `config/central_gauge.json` の switch、前の日のページは変えない)。上がり好走のワイドの自動購入の ◎ も 11/14 から予想2(phase267)。is_primary・札の材料・成績のページは予想1 のまま(研究方針 15.5)。
- 札は言葉だけで分かる形・説明は 1〜2 文(ユーザーはスマホで見る。種類の上限は 11/07 に外した、1 頭は直前 3・詳細 5、phase228)。量が 1 ポイント未満の札は出さない(phase276。騎手の傾向のルメール・丹内を外し、高杉・平場は残す)。`viz/site` は会話から読めないので `http://127.0.0.1:8765/` を UTF-8 で読む。

## 3. 次に動く日(直近 3 つ。全部は `config/notify_schedule.json`、手順は各設計書)

- **中央の開催日 11/14(土)・15(日)の朝**
  - ユーザーの手(自動購入): 即PAT の入金(節ごとに 1 回。残高は節の最終日の翌日の午前に口座へ戻る、JRA)と、朝 8:20 以降・最初のレースの前に `ipat_auto.py arm --date <日> --day-cap 3600`(前の日には作れない)。まとめるなら期間の印 `ipat_period.py arm --from --to --day-cap`(phase244、1 回で 31 日まで、日の封は送り手が 08:40 以降に自動。作るときに前もって作った 11/15 の印は外す)。11/15 の印は 11/08 に空の計画へ結びついたので作り直す。
  - 会話の始めに STOP(`data/ipat/STOP`)が残っていたら伝える(11/08 夜に消えた。東京12R ワイド 5-7 は履歴に無く買えていない、phase241・239)。arm の前に `data/ipat/up_wide_<日>.json` の axis_model が v2・no_axis が半分より少ないか(phase267)。
  - 11/14 に見る(画面の替えの最初の日): 一覧・レース詳細・直前の画面が新しい形で出たか、`data/central_gauge/2026-11.jsonl` に行が出たか(phase266)/中央の記録 5 つに当日の行が出たかと `logs/record_errors_2026-11-14.json`(phase251)/予想2 の行が記録されたか・朝の予想の照合が結ばれたか(model_mismatch でない)・「騎手名 … 成績を引けません」の warning の数(phase265_jockey_name_fix_design 5 章 6)/`levels_2026-11-14.json` と札 2 つが出たか(phase255)/図の上の行と結果の図が当日のレースで出るか(phase254・256)/直前の急落の所要秒・0B32/0B34 の発表・phase240 の 1 回目(phase242)。
- **地方の開催日ごと(phase235)**: 地方の複勝オッズの取れ方を `logs/nar_pre/odds_<日>.jsonl`(ok の数)と `odds_budget_<日>.json`(1 日 80 まで)で見る。`logs/nar_pre/ODDS_STOP` があれば止まっている(robots の不許可。消すのはユーザー)。
- **11/21(土)の朝(予想3 の表示の初日、phase268)**: `feat_2026-11-21.json`・3 つ目のタブ(スマホの幅)・発走 30 分前ごろの数字・記録の行・record_errors を見る(設計 7 章)。11/14・15 の画面の替えに問題があれば `config/yosou3.json` の start を後ろに。

## 4. 触ってはいけない物

- `reports/model_freeze.json` の main・display 区分のコードと config(ハッシュが変わると predict が止まる)、`src/keiba_ai/cli.py`。
- 取り置き 中央 2026-01〜09・地方 2026-07〜09(過去走として読むだけ。地方は v5 の最終の検証に取っておく)。事前登録・台帳・oos_ledger の既存の行(追記のみ)。
- `data/cache/*.pkl` は .gz(phase213)。train_v3 は pkl が無いと黙って作り直すので、走らせる前に展開する。
- 固定の対象の一覧は `uv run python scripts/pin_guard.py check`。フックを `KEIBA_PIN_OK=パス` で通すのは、ユーザーの明示の承認のときだけ。登録の固定の対象(registration.json と phase95・96・78 段 B・H003・H009b のハッシュ)も同じ。

## 5. 進行中・相談待ち(1 行ずつ。中身は各設計書の末尾「今の状態」、前の表の全文は `reports/status_archive/2026-11-12.md`)

- 11/14 から数える・見る物(1 章・3 章): 直前オッズの記録(phase185・240)・中央の画面の替えと目安 2 つと自動購入の ◎(phase266・267、台帳 6 章に 4 行、研究方針 15.5 に R4 の例外)・前残り・差し・上がり矢印(phase254・256、`site_corner.py`、境は `config/corner_bias_live.json`、表示は 11/10 に全部済み)・前走の相手のその後の札 2 つ(phase253・255)。予想3(phase268、`site_yosou3.py`)は 2026-11-21 のレースから表示(選ぶ年は 2025、研究方針 15.6)。
- 直前の急落に乗る自動投票(phase242): 11/14 から dry(既定)。本番は IPAT の印 + この戦い方の印(ユーザー)で 1 レース単勝 1 点。
- 自動購入(phase186・218・241・243): 既定は買わない。手の buy・stat・history は `ipat_auto.py`(保存済みの認証と y 1 回)。v1.1(印を作り直したら after_arm の行を送る)は設計・reviewer 済み、実装は 11/08 に止めて元に戻した(ユーザーの判断待ち)。
- 上がり好走のワイド(phase239): 係 `plan_up_wide.py plan` が計画に書く(タスク keiba-plan-up-wide は毎日 08:15〜16:15、10 分おき)。開催日の朝 08:20 以降に arm --day-cap 3600(+ 他の戦略、ユーザー)。
- A1 の打ち切りの評価(phase223・259): 記述で、判定ではない(`reports/confirm/early_stop_a1.md`)。11/28 の判定は行わない・凍結は続ける。v2 の買い目 A 101.2% は参考(長い期間は phase264 で 73.9%)。
- build_site の分割(phase251): **新しい札は site_race.py へ**(置き場所は build_site.py の先頭の表)。
- 止まったタスクの起こし直し(phase250): 最初の 1 週間(〜11/16)は launcher の警告と日のログで、起こし直し・メモリの待ちの回数を見る。
- 地方の結果ページの取り直し(phase262、1 日 200 ページの中の 40 ページ): launcher は 11/11 22:32 に起こし直した。取り直しのすぐ後に作り直しが走るかを見る。
- 来にくい人気薄の札(phase230〜233): 記録中(1 章)。3勝クラスの 2〜3 走目の人気馬の札・「来る」2 個以上(2027-04)・買い方への組み込み(look の後に R4)は別。
- 朝のまとめの進捗(phase257 v1.2): 中央の記録 3 つに「36 レース中 35 レースを記録」を 11/12 に実装(466ea86。見張りは記録の JSONL とレースの一覧だけを読み、DB を開かない)。見張りは 11/12 09:06 に起こし直した(ユーザーの了承)。**次の 1 手: 11/14 以降のまとめで進捗が出たかを見る**(数が出るのは 11/15 の朝から)。表までの頭数・点数は 2 段目の候補。
- 春の評価の順番の表(phase271、issue 47): 11/12 実装(表 `config/eval_order.json` 35 行・道具 `eval_order.py status|check <id> [--run]`・予想ページ「記録を開ける順番」・研究方針 15.7・台帳 6 章に 1 行)。設計は v1.4(実装で出た 8 点に答え済み、直しは c63337e)。issue 47 は結果のコメント済みで、3 月の相談まで開けておく。**12/27 までに固める決め 2 本**は 11/12 に設計・レビュー・承認・**実装・固定まで済み**(道具・登録・台帳 6 章に固定の行): 印の突き合わせ phase272(`signal_join.py`、1c0ec40。表に p105_d・p105_m を足して 37 行)、地方の偏り・動き phase273(`nar_h028_29.py`、787f5c3)。11/12 に 3 か所を直して固定を作り直した(272 v1.4・273 v1.3、台帳 3b0dfdb)。
- 3 つの見方の組み合わせ(phase275): 11/13 run 済み。主は「見込みあり」(3着内だけ。勝ちは差を確認できない・回収率は 100% 未満・開発の窓の読み直し)。適性だけの分は差を確認できない、血統 × 馬場は門で走らせず。11/13 追いの確かめ(設計書 9 章、物差しを 10 分前の単勝 + 複勝に)も run 済み: 上積みは残る向き(主2 −0.00042、1 回目の約 8 割。弱い証拠・同じ窓の 2 回目・「確認」ではない)。適性だけの分は今回も差を確認できない。ユーザー 11/13「2」(画面に出して前向きに数える)→ phase277。
- 「3 つの見方がそろう」札(phase277、中央・表示だけ): 設計 v1.5(reviewer 済み)。ユーザー 11/13「1.よい 2.だめ。明日。 3.よい 4.よい」= **始める日は 2026-11-14 のレースから**(予想3 のタブと記録は 11/21 のまま。札のためだけに予想3 の計算を裏で使い、材料は `data/three_views/y3/`)。**11/13 の夜に start まで済み**(開始の行 891c764 → 係数 c73b64d → 差し込み 6877a56 → ユーザー「スタートしよう」→ start・台帳の表示の行・eval_order の p277 = 4a6b485。確かめた物は設計 7 章)。**11/14 の昼に見る**: `three_views_records.py counts`(札の行と理由の行・馬場状態の出どころ)と `logs/record_errors_2026-11-14.json`。初日は札が出ない可能性あり(予想3 の材料の守り)。**戻すときは start を 2099-01-01 に(1 行)**。
- パドック映像(phase201 段 3b): 約 30 晩(12 月中ごろ)→ 前半・後半とも 9 割で counts → check-a → run を 1 回ずつ(毛艶は check-a を通った物だけ)。
- ばんえいの坂の姿勢(phase269、私的利用はユーザーの決定): 11/13 にやり直し(2 回目・最後)を動かし、**通らなかった**(馬番 11R 7 頭/線 8・点の確信度 11R 0.1 台と 1R 0.3〜0.5/線 0.5・関節の絵 2/10 枚/線 8・坂の上の規則は札 4 つのうち 1 つしか拾えず)。段 2(残り 22 本の取得)には進まない。追跡と関節は再び動かさない。ユーザー 11/13 夜「2」→「1」で、別の形 = **坂の時刻を全景から目で読む小さな試し(phase278)**を設計(`reports/phase278_banei_slope_time_design.md`。手元の 2 本だけ・取得なし・読み手 2 人)。**承認待ち**(公式の数との突き合わせを入れるか)。承認の後に、新しい会話で道具 → 読み(中央の開催日 11/14・15 を避け 11/16 以降)。
- 的中率・期待値ページ(phase234・235): 地方の複勝の過去の実際は記録がたまるまで「—」。
- 先の長い物: JRA-VAN 中心(phase200・203・217、段 C は 185 の後・一本化は 2027-05)・ばんえい(phase207〜210、記録中・look 1 は 2027-03)・地方の土台と木(phase190・191、棚・v5 は 2027-04)・クラスの穴バイアス(phase221・222、P-待機・2027-04 の危険度の設計で使う)・通知と地方の投票(phase212、合算の上限は未決・ユーザー)。
- 閉じた(再び持ち出さない): トリプル馬単の持ち越し(phase258、人気を外した側は数えない)・印が人気薄を拾ったレース(phase260、買い方の候補として出さない・数え直さない)。
- 過ぎた日・済みか未確認: 11/7(土)の昼の平場の影 `data/shadow_special/2026-11.jsonl`(phase188)と中央のページの新しい表示 3 つ・直前の画面の騎手の行。11/8 以降の `uv run python scripts/banei_odds.py counts --date 2026-11-07`(phase208)。11/10・11/11 の週次の確かめ(期日の表)。

## 6. 作業の種類ごとに読む文書

| 作業 | 読む物 |
|---|---|
| 予想を出す・運用する | `使い方.md`、`OPERATIONS_LIVE.md` |
| 予想の出力・買い目・見送りを変える | `docs/prompt_spec.md`、該当の設計書の決定の節 |
| 研究を始める | `research_policy.md` 0章・15章、`hypothesis_status.md`、必要なら台帳と `oos_ledger.md` |
| データ取得 | `docs/scraping_design.md`、オッズは phase48 の 1〜6 章、地方は phase14 |
| 予想サイト | `scripts/build_site.py` の該当関数、phase20 |
| 経緯・過去の結果 | `reports/README.md` → その phase の設計書。旧 STATUS は `reports/status_archive/`(11/06 まで `status_archive.md`)。サイトの「記録」`http://127.0.0.1:8765/phases.html` |
