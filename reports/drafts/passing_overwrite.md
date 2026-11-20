# 通過順位が 1 頭だけのレースの上書きの経路と直し方(問題台帳 P174)

下書き(2026-11-20、無人の作業)。決めていない。直していない(本体の作業ツリー・DB は書いていない)。前の数え: reports/drafts/passing_empty.md(20b78acc)。

## 結論

- 11 レースとも、netkeiba の結果ページの「コーナー通過順」の列に 1 頭(京都 9R 10-17 だけ 3 頭)しか入っていない途中の形のときに取り込んだ。今の page_cache のページで列が入っている馬と、keiba.db で通過順位のある馬は、11 レースとも馬番まで同じ。入っていた馬の着順に決まりは見えない(1・6・7・9・10・12・14・15・18 着など)。
- 形は 2 つ。
  - **形1(3 レース・10-17)**: 10-17 に表から全頭を埋めた。10-18 に取り直したページが途中の形で、upsert で 17・17・13 頭が NULL になった。照合は 1 頭でも値があれば済みにする(passing_fill.py:108)ので、照合待ちからも全頭空からも外れた。
  - **形2(8 レース・10-03〜10-11)**: 一度も埋まっていない。
    - 5 レース: 全頭空のまま取り直したページが途中の形だった(取り直しは 1〜2 日後)。
    - 10-04 の 3 レース: 10-04 の一括の終わりの時点で、すでに途中の形だった。
    - どれも全頭空でなくなったので、取り直しの対象から外れた。表の補填(10-12〜)も「一部でも値があるレースは触らない」(phase60 の決め、tests/test_passing_fill.py:62)で外れた。fill_race は skip:not_missing を記録に書かない(:72-73)ので、記録に行が無い。
- 「上書きされた」は読みで確かめた。
  - keiba.db の entries.passing_order を書くのは cli.py:101(storage.insert_entry)と passing_fill.py:87(NULL の行だけ)の 2 か所(scripts・src の grep。jvdata.py:616 は keiba_jv.db に書く)。
  - 消したと書いたログの行は無い。時刻の並び、照合の記録(食い違いは全部が列の NULL)、今のページとは合う。
- **11 レースとも、取得なしで全頭を戻せる材料がある。**
  - JRA-VAN の keiba_jv.db に、着順のある 176 頭の値が全部ある。page_cache のページの表 Corner_Num から作る値と 176/176 一致。
  - 形1 の 3 レースは、passing_fill.jsonl に記録した埋めた値とも 18/18・18/18・16/16 一致。
- 途中の形のページを取り込んだのは、10-18 の取り直しが最後。10-24〜11-15 の 8 回の実行では 0。
  - 照合の記録 307 件のうち、全頭に届かないのはこの 3 件だけ。
  - DB でも、10-18 以降のレースに途中の形は 0。
- 確認期間(10-03〜11-15)の中央の着順のある馬 6,162 頭で、keiba.db と keiba_jv.db の両方に値がある 5,879 頭を比べると、食い違いは 2 頭だけ(下の 2 レースの列の値)。

## 上書きの経路

| 段 | 場所 | 動き |
|---|---|---|
| パーサー | parser.py:84-89・324 | `cell.get_text(strip=True) or None`。空の欄は None |
| 保存 | cli.py:99-101 → storage.py:189-204 | entries の全列を `excluded.<列>` で上書きする。None でも上書きし、前の値を残す決まりは無い |
| 前の取り直し | weekend_batch.py:200-216 | 全頭空か照合待ちのレースを順に処理する。refetch_fresh(:80-84)→ verify_race → 全頭空のときだけ予想の前に埋め直す |
| 照合 | passing_fill.py:105-113 | 1 頭でも値があれば verified を書く(食い違いが全部 NULL でも)。その後は to_verify(:93-102)から外れる |
| 埋め | passing_fill.py:70-90 | 全頭空でなければ何もしない |

全頭空に戻った取り直しは埋め直す(phase60 中M3)。途中の形は埋め直さない。

## 11 レースの確かめ

「いつ」は logs/weekend_batch.log の「完了」行で、全頭空の一覧から外れた回。「表」は今の page_cache のページの表から作れた馬の数。「JV」は keiba_jv.db にある馬の数。

| race_id | 日・場・R | 形 | いつ途中の形になったか | 通過のある馬 / 着順のある馬 | 表 | JV | 列の値と表・JV |
|---|---|---|---|---:|---:|---:|---|
| 202605040101 | 10-03 東京 1R | 2 | 10-03 は全頭空 → 10-04 の取り直し | 1/15 | 15 | 15 | 一致 |
| 202605040201 | 10-04 東京 1R | 2 | 10-04 の一括の終わりにすでに | 1/12 | 12 | 12 | 一致 |
| 202605040209 | 10-04 東京 9R | 2 | 同上 | 1/15 | 15 | 15 | 一致 |
| 202608040209 | 10-04 京都 9R | 2 | 同上 | 1/18 | 18 | 18 | **食い違い**: 列は 3 区切りで、表・JV(4 区切り)の後ろ 3 つと同じ |
| 202608040310 | 10-10 京都 10R | 2 | 10-11 まで全頭空 → 10-12 の取り直し | 1/15 | 15 | 15 | 一致 |
| 202605040408 | 10-11 東京 8R | 2 | 10-11 は全頭空 → 10-12 の取り直し | 1/17 | 17 | 17 | **食い違い**(同上) |
| 202605040410 | 10-11 東京 10R | 2 | 同上 | 1/16 | 16 | 16 | 一致 |
| 202608040412 | 10-11 京都 12R | 2 | 同上 | 1/16 | 16 | 16 | 一致 |
| 202604040111 | 10-17 新潟 11R | 1 | 10-17 に埋めた → 10-18 19:30 の照合で 1/18 | 1/18 | 18 | 18 | 一致(記録の値とも 18/18) |
| 202605040606 | 10-17 東京 6R | 1 | 10-17 に埋めた → 10-18 17:33 の照合で 1/18 | 1/18 | 18 | 18 | 一致(18/18) |
| 202608040609 | 10-17 京都 9R | 1 | 10-17 に埋めた → 10-18 19:30 の照合で 3/16 | 3/16 | 16 | 16 | 一致(16/16) |

- 計: 着順のある 176 頭のうち NULL は 163 頭。取消・中止の馬はいない(entries の行 = 着順のある馬)。
- 着順のある馬で数えると、「半分以上・全頭未満」のレースは 456 レースで 0。判定の線を「半分未満」にしても「全頭未満」にしても、今のデータでは同じ 11 レースになる。

## 直し方の案(並べるだけ)

| 案 | 中身 | 形1 を防ぐ | 形2 を防ぐ | 今の 11 | netkeiba の取得の増え |
|---|---|---|---|---|---|
| A 判定を広げる | passing_missing(weekend_batch.py:71-77)と all_missing(passing_fill.py:38-40)を「着順のある馬で通過順位のある馬が半分未満」(か「全頭未満」)にする。fill_race は NULL の馬だけを表で埋める | 防ぐ(全頭未満のとき。半分以上残った形は、半分未満では拾わない) | 防ぐ | 次の一括で戻る(上限なしのとき) | 上限なしなら、次の一括で +11。列がそろっていればそこで終わる。欠けたままのときは版で違う(下の注意)。開催日から 14 日の上限を passing_missing に付けると、今の 11 は対象外(D が別に要る)。今後の分は 10-18 以降 0 件なので、見込みはほぼ 0(過去の数からの見込み) |
| B 照合を全頭そろうまで済みにしない | verify_race は、着順のある全頭に列の値があるときだけ verified を書く | 防ぐ(NULL の馬を表で埋め直す処理を足すときだけ) | 効かない(記録に行が無い) | 戻らない(3 つは 14 日を過ぎ、8 つは記録に行が無い) | 途中の形のレース × 14 日の中の実行(約 4 回)。過去の 3 つなら最大 9。to_verify は最後の filled の日から 14 日を数えるので、埋め直しで filled を書くと窓が延び続ける。最初の filled の日で数える直しが要る |
| C 空の上書きを防ぐ | 前の取り直しの前に、着順のある馬の通過順位を控える。取り直しと照合の後に、NULL になった馬だけ控えの値を戻す | 防ぐ | 効かない | 戻らない | 0 |
| D 一度だけの補修(取得なし) | 163 頭を keiba_jv.db(か page_cache の表)の値で埋める | — | — | 戻る | 0(filled とは別の名前で記録に残し、照合待ちに入れないとき)。filled と書くと、形2 の 8 つが次の一括の照合で +8 になる(形1 の 3 つは照合済みで戻らない)。ページがまだ途中の形なら、今の決まりでは取り直しでまた NULL に上書きされ、埋め直されない |
| E 一度だけの補修(取り直し) | 11 レースを取り直す。列がそろっていれば列を使い、欠けていれば表で埋める | — | — | 戻る | 11。今の列がそろっているかは確認できない |
| F 照合・補修の相手を keiba_jv.db に | 後日の照合と途中の形の埋め直しを、netkeiba の取り直しでなく keiba_jv.db との突き合わせで行う | 防ぐ | 防ぐ | 戻る | 減る。今の前の取り直しは 1 回につき照合待ち 21〜68 と全頭空 2〜7。ただし JV は週次で遅れる(今の最新は 11-15)。JRA-VAN への切り替え(phase200)の範囲 |

案ごとの注意:
- **A の取得の数は、広げる場所で違う**(列が欠けたままのとき):
  - A1: all_missing そのものを広げる。verify_race(:108)も all_missing を呼ぶので、途中の形のページでは照合が None を返し、verified を書かない。その後は「取り直し → 照合なし → 表で埋め直し → 新しい filled の行」が実行ごとに続き、to_verify の窓(最後の filled の日から 14 日)も延び続ける。以後は実行ごとに +8 で止まらない(形1 の 3 つは 10-18 に照合済みなので照合待ちに戻らない)。止めるには、B の「最初の filled の日で数える」直しが A にも要る。passing_missing の 14 日の上限では、この経路は止まらない。
  - A2: 埋めの判定だけを別の関数で広げ、照合は今のまま(all_missing は全頭空のまま)にする。2 回目の一括の照合で +8 の後に「1 頭で照合済み」と書かれ、計 19 で止まる。ただし「1 頭で照合済み」の記録は残る。
  - A3: passing_missing だけを広げ、埋めは広げない。列がそろうまで、実行ごとに +11(passing_missing には日数の上限が無い)。
- **A**: phase60 の決め「一部でも値があるレースは触らない」を変える。tests/test_passing_fill.py:62 は意図して変わる(直す 1 本と、途中の形で NULL の馬だけ埋まる 1 本)。
  - 変わらない見込みのテスト(動かしてはいない): :78 は全頭 NULL の場合。tests/test_weekend_batch.py:67・70 は全頭ありと全頭空の 2 点。
  - 食い違いの 2 レースでは、列の 3 区切りの 1 頭と、表の 4 区切りの残りが混ざる。
- **B**: 単独では値が戻らない。照合の意味が変わるので、:69-78 に 1 本足す。
- **C**: 照合より前に戻すと、表の値どうしを比べる偽の一致になる。B と組で設計が要る。
  - 日曜の「全頭空に戻る → 新しいページの表で埋め直す」(中M3)が、「控えを戻す」に替わる。
  - ensure_result・track_bias_live・track_bias_fetch・backfill_hist から呼ぶ fetch_and_store_race_result は守らない。前の 3 つは当日の未確定のレースだけを取る(読みの範囲で)。backfill_hist は確かめていない。
- **D**: phase60 中M4 では「weekend_batch.lock を持つ間だけ動く」と決めているので、平日に lock を取って動かす。前後の写しを残す(archive/passing_refill_once.py の形)。
  - 決めること: 食い違いの 2 頭(列は 3 区切り)を残すか、JV・表の 4 区切りで全頭そろえるか。
  - 根拠: JV と表は 176/176 一致。照合で全頭一致した 304 レースでは値どうしの食い違いが 0。phase60 中M6 では列と表の両方がある 40,406 件のうち一致 40,403。
- **F**: 直線の 4 レース(新潟 芝1000m)は、keiba.db には値があり keiba_jv.db では空(69 頭)。今の passing_missing と同じく直線は外す。

**おすすめ(印だけ)**:
- ★ D で今の 11 を戻す。元は keiba_jv.db、2 頭も 4 区切りで全頭そろえる。記録は filled とは別の名前にして照合待ちに入れない(取得 0)。JV との 176/176 の一致を照合の代わりにする。
- ★ A で今後の 2 つの形を防ぐ。版は A1 + B の「最初の filled の日で数える」直し。線は全頭未満、passing_missing の上限は開催日から 14 日、NULL の馬だけを表で埋める。照合は、全頭そろったときだけ verified を書く。
  - A2 は短いが、「1 頭で照合済み」の記録が残る。
- F は JRA-VAN への切り替えのときに検討する。
- 案 A・B・E・F は netkeiba の取得量を変えるので、外部サイトへのアクセス方針に触る設計として reviewer が必須(CLAUDE.md)。D は取得 0 で、DB の構造も変えない。

## どの記録・固定に効くか

- 固定のファイル: どの案も cli.py・storage.py・parser.py(T3・K1(勘 H106)・v3 の固定)を変えない。
  - 変えるのは scripts/weekend_batch.py・scripts/passing_fill.py・tests/test_passing_fill.py で、どれも固定の一覧に無い。
  - weekend_batch の check_freeze(凍結 main)は src・config・回帰の記録だけを見るので当たらない。
  - F は keiba_jv.db を読むだけ(DB の構造は変えない)。
- DB の入力が変わる: 11 レース・163 頭(D で 2 頭を置き換えると 165)。2026-10 の中央なので、取り置きの外。phase60 7章の枠で:
  - 予想1 の一括(凍結 main、features の pace_style)と予想2 の影(model_v2): 直した後の予想から、この 11 レースに出た馬の展開の入力が変わる。記録済みの予想は変わらない。
  - H003・H009b: phase60 では、事前登録に「表から作った値」と書く決め。
  - 表示(4角の図・jra_live)は表示だけ。
- passing_order を読むコード(scripts・src の grep 52 本、archive を除く)のうち、固定の一覧に載るのは 17 本。それぞれが keiba.db の 2026-10 の行を読むかは確かめていない。
  - src: features.py・pace.py・model_v2.py(凍結 main・T3・v3・K1)、hana.py・replay.py(K1)、backtest.py(T3)、nar.py・nar_model.py(地方側)、parser.py・storage.py(書き手)
  - scripts: h009_escape_pressure.py(H009b)、horse_aptitude.py・market_lore_check.py(H003・H009b)、hist_recheck.py・jockey_lore.py(K1・phase78 段 B・v3)、undervalued_factors.py(K1・v3)、graded_trends.py(phase95)
- T3 の試行の日(10-10・10-11)の 4 レース(202608040310・202605040408・202605040410・202608040412)が入る。
  - phase60 中M1 の「10/10〜12 の予想の入力は変えない」は、記録済みの予想のこと。
  - 10/12 の夜に 44 レースを埋めたのと同じ扱いでよいかは、確認が要る。
- 予想3(人気との差のモデル、11/21 から表示。yosou3_features.py)と、予想1 を直した別の版(phase314、11/28・29 の試運転)も passing_order を読む。入れる日を試運転と重ねないかは、確認が要る。

## 次に起きうること

11-21(土)の一括で、照合待ち 68 と全頭空 4 を取り直す(今の決まりのまま約 72 ページ)。途中の形のページに当たれば、形1 がまた起きうる。ただし埋めた値は記録に残り、JV の値もあるので後から戻せる。急ぎではない。

11-15 の全頭空の 4 レース(全頭空のレース、台帳 P122。202603030410・202605050407・202605050408・202608050401)も、keiba_jv.db には着順のある 51 頭が全部ある(race_id で確かめた)。11-21 の取り直しで埋まらなかったときは、D と同じ手順で取得 0 で埋められる。

## 決めてほしいこと

1. どの案にするか(★ D + A)。
2. D の元(★ keiba_jv.db)と、食い違いの 2 頭の扱い(★ 全頭そろえる)。
3. 取得が増える案を選ぶときの外部アクセスの方針。
   - A: 次の一括で 11。列が欠けたままのとき、A1 だけなら実行ごとに +8 が続く。A1 + B なら窓の 14 日で止まる。A2 は計 19。
   - passing_missing に開催日から 14 日の上限を付ければ、今の 11 の分は 0(D で戻す)。
   - B は最大 9、E は 11。
4. 入れる日(予想3 の始まり 11/21、phase314 の試運転 11/28・29 との重なり)。

## 使ったもの

- 道具(リポジトリの外): C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\po_tools\po_read.py 〜 po_read7.py
  - 接続は毎回 `sqlite3.connect("file:<db>?mode=ro", uri=True, timeout=5)` で開いて閉じた。keiba_jv.db は同じ接続に `attach 'file:<keiba_jv.db>?mode=ro'` で読んだ。1 回の実行は 1 秒未満(12:48〜13:03)。
- 値の扱い: po_read2・3・5・6 は、通過順位の値をメモリの中で比べた。出力は一致の数・区切りの数・空かどうかだけ。課題の「空かどうかだけ」より一歩踏み込んでいる。この文書に値は書いていない。着順は「通過順位のある馬の着順」だけを読んだ。
- ログ: logs/passing_fill.jsonl(941 行。filled 581・skip 53・verified 307)、logs/weekend_batch.log の「実行の開始」行と「完了」行(18 行)。

```sql
-- keiba.db: 11 レースの馬ごと(値は読まず NULL かだけ)
SELECT horse_number, finish_position, passing_order IS NOT NULL,
       passing_order IS NOT NULL AND trim(passing_order) = '' FROM entries WHERE race_id = ? ORDER BY horse_number;
-- page_cache のページ(PassageRate の欄が空かどうかと、表 Corner_Num から作れる馬の数を Python で数えた)
SELECT status, length(content) FROM page_cache WHERE cache_key = 'https://race.netkeiba.com/race/result.html?race_id=' || ?;
SELECT content FROM page_cache WHERE cache_key = ?;
-- 確認期間の全レースの分け(着順のある馬で数えた)
SELECT r.race_id, r.date, r.surface, r.distance_m, r.track_code,
       sum(e.finish_position IS NOT NULL), sum(e.finish_position IS NOT NULL AND e.passing_order IS NOT NULL),
       count(e.race_id), sum(e.passing_order IS NOT NULL)
  FROM races r LEFT JOIN entries e ON e.race_id = r.race_id
 WHERE r.date >= '2026-10-03' AND r.date <= '2026-11-20' GROUP BY r.race_id;   -- 中央 = race_id[4:6] が 01〜10
-- keiba.db と keiba_jv.db の突き合わせ(件数だけ)
SELECT count(*), sum(k.passing_order = j.passing_order), sum(k.passing_order <> j.passing_order),
       sum(k.passing_order IS NULL AND j.passing_order IS NOT NULL), sum(k.passing_order IS NOT NULL AND j.passing_order IS NULL)
  FROM entries k JOIN races r ON r.race_id = k.race_id
  LEFT JOIN jv.entries j ON j.race_id = k.race_id AND j.horse_number = k.horse_number
 WHERE r.date >= '2026-10-03' AND r.date <= '2026-11-15' AND k.finish_position IS NOT NULL
   AND substr(k.race_id, 5, 2) IN ('01','02','03','04','05','06','07','08','09','10');
--   → 6,162 頭: 一致 5,877・食い違い 2(2 レース)・keiba だけ NULL 214(15 レース = この 11 + 11-15 の全頭空 4。race_id で確かめた)・JV だけ NULL 69(直線 4 レース)・JV の行なし 0
```

行数 0 の確かめ: keiba.db の中央は 456 レース(10-03〜11-15)、着順のある馬は 6,162 頭。keiba_jv.db の 2026-10 の entries は 3,853 行、races の最新の日は 2026-11-15。

## 11/20 夕の Fable の全体レビューの直し(`reports/drafts/fable_review_1120.md` の D2)

- 案 D は「取得 0・DB の構造は変えない」でも、事前登録した前向きの記録 H009b(`scripts/h009_escape_pressure.py:281-283`、`scripts/h009b_forward.py:72・187`)と H003(`scripts/market_lore_check.py:98・140-148`)の入力を替え、評価に入るレースの数も動きうる。どちらの守り(`scripts/forward_guard.py`)も DB の中身は見ないので跡が残らない。→ CLAUDE.md の「事前登録に触る設計」として reviewer に通す。入れる前に `reports/confirm/data_notes.md` に 1 行・oos_ledger に「データの補修」の行(80 行と同じ形)。
- 上の「事前登録に『表から作った値』と書く決め」は phase60 77 行の予定の写しで、登録の文(prereg 13・22 行)は「判定は確定日以降の最初の実行の時点の DB」「通過順位の無い走は入れない」。JRA-VAN を元にしても登録の定義は破らないが、phase60 の予定と台帳 80 行の注記の約束とはぶつかる。
- 食い違いの 2 頭を 4 区切りにそろえると、最初の値(逃げの判定)が替わる。値の置き換えとして別に注記する。