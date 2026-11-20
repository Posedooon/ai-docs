# 初ブリンカーの札(C-2)の合流の前の門 — 数えた結果(2026-11-20 12:51〜12:56)

## 結論

- 「発走除外」は **両方の DB とも 0 行**(2026-01〜09 を除いた範囲)。「除外」を含む別の表記も、数字のコードも、知らない値も無い。
- 札が替わりうる馬(影響の上限)も **0 頭**(同じ範囲)。
- 窓の外では、下書き 2 章 3 の通す線の「0 件で、別の表記も無い」に当たる。**窓(2026-01〜09)の中は確認できない**。本番の判定(site_blinker.history)は `date < 今日` だけで読むので、窓の中の行も使う。そこは今走る馬にいちばん近い期間。
- 別の穴を 1 つ見つけた: 過去の DB の runs には地方・海外の走が 240,181 行混じり、site_blinker.py はそれを区分で絞らずに「中央の前の走」に数える(5 章 1)。今回の直しの外。

## 1. 開く前の確かめ

| 確かめた物 | 結果 |
|---|---|
| keiba_jv.db の更新時刻 | 2026-11-16 21:00:18.387(読み終わりの 12:56 も同じ) |
| 週次の更新のログ `logs/jvrace/race_weekly_task.log` の終わり | 2026-11-16 21:00 の phase200_task が ok で終わり、記録 `difn_20261116210018.json`。DB の時刻と一致 |
| keiba_jv_hist.db の更新時刻 | 2026-10-31 20:43:20.500(読み終わりも同じ)。-wal は 0 バイト |
| 動いている python(12:50・12:56) | site_server・live_launcher・notify の見張り・調教の試行の常駐と、別の担当の pytest だけ。JV の取得・jvhist の読み込み(jvrace・jvhist・phase200)は無し |
| 時刻 | 金曜 12:50。週次(月 21:00)・開催日の朝(07:50〜08:50)の外 |

- keiba_jv_hist.db は WAL のため、mode=ro で読んでも `-shm` の時刻が 12:51:33 に動いた。本体の DB の中身と -wal は変わっていない。

## 2. 表の形

| 表 | 日付が YYYY-MM-DD でない行 | 2026-01〜09 を除いた行数 | その範囲の最初と最後 |
|---|---|---|---|
| keiba_jv.db entries_jv | 0 | 292,250 | 2020-01-05〜2026-11-15 |
| keiba_jv_hist.db runs | 0 | 636,042 | 2012-01-01〜2019-12-31 |
| keiba_jv.db runs_ext(地方・海外の走) | 0 | 166,981 | 2020-01-01〜2026-11-11 |

- 日付の形の確かめだけは、窓の条件を付けずに全行の date の列を見た(窓を文字の比べで外すため、形を先に確かめる必要があった)。ほかの列と値は窓の外だけ。
- entries_jv の holdout の旗は、除いた範囲では全行 0(292,250 行)。
- 着用(blinker)の列は両方とも整数の 0/1 だけ(entries_jv 0 が 258,631・1 が 33,619、runs 0 が 605,489・1 が 30,553)。site_blinker.py の `int(b or 0)` と食い違う値は無い。
- 区分と場の番号(race_id の 5〜6 桁目、01〜10 = 中央)で分けると:
  - entries_jv は全行が区分 7(確定)・中央の場(292,250 行・38,024 頭)。
  - runs は中央(区分 7・場 01〜10)が 395,861 行・43,869 頭、地方(区分 A)が 239,266 行・37,279 頭、海外(区分 B)が 915 行・208 頭。区分の意味は `scripts/jvhist/records.py` 13 行・`scripts/jvhist/rules.py` 24 行(LOCAL_KINDS = A・B)・`src/keiba_ai/jvdata.py` 20 行(EXT_KINDS)。

## 3. 異常区分の値の種類(2026-01〜09 を除く)

### keiba_jv.db entries_jv(2020-01-05〜2026-11-15、全行が中央)

| 値 | 型 | 行 | 頭数 |
|---|---|---|---|
| (空 = 異常なし) | null | 289,876 | 37,922 |
| 中止 | text | 1,335 | 1,271 |
| 競走除外 | text | 576 | 564 |
| 取消 | text | 454 | 451 |
| 降着 | text | 8 | 8 |
| 失格 | text | 1 | 1 |
| **発走除外** | — | **0** | **0** |

### keiba_jv_hist.db runs(2012-01-01〜2019-12-31)

| 値 | 中央(区分 7) 行 / 頭数 | 地方(区分 A) 行 / 頭数 | 海外(区分 B) 行 / 頭数 | 合計の行 |
|---|---|---|---|---|
| (空 = 異常なし) | 392,532 / 43,722 | 236,391 / 37,041 | 898 / 205 | 629,821 |
| 中止 | 1,911 / 1,787 | 659 / 656 | 2 / 2 | 2,572 |
| 取消 | 656 / 649 | 1,439 / 1,396 | 14 / 5 | 2,109 |
| 競走除外 | 723 / 711 | 766 / 750 | 1 / 1 | 1,490 |
| 降着 | 30 / 30 | 6 / 6 | — | 36 |
| 失格 | 8 / 8 | 5 / 5 | — | 13 |
| 再騎乗 | 1 / 1 | — | — | 1 |
| **発走除外** | **0** | **0** | **0** | **0** |

- 値の一致はコードで決めた(`== "発走除外"` が真の行は 0)。値ごとに 16 進は 1 通りだけで、空白や空文字の混じり、数字のコード、対応表の 7 つ以外の値はどちらにも無い。型は text と null だけ。
- `LIKE '%除外%'` に当たるのは両方とも「競走除外」だけ。
- 値ごとの行の合計は表の行数と一致する(entries_jv 292,250・runs 636,042)。
- 頭数の列は値ごとの別の頭の数(同じ馬が複数の値に出れば重ねて数える)。

## 4. 影響の上限(2026-01〜09 を除いた範囲での数)

| 数え方 | 頭数 |
|---|---|
| 下書きの式(発走除外の行で着用なし)entries_jv / runs / 両方の和集合 | 0 / 0 / 0 |
| 札が実際に替わりうる馬(発走除外の行があり、着用 1 の行が無く、全行が取消・発走除外・競走除外の中。両方の DB の行を馬ごとに合わせ、site_blinker.classify と同じ順で前後の定義を比べた) | 0 |
| 逆の向き(替わって札が増える側) | 0 |

- 発走除外の行を持つ馬が 0 頭なので、地方・海外の走(runs_ext)で外す段まで行かない(runs_ext は引いていない)。
- 窓を外した数なので厳密な上限ではない: 2026-01〜09 の中の発走除外は入っていない。

### 案(決めるのはユーザー)

- **案 a(おすすめ)**: 窓の中は数えずに、予定どおり 11/24 以降に合流する。窓の外では札は 1 頭も替わらないので、直しは「3 つにそろえる守り」として入る(jvdata.entry_row・jvhist/rules.py・retro_common.py は 3 つとも走に数えない)。窓の中にもし発走除外があっても、向きは札が減る側だけ。台帳 6 章の文案の【結果】は「発走除外 0 件(entries_jv 2020-01-05〜2026-11-15・runs 2012〜2019、2026-01〜09 を除く。窓の中は数えていない)・影響の上限 0 頭(同じ範囲)」で埋められる。
- 案 b: 合流の前に、窓の中の異常区分の **値の種類と件数だけ** を数える許可を取ってから合流する(取り置きの行に触るので、ユーザーの明示の許可が要る)。
- 案 c: 合流しない。札は今と変わらないが、定義の書き方がほかの 3 か所と揃わないまま残る。

## 5. 気づいた物

1. **別の穴の候補(今回の直しの外)**: `scripts/site_blinker.py` の history(113〜117 行)は keiba_jv_hist.db の runs を区分で絞らずに読み、地方(A)・海外(B)の 240,181 行も「中央の前の走」として足す。地方・海外の走がある馬を外す手がかり(has_ext)は keiba_jv.db の runs_ext(2020-01-01〜)からしか取らない。設計書 11 行は「地方か海外の走がある → 出さない」なので、2012〜2019 にだけ地方・海外の走がある馬は、設計では「確かめられない」のはずが「初ブリンカー」になりうる(向きは札が増える側)。今走っている馬で当たる頭数は確認できない(数えるなら、keiba_jv_hist.db runs の区分 A・B の horse_id と、entries_jv の 2026-10-01 以降の horse_id の重なりから runs_ext の馬を除く、が 1 本の問い合わせで出せる。今回は担当の外なので数えていない)。地方・海外の行の着用の値も分けて見ていない。問題台帳に足すかはユーザーの決め。
2. 下書き 1 章の「両方の DB とも同じ表(`src/keiba_ai/jvdata.py` の ABNORMAL)から書かれる」は少し違う。keiba_jv.db は `src/keiba_ai/jvdata.py` 30 行の ABNORMAL、keiba_jv_hist.db は `scripts/jvhist/records.py` 20 行の ABNORMAL(こちらは "0" → 空を持つ)。字面は 7 つとも同じ。
3. 2 つの読み込み口(`jvdata._load_se`・`scripts/jvhist/load.py`)に、異常区分を条件に行を落とす所は grep と読んだ範囲では見当たらない(読んだ範囲で落とすのは、jvdata がデータ区分 "0"・"9"・前日の区分・馬番なし、jvhist が日付の範囲と新しさの比べ。put_se の本体と parse_se は読んでいない)。なぜ中央の SE にコード 2 が無いのかは確認できない(週次の更新の 11/09〜15 の照合でも、珍しい値は取消 1・競走除外 1 だけ)。
4. 別の穴の候補(どちらの定義でも同じ): entries_jv の最後の日より後の開催日は、朝の写し(`blinker_today.py` の parse_raw。horse_id・名前・着用・区分だけで異常区分を持たない)の馬を全部「走」に足す(site_blinker.py 135〜140 行)。その日に取消・除外になった馬も走に数える。向きは札が増える側。頻度は確認できない(写しと判定のファイルは札の記録なので読んでいない)。
5. 初ブリンカーの調べ(phase35)の「単勝オッズのある走」と同じになるかは今回も確認できない(keiba.db の着順・オッズは読まない決まり)。

## 6. 使った問い合わせ

道具は次の 3 本(結果は同じフォルダの `c2_gate_schema.json`・`c2_gate_count.json`・`c2_gate_kind.json`)。
- `C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\c2_gate_schema.py`
- `C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\c2_gate_count.py`
- `C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\c2_gate_kind.py`

接続は `file:<絶対パス>?mode=ro`・timeout 5・問い合わせごとに閉じる。窓の条件 W = `NOT (date >= '2026-01-01' AND date < '2026-10-01')`。

```sql
PRAGMA table_info(entries_jv);  -- runs_ext・runs も同じ
-- 日付の形だけは全行(W なし)の date の列
SELECT count(*) FROM <表> WHERE date IS NULL OR date NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]';
-- ここから下はすべて W つき
SELECT count(*) FROM <表> WHERE W;
SELECT min(date), max(date) FROM <表> WHERE W;
SELECT abnormal, typeof(abnormal), hex(abnormal), count(*), count(DISTINCT horse_id)
  FROM <entries_jv|runs> WHERE W GROUP BY abnormal, typeof(abnormal), hex(abnormal);
SELECT typeof(blinker), blinker, count(*) FROM <entries_jv|runs> WHERE W GROUP BY 1, 2;
SELECT abnormal, count(*) FROM <entries_jv|runs> WHERE W AND abnormal LIKE '%除外%' GROUP BY abnormal;
SELECT holdout, count(*) FROM entries_jv WHERE W GROUP BY holdout;
SELECT kind, substr(race_id, 5, 2) BETWEEN '01' AND '10', abnormal, count(*), count(DISTINCT horse_id)
  FROM <entries_jv|runs> WHERE W GROUP BY 1, 2, 3;
SELECT kind, substr(race_id, 5, 2) BETWEEN '01' AND '10', count(*), count(DISTINCT horse_id)
  FROM <entries_jv|runs> WHERE W GROUP BY 1, 2;
-- 下書きの式
SELECT DISTINCT horse_id FROM <entries_jv|runs> WHERE W AND abnormal = '発走除外' AND coalesce(blinker, 0) = 0;
-- 札が替わりうる馬: 発走除外の馬の集合 S を両方から取り、S の馬の行を両方から読んで Python で classify と同じ判定
SELECT DISTINCT horse_id FROM <entries_jv|runs> WHERE W AND abnormal = '発走除外';
SELECT horse_id, date, blinker, abnormal FROM <entries_jv|runs> WHERE W AND horse_id IN (<S を 500 ずつ>);  -- S が空なので呼んでいない
SELECT DISTINCT horse_id FROM runs_ext WHERE W AND horse_id IN (<替わる馬>);  -- 替わる馬が 0 頭なので呼んでいない
```

- 読んだ列は horse_id・date・kind・race_id(場の番号の 2 桁)・blinker・abnormal と entries_jv の holdout の旗だけ。着順・タイム・オッズは読んでいない。2026-01〜09 の行は、日付の形の確かめで date の列を見た以外は読んでいない。
- 本体の作業ツリーには何も書いていない(終わりの `git status --porcelain` は空、ブランチは code のまま)。
