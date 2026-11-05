# phase217 設計 v1: 騎手・調教師のマスタと DIFN の週次(phase200 段 B の後半)(2026-11-05)

ユーザー 11/05「B 5,6」(5 = この設計、6 = 窓口 phase203)。全体は phase200、前半は phase202(馬のマスタ・ラップ)。DB の構造と外部アクセスに触るので reviewer の後に実装。

## 1. 前提(11/05 に読むだけで確かめた事実)

- JV-Link の option 4(セットアップ)はこの PC では -301(認証エラー、phase163 D5'-結果)。**全件の騎手・調教師は JV-Link からは取れない**。option 1(通常)の DIFN は直近 1 年の変更分だけ(提供は月曜 14:00 ごろと 20:00 ごろ)。
- TARGET の手元 `C:\TFJV\TFJ_KISI.DAT`(6,534,918 バイト)・`TFJ_CHOK.DAT`(5,704,174 バイト)は JV-Data の生の KS(4,173 × 1,566 人)・CH(3,862 × 1,477 人)。種別・CRLF・番号の重なりなし、作成日 2002-12-20〜2026-10-08、現役 128 人・188 人。
- keiba_jv.db は 2020-01〜2026-11-01、出てくる騎手 341 人・調教師 367 人。馬のマスタの最新の作成日も 2026-10-08(TARGET の更新の日)。
- KS・CH には今の時点の値(抹消・騎乗資格・見習・東西・所属厩舎)と、作成日の時点の累計(本年・前年・累計の成績、最近の重賞勝ち、初騎乗・初勝利)が入る。

## 2. 決定

| ID | 決定 |
|---|---|
| J1 | 表 `jockeys_jv`(騎手コードが PK): 区分・作成日・名前・カナ・略称・欧字・性別・生年月日・免許交付日・元のファイル。`trainers_jv` も同じ形(調教師コード) |
| J2 | 今の時点の値は別の表 `jockeys_now`(抹消区分・抹消日・騎乗資格・見習・東西・招待地域・所属調教師コードと略称)・`trainers_now`(抹消区分・抹消日・東西・招待地域)。コードは生のまま(対応表は作らない)。過去のレースの特徴には使わない(phase202 M2 と同じ) |
| J3 | **成績の累計・最近の重賞勝ち・初騎乗・初勝利は読まない**(作成日の時点の累計でリーク。要るなら races・entries から as-of で数える) |
| J4 | 版の規則は UM と同じ: 同じコードは作成日が同じか新しい方で上書き、区分 0 は作成日が同じか新しければ消す。storage の形の表は無い(keiba.db に騎手・調教師の表が無い)ので写さない |
| J5 | 全件は TARGET の手元から読むだけ(`scripts/phase217_masters.py target`)。TFJV.EXE の実行中は始めない・読む前後でサイズと更新時刻が同じ・keiba_jv.db の書き手の lock(jvdata.DbLock)。始める前に keiba_jv.db を `D:\keiba_backup\phase217\` に写す |
| J6 | **週次の DIFN**: `phase200_race_update.py` に `--spec DIFN` を足す。`fetch_race.ps1 -DataSpec DIFN -Option 1 -Keep UM,KS,CH,RA,SE`(RA・SE は地方・海外の走で、既存の races_ext・runs_ext の規則で入る)。BR・BN・RC は数えるだけ。load_log の source は `jvlink_difn`(fromtime は RACE と別に持つ)。初回の fromtime は `20261001000000`(TARGET の作成日 10/08 より前から重ねる。版の規則で何度入れても同じ)。突き合わせ(phase197)は RACE だけ |
| J7 | 週次のタスク `keiba_jv_race_weekly`(月 21:00)は RACE の後に DIFN を同じ実行で続ける。**DIFN の自動の実行は `config/jvlink_schedule.json` の `jobs` の DIFN の行の `enabled` が true のときだけ**(実装の時点は false。手で 1 回の試し(CountOnly → 本取得)をユーザーの承認で見てから true にする) |
| J8 | 取り置き: マスタは属性なので印は要らない。特徴量・予想の経路が 4 つの表を参照しないことをテストで確かめる(phase202 reviewer 5 と同じ grep) |
| J9 | JV-Link の lock は phase203 v1 の部品(`scripts/jvlink_lock.py`)で取る(RACE と DIFN の 1 回の実行で 1 回取る) |

## 3. 変更するファイル

`src/keiba_ai/jvdata.py`(parse_ks・parse_ch・表 4 つ・load_record の KS/CH)、新規 `scripts/phase217_masters.py`(target・check)、`scripts/phase200_race_update.py`(--spec、source・Keep・fromtime の切り替え、RACE の後に DIFN)、`config/jvlink_schedule.json`(jobs に DIFN の行、enabled false)、`tests/test_phase217.py`。

## 4. 検証

- テスト(合成の KS・CH): 位置・長さの誤り、今の値の分け方、版と区分 0、累計を読まないこと、DIFN の source と fromtime の分離、enabled false で DIFN を呼ばないこと、経路の grep。
- 実行の後(`check`): 2020〜の出走の騎手コード・調教師コードのうちマスタにある率(見込み 100%)、entries の騎手名・調教師名と略称の一致率、生年月日の欠け。件数と率だけを `reports/phase217_logs/` に。
- DIFN: CountOnly で readcount・downloadcount(承認つき 1 回)→ 本取得 1 回 → 型ごとの件数と、TARGET の版との作成日の前後。

## 5. 戻し

- 表 4 つは DROP で消える(他の表に触らない)。困れば `D:\keiba_backup\phase217\` の写しに戻す。週次は `enabled` を false。

## 6. reviewer の指摘と対応(11/05、この節が上の表より優先)

| # | 指摘 | 対応 |
|---|---|---|
| 5 | 略称は同姓の新人で変わる・免許交付日も短期免許で変わり得る。_now の過去レースへの使用は予想の経路の grep だけでは防げない | 略称・免許交付日は `jockeys_now`・`trainers_now` へ(J1 の表は名前・カナ・欧字・性別・生年月日だけ)。結合はコードだけ。grep のテストを `scripts/*.py`(archive を除く)にも広げ、`*_now` の表を読むのは phase217_masters.py だけにする |
| 2(phase203) | RACE→DIFN で lock を 2 回取ると自分に阻まれる | 週次の 1 回の実行(RACE と DIFN)を 1 つの hold で囲む。fetch_race.ps1 は lock を取らない(確認済み) |

## 7. 結果(11/05)

- 実装 ebe38f1。テスト: `tests/test_phase217.py`・`tests/test_phase203.py` と関係する既存 86 件、全体 2,559 件合格(xdist -n 4)。
- 取り込み(22:05、`phase217_logs/target_20261105220553.json`): 写し `D:\keiba_backup\phase217\keiba_jv.db`(sha 一致)の後、KS 1,566(区分 1 514・2 1,052)・CH 1,477(386・1,091)、空白行 0。
- 確かめ(`check_20261105220554.json`): 2020〜の出走の騎手コード 341・調教師コード 367 は**全員マスタにあり、生年月日の欠けも 0**。レースの時点の名前と今の略称の一致は騎手 341/342・調教師 367/368(1 人ずつの違いは名前の変わった人とみられる。結合はコードだけなので影響なし)。
- launcher を 22:06 に `Start-ScheduledTask keiba-live-launcher` で起こし直した(片付けはそれ以降)。朝の予想を止める未コミットの変更なし(`t3_worktree_block` が空)。
- **DIFN の件数だけの試し(22:15、ユーザー「いいよ」)**: `--spec DIFN --count-only`(fromtime 20261001000000)→ JVInit 0・JVOpen 0、readcount 76・downloadcount 54、lastfiletimestamp 20261105185233(提供は月曜だけでなく木曜にもある)。10 秒。phase203 の部品で lock を取り、終わった後は lock なし・mutex 空き(`logs/jvrace/count_difn_20261105221520.json`)。
- **本取得(22:21、ユーザー「まあいいよ」)**: `--spec DIFN` → ok、30 秒、レコード 20,786(残す型 17,236: UM 12,939・SE 2,548・CH 927・KS 569・RA 253。BN 2,016・BR 1,528・RC 6 は数えるだけ)。区分: UM 1 新規 670・4 更新 11,860・9 抹消 384・3 再登録 25、KS 2 569、CH 2 926・1 1、RA/SE は地方 A と海外 B だけ。馬のマスタ 215,202 → 215,766 頭(作成日が 10/08 より新しい物 6,780)、2020〜に走った 39,795 頭は全頭マスタあり。騎手 128・調教師 190 人が新しい版。races_ext・runs_ext は 11/03 まで。**中央の races・entries・payouts・races_jv・entries_jv は取り込みの前の写しと件数・中身のハッシュとも同じ**(finalize の 78 は全体の同着の行の数え直しで、値は変わらない)。次の fromtime は 20261105185233(`logs/jvrace/difn_20261105222145.json`)。
- **enabled を true に**(22:25、同じ承認): 次の月曜 11/09 21:00 の週次から RACE の後に DIFN を続ける。止めるときは `config/jvlink_schedule.json` の enabled を false。11/09 21:00 の RACE の週次が部品で lock を取る最初の回。
