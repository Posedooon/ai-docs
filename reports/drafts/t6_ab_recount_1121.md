# H014-T6 の a・b を窓 D−15〜D−2 で数え直す手順

2026-11-21 夜の下書き。道具は本物のデータに当てていない(counts も回していない。作り物のテスト 6 本と、本物の DB の列の名前の確かめだけ)。

## 道具
- `scripts/training/ab_recount.py`(テスト `tests/test_training_ab_recount.py`)。phase76 10.5 の 4 の「実装」。決めは道具の先頭に書いた。
- 母集団は phase49 の Dev の行と同じ。phase49 と同じ `h010_jockey_condition.build("2024-12-31")` を呼び、結果から race_id・日付・馬のキーだけを取り出す。着順とオッズは build の中の資格の判定にだけ使われる。
- 出力は `reports/h014_logs/ab_recount_d15_d2_counts.json` と `ab_recount_d15_d2.json`(a・b と分布)。あれば止まる。
- テスト 6 本(5 本を越える理由: a の切り上げ・b の切り捨ての向きは登録に書く値そのものなので 1 本足した)。

## 順
1. 下の問に答えをもらい、3 ファイルをコミット。
2. `uv run python scripts/training/ab_recount.py counts` を 1 回。前の窓 D−14〜D−1 で数えた件数が phase49 の `reports/phase49_logs/counts.json` の 4 項目(行 125,311・年ごとの行・T6 の非 NULL 111,190・群 30,665 と 24,969)と 1 つでも違えば止まり、出力を書かない。止まったら原因を推測せずユーザーに聞く。
3. 台帳 6 章の末尾に開始の行(6 週分の提供の記述の開始の行 commit 1267823e の形)。内容の文案: 「**phase76 a・b の数え直しの run の開始の行**(`ab_recount.py run` を 1 回。窓 D−15〜D−2、Dev 2022〜2024、phase49 と同じ行、θ は計算し直さない。道具の sha256 …)」に、印を足す。印は `h014_t6_ab_recount_started` に `=` と counts の JSON の sha256 の 64 桁を、間を空けずに続けた物。台帳に 1 回だけ(結果の行に同じ印を書かない)。コミット。
4. ユーザーの一言の後 `uv run python scripts/training/ab_recount.py run` を 1 回 → 結果の行 → 登録の下書き 2 章の a・b。
- counts と run の間に、道具と `h014_training_explore.py`・`h014_t6_forward.py`・`h010_jockey_condition.py`・`horse_aptitude.py`・`fade_check.py`・`hist_recheck.py`・`model_v2.py` を変えない(変わると run が止まる)。開始の行を書いた後に run が止まったら、ユーザーに聞く(印は 1 つしか書けない)。

## 聞く事(★ はこの紙で付けた)
1. 母集団: **b にした**(登録の下書きの定義どおり、phase49 と同じ行。本体の判断、2026-11-21 夜)。
2. Dev の「データの無い期間」の NULL も窓と一緒にずらす。★ a ずらす(今の道具) / b 前のまま。
3. 登録案 2 章の記述(年・トレセン別の分位点、固定の a・b での群の割合、坂路の途切れの前後)を同じ 1 回に入れる。★ a 入れる(今の道具。分けると Dev をもう 1 回見る) / b a・b だけ。
4. a > b にならない、または float の誤差で整数が割れたとき。★ a 道具は a・b を空にして両方の値を書き、ユーザーが決める(今の道具) / b 止める。
5. 回す時刻。h010.build の cache(`data/cache/phase43_rows_2024-12-31_fixed.pkl`)が今は無いので、counts は 2020〜2024 の全レースで予想2 の特徴まで作り直す(重い。時間とメモリは確認できない)。調教 6 年分もメモリに載せる。★ なし。
6. テスト: a・b の向きの 1 本は**足した**。
7. (新しい問い)h010.build の読み方。中の materialize は 2 つの DB の全部の行をいったん SQLite のメモリに写してから 2024-12-31 より後を消す(phase49・phase76 9 章と同じ。Python の側には渡らない)。a このまま(phase49 と同じ関数) / b 期間で絞る `db_window.load_window` に差し替えて呼ぶ形に道具を直す。**★ なし・一言が要る**(本体が 11/21 夜に ★ を外した: 取り置きの期間〔中央 2026-01〜09〕の行がいったんメモリを通る読み方なので、ユーザーの一言なしに counts を回さない。台帳の前例は探していない)。

- 聞かずに置いた物: 開始の行は台帳 6 章(道具は 6 章だけを見る)。トレセン別の「馬のトレセン」は既存の horse_center(D−90〜D−1)のままで、記述だけに使う。

## 既存の道具との関係
- `h010_jockey_condition.build`: そのまま呼ぶ。cache が無ければ作り直して上の pkl を書き、あればそれを返す(既存の動き)。`reports/phase37_logs/dev.json` も読む。資格の 3 条件はこの中なので、作り物のテストでは守っていない(本物では counts の一致で確かめる)。
- `h014_training_explore.py` の load_training・window・all4_ok・features・horse_center・flags を import した。features は窓 D−14〜D−1 を直に書いているので、窓だけ替えた数えを `t6_at` に置き、前の窓で features と 1 行でも違えば止まる。features に窓の引数を足すほうが定義は 1 つになるが、phase49 の出力を作った道具なので直していない。
- 窓の値は `h014_t6_forward.WINDOWS` から読む。git の汚れの守りは持たない(counts に道具の sha256、台帳の印に counts の sha256)。
