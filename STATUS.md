# STATUS(作業の入口。これだけ読めば始められる)

- 更新 2026-11-09。**3KB 前後に保つ**。結果の要約・経緯は書かない(phase の結論 `reports/README.md`、仮説 `reports/hypothesis_status.md`、旧版の全文 `reports/status_archive/`、期日 `config/notify_schedule.json`)。各 phase の今の状態は設計書の末尾「今の状態」。
- 本体 `code` ブランチ。ai-docs は文書の鏡(本体を直してから同期)。

## 0. 方針

- 目指す形: 発走の直前に、市場の確率を土台にして割安な馬と危ない人気馬を示す道具。物差しは発走前のオッズの回収率。11/06 に重心を「危ない人気馬を外す・複勝に寄せる」側に置くと決めた(`reports/review_2026-11-06.md` 10 章に決定 18 件)。
- 研究方針 v5「記録第一」(research_policy 15 章): 新しい物は自由に試し、終わりに oos_ledger 6 章へ 1 行。検定は本命の入れ替えと主の買い目の変更だけ(R4)。既存の登録は途中で見ない。表示だけの物は校正が合えば出す。

## 1. 会話の始めに確かめる

- 調教の取得の試行: `data/raw/jravan/daily/status.json`(〜11/21。止まっていたら伝える)。ログの最後の行のハッシュを週 1 回 `reports/phase50_logs/log_head.txt` へ(次は 11/18 ごろ)。
- K1(H106): 終わった月が `reports/phase150_logs/records_manifest.json` に無ければ `uv run python scripts/k1_forward.py counts`(月末の 3 日後から)→ oos_ledger 5 章に 1 行 → コミット。look の前に `scripts/phase205_k1_look_side.py check` と audit_2026-11-03 10 章の相談。
- H113: 同じく `reports/phase160_logs/records_manifest.json` を見て `uv run python scripts/h113_forward.py counts`(火 22:00〜24:00 と 0B41 のタスクの実行中は避ける)→ 台帳 → コミット。
- phase183(地方の ◎ の複勝、R4): `uv run python scripts/nar_place_trial.py counts`。抜けの率が低い・changed_modules があれば伝える。2,000 に届いたら台帳に開始の行 → コミット → `look`(1 回)。
- phase233(来にくい人気薄の札、記述の前向き): 月の始めに `uv run python scripts/phase233_unwon_fade.py counts`(件数だけ。記録の欠けが 5% を超える月があれば伝える)。札の馬が 3,000 頭に届いたら台帳に開始の行 → コミット → `look`(1 回)。
- phase240(締切前の最後のオッズ、中央の開催日の後): `uv run python scripts/late_odds.py counts`(頭数と欠けだけ。`data/late_odds/status.json` が stopped なら理由を伝える)。大きく売れた馬が 10 頭を超えたら `report`(10 頭・20 頭のときだけ動く)→ 表をユーザーに見せる。
- phase201 段 3b(タスク keiba_paddock_3b、毎晩、12 月中ごろまで): `logs/paddock/nightly3b.log` の最後の晩と `data/paddock/FETCH_STOP` を見る(印があれば理由を伝える。消すのはユーザー)。止めるときは `data/paddock/STOP`。
- phase242(締切直前の急落に乗る自動投票、中央の開催日の後): `uv run python scripts/late_drop.py counts`(件数だけ。`data/late_drop/status.json` が stopped なら理由を伝える)。選んだ点が券種ごとに結果つき 20 点に届く前に、表の道具を作る(台帳 6 章の行)。
- phase245(ばんえいの大きく売れた馬・ずっと 1 倍台、記述の前向き、11/09〜): ばんえいの開催日の後(発売中の 14〜21 時は避ける)に `uv run python scripts/banei_sold.py counts`(件数だけ)。売れた馬(結果つき)が 50・100 頭に届いたら `report` → 表をユーザーに見せる。
- phase246(1 時間で急に売れた馬の札、中央の開催日の後): `uv run python scripts/hour_move.py counts`(件数と欠けだけ。`data/hour_move/status.json` が stopped なら理由を伝える)。札の馬(結果つき)が 100・300 頭に届いたら `report` → 表をユーザーに見せる。
- phase252(調教が坂路だけ・ウッドだけの札、中央の開催日の後): `uv run python scripts/train_kind.py counts`(件数と unknown の割合だけ。unknown が 5% を超えたら理由を伝える)。札の馬が 300 頭に届いたら `report`(中間。外すか続けるかの読みだけを見せ、表は開かない)、600 頭で `report`(最後)→ 表をユーザーに見せる。
- phase266(中央の画面の目安、11/14〜): 月の始めに `uv run python scripts/central_gauge.py counts`(件数だけ。no_a1_pre が多ければ札の記録が途切れている)。成績の表は 2027-04 の半年の見直しで 1 回(未勝利戦は除く)。
- phase268(予想3、11/21〜): 中央の開催日の後に `uv run python scripts/yosou3_records.py counts`(件数だけ。feat_guard の日 = 守りで出せなかった日、age_band が 90-120 に寄っていないか)。成績の表は 2027-04 に 1 回(look 前の札の馬と未勝利戦は除く)。
- phase255(前走の相手のその後の札 2 つ、中央の開催日の後): `uv run python scripts/race_level_tag.py counts`(件数と unknown の割合だけ。`data/race_level/levels_<日>.json` が開催日にできているかも)と、JRA-VAN の週次の更新(月 21:00)の後に `check`(レベルの不一致が 2% を超えたら理由を伝える)。札ごとに札の馬が 300・600 頭に届いたら `report`(中間は読みだけ見せる)→ 表をユーザーに見せる。

## 2. いま動いている物

- 自動運用 `scripts/live_launcher.py`(Windows のタスク。OPERATIONS_LIVE.md)。閲覧は Funnel → 8765。週次のタスク: 0B41・0B42 火 22:00、中央の RACE と DIFN 月 21:00(`config/jvlink_schedule.json`)。通知 `keiba-notify` 毎時。夜の点検 `keiba-night-check` 毎晩 21:00(テスト + pin_guard、落ちたら通知 N12、phase249)。タスクの全体図は review_2026-11-06 5 章。
- 朝のまとめ(7:30)に「期間で動いている取得」(`config/notify_running.json`、phase257)。**期間の取得を始める・終えるときは、その一覧に 1 行足す・消す**。
- 前向きの記録(途中で見ない): H106・H113・H096(v4)・v3・H003・H009b・H006・H028・H029・H066〜H076・phase105・107・track_bias・phase183・phase206・phase210。地図は review_2026-11-06 9 章。`data/signals/`・`data/shadow_special/`・`data/place_trial/`・`data/nar_value/` は消さない。
- 予想の本命は A1(影で v2)。確認期間は 11/08 で打ち切り(事前登録の修正 3、phase259。**11/28 の `--judge` は行わない**)。凍結は続ける(A1 は裏で動かす)。**中央の画面は 11/14 のレースから印が予想2**(phase266。判定の札・買い目A は予想1 のタブの中だけ、目安「レースの堅さ」「来にくい根拠の数」を足した。切り替えは `config/central_gauge.json` の switch、前の日のページは変えない)。上がり好走のワイドの自動購入の ◎ も 11/14 から予想2(phase267)。is_primary・札の材料・成績のページは予想1 のまま(研究方針 15.5)。運用の騎手名の食い違いは phase265 で直した(0a920ac、予想2 で計算する回だけ)。

## 3. 次に動く日(直近 3 つ。全部は `config/notify_schedule.json`、手順は各設計書)

- **中央の次の開催日 11/14・15 の朝(自動購入、ユーザーの手)**: 即PAT の入金(節ごとに 1 回。残高は節の最終日の翌日の午前に口座へ戻る、JRA)と、朝 8:20 以降・最初のレースの前に `ipat_auto.py arm --date <日> --day-cap 3600`(前の日には作れない)。まとめるなら期間の印 `ipat_period.py arm --from --to --day-cap`(phase244、1 回で 31 日まで。作るときに前もって作った 11/15 の印は外す)。11/15 の印は 11/08 に空の計画へ結びついたので作り直す。STOP は 11/08 夜に消えた(東京12R ワイド 5-7 は履歴に無く買えていない)。会話の始めに STOP が残っていたら伝える(phase241・239)。arm の前に `data/ipat/up_wide_<日>.json` の axis_model が v2・no_axis が半分より少ないか(phase267)。11/14 は画面の替えの最初の日: 一覧・レース詳細・直前の画面が新しい形で出たか、`data/central_gauge/2026-11.jsonl` に行が出たか(phase266)。
- **地方の開催日ごと phase235**: 地方の複勝オッズの取れ方を `logs/nar_pre/odds_<日>.jsonl`(ok の数)と `odds_budget_<日>.json`(1 日 80 まで)で見る。`logs/nar_pre/ODDS_STOP` があれば止まっている(robots の不許可。消すのはユーザー)。
- **11/7(土)の昼**: 平場の影 `data/shadow_special/2026-11.jsonl`(phase188)と、中央のページの新しい表示 3 つ・直前の画面の騎手の行が出たか。
- **11/8 以降**: `uv run python scripts/banei_odds.py counts --date 2026-11-07`(phase208)。11/10・11/11 の週次の確かめは期日の表。

## 4. 触ってはいけない物

- `reports/model_freeze.json` の main・display 区分のコードと config(ハッシュが変わると predict が止まる)、`src/keiba_ai/cli.py`。
- 取り置き 中央 2026-01〜09・地方 2026-07〜09(過去走として読むだけ。地方は v5 の最終の検証に取っておく)。事前登録・台帳・oos_ledger の既存の行(追記のみ)。
- `data/cache/*.pkl` は .gz(phase213)。train_v3 は pkl が無いと黙って作り直すので、走らせる前に展開する。
- 固定の対象の一覧は `uv run python scripts/pin_guard.py check`。フックを `KEIBA_PIN_OK=パス` で通すのは、ユーザーの明示の承認のときだけ。登録の固定の対象(registration.json と phase95・96・78 段 B・H003・H009b のハッシュ)も同じ。

## 5. 進行中・相談待ち(今の状態は各設計書の末尾)

| phase | 状態 | 次の 1 手 | 文書 |
|---|---|---|---|
| 185・240 直前オッズ | 185 は 11/08 済み(0B31・JRA 公式とも「あり」)。240 は 11/08 実装・台帳に開始の行・タスク keiba-late-odds(数えるのは 11/14 から) | 開催日の後に counts、10 頭で report → ユーザーに表 | phase240_late_odds_record_design |
| 242 直前の急落に乗る自動投票 | 11/08 実装・台帳に開始の行。既定は dry、本番は IPAT の印 + この戦い方の印(ユーザー)で 1 レース単勝 1 点 | タスク keiba-late-drop は 11/08 に登録(11/14 から dry)。最初の開催日に所要秒・0B32/0B34 の発表・phase240 の 1 回目を見る | phase242_late_drop_bet_design |
| 234・235 的中率・期待値ページ、地方の複勝オッズ | 11/08 実装(案 1: 過去の実際を並べ太字はそちらが 100 円以上)。地方の複勝は 11/08 13:01 から取得 | 地方の複勝の過去の実際は記録がたまるまで「—」 | phase234_hit_ev_pages_design |
| 200・203・217 JRA-VAN 中心 | 段 A・B 済み、週次が稼働 | 段 C は 185 の後。一本化は 2027-05 | phase200_data_architecture_design |
| 201 パドック映像 段 3a・3a2・3b | 3a・3a2 は 11/08 済み(3a2: 状態の候補は腹の中ほどの深さ・引き綱の前後、判定しない 5・使わない 3)。3a と 11/01 の動画 4,668 本は 11/08 に消した(関節の h5 は残す)。3b は 11/08 にタスク keiba_paddock_3b(2024 年 45,796 本)、夜に v1.3 で毛艶 2 つを足し台帳の開始の行を書き直した(数値は最大 6 つ) | 3b は約 30 晩(12 月中ごろ)→ 前半・後半とも 9 割で counts → check-a → run を 1 回ずつ(毛艶は check-a を通った物だけ) | phase201_stage3b_design |
| 212 通知・地方の投票 | 通知は送信中、投票は買わない | 合算の上限は未決(ユーザー) | phase212_notify_bet_design |
| 186・218 自動購入 | 本物の 1 回 済み(11/07 単勝 100 円、IPAT で受付を確認)・cred 済み・既定は買わない。手の buy・stat・history は `ipat_auto.py` で保存済みの認証と y 1 回(phase241、11/08)。phase243(11/08): 買えたか分からなくても止めない(その買い目は送り直さず上限に数える)・前の ipatgo から 1 秒・不明の数は `auto_<日>.json` の today と check | 計画は phase239 の係が書く(arm は 08:20 以降、ユーザー。phase244 の期間の印なら封は送り手が 08:40 以降に自動、作るのはユーザー)。v1.1(印を作り直したら after_arm の行を送る)は設計・reviewer 済み、実装は 11/08 に自動モードの判定で止まり元に戻した(ユーザーの判断待ち) | phase218_ipat_auto_design |
| 266・267 中央の画面の替え(印は予想2)・目安 2 つ・自動購入の ◎ | 11/11 実装・台帳 6 章に 4 行(11/14 から)。研究方針 15.5 に R4 の例外 | 11/14 の朝に画面と記録を見る。月の始めに central_gauge.py counts、表は 2027-04 | phase266_central_screen_gauge_design・phase267_up_wide_axis_v2_design |
| 268 予想3(人気との差のモデル、中央・表示だけ) | 11/11 設計 v1.1(案 1・3 つ目のタブ、ユーザーの決定)。選ぶ年は 2025(案 a、R5 の例外は研究方針 15.6)。run 1 回は門を全部通過。11/11 ユーザーの了承で、当日の部品 `site_yosou3.py`・3 つ目のタブ・材料の再現(99.6%)まで済み、**2026-11-21 のレースから表示**(`config/yosou3.json` の start、台帳 6 章に表示の行) | 11/21 の朝に、feat_2026-11-21.json・3 つ目のタブ(スマホの幅)・発走 30 分前ごろの数字・記録の行・record_errors を見る(設計 7 章)。11/14・15 の画面の替えに問題があれば start を後ろに | phase268_central_yosou3_design |
| 239 上がり好走のワイド(BOX と ◎ 流し) | 11/08 実装・台帳に開始の行。係 `plan_up_wide.py plan` が計画に書く(◎ が札なら ◎ → 札へ流し up_axis、◎ が札でなければ札 3 頭ちょうどの BOX up_wide3、1 点 100 円・12 レースまで、中央。読み B は 11/08 ユーザー) | タスク keiba-plan-up-wide は毎日 08:15〜16:15、10 分おき(11/08 夜に 1 回きりのトリガーを直した)。開催日の朝 08:20 以降に arm --day-cap 3600(+ 他の戦略、ユーザー)。月の始めに `report` | phase239_up_wide_plan_design |
| 207〜210 ばんえい | 記録中(208・210) | 11/8 counts、look 1 は 2027-03 | phase210_banei_passing_design |
| 269 ばんえいの坂の姿勢を映像から(私的利用はユーザーの決定) | 11/11 一歩目の 2 本(2025-10-19 1R・11R)を取得し目で見た: 横からの寄りで姿勢と馬番が見えるが、寄りに登りが映るのは前の馬に偏る(1R 8/10・11R 3/10) | 平日の昼(11/14・15 の中央の開催日と 21:30〜07:30 は避ける)に `frames.py pose` を 3 か所の 1 秒ずつ CPU で → ユーザーに見せて v1.1 | phase269_banei_slope_pose_design・phase269_history |
| 190・191 地方の土台と木 | 棚 | v5 は 2027-04 | phase190_nar_market_base |
| 223 A1 の判定の準備 → 259 打ち切りの評価 | 11/10 run 済み(事前登録の修正 3。**記述で、判定ではない**): 384R で A1 の本命の複勝率は 1 番人気より低かった(−17.4pt、区間は 0 より下)、v2 も同じ向き(−14.1pt)。出力 `reports/confirm/early_stop_a1.md`。11/28 の判定は行わない・凍結は続ける | 中央の画面の替え(予想2 か新しいモデル、地方は変えない)を別に設計。v2 の買い目 A の払戻 ÷ 点数 101.2%(参考)の内訳は 11/10 に数えた(1 本頼みではないが区間は 100% を含む。3連複 6 点の 83R が作っている、`reports/phase259_logs/plan_a_breakdown.md`)。長い期間(中央 2021〜2023、phase264、11/11 run 済み)は同じ形 73.9% [68.4, 79.9]・買い目 A の全部 74.9% で届かない向き(今の運用の姿の版も 72.3%・74.5%)。運用の騎手名の食い違い(出馬表の長い名前で成績を引けない)は phase265 で 11/11 に直した(予想2 で計算する回だけ)。**11/14 に、予想2 の行が記録されたか・朝の予想の照合が結ばれたか(model_mismatch でない)・「騎手名 … 成績を引けません」の warning の数を見る**(phase265_jockey_name_fix_design 5 章 6) | phase259_a1_early_stop_design |
| 全体の見直し・251 build_site の分割 | 決定 18 件。251 は 11/09 昼に入れ替え済み(06c0ba2。作り比べ・テスト・常駐の作り直しとも元と同じ)。**新しい札は site_race.py へ**(置き場所は build_site.py の先頭の表) | 11/14 の朝に中央の記録 5 つに当日の行が出たかと `logs/record_errors_2026-11-14.json` を見る | phase251_build_site_split_design |
| 250 止まったタスクの起こし直し | 11/09 実装・launcher は 06:49 に起こし直し済み(netkeiba の 5xx はサイトで待ちを共有して取り直す・404 は全体を止めない・固まった子の打ち切り・空きメモリ・死んだ lock・パドックの 5xx は今夜だけ・0B41 の空き不足の印) | 最初の 1 週間は launcher の警告と日のログで、起こし直し・メモリの待ちの回数を見る | phase250_auto_restart_design |
| 221・222 クラスの穴バイアス | P-待機 | 2027-04 の危険度の設計で使う | phase222_class_split_design |
| 254・256 当日の前残り・差し、上がりやすい馬の矢印(›››) | 11/10 表示の 1 回目(展開図の ›››・図の上の「今日のここまで 差し寄り・強め」、中央・地方、`site_corner.py`、境は `config/corner_bias_live.json`) | 11/10 開催日のページの場ごとの行・結果の後の 3角→4角→ゴールの図も出し、展開図の「一緒に来やすい」の白い線はやめた(ユーザー)。設計 6.1 は全部済み | 11/14 の中央の開催日に、図の上の行と結果の図が当日のレースで出るかを見る | phase254_corner_bias_design・phase256_up_arrows_design |
| 262 地方の結果ページの取り直し(コーナー通過順位の表) | 11/10 実装(確定から 25 分後に 1 回目・2 回まで、1 日 200 ページの中の 40 ページ、DB は変えない)。11/11 夜の確かめ: 表の無かった 10 レースとも 1 回目で取れた(1 日 115/200 ページ)。常駐は 11/09 06:49 起動のままで、印での作り直しはまだ効かない(1 時間ごとの作り直しで出ている) | 常駐(launcher)の起こし直しをユーザーに確かめる → 起こし直したら、取り直しのすぐ後に作り直しが走るかを見る | phase262_corner_refetch_design |
| 230〜233 市場の甘さの地図 → 情報を足す → 未勝利の重なり → 「来にくい人気薄」の札 | 230〜232 run 済み。233 は 11/07 に実装・登録(札は次の作り直しから、記録中) | 月の始めに counts(1 章)。3勝クラスの 2〜3 走目の人気馬の札・「来る」2 個以上(2027-04)・買い方への組み込み(look の後に R4)は別 | phase233_unwon_fade_tag_design |
| 253 前走の相手のその後(記述) | 11/09 run 済み(人気に入りきっていない向き。札の候補 2 つ) | 札は 255 へ(ユーザー「両方」) | phase253_race_level_design |
| 255 札「前走は弱い相手に勝っただけ」「前走の相手がその後よく走っている」 | 11/09 実装・台帳 6 章に 2 行(数え始め 11/14)。2026-10 で jv だけ / keiba.db だけのレベルの一致 99.95%、札あり・なしの作り比べは札の所だけ違う | 11/14 の朝に levels_2026-11-14.json と札が出たかを見る。開催日の後に counts、週次の更新の後に check | phase255_race_level_tags_design |
| 257 朝のまとめの「期間で動いている取得」 | v1.1 済み(Discord の見出し・太字・小さい字。11/10 の試しの送信で小さい字も出た) | **ユーザー 11/10「実際の取得が始まったら進捗(何分の何取得できてるか)も載せたい」**。11/14 から始まる 3 つの前に、項目ごとの数え方を設計(通知は DB を開かない・counts の道具は台帳のファイルに書く物があるので毎朝は回せない)→ 承認 → 実装 | phase257_digest_running_design |
| 258 トリプル馬単の持ち越し(記述) | 11/10 run 済み・読み C。同じ日に閉じた(ユーザー「考えなくて良い」) | なし(人気を外した側は数えない) | phase258_triple_umatan_design |
| 260 印が人気薄を拾ったレースの 3連単・その馬の単勝・複勝(記述) | 11/10 run 済み・読み C × 4(中央 2021〜2024。回収率 70〜77%、一番大きい 1 本を除くと 62〜70%)。同じ日に閉じた(ユーザー「閉じる」) | なし(「印が人気薄を拾ったレースを選ぶ」向きは買い方の候補として出さない・数え直さない) | phase260_mark_longshot_design |

- 札の種類の上限は 11/07 に外した(1 頭は直前 3・詳細 5 のまま、phase228)。札は言葉だけで分かる形・説明は 1〜2 文(ユーザーはスマホで見る)。`viz/site` は会話から読めないので `http://127.0.0.1:8765/` を UTF-8 で読む。

## 6. 作業の種類ごとに読む文書

| 作業 | 読む物 |
|---|---|
| 予想を出す・運用する | `使い方.md`、`OPERATIONS_LIVE.md` |
| 予想の出力・買い目・見送りを変える | `docs/prompt_spec.md`、該当の設計書の決定の節 |
| 研究を始める | `research_policy.md` 0章・15章、`hypothesis_status.md`、必要なら台帳と `oos_ledger.md` |
| データ取得 | `docs/scraping_design.md`、オッズは phase48 の 1〜6 章、地方は phase14 |
| 予想サイト | `scripts/build_site.py` の該当関数、phase20 |
| 経緯・過去の結果 | `reports/README.md` → その phase の設計書。旧 STATUS は `reports/status_archive/`(11/06 まで `status_archive.md`)。サイトの「記録」`http://127.0.0.1:8765/phases.html` |
