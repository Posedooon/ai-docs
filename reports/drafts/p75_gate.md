# 上がり好走のワイドの規則(問題台帳 P75)の合流の前の確かめ

2026-11-20 12:46 に始め、12:55 に照合を終えた。読んだのは DB だけで、本体の作業ツリーには書いていない(終わった後の `git status` は clean)。
比べた物は 2 つ。旧は本体(ブランチ code)の `scripts/site_fade.py` にある up_good・l3f_rank_map と、code の `scripts/plan_up_wide.py` にある前走を選ぶ関数・札の馬番の関数。新は枝 `wip/1120-p75-up-wide-rules` の `scripts/up_wide_rule.py` と、枝の `plan_up_wide.py` の同じ 2 つの関数。

## 結論

- **照らせた範囲では、旧と新の答えは全部同じだった。** 期間は中央の 15 開催日(2026-10-03〜11-15。11-16 は開催なし)で、456 レース・6,190 頭を対象にした。前走、上がりの順位の表、馬ごとの札、レースごとの札の馬番、着順の帯のどれも食い違いは 0 件。
- **ただし実データで照らせたのは 1,496 頭(24%)だけ。** 取り置き(中央 2026-01〜09)を読まないため、前走を 2026-10-01 以降の走に絞った。残りの 4,694 頭は窓に前走が無く、照らしていない。
  - この 4,694 頭には、前走が取り置きの中の馬、初出走の馬、前走が 2025 年以前の馬がまざる。内訳は取り置きを読まないと分けられない。
  - 窓が効いた証拠: 10-03・10-04 は前走の見つかった馬が 0 頭だった。取り置きの行が見えていれば、ここは 0 にならない。
- 照らした 1,496 頭の内訳は次のとおりで、旧と新で同じだった。
  - 札あり(前走 3着内で上がり 3 位以内): 205 頭
  - 前走 3着内だが上がり 4 位以下: 163 頭
  - 前走 4着以下など(札の判定の外): 1,128 頭
- 補いの確かめ(実データではない): 関数の文の形を ast で比べた。比べる前に 2 つだけ外した。
  - 外した物: 参照の書き方(`p109.X` → `X`)と docstring
  - 規則の 5 つ(着順の帯・上がりの順位・札の判定・順位の表・上がりの順位の上限 = 3)は同じだった
  - `plan_up_wide.py` の関数と定数も、site_fade → up_wide_rule の付け替えのほかに違いは無かった
  - これは照らせなかった 4,694 頭にも同じ答えが出る根拠になる。ただし実データでの確認ではない
- 比べ方が違いを拾えるかも確かめた。新の上限(UP_TOP)を 3 から 2 に変えると 48 頭で食い違いが出た。3 に戻すと 0 件。
- **合流を止める材料は見つからなかった。** 設計書の合流の日の手順 2(過去の開催日でレースを選ぶ関数の結果を両版で比べる)は、まだ残っている(下の「確かめていない物」)。

## 開催日ごとの頭数

| 日 | レース | 対象の頭数 | 前走が窓の中 | 順位が引けた | 旧で札あり | 旧で札なし(3着内・上がり4位以下) | 前走4着以下など | 食い違い |
|---|---|---|---|---|---|---|---|---|
| 10-03 | 24 | 349 | 0 | 0 | 0 | 0 | 0 | 0 |
| 10-04 | 24 | 362 | 0 | 0 | 0 | 0 | 0 | 0 |
| 10-10 | 24 | 315 | 9 | 9 | 0 | 0 | 9 | 0 |
| 10-11 | 24 | 344 | 6 | 6 | 0 | 0 | 6 | 0 |
| 10-12 | 24 | 321 | 6 | 6 | 0 | 0 | 6 | 0 |
| 10-17 | 36 | 472 | 33 | 33 | 1 | 2 | 30 | 0 |
| 10-18 | 36 | 450 | 55 | 55 | 3 | 5 | 47 | 0 |
| 10-24 | 36 | 468 | 122 | 122 | 16 | 11 | 95 | 0 |
| 10-25 | 36 | 467 | 145 | 145 | 16 | 13 | 116 | 0 |
| 10-31 | 24 | 305 | 124 | 124 | 29 | 12 | 83 | 0 |
| 11-01 | 24 | 318 | 135 | 135 | 17 | 13 | 105 | 0 |
| 11-07 | 36 | 501 | 196 | 196 | 25 | 36 | 135 | 0 |
| 11-08 | 36 | 497 | 171 | 171 | 31 | 25 | 115 | 0 |
| 11-14 | 36 | 516 | 258 | 258 | 36 | 27 | 195 | 0 |
| 11-15 | 36 | 505 | 236 | 236 | 31 | 19 | 186 | 0 |
| 計 | 456 | 6,190 | 1,496 | 1,496 | 205 | 163 | 1,128 | 0 |

- 馬 ID が空の行は 0。1 日の中で同じ馬が 2 回出る行も無かった(対象の頭数 = entries の行数)。
- 10 月の前半は、窓の中に前走のある馬がほとんどいない。11-14・11-15 では約半分(50.0%・46.7%)。

## 比べた物と結果

| # | 比べた物 | 量 | 食い違い |
|---|---|---|---|
| 1 | 前走(race_id・着順)。code 版と枝版の prev_runs をそのまま呼んだ | 1,496 頭 | 0 |
| 2 | 上がりの順位の表(l3f_rank_map の返り値の辞書まるごと) | 前走のレースのべ 921、順位のべ 12,782(開催日ごとに数えて足した数。同じレースが別の日の馬の前走として重なる) | 0 |
| 3 | 馬ごとの札の判定(True / False / None) | 1,496 頭 | 0 |
| 4 | レースごとの札の馬番(code 版と枝版の up_numbers) | 456 レース(札のあるレース 136、札 205 頭) | 0 |
| 5 | 着順の帯(fin_band) | 前走の行に見えた着順 18 種(全部整数)+ 境目の作り物 19 個(0・負・文字・小数・空・None など) | 0 |

- 旧の札あり 205 頭と、レースごとの札の馬番 205 頭は同じ数。
- 新の部品は `git show` で取り出し、ハッシュが枝の物と同じことを確かめた。site_fade・phase109(上がりの研究の道具)は本体の物を使い、ハッシュが code と同じことを確かめた。
- 読み込んだファイルの場所も出力で確かめた。旧は `C:\Users\kudou\競馬AI\scripts\site_fade.py`、新は作業場所の `p75_gate\up_wide_rule.py`。本体には `scripts\up_wide_rule.py` が無いことも確かめた(取り違えの罠を避けるため)。
- DB は絶対パスで開いた(keiba.db → keiba_hist.db の順。plan_up_wide の DBS と同じ)。読めなければ 0 件どうしで「一致」になる罠は、上の頭数が 0 でないことで避けた。
- 枝を切った 008fbfd8 の後、code の site_fade・phase109・plan_up_wide・そのテストに変化は無い。

## 確かめていない物

1. **窓に前走の無い 4,694 頭。** 前走が取り置きの中の馬・初出走の馬・前走が 2025 年以前の馬がまざり、内訳は取り置きを読まないと分けられない。照らすには、取り置きの行(前走の着順と上がり)をこの照合のためだけに読む必要がある。読んでよいかはユーザーの決め。読まずに広げる道もある。11/21 以降の開催日を足していけば、窓の中に前走のある馬が増える。
2. **実データで通っていない分かれ道。** 次の 3 つは、作り物の値と関数の文の形の一致だけが根拠。
   - 「同じレースが 2 つの DB にあれば先の DB」: keiba_hist.db は 2023-09-30 までなので窓の中に行が無い(枝のテストの作り物で見ている)
   - 上がりの順位が引けない馬: 前走のある 1,496 頭はみな順位が引けた(0 頭)
   - 数にできない着順: 前走の行の着順は整数 18 種だけだった(境目の作り物 19 個では同じ答え)
3. **馬の出どころ。** 今回は entries(race_id・horse_id・馬番だけ)から馬を取った。本番の係は予想の表(predictions)と meta から馬を取る。次の物は実データで比べていない。ただし、どれも枝で書き換わっていないことは ast で確かめた。
   - ◎(朝の予想の本命)の読み方
   - 取消の除き方
   - 名前から馬番への照合
   - レースを選ぶ関数(select_races)
4. **設計書の合流の日の手順 2。** 「過去の開催日で select_races の結果を両版で比べる」はまだ残っている。logs/jra_live のレース一覧は 11 日分ある(races_2026-10-12〜11-15)。meta は 2026 年の物が 326 ファイルあるが、どの開催日の分かは確かめていない。
   - select_races は plan_up_wide を import して呼ぶ。そうすると ipat_auto も一緒に読み込まれる。今回は「ipat の入口を動かさない」に従い、この形にしなかった。
5. **画面の札の経路は範囲の外。** 画面の札(site_fade.central)は graded_trends の前走を使う。係の前走の選び方(prev_runs)と同じかは比べていない。旧の買い目は prev_runs + site_fade.up_good だったので、今回の比べ方で旧の買い目の規則は覆っている。

## ユーザーに聞くこと

- 窓に前走の無い 4,694 頭を照らすために、取り置きの行(前走の着順・上がり)をこの照合のためだけに読んでよいか。読まないなら、今回の 1,496 頭と関数の文の形の一致で合流の判断に足りるか。

## 道具と出力(作業場所の中だけ)

- 照合の道具: `C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\p75_gate_tools\compare_p75.py`
- 関数の文の形の比べ: `C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\p75_gate_tools\ast_same.py`
- 結果の JSON: `C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\p75_gate_tools\result.json`
- 取り出した物: `C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\p75_gate\` の中の 3 つ。up_wide_rule.py(blob 78b75593)、plan_up_wide_code.py(cb42c6ed)、plan_up_wide_branch.py(320731ac)。
- 動かし方: `uv run python -B <道具>`(本体の scripts に __pycache__ を書かないため -B)。plan_up_wide は import していない。prev_runs・up_numbers の 2 関数だけを ast で抜き出して動かした。

## 使ったクエリ

接続は `file:<絶対パス>?mode=ro`。接続ごとに次の一時の view を作り、窓の外(取り置き)の行を見えなくした(一時の view は DB のファイルに書かない)。

```sql
CREATE TEMP VIEW races AS SELECT * FROM main.races WHERE date >= '2026-10-01';
CREATE TEMP VIEW entries AS SELECT * FROM main.entries
  WHERE race_id IN (SELECT race_id FROM main.races WHERE date >= '2026-10-01');
SELECT min(date) FROM races;  -- 2026-10-01 以上であることを assert
```

開催日と対象の馬(当日のレースは結果の列を読まない)。

```sql
SELECT DISTINCT date FROM main.races WHERE date BETWEEN '2026-10-03' AND '2026-11-16' ORDER BY date;
SELECT e.race_id, e.horse_id, e.horse_number FROM main.entries e JOIN main.races r ON r.race_id = e.race_id
  WHERE r.date = ? ORDER BY e.race_id, e.horse_number;
```

前走(code 版・枝版の prev_runs の中の文。上の view を通る)。

```sql
select e.horse_id, r.date, e.race_id, e.finish_position from entries e join races r on r.race_id = e.race_id
  where e.horse_id in (...) and r.date < ? and e.finish_position is not null;
```

上がりの順位(site_fade.l3f_rank_map と up_wide_rule.l3f_rank_map の中の文。前走のレースだけ)。

```sql
SELECT race_id, horse_id, finish_position, final_3f FROM entries WHERE race_id IN (...);
```

着順の値の種類(前走の文と同じ条件)。

```sql
SELECT DISTINCT typeof(e.finish_position), e.finish_position FROM entries e JOIN races r ON r.race_id = e.race_id
  WHERE e.horse_id IN (...) AND r.date < ? AND e.finish_position IS NOT NULL;
```

下ごしらえで読んだ物(件数だけ)。

```sql
pragma table_info(races); pragma table_info(entries); pragma table_info(predictions);
select min(date), max(date) from races;   -- keiba.db 2023-10-01〜2026-11-15、keiba_hist.db 2020-01-05〜2023-09-30
select r.date, count(distinct r.race_id), count(e.horse_id), group_concat(distinct r.track_code)
  from races r left join entries e on e.race_id = r.race_id where r.date between '2026-10-01' and '2026-11-16' group by r.date;
select race_date, count(distinct race_id), sum(is_primary=1), sum(model_kind='v2')
  from predictions where race_date between '2026-10-01' and '2026-11-16' group by race_date;
```
