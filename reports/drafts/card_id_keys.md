# 中央の予想の記録のキーの形(問題台帳 N-B10-3「当日の出馬表の hid に馬番の文字列が入りうる」)

下書き(2026-11-20、無人の作業)。決めていない。

読んだ元:
- scripts/site_today_card.py:4-5(元の (b) = predictions の probs_json、キー = horse_id)、:45-67(first_probs: is_primary = 1 のレースごとの一番早い行。:51-52 の並び)
- src/keiba_ai/cli.py:361-364(キーは horse_id、無ければ馬番の文字列)
- reports/fix_overview_2026-11-18_logs/issues_appendix.md:2239-2243(N-B10-3)、reports/issue_ledger.md:145
- DB: 直下の keiba.db の predictions を mode=ro で。1 か月分か 1 日分ずつ、問い合わせごとに接続を閉じた(1 回の最長 0.008 秒)。キーは SQLite の json_each で取り、確率の値は SQL の外に出していない。結果は読んでいない。**2026-01〜09 の行は WHERE で外した**(数えていない・読んでいない)。

## 結論

- 記録のある **15 開催日(2026-10-03〜11-15)・2,382 行・キー 32,132 個の全部が 10 文字の英数字**(馬の ID の形)。**馬番の形(1〜2 桁の数字)は 0 個**、ほかの形も 0 個。
- 当日の出馬表(site_today_card)が読む行(is_primary = 1 のレースごとの一番早い行)だけに絞っても、456 レースで馬番の形 0。probs_json が読めない・空の行も 0(全行が JSON の object)。
- 2026 年より前の行は 0(predictions の行は 2026-10-03 から)。
- この期間には horse_id の欠けた馬は記録に出ていない。cli.py:362-364 の形は今もコードに残るので「起こりうる」は消えないが、頻度は 15 開催日で 0 回。当日の出馬表の本番は 2026-11-21 からで、それ以降の日はまだ記録が無い(確認できない)。

## 日ごとの表

「当日の出馬表が読むレース」= その日の is_primary = 1 の行のうち、レースごとに (predicted_at, prediction_id) が一番早い行(site_today_card.py:51-52 と同じ)。

| 日 | 行 | 予想1 / 予想2 の行 | キー: 馬の ID の形 | キー: 馬番の形 | その他 | 当日の出馬表が読むレース | そのレースのキー: 馬番の形 |
|---|---:|---|---:|---:|---:|---:|---:|
| 2026-10-03 | 54 | 27 / 27 | 800 | 0 | 0 | 24 | 0 |
| 2026-10-04 | 96 | 48 / 48 | 1,446 | 0 | 0 | 24 | 0 |
| 2026-10-10 | 48 | 24 / 24 | 630 | 0 | 0 | 24 | 0 |
| 2026-10-11 | 48 | 24 / 24 | 688 | 0 | 0 | 24 | 0 |
| 2026-10-12 | 144 | 72 / 72 | 1,926 | 0 | 0 | 24 | 0 |
| 2026-10-17 | 216 | 108 / 108 | 2,830 | 0 | 0 | 36 | 0 |
| 2026-10-18 | 216 | 108 / 108 | 2,696 | 0 | 0 | 36 | 0 |
| 2026-10-24 | 216 | 108 / 108 | 2,804 | 0 | 0 | 36 | 0 |
| 2026-10-25 | 198 | 99 / 99 | 2,558 | 0 | 0 | 36 | 0 |
| 2026-10-31 | 144 | 72 / 72 | 1,828 | 0 | 0 | 24 | 0 |
| 2026-11-01 | 144 | 72 / 72 | 1,902 | 0 | 0 | 24 | 0 |
| 2026-11-07 | 216 | 108 / 108 | 3,006 | 0 | 0 | 36 | 0 |
| 2026-11-08 | 216 | 108 / 108 | 2,982 | 0 | 0 | 36 | 0 |
| 2026-11-14 | 210 | 105 / 105 | 3,008 | 0 | 0 | 36 | 0 |
| 2026-11-15 | 216 | 108 / 108 | 3,028 | 0 | 0 | 36 | 0 |
| 計 | 2,382 | 1,191 / 1,191 | 32,132 | 0 | 0 | 456 | 0 |

- 形の分け方: 馬番の形 = 1〜2 桁の数字だけ。馬の ID の形 = 10 文字の英数字。その他 = どちらでもない。10 文字の値が horses の表に実在するかは見ていない。
- 「予想1 / 予想2 の行」は model_kind の a1:general / v2。

## 次の案(並べるだけ。決めていない)

| 案 | 中身 | 要る物 |
|---|---|---|
| ★ A 初日にもう一度 | 台帳の行のとおり、2026-11-21(当日の出馬表の本番の初日)の朝の予想の後に、同じ数えを 1 日分だけ回す(下の 2 つのクエリの :d を 11-21 に) | なし(読むだけ) |
| B 守りを足す | site_today_card で、キーが馬番の形なら hid を付けない(弾く)。今は 0 回なので急がない | コードの変更・承認 |
| C 置く | 15 開催日で 0 回なので、問題台帳の行に件数だけ書き足して閉じる候補にする | 閉じるのはユーザーの決め |

## 使ったクエリ

道具: C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\a8_nk.py(リポジトリの外)。接続は毎回 `sqlite3.connect("file:<keiba.db>?mode=ro", uri=True, timeout=5)` で開いて閉じた。

```sql
-- 2026 年より前の行(0 だった)と 2026-10 以降の行
SELECT count(*), min(race_date), max(race_date) FROM predictions WHERE race_date < '2026-01-01';
SELECT count(*), min(race_date), max(race_date) FROM predictions WHERE race_date >= '2026-10-01';
-- 1 か月分の日の一覧(2026-10・2026-11)
SELECT race_date, count(*) FROM predictions WHERE race_date >= :from AND race_date < :to GROUP BY race_date ORDER BY race_date;
-- 1 日分の行(probs_json は型だけ)
SELECT prediction_id, race_id, predicted_at, is_primary, model_kind,
       CASE WHEN json_valid(probs_json) THEN json_type(probs_json) END
  FROM predictions WHERE race_date = :d;
-- 1 日分のキー(値は取らない)
SELECT p.prediction_id, j.key
  FROM predictions p, json_each(CASE WHEN json_valid(p.probs_json) THEN p.probs_json ELSE '{}' END) j
 WHERE p.race_date = :d;
--   形の分け(Python): re.fullmatch(r"\d{1,2}") → 馬番の形、re.fullmatch(r"[0-9A-Za-z]{10}") → 馬の ID の形、ほか → その他
--   当日の出馬表の行: is_primary = 1 の行を (race_id, predicted_at, prediction_id) で並べ、レースごとに最初の 1 行
```

行数 0 の確かめ: 2026-10 以降の行は 2,382(0 でない)、各日の行は 48〜216。
