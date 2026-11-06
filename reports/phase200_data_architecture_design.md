# phase200 設計 v1: データ取得の全体の組み替え(JRA-VAN を中心に)(2026-11-03)

ユーザー(11/03)「今後も見据えて設計も組み替えておこう」。理由は速さ・規約の安心・容量。phase197(中央の JV 版の DB)・phase198(時系列オッズの容量)・phase199(地方競馬DATA)をこの設計の部品とする。docs/scraping_design.md より、JRA-VAN の経路はこの設計が優先。

## 1. 前提(11/03 に確かめた事実)

- 中央は JV-Data で netkeiba と全件一致(phase197 D7-結果)。番号(レース・馬・騎手)も同じ。TARGET の手元から 7 年分を 43 秒で作れる。
- 地方は JRA-VAN に無い。地方競馬DATA は別の契約(未)。
- 記録中の物(v3 〜2027-04、H113 最長 2028-04、A1 の予想、build_site)は netkeiba 由来の keiba.db を入力に固定。
- JV-Link は同時に 1 つ。今は取得ごとに `jvlink.lock` を取り、取れなければすぐ失敗する(週次 0B41・0B42 と H113 の週次は火 22:00、調教は 08:00・11:00・14:00・18:00・23:30)。
- JRA-VAN の提供: 成績の確定版・変更分のマスタ(DIFN)・血統(BLDN)は月曜 14:00 ごろ。当日の速報(0B11 馬体重・0B14/0B16 取消・騎手変更・馬場・0B12 速報成績)は開催日。

## 2. 目標の形

| データ | 今 | 目標 |
|---|---|---|
| 中央の成績・出馬表・払戻 | netkeiba → keiba.db | **JV-Data → keiba_jv.db**(週次で積み足し)。keiba.db は記録中の物のために続け、段 E で止める |
| 中央の当日(馬体重・取消・騎手変更・馬場) | netkeiba の出馬表 | JV-Link の速報(段 C) |
| 中央の発売中のオッズ | JRA 公式のページ → netkeiba | 0B31(phase185 の 11/7 の判定の後)、JRA 公式は予備 |
| 時系列オッズ・調教 | JV-Link | そのまま(時系列は phase198 の v2) |
| 馬・騎手・調教師の基本 | netkeiba の horses(一部) | JV の DIFN(UM・KS・CH)、過去は TARGET の UM_DATA(段 B) |
| 地方 | netkeiba → keiba_nar.db | そのまま。地方競馬DATA はユーザーの決めの後に同じ形で(段 F) |

## 3. 決定

| ID | 決定 |
|---|---|
| A1 | **中央の正は keiba_jv.db**。書き手は `jvdata.load_record` だけ(TARGET の手元・JV-Link のどちらも同じ規則 D3a)。新しい研究・新しいモデル・新しい表示はここを読む。固定・登録・記録中の物は keiba.db のまま(変えるのはユーザーの承認と別の設計) |
| A2 | **読み手の入口** `src/keiba_ai/sources.py`: `central_db(purpose, until=None)`。purpose は必須(既定なし)。`frozen` = keiba.db。`research` = keiba_jv.db、要る期間の終わり `until` が keiba_jv.db の最新日より後なら**止める(エラー)**。`display` = keiba_jv.db、keiba.db(netkeiba、取得中)に keiba_jv.db の最新日より後の確定のレースがあれば keiba.db に戻してログに出す(日数の閾値は使わない = 年末年始の空きで誤って戻らない)。戻り値に使った DB と理由を持たせ、呼び手は出力に記録する。表の形と番号は keiba.db と同じ(storage.init_db・phase197 D7-結果)なので戻っても呼び手はそのまま動く |
| A2a | **段 A では固定・登録・記録中の物(v3・H113・A1・build_site・predict の経路)の読み手に手を入れない**。sources.py を使うのは新しい物だけ。既存の物を移すときは別の設計で、pin_guard・T3 の基準・build_site の出力の一致を確かめる |
| A3 | **JV-Link の時間割** `config/jvlink_schedule.json`: 決まった取得(調教の 5 枠、火 22:00 の週次と H113、月 21:00 の RACE)を 1 か所に書く。**決まった取得(調教・週次・H113)の動きは変えない**。新しい取得・臨時の取得だけが、始める前にこれを見て、決まった取得の前 60 分・後 15 分(火の週次は 21:30〜翌 01:00)には始めず、**次の決まった取得の 15 分前を締め切りとして JV-Link の待ちと子のプロセスに上限を付ける**(長引いて決まった取得の lock を塞がない)。lock があれば始めない。共通の窓口(broker)は段 G |
| A4 | **週次の更新**(段 A): 月 21:00、`JVOpen("RACE", fromtime, option 1)`。fromtime は前回の**成功した**取り込みの最後の提供の時刻(load_log の `last_file_ts`)、初回は 20261004000000。取り込みは何度やっても同じ結果(区分の順位と作成日の規則 D3a)。全部を入れて finalize した後にだけ ok の行と `last_file_ts` を書く(途中で落ちれば次回は同じ fromtime から)。TFJV.EXE が動いていれば始めない。生のファイルは `data/raw/jravan/race_cur/` に gz で残し sha を load_log に。取り込みの後に、その期間だけ phase197 の突き合わせを回す。Windows のタスクの登録はユーザーの承認の後 |
| A4-登録 | **11/03 21:28(ユーザーの許可「試しに取ってみよう、タスク登録は許可」)**: タスク `keiba_jv_race_weekly`(月 21:00〜、初回 11/09)と `keiba_jv_race_trial`(11/04 01:30 の 1 回、07:00 で期限切れ・1 日後に消える)。入口 `scripts/phase200_task.py`(pythonw、既存の週次と同じ設定: ログオン中・電池でも動く・時間の上限なし・重なれば無視・逃したら動ける時に)。11/03 21:26 は火の週次と H113 の 60 分前で時間割が止めたので、試しは週次の後の 01:30 に。手で起こして「始めない」(終了コード 2)と lock の残りの無いことを確かめた。記録は `logs/jvrace/`(作業ツリーを汚さない) |
| A4a | 段 C の速報は蓄積の表と別の表に入れ、行ごとにデータ区分・取得時刻を持つ。確定(区分 7)は速報より優先。段 D のモデルは発走前の時点で切る(as-of)ことを設計の条件にする(確定のオッズ・馬体重を発走前の特徴に使わない) |
| A5 | **生のファイルの保存**: JV-Link の生は gz で残す(DB はいつでも生から作り直せる)。TARGET の手元は読むだけ・写しは取らない |
| A6 | **取り置き**: 新しい表は全部 holdout の印を持つ(phase197 D9)。評価は `eval_race_ids` を通す |
| A7 | **見張り**: STATUS の「会話の始めに確かめる」に keiba_jv.db の最新日(9 日)を足す。launcher への組み込みは段 C で |
| A7-表示 | **11/03 ユーザーの許可「1,2,許可」**: サイトの「自動の更新」の表に 1 行「JRA-VAN の週次の更新 | 最後の成功 | MM/DD のレースまで · netkeiba と一致(か N 件ずれ・失敗)」(`build_site.jv_update_row`、`logs/jvrace/update_*.json` を読むだけ)。build_site は固定・予想の経路の外(pin_guard 一致を確認) |
| A8 | **netkeiba の中央の取得の停止**(段 E)の開始の条件は日付ではなく、**keiba.db を読む登録物(v3・H113 最長 2028-04・A1 など)がすべて終わったか、keiba_jv.db で同値を示して移すことをユーザーが承認した後**。別の設計で。それまで止めない |

## 4. 段

| 段 | 中身 | いつ |
|---|---|---|
| A | 週次の更新(A4)・`sources.py`(A2)・時間割(A3)。初回の本取得(10/04〜)は 11/04 以降の昼 | 今回 |
| B | マスタ: TARGET の UM_DATA(過去)と DIFN の週次 → keiba_jv.db の horses・jockeys・trainers | A の後 |
| G | JV-Link の窓口(broker): 時間割から順に動かし、lock の取り合いで失敗しない | C の前 |
| C | 当日の速報(0B11・0B14/0B16・0B12、0B31 は phase185 の判定しだい)→ keiba_jv.db の当日の表 | phase185(11/7)の後 |
| D | 新しいモデル・表示を keiba_jv.db で(既存の固定は変えない) | B・C の後、物ごとに |
| E | netkeiba の中央の停止(別の設計) | A8 の条件を満たした後 |
| F | 地方(地方競馬DATA の契約しだい) | ユーザーの決めの後 |

## 5. 変更するファイル(段 A)

新規: `scripts/phase200_race_update.py`(週次の更新)、`src/keiba_ai/sources.py`、`config/jvlink_schedule.json`、`tests/test_phase200.py`。追記: `docs/scraping_design.md` 9.3(JRA-VAN の経路はこの設計を見る)、`STATUS.md`、`OPERATIONS_LIVE.md`(タスクの登録の後)。既存の取得・固定の物は変えない。

## 6. リスク

- JV-Link の取り合い → A3 の時間割で避ける。それでも lock があれば始めない(待たない)
- 速報の版・訂正・削除の混入 → load_record の D3a の規則(区分の順位・作成日・0 は消す)。週次の後に件数の要約を出す
- 月 21:00 に PC が寝ている → 次の実行で fromtime から取り直す(取りこぼさない)。最新日が 9 日を越えれば見張り(A7)で気づく
- keiba_jv.db と keiba.db の食い違い → 週次の後に直近の週だけ phase197 の突き合わせを回し、まれな型・払戻の金額のずれは報告

## 7. reviewer の指摘と対応

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 「待たない」が決まった取得にも掛かると Forward に欠け | A3: 決まった取得の動きは変えない。新しい取得は次の決まった取得の 15 分前を締め切りに上限を付ける |
| 2 | current が黙って keiba.db に戻る・年末年始の空き | A2: purpose は必須、research は止める、display だけ戻す。日数ではなく keiba.db の方が新しいかで判定、使った DB を記録 |
| 3 | 凍結の経路を変えていない検証 | A2a: 段 A では固定の読み手に触らない。移すときは別の設計で pin_guard・T3・build_site の一致 |
| 4 | 版の上書き・fromtime の取りこぼし・リーク | A4: 冪等、成功の後にだけ fromtime を進める。A4a: 速報は別の表、確定を優先、段 D は as-of を条件に |
| 5 | 段 E の条件が日付 | A8: 登録物がすべて終わるか、同値を示して移すことの承認の後 |
| 確認 | 表の形と番号が同じか | 同じ(storage.init_db、phase197 で番号 100% 一致)。A2 に明記 |

## 今の状態(2026-11-06、STATUS から移した)

- 中央の正は `keiba_jv.db`(phase197 段 1 で netkeiba 版と全件一致)。新しい物は `sources.central_db(purpose)` を通す。固定・記録中の物は keiba.db のまま、netkeiba の中央の取得は A8 の条件まで続ける。
- 段 A(週次の更新 `scripts/phase200_race_update.py`・時間割 `config/jvlink_schedule.json`・タスク 2 つ、11/03 ユーザーの許可)は実装済み。初回の本取得は 11/04 01:30 に ok(天気は JV を正・prev.db は消した)。サイトの「自動の更新」に週次の更新の 1 行。
- 段 B: 前半 phase202(馬のマスタ・ラップ)11/03 済み。後半 phase217(騎手 1,566・調教師 1,477 人を TARGET の手元 TFJ_KISI/CHOK から。今の値は `*_now` の表)11/05 済み。DIFN(馬・騎手・調教師のマスタの変更分)の週次は 11/05 22:25 に有効(止めるのは `config/jvlink_schedule.json` の enabled を false)。
- 窓口 phase203 v1(部品 `scripts/jvlink_lock.py`、phase200 の週次だけ移した、launcher が 5 分ごとに新しい形の残りを片付ける)。JV-Link の option 4 はこの PC で -301 なので全件はとれない。過去を 2007 年まで延ばすのは phase204 で「今はしない」案。地方は phase199(問い合わせの下書き `reports/phase199_inquiry_draft.md`、送るのはユーザー)。
- 11/06 の決定(`review_2026-11-06.md` 4 章): 2027-05 に「同値の証明」1 回で運用の読み手を keiba_jv.db へ移す(H113 の終わりは待たない)。段 C(当日の速報 0B11 等)は phase185(11/7)の後に進める。
