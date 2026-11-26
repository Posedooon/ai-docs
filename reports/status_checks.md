# 会話の始めと開催日の後の確かめ(STATUS 1 章・3 章から分けた)

- 2026-11-17 に STATUS.md を縮めたとき、確かめの手順をここへ移した(前の全文は `reports/status_archive/2026-11-17.md`)。毎回の物は STATUS 1 章にも 1 行ある。
- コマンドはどれも `uv run python scripts/…`。読むだけの物は確認なしで走らせてよい。見るのは件数と欠けだけ(記録の中身は開けない)。
- 済んだ確かめは消す。新しい確かめは 1 行で足し、詳しい手順は設計書に書く。

## 1. 毎回(会話の始め)

- 止めの印: `data/ipat/STOP`・`data/paddock/FETCH_STOP`・`logs/nar_pre/ODDS_STOP`。あれば理由を伝える(消すのはユーザー)。全体の停止 `logs/live_launcher.blocked` も見る(取得の子の 403・Bot 対策などで中央の発走前の予想ごと止まる。11/21 からは帯広の結果の取得 phase304 も入る。中身の理由を伝え、消すのはユーザー。2026-11-20 に足した)。
- 調教の取得(試行は 11/21 に集計済み、以後は運用で続ける。予想3 と調教の札が読む): `data/raw/jravan/daily/status.json`(止まっていたら伝える)。ログの最後の行のハッシュを週 1 回 `reports/phase50_logs/log_head.txt` へ(11/21 に 807 行)。
- パドック(phase201 段 3b、タスク keiba_paddock_3b、毎晩 0:30、11 月末ごろまで): 取得の有無は `data/paddock/runs.jsonl` で見る(`logs/paddock/nightly3b.log` には取得の行が出ない晩がある。関節の処理が動いている間の区切りの行は、その出力に上から書かれて消える。11/26 に確かめた。休んだ理由は消す段の `ok − processed` = 読み残しで見る)。止めるときは `data/paddock/STOP`。11/22 夜から 1 晩 4,000 本まで・昼の回 keiba_paddock_day(毎日 07:45、中央の開催日は最後の発走の 15 分後から 20:45 まで、phase330)。昼の回のログは `logs/paddock/day_<日>.log`、昼の回だけ止めるのは `data/paddock/DAY_STOP`。入り直しが続く・0:30 に読み残しで休む晩が出たら、1 晩の上限を下げるかを聞く。
- 地方の ◎ の複勝(phase183、R4): `nar_place_trial.py counts`。抜けの率が低い・changed_modules があれば伝える。2,000 に届いたら台帳に開始の行 → コミット → `look`(1 回)。
- 天候の直し(phase290、タスク keiba-weather-fix、毎日 00:30): `weather_fix.py status` の skips_in_row が 2 以上か last_ok_at が 2 日より前なら伝える(lock の古さも出る)。
- 1 回だけの評価の前に `eval_order.py check <id>`(phase271。表は `config/eval_order.json`、一覧は `eval_order.py status`)。
- K1・H113 の終わった月の manifest(手順は 2 章の最初の 2 行)。

## 2. 月ごと

- K1(H106): 終わった月が `reports/phase150_logs/records_manifest.json` に無ければ `k1_forward.py counts`(月末の 3 日後から)→ oos_ledger 5 章に 1 行 → コミット。look の前に `phase205_k1_look_side.py check` と audit_2026-11-03 10 章の相談。
- H113: 同じく `reports/phase160_logs/records_manifest.json` を見て `h113_forward.py counts`(火 22:00〜24:00 と 0B41 のタスクの実行中は避ける)→ 台帳 → コミット。
- 月の始め: `phase233_unwon_fade.py counts`(来にくい人気薄の札。記録の欠けが 5% を超える月があれば伝える。札の馬が 3,000 頭に届いたら台帳に開始の行 → コミット → `look` 1 回)・`central_gauge.py counts`(phase266 の目安。no_a1_pre が多ければ札の記録が途切れている)・`plan_up_wide.py report`(phase239)。
- 月の始め: `nar_venue_shift.py counts`(phase305、11/18〜)。「前と違う」・部品のエラー・掛からなかった行(model_changed・display_changed)が出たら伝える。3,000 頭に届いたら、phase183 の look の後に `report mid` を 1 回 → 外すか続けるかをユーザーに。最後は 2027-11-30 の後に `report final`。**部品 `site_nar_venue.py` と道具を直すと登録と合わなくなり止まる**(直すなら台帳に 1 行と登録のし直しの相談)。
- 月の始め: `nar_going_shift.py counts`(phase313、地方の今日の馬場での実績の足し引き、11/24〜)。「残した一覧と違う」・部品のエラー・掛からなかった行・発走前の馬場が無くて数えなかったレースが多い月があれば伝える。30,000 頭に届いたら、phase183 の look の後に `report mid` を 1 回 → 外すか続けるかをユーザーに。最後は 2027-11-30 の後に `report final`。**部品 `site_nar_going.py`・道具・`site_nar_venue.py` を直すと登録と合わなくなり止まる**。phase305 を外すときは `nar_going_shift.py p305-stop` で止めた日を残す。
- 月の始め: `nar_v4_forward.py counts --from 2026-10-28`(地方 v4 の Forward、phase122 設計 2 章 21・49 行。件数と除外の理由だけで値は見ない。--from を付けないと Forward の前の 10/16 からを数えて割合が薄まる。期間は `reports/nar_v4_registration.json` の start〜end)。除外 ÷(ok + 除外)が **15% を越えたら、次の look の前にユーザーに相談**(選べるのは除外の原因を運用で直すことだけ)。20% を越えると look で記録が終わる。11/01 の整理で手順から落ちていたのを 2026-11-20 に戻した。次の look は 12/28 なので 12/01 が最後の機会。
- 月の始め: `nar_h028_29.py counts`(phase273)。記録の欠けが 15% を越えた・発走時刻なしが出た・偏りの記録の定義の版が 2 種類以上なら伝える。2027-01-16 以降に `freeze` を 1 回(結果は読まない)、look は 3 月の相談で水準を決めた後。

## 3. 開催日の後

### 中央(件数と欠けだけ)

- `data/late_odds`・`data/late_drop`・`data/hour_move` の `status.json` が stopped なら理由を伝える。
- `late_odds.py counts`(phase240): 大きく売れた馬が 10 頭・20 頭で `report` → 表をユーザーに見せる。
- `late_drop.py counts` と `late_drop_table.py report`(phase242): 返還を除いた結果つきの点が券種ごとに 20・50 点で表 → ユーザーに見せる。
- `hour_move.py counts`(phase246): 札の馬(結果つき)が 100・300 頭で `report` → 表をユーザーに見せる。
- `train_kind.py counts`(phase252): unknown が 5% を超えたら理由を伝える。300 頭で `report`(中間。外すか続けるかの読みだけ、表は開かない)、600 頭で最後の `report` → 表をユーザーに。
- `race_level_tag.py counts`(phase255、札 2 つ): unknown の割合と、`data/race_level/levels_<日>.json` が開催日にできているか。週次の更新(月 21:00)の後に `check`(不一致が 2% を超えたら理由を伝える)。札ごとに 300・600 頭で `report`(中間は読みだけ)→ 表をユーザーに。
- `blinker_today.py status --date <日>`(phase287、11/21〜): copy と judged が ok か。no_copy・gap・stopped なら理由を伝える。
- `yosou3_records.py counts`(phase268、11/21〜): feat_guard の日 = 守りで出せなかった日、age_band が 90-120 に寄っていないか。成績の表は 2027-04 に 1 回(look 前の札の馬と未勝利戦は除く)。
- `super_danger.py counts`(phase293、11/21〜): 件数だけ。materials の欠け(ハンデ戦の no_weight・unknown)が多ければ伝える。
- 自動購入の朝(ユーザーの手、OPERATIONS_LIVE 10 章): 即PAT の入金(節ごとに 1 回)と、8:20 以降・最初のレースの前に `ipat_auto.py arm --date <日> --day-cap 3600`(まとめるなら期間の印 `ipat_period.py arm`、phase244)。arm の前に `data/ipat/up_wide_<日>.json` の axis_model が v2・no_axis が半分より少ないか(phase267)。

### 地方

- 複勝オッズ(phase235): `logs/nar_pre/odds_<日>.jsonl` の ok の数と `odds_budget_<日>.json`(1 日 80 まで)。`logs/nar_pre/ODDS_STOP` があれば止まっている(robots の不許可。消すのはユーザー)。

### ばんえい(発売中の 14〜21 時は避ける)

- `banei_sold.py counts`(phase245、11/09〜): 売れた馬(結果つき)が 50・100 頭で `report` → 表をユーザーに見せる。ばんえいの記録の版の守り(phase316)は 2026-11-26 に入った(counts の `guard` が ok で `misses` が 0 のときだけ report が動く。ok でなければ report を回さずに聞く)。report の前に、行の欠けと単勝の無い馬の件数を数え直して表に添える(phase339 設計 5 章。1 以上なら開く前に聞く。11/26 の時点は 0。道具には足さない決め)。
- 当日の結果(phase304、11/21〜): **最初の開催日の夜(22:05 以降)と翌朝(朝の予想 nar_predict の取り込みの後)に 1 回ずつ** `banei_result_check.py --date <開催日>`(読むだけ。結果が入るのは 14:35 ごろ以降なので朝の確かめに混ぜない)。最後の「問題なしに数えない物」を伝え、帯広のカードと詳細は画面で見る。partial ばかり・突き合わせが合わないなら `config/banei_result_live.json` の start を 2099-01-01 に戻す。4 回以上のレース(◆)があれば 10 分を延ばすかを相談。

## 4. 日付の決まった確かめ

### 11/20(金)の朝(phase307 v1.1)

- 7:30 の朝のまとめの勘①「重いダートの断然人気」が「N/600 頭」(月の断りなし。11/18 までで 50)で出たか。「確認できない」なら `data/notify/counts_latest.json` の k1 の error を見る。

### 11/21(土)の朝と夜(中央で 7 つが始まる日)

- 予想3(phase268、設計 7 章): `feat_2026-11-21.json`・3 つ目のタブ(スマホの幅)・数字(30 分前の予想の後の作り直しで出るので、実際は発走 25〜15 分前ごろ)・記録の行・record_errors。戻すときは `config/yosou3.json` の start を後ろに。
- 予想3 を中心にするかの数え(総覧 21、`scripts/yosou3_center_count.py`、053408b7。線は 11/21 に決め直した = 発走 15 分前まで・90% 以上・丸 1 日出ない日 0・障害は数えない): 11/21・22・23・28 の各開催日の最終レースの後に回す(前に回すとその日が丸 1 日出ない・0% に見える)。記録は残るので後から数えられる。
- 目安の買い 複勝(phase279): 一覧・詳細・直前の画面に出たかと `central_gauge.py counts` の gauge_buy。戻しは `config/gauge_buy.json` の start を 2099-01-01 に + 台帳 1 行。版 3 から: gauge_buy の old_ver_races が 0・hm_line が台帳の版 3 の行の値と同じ・unk_by_tag に error が無いか。発走の後のページに札と「確認できない」が並んでいないか(1時間で急に売れた馬の係が止まると起きうる)。
- 初ブリンカー(phase287): 9:00 ごろに `blinker_today.py status`(copy・judged が ok か。gap なら 11/14・15 が週次で keiba_jv.db に入ったか)と、詳細の馬の行・直前の画面。戻しは `config/first_blinker.json` の start を 2099-01-01 に + 台帳 1 行。
- ‼超危険馬(phase293): 詳細の馬の行に出たかと `super_danger.py counts` の materials(ハンデ戦で no_weight が多いなら出馬表の直しが効いていない)。戻しは `config/super_danger.json` の start を 2099-01-01 に + 台帳 1 行。
- 当日の中央の出馬表(phase282、設計 5 章の 5): `data/today_card/card_2026-11-21.json` のそろい(complete・missing)、`data/race_level/levels_2026-11-21.json` の馬の数と card_sha、予想3 と 3 つの見方の feat の races と card_sha、ハンデの札の記録の w_now。
- 「3 つの見方がそろう」札(phase277): 出馬表の直しでこの日から札が付き始めるはず(11/15 は 34 レースとも出馬表に無い・オッズ待ちで 0 頭)。戻しは start を 2099-01-01 に。
- 天候・馬場(phase288・289): 夜に `weather_live.py status`・`counts`(1 回の秒数・朝の発表の前の戻り値・途中の −1 と WE の減り・待たせた数・発走 10 分前の古さ。止めや困る待たせ方があれば 11/22 は自動で 15 分おきのまま)。画面は中央と地方のレース詳細の見出しの下の行と一覧の場の見出しに出たか(分からない項目は出ないのが正しい)。地方は `weather_live_nar.py status` の reads。
- ばんえいの当日の結果(phase304): 3 章のとおり夜と翌朝。
- 調教の取得の試行の終わり(期日の表 11/21): 済み(11/21 00:02 に集計、7c505764。結果を使うのはユーザーの決め 485f902b)。
- 予想3 と調教の札(phase252)が全部のレースで「確認できない」なら、まず前の晩 23:30 の調教の取得の終わり方を見る。前の日の最後の取得が一時の失敗で終わると、18:00 が成功していてもその日は全部出ない(`site_train_kind.py:70-97` は 0 時より前の最後の 1 回だけを見る。その日のうちには戻らない。直しは roadmap 4 章)。
- 当日の中央の出馬表(phase282)には戻す切り替えが無い。止めるなら予想3(`config/yosou3.json`)・3 つの見方(`config/three_views.json`)の start。前走の相手の札(`config/race_level.json`)の start は 11/10 からの記録まで止めるので使わない。
- 全体の停止 `logs/live_launcher.blocked`(1 章): 帯広の結果の取得で 403 などが出ると、設計どおり中央も止まる。理由を見てから消すのはユーザー。

### 11/22・23 の朝

- 天候の直し(phase290): 週の取り直しの後の直し直し(`runs.jsonl` の committed・changed)。

### 11/24(火)から、最初の地方の開催日の昼と翌朝(phase313、設計 8 章)

- 発走前の馬場が出た後の作り直しの後に: 作り直しのログに失敗が無いか・時間が前の日より大きく延びていないか・`logs/record_errors_<日>.json` に「地方の今日の馬場での実績の足し引き(phase313)」が無いか。注記は画面の説明文を隠す作りなので出ない(見ない)。
- その翌朝に `nar_going_shift.py counts` の「足し引きが付いたレース」・「掛からなかった行」・発走前の馬場が無くて数えなかったレースを読む(ダートのレースがあったのに 0 なら、理由を調べてユーザーに伝える)。朝のまとめの「今日の馬場での実績の足し引き」の頭数も同じ数か。
- 地方の予想の履歴のカード(`site_nar.py:1198-1220`)の「3着内率が最大」は、11/18 から足し引きの前の値のまま。食い違うレースがあるかを画面で見るだけ(直しは roadmap 4 章、問題台帳 P162)。

### 11/24 ばんえいの守り・11/25 版の印を入れる日(phase316・phase315)

- 11/24 はばんえいの守り(phase316)だけ、11/25 に版の印(11/20 ユーザー「全部おすすめ」、手順は `reports/drafts/merge_plan_1124.md` 3 章)。
- 版の印の設計 10 章の 7 の手順の前に、版の印の枝の一覧へ 3 つ: `pred_extra` に `src/keiba_ai/nar.py`、常駐の初ブリンカーの files に `scripts/site_blinker.py`、`purchase_files` に `scripts/up_wide_rule.py`。翌朝の版の印の確かめで「一覧の外の部品」「台帳と違う」が出ないか。11/25 の朝はばんえいの売れた馬の行が「確認できない」でないか・跡のファイルが無いか。

### 12/01(月の始め)

- 2 章の地方 v4 の counts を必ず(12/28 の look の前の最後の機会)。守りの穴(phase317)の実装の前に、予想1 を直した別の版(phase314)の事前登録が済んでいるか(roadmap 1 章)。

### 12 月中ごろ

- パドック 3b が終わったら、前半・後半とも 9 割で counts → check-a → run を 1 回ずつ(毛艶は check-a を通った物だけ)。関節の調整前の JSON の gzip の 2 回目(平日の昼に pack → drop。drop はユーザーの OK の後)。期間の取得の一覧(`config/notify_running.json`)から外す。

### 12/27・12/28

- 記録の無い札の数え直しの 3 回目(12/27)は `reports/phase49_logs/tag_peek_2026-12-27.py`(外す群は 11/20 に決め済み = 案 B、問題台帳 P161)。手順は `reports/drafts/p161_recount_exclusions.md` 7.2: 結果を読まない `--check` → 台帳 6 章に開始の行と注の 2 行をコミット → 1 回。12/26 の結果の取り込みの後(地方は翌日)、12/27 の昼以降に回す。
- 12/28 の地方 v4 の look の前に、守りの穴の Python の版の見張り(phase317 の ②)が入っているか。地方の取り直しの直し(C-3)を入れたなら、台帳に運用の変更の 1 行があるか。

## 5. まだ見ていない確かめ

- 番長の札(phase302): 直前の画面に出たか(レース詳細は 11/17 に確かめた)。

## 6. 半年の棚卸し(2027-04〜05 ごろ)

- `nar_kochi_kouryu.py counts`(phase292、高知馬の札。100 走で中間・200 走で最後の `report`)。
- `nar_bancho.py counts`(phase302、番長の札。300 走で中間・600 走で最後の `report`)。
- 中央の目安(phase266)の成績の表は 2027-04 の半年の見直しで 1 回(未勝利戦は除く)。
