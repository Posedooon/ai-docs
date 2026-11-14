# phase242 の表の道具 設計 v1.0(2026-11-14)

## 1. 目的

- 直前の急落に乗る自動投票(phase242)の台帳 6 章の開始の行は「決めの行の選んだ点が券種ごとに結果つき 20 点・50 点に届いたら表、検定なし。表の道具は 20 点に届く前に作る」。11/14 の 1 日目の選んだ点は馬単 5・単勝 1(同じペースなら馬単は 4 日目の 11/22 ごろに 20)。その道具を作り、20 点に届く前に固定する。

## 2. 決め

- 新しいファイル `scripts/late_drop_table.py`(読むだけ。送り手 late_drop.py と ipat_* を import しない・呼ばない)。コマンドは `report` だけ。
- 元: `data/late_drop/decisions_<日>.jsonl`(日 ≥ 2026-11-14)の kind = decision の行。レースごとに最後の行の `types[券種].chosen`(TANSYO・UMAREN・UMATAN)。送った点(send)は単勝の表に別の行で添える(look は増やさない)。dry・本番・送らないの別は問わない。
- 結果: keiba.db(読み取り専用)の payouts に行があるレースだけを「結果つき」に数える。払戻は payouts の組(単勝 = 馬番、馬連 = 小さい順「a-b」、馬単 = 着順の順「a-b」)。点に取消・除外の馬(entries の着順も確定の単勝も無い)がいれば返還として数えない。競走中止は外れ。
- look: 券種ごとに、結果つきの選んだ点が 20・50 に届いたとき、その券種の表を 1 回だけ作る(`data/late_drop/table_runs.jsonl` に 1 行、表は `reports/phase242_logs/table_<券種>_<look>.json`)。届かなければ券種ごとの点の数だけを返し、何も書かない。
- 表(券種ごと、100 円 1 点): 点の数・的中の数・払戻の計・回収率・一番大きい 1 本・それを除いた回収率。検定はしない。note「20〜50 点は高配当 1 本で見え方が大きく変わる」。
- 購入の守りのテスト(test_ipat_buy)の「late_drop の名前を書けるのは late_drop.py だけ」に `late_drop_table.py` を足す。同じテストで「late_drop_table.py は late_drop を import しない」を確かめる(ipat_buy・ipat_auto の名前は今の一覧のまま書けない)。呼べるファイルは増えない。

## 3. 台帳

- 実装のコミットの後、20 点に届く前に、台帳 6 章に「表の道具の固定」の 1 行(late_drop_table.py の sha256・looks 20・50・数え方)。届いた後は道具を変えない。送り手のファイル・設定は変えない(開始の行の sha はそのまま)。

## 4. 手順

1. 道具とテスト → 関係のテスト(test_late_drop_table・test_ipat_buy・test_phase212_repo・test_late_drop)→ 全体のテストと pin_guard。
2. 11/14 の実データで `report` を動かし、届いていない(何も書かない)ことと、点の数が `late_drop.py counts` と同じことを見る(結果の中身は見ない)。
3. 台帳 6 章に 1 行 → コミット。STATUS 1 章の `late_drop.py counts` の行に「開催日の後に `late_drop_table.py report`、届いたら表をユーザーに見せる」を足す。

## 5. テスト(5 本。新しい 4 本は `tests/test_late_drop_table.py`、1 本は test_ipat_buy に 1 行)

1. 結果つきの選んだ点が 19 の券種は表を作らず何も書かない(look の門を外すと落ちる)。
2. 20 で表を作った後、もう一度呼んでも作らない(1 回の記録を外すと落ちる)。
3. 取消の馬を含む点は数えない(返還の扱いを外すと落ちる)。
4. 馬単は着順の順、馬連は小さい順の組で払戻を引く(取り違えると落ちる)。
5. test_ipat_buy: late_drop_table.py が late_drop を import すると落ちる。

## 6. リスク

- 20〜50 点は少なく、高配当 1 本で回収率が大きく動く(一番大きい 1 本を除いた値を並べる)。
- 結果の取り込みが遅れたレースは「結果つき」に入らない(後の report で入る)。

## 7. 変更するファイル

新 `scripts/late_drop_table.py`・`tests/test_late_drop_table.py`、`tests/test_ipat_buy.py`(許可の一覧に 1 つ + 1 行)、台帳 6 章に 1 行、phase242 設計 11 章・README・STATUS 1 章。

## 8. レビューの指摘と対応

| # | 指摘 | 対応 |
|---|---|---|
