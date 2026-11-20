# 地方の「予想はあるが結果の行が無い」7 レース(2026-11-20 の読むだけの調べ)

## 結論

概要: 7 レースは全部「競走の取り止め」で、取り込みの漏れではありません。DB に結果の行が無いのは設計どおりの終わり方です。ただ、扱いの呼び名が「中止」ではなく「結果なし」になっていて、画面にも「中止」と出ない作りです。

- 当日、地方の内外の偏り表示の取得(nar_bias_live)が結果ページを保存していました(nar_live_results)。7 つとも次の形です。
  - 結果の表が 0 行。払戻の欄は「返還」。
  - 盛岡の 6 つ(10/20 の 1R・2R、10/25 の 2R・3R・11R・12R): 「濃霧による視界不良のため取り止めとなりました。」
  - 浦和 10/23 の 3R: 「トラブルにより競走取り止めとなりました。」
- 翌朝の正式な取り込み(nar_predict の中の backfill_nar.run_all)のログでは、7 つとも「結果なし(保存しない): 出走馬・着順を確認できない」でした。取得の失敗は 0、取得の上限にも届いていません。
- 10/25 の盛岡 12R は重賞の絆カップです。10/25 は 1R と 4〜10R だけが走っています(races にある R は 1, 4〜10)。

## どの段でどう扱われたか

概要: 当日も翌朝も「中止」と判定されず、「確定しないページ」「結果なし」として扱われました。原因は、中止を見分ける関数(nar.is_cancelled_page)が「表の行が 1 つ以上ある」と「『中止』の字がある」の両方を求めることです。取り止めのページは表が 0 行で、字も「取り止め」です。

| 段 | 何が起きたか | 根拠 |
|---|---|---|
| 当日(nar_bias_live.page_status) | 表が 0 行で中止にならず pending。発走から 60 分を過ぎて `partial` で保存された。fetched_at は 12:45・13:15(10/20)、14:30(10/23)、15:24・15:24・18:45・19:15(10/25) | nar_live_results の 7 行。status は 7 つとも partial |
| 翌朝の取り込み(nar.fetch_and_store_nar_race) | entries が 0 なので中止の枝に入らず、NarPageError → 「結果なし」。保存しない | logs/nar_predict.log の 1150・1151・1524・1740〜1743 行。日の計は「中止0 結果なし2」(10/20)・「結果なし1」(10/23)・「結果なし4」(10/25) |
| その後 | 取り込みの範囲は「DB の最終日の翌日から」なので、二度と取りに行かない | nar_predict.py 325〜330 行 |

- 中止の枝に入っても、races・entries には行を入れません(nar.py 275〜278 行)。どちらの枝に入っても DB の中身は同じで、「7 つの行が無い」のは正しい終わり方です。違いはログの呼び名と、翌朝の取り込みで取ったページを取得のキャッシュに置くかどうか(中止の枝だけ置く)だけです。
- 浦和 3R の当日のページは「13:30発走」です。予想の行の発走時刻は 13:20 で、発走時刻が 13:20 から 13:30 に変わっていました。

### 原因ではないもの

- parse の失敗: ログでは、7 つのうち 6 つに「RaceData01 の形式を一部解析できませんでした」が出ます。ただし、これは朝の出馬表を取ったときの警告です。結果のあるレースにも同じ日に出ています(例: 10/20 の盛岡の 3R〜8R・12R、門別と浦和の 1R〜12R。logs/nar_predict.log の 1027〜1059 行)。翌朝の取り込みでは例外は出ず、「失敗0」です。
- 取得の上限: その日の nar_bias_live のページ数は 102(10/20)・78(10/23)・84(10/25)で、上限の 200 に届いていません。
- コーナー通過順位の取り直し(phase262): 確定のページだけを取り直す作りです。7 つは partial なので対象外でした。
- 10/25 の 14:16〜15:24 の空き: 13:15 に起きた nar_bias が通信の不調で 61 分かかり、終了コード 28 で全体が止まりました。盛岡 2R・3R が partial になった時刻が遅れたのはこのためで、取り止めとは別の件です(今のコードでは、この終了コードは刻みを飛ばすだけで、全体は止めません。phase225)。

### 当日の表示への小さな影響

- nar_bias_live は、場ごとに R の順で見ていき、確定しないページがあるとその場の残りを取りに行きません。そのため、取り止めのレースが発走から 60 分を過ぎるまで、同じ場の後ろのレースは待たされます。
  - 浦和 10/23 の 4R(発走 13:50)は、3R が partial になった 14:30:32 の 3 秒後に確定のページを取っています。
  - 盛岡 10/20 の 3R(発走 12:55)は 13:15:14 で、2R が partial になった 4 秒後です。
  - 待ちが無ければいつ取れていたかは確認できません。
- 取り止めのレースは、発走から 60 分まで 1 刻みごとに 1 ページずつ使います。レースごとの使ったページ数は数えていません。

## 同じ形が他の日にもあるか

概要: 2026-10-10 以降では、この 7 つ以外にありません。本物の取り込みの漏れも、この期間には見つかりませんでした。

- 予想のある地方のレース(ばんえいは除く、10/10〜11/19): 1,658。このうち races に行が無いのはこの 7 つだけです。
- races に行があって entries が 0 行のレース: 0。
- nar_live_results(10/11〜11/20、今日の分を含む): confirmed が 1,658 行、partial が 7 行(この 7 つだけ)。上の予想の 1,658(10/10〜11/19)とは範囲が違う別の数で、同じ値になったのは偶然です。confirmed なのに races に行が無いもの: 0。
- 日ごとの取り込みのログ(10/10〜11/19 の結果、41 回): 「結果なし」が出たのは 10/20・10/23・10/25 の 3 回だけです。「中止」と「失敗」は全部 0。
- 日ごとのレース数で、予想と races が合わない日は 10/20(48 と 46)・10/23(36 と 35)・10/25(42 と 38)の 3 日だけです。差はこの 7 つと一致します。10/10 は予想の行がありません(予想は 10/11 から)。

### 過去の一括取得(2023〜2026 年の race_id。期間の月は数えていない)

ここは件数だけです。当時のページは残っていないので、取り止めか漏れかは確認できません。

- logs/backfill_nar.log.gz の「結果なし」は 437 行で、race_id にすると 288。「中止」の行は 0 です。
- 取り置き(地方 2026-07〜09)の 16 を除いた 272 で数えました。
  - races に行があるもの: 0。
  - 場と日の組は 45。そのうち 1 日まるごと(その場のその日のレースが races に 0)が 13、一部だけが 32。
  - その日の地方のレースが races に 1 つも無い日: 0。
- 一括でも毎日の取り込みでも、中止の枝に入った回数は 0 です。中止の枝は、地方のページでは働いていないことになります。

## 効く記録

概要: 確かめた記録は 6 つです。そのうち 4 つは開始が 10/25 より後なので、7 つは期間に入りません。中央の 2 つ(H003・H009b、開始 10/17)は期間に入りますが、地方は日単位でしか見ないので効きません。今後また取り止めがあったときも、どの記録も「行が無いレース」として外すか数えないので、成績の数字は歪みません。ただし、本物の漏れが起きても同じ形で消えます。

| 記録 | 開始(確かめた場所) | 7 つ | 今後に取り止めが出たとき(コードの読み) |
|---|---|---|---|
| 地方 v4 の前向き(phase122) | 2026-10-28(reports/nar_v4_registration.json) | 期間の外 | races から数えるので分母に入らない。除外の数(上限 20%)にも出ずに消える |
| 地方の ◎ 複勝の前向き(phase183) | 2026-11-02(reports/phase183_logs/registration.json) | 期間の外 | 清算(site_place_trial.settle)が「結果なし」で外して、理由を数える。発走前の予想の割合(coverage)の分母には残る |
| 今日の馬場での実績の足し引き(phase313) | 2026-11-24(reports/phase313_logs/registration.json) | 期間の外 | 履歴は races から読む。走っていないレースは入らない(正しい) |
| 勘 K1 の前向き(H106) | 2026-10-30(reports/h106_registration.json) | 期間の外 | races から数える。地方 v4 と同じ |
| 中央の前向き H003 | 2026-10-17(reports/h003_logs/forward_period.json) | **期間の中**だが効かない。h003_forward.nar_missing_days は keiba_nar.db の races を日単位で見る(DISTINCT date)。10/20・10/23・10/25 は他のレース(46・35・38)があるので「欠けた日」にならず、行は減らない | 1 日まるごとの取り止めだけが「欠けた日」になり、その間の行を除く |
| 中央の前向き H009b | 2026-10-17(reports/h009b_logs/forward_period.json) | 期間の中。h009b_forward.py では、地方の欠けた日の扱い(nar_missing_days・keiba_nar)が grep で 0 件。h003_forward は期間の関数だけを使っている | 地方の扱いが見当たらないので、効かないはず(使っている部品の奥までは読んでいない) |
| 予想と結果の不一致の数え(nar_predict の status) | — | 数えない(結果の行が無いレースは 0) | 同じ |
| 画面(site_nar.nar_state) | — | 当日の partial のページを読む。全頭の行が無く中止でもないので、翌々日からは「? 結果未取得」になるはず。「⊘ 中止」にはならない。画面そのものは見ていない | 同じ |

- 記録のファイル(data/place_trial など)は読まない決めなので、各記録に実際に何件入っているかは確認できません。

## 潜在の穴(今回は起きていない)

1. **本物の漏れが黙って消える。** 取り止めの字が無い「結果なし」(例: 一時的に表の無いページが返った)も、WARNING が 1 行出るだけです。終了コード 0 で、取り直しもありません。取り込みは「DB の最終日の翌日から」なので、その日の 1 レースは二度と取りに行かれません。今は取り止めと本物の漏れを見分ける見張りがありません。
2. **1 日まるごとの取り止め(確認できない)。** ある日に地方の全場が取り止めになり、地方のカレンダーにその日が載ったままだと、翌朝の nar_predict は「履歴の欠け」(終了コード 12)で落ち続け、その日の予想が出なくなるはずです(history_gaps のコードの読み)。過去の「結果なし」の日に、地方のレースが races に 1 つも無い日はありませんでした(取り置きの月を除く)。カレンダーに載るかどうかは確認できません。

## 直し方の案(並べるだけ。直していない)

概要: DB の中身を直す必要はありません。直す価値があるのは「本物の漏れの見張り」と「呼び名・画面」です。中止を見分ける関数がある src/keiba_ai/nar.py は固定の対象(K1・地方 v4)なので、そこには触れずに済む案を先に並べます。

| 案 | 何をするか | 触るファイル(固定か) | 効き | テスト |
|---|---|---|---|---|
| A 置く | 直さない。問題の台帳に「原因は取り止め(当日のページの表示)」と 1 行足すだけ | なし | 7 つは今のまま(画面は「結果未取得」) | 0 |
| ★ B 漏れの見張り | 朝の取り込みの後か夜の点検(phase249)で、前日の予想があって races に無いレースを探す。当日のページ(nar_live_results)に「取り止め」があれば中止として数え、無ければ警告に出す。読むだけで、取得は増えない | scripts/live_launcher.py か夜の点検の道具(固定の一覧に無い) | 穴 1 が見える。7 つは「中止 7・警告 0」になる | 1 本(取り止めの字が無いのに races に無いレースを見逃したら落ちる) |
| C 当日の判定 | nar_bias_live.page_status で「表 0 行 かつ 『取り止め』」を cancelled にする | scripts/nar_bias_live.py(固定の一覧に無い) | 後ろのレースを待たせない。今後の取り止めは画面に「⊘ 中止」と出る。7 つの行は partial のまま(DB の行の書き換えは別の許可) | 1 本(取り止めのページを pending にしたら落ちる) |
| D 画面の判定 | site_nar.race_result で、partial でも「表 0 行 かつ 『取り止め』」なら中止として出す | scripts/site_nar.py(固定の一覧に無い) | 7 つも含めて画面が「⊘ 中止」になる | 1 本(C と同じ壊れ方。C と D を両方やるなら共通の関数で 1 本) |
| E 取り込みの呼び名 | backfill_nar.run_all の NarPageError の枝で、ページに「取り止め」があればログと数えを「取り止め」にする(DB は今と同じく入れない) | scripts/backfill_nar.py(固定の一覧に無い) | ログで本物の漏れと見分けられる。B の材料にもなる | 1 本 |
| F 中止の関数を直す | nar.is_cancelled_page に「0 行」と「取り止め」を足す | src/keiba_ai/nar.py(**K1(H106)・地方 v4 の固定**)。nar_predict の code_sha256 も変わる | C と E を 1 か所で直せるが、固定を作り直す明示の許可が要る。DB の中身は変わらない | 1 本 |

- おすすめは B(★)です。今のところ実害は呼び名と画面の言葉だけです。一方、本物の漏れが黙って消える穴 1 は、前向きの記録の数え(どれも races から数える)に効きます。C と D は、表示の言葉を直したいかどうかで選んでください。F は C と E で足りるので勧めません。
- ユーザーに決めてほしいこと:
  1. B を作るか(作るなら、見張りの入れ先を朝の取り込みの後にするか、夜の点検にするか)
  2. 7 つの画面の言葉を「⊘ 中止」に直すか(D)

## 本体の会話への申し送り

- reports/drafts/nar_scratch_counts.md の 71 行の「レースの中止か結果の取り込み漏れかは確認できない」は、「当日のページの表示では 7 つとも取り止め(盛岡 6 は濃霧、浦和 1 はトラブル)」に書き換えられます。
- 問題の台帳(P174〜)に足すなら、案の文は次のとおりです。「地方の取り止めは『中止』でなく『結果なし』と数えられ、画面は『結果未取得』。本物の取り込みの漏れと見分ける見張りが無い(調べ 2026-11-20、7 レースは全部取り止め)」
- 作業ツリー: 調べの後に `git --no-optional-locks status --short` を実行して、出力は空(clean)、ブランチは code でした。

## 使ったクエリと読んだ物

スクリプトは scratchpad の round2_nar_missing_q1.py〜q5.py です。DB はすべて `file:C:\Users\kudou\競馬AI\keiba_nar.db?mode=ro` で、問い合わせごとに閉じました。

```sql
-- q1: 7 レースの行
SELECT COUNT(*) FROM races WHERE race_id=?;  SELECT COUNT(*) FROM entries WHERE race_id=?;
SELECT prediction_id, race_date, race_number, post_time, predicted_at, status, reason, post_hoc, shutuba_fetched_at
  FROM nar_predictions WHERE race_id=? ORDER BY prediction_id;
SELECT date, fetched_at, status, length(html_zlib) FROM nar_live_results WHERE race_id=?;
SELECT fetched_at, sha256 FROM nar_shutuba WHERE race_id=? ORDER BY fetched_at;
SELECT race_id FROM races WHERE date=? AND substr(race_id,5,2)=?;      -- 同じ日・同じ場の R
SELECT DISTINCT race_id FROM nar_predictions WHERE race_date=? AND track_code=?;
-- q2・q3: 当日のページの形(html_zlib を展開し、All_Result_Table の行数・決まった語の有無・同じ場の確定のページに無い文の行だけを出した。着順・オッズ・払戻の値は出していない)
SELECT html_zlib FROM nar_live_results WHERE race_id=?;
SELECT status, COUNT(*), MIN(date), MAX(date) FROM nar_live_results WHERE date >= '2026-10-10' GROUP BY status;
SELECT l.date, l.race_id, (SELECT COUNT(*) FROM races r WHERE r.race_id=l.race_id) FROM nar_live_results l
  WHERE l.status='partial' AND l.date >= '2026-10-10';
-- q4: 同じ形が他の日にあるか(2026-10-10〜2026-11-19、ばんえい 65 は除く)
SELECT DISTINCT p.race_date, p.race_id FROM nar_predictions p WHERE p.race_date BETWEEN '2026-10-10' AND '2026-11-19'
  AND p.track_code <> '65' AND NOT EXISTS (SELECT 1 FROM races r WHERE r.race_id = p.race_id);
SELECT COUNT(DISTINCT race_id) FROM nar_predictions WHERE race_date BETWEEN '2026-10-10' AND '2026-11-19' AND track_code <> '65';
SELECT COUNT(DISTINCT p.race_id) FROM nar_predictions p JOIN races r ON r.race_id=p.race_id
  WHERE p.race_date BETWEEN '2026-10-10' AND '2026-11-19' AND NOT EXISTS (SELECT 1 FROM entries e WHERE e.race_id=p.race_id);
SELECT l.date, l.race_id FROM nar_live_results l WHERE l.status='confirmed' AND l.date BETWEEN '2026-10-10' AND '2026-11-19'
  AND NOT EXISTS (SELECT 1 FROM races r WHERE r.race_id=l.race_id);
SELECT race_date, COUNT(DISTINCT race_id) FROM nar_predictions WHERE race_date BETWEEN ... AND track_code <> '65' GROUP BY race_date;
SELECT date, COUNT(*) FROM races WHERE date BETWEEN ... AND substr(race_id,5,2) <> '65' GROUP BY date;
SELECT status, fetched_at FROM nar_live_results WHERE race_id=?;      -- 取り止めの後ろのレース
-- q5: 過去の一括の「結果なし」の race_id(取り置き 2026-07〜09 の 16 は除く)
SELECT COUNT(*) FROM races WHERE race_id=?;
SELECT COUNT(*) FROM races WHERE date=? AND substr(race_id,5,2)=?;
SELECT COUNT(*) FROM races WHERE date=?;
SELECT COUNT(*) FROM races;   -- 48,275(0 でないことの確かめ)
```

- 読んだログ
  - logs/nar_predict.log: 「結果なし(保存しない)」「中止: race_id」「の取得に失敗」と、日ごとの「進捗・完了」の行
  - logs/nar_bias_live/budget_2026-10-20・23・25.json
  - logs/live_launcher/2026-10-25.log.gz: nar_bias と停止の行
  - logs/backfill_nar.log.gz: 「結果なし」の race_id を数えただけ
- 読んだコード
  - scripts/backfill_nar.py(run_all・nar_days)
  - src/keiba_ai/nar.py(is_cancelled_page・fetch_and_store_nar_race)
  - scripts/nar_predict.py(run・history_gaps・status)
  - scripts/nar_bias_live.py(page_status・fetch_results)
  - scripts/site_nar.py(race_result・nar_state)
  - scripts/site_place_trial.py(settle)
  - scripts/nar_v4_forward.py(collect)
  - scripts/live_launcher.py(action・nar_gap_days)
- 登録のファイルは開始日の値だけを読みました: reports/nar_v4_registration.json、reports/phase183_logs/registration.json、reports/phase313_logs/registration.json、reports/h106_registration.json、reports/h003_logs/forward_period.json、reports/h009b_logs/forward_period.json
- grep したコード: scripts/h003_forward.py(nar_missing_days)、scripts/h009b_forward.py(地方の扱いは 0 件)、scripts/k1_forward.py(races から数える)、scripts/nar_going_shift.py
- 外部のサイトにはアクセスしていません。

## 11/20 夕の Fable の全体レビューの直し(`reports/drafts/fable_review_1120.md` の D3)

- 穴 2 の「翌朝の nar_predict は落ち続け」は強すぎた。`scripts/nar_predict.py:324-331・169-178` は取り込みの後の最終日を読み直すので、止まるのは全場が取り止めの日の次の開催日の 1 日だけ(EXIT_STALE、`--allow-stale` なら出る)。その後は取り止めの日を欠けとして見なくなる(途中の日の欠けは history_gaps が見ない。案 B の見張りの根拠が 1 つ増える)。
- 「is_cancelled_page が表の行が 1 つ以上あることを求める」は場所が違う。`src/keiba_ai/nar.py:143-145` は「全頭の着順が空 かつ『中止』の字」だけで、0 行をはじくのは呼ぶ側(`nar.py:275`・`scripts/nar_bias_live.py:115` の `if entries and …`)。結論(取り止めは中止の枝に入らない)は同じ。案 F の直す場所は呼ぶ側も含めて書き直す。