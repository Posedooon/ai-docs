# phase244 設計: 期間の印(開催日ごとの印を、期間でまとめて 1 回に)(v1、2026-11-08)

- 11/08 ユーザー「期間でまとめる形にしますか」(案 1。案 2 の全部自動・案 3 の今のままは選ばなかった)。入金は手のまま(ユーザー「自分で入金する部分は納得している」)。
- 今は開催日の朝ごとに `ipat_auto.py arm --date <日>`(phase218)。印はその時の計画に結びつくので前の日には作れない(11/15 の印は 11/08 に作り、空の計画に結びついた)。

## 1. 決めたこと

- **期間の印** `data/ipat/armed_period.json` = {from, to, day_cap, strategies, at}。作るのはユーザーだけ:
  `uv run python scripts/ipat_period.py arm --from 2026-11-14 --to 2026-11-29 --day-cap 3600`。
  門は phase241 と同じ(Claude Code のシェル=環境変数 CLAUDECODE では断る・標準入力と出力がコンソールのときだけ・y を 1 回)。
  期間は今日以降に始まり、長さは 31 日まで。上限は 100〜day_max。戦い方は phase239 の係の 2 つ(`up_wide3`・`up_axis`)だけ。作り直せば置き換わる(前の期間を確認の文に出す)。
- 期間の中に**前もって作った日の印**(その日の 0 時より前に作った物。自動の行を 1 つも送れない)があれば、確認の文に出して外す。その日に作った日の印は残す。
- **日ごとの封(seal)**: 送り手 `ipat_auto.run` の毎回(20 秒おき)の頭で `ipat_period.seal(day, t)`。次をすべて満たす日に 1 回だけ、`ipat_auto.arm(day, day_cap)` で今の計画に結びついた日の印を作り、印に `by: "period"` を足す。
  1. 期間の中の日。
  2. 今日まだ封をしていない(`data/ipat/period_<日>.json` が無い)。
  3. 日の印が無い(あれば手の印として尊重し、その日は封をしない。封の記録に manual と書く)。
  4. `data/ipat/STOP` が無い。
  5. 08:40 以降で、送り手の end_time より前。
  6. 係の件数のファイル `up_wide_<日>.json` が、dry でなく 20 分以内に書かれている(係が今朝の計画を書き終えた鼓動)。
  7. 計画の生きている行が 1 つ以上あり、全部が期間の戦い方で、形が正しい。
- 満たさない日は封をしない(安全側)。計画があるのに印が無ければ、今のとおり 09:30 に通知 P8 が来る(期間が終わった後の最初の開催日も、これで気づく)。封ができると、今の通知 P3「今日の本番の印ができました(1 日 N 円まで)」が来る。
- 一度封をした日は、ユーザーが `ipat_buy.py disarm --date <日>` で外しても作り直さない。期間をやめるのは `ipat_period.py disarm`(今日の封は残る。今日もやめるなら disarm --date も)。`ipat_period.py status` で期間と封の日を見る。
- 封の失敗(例外)は送り手を止めない(型の名前だけ状態に書き、その回の送りは続ける)。`run --dry` は封をしない。
- 送り手の守り(印の後の行は送らない・計画の書き換え・上限・締切・同じ鍵 1 日 1 回・lock・STOP)は変えない。

## 2. 変えるファイル

- 新 `scripts/ipat_period.py`(arm・disarm・status・seal)、新 `tests/test_ipat_period.py`。
- `scripts/ipat_auto.py`: run の回の頭で seal を呼び、結果を `auto_<日>.json` の `period` に書く(期間が無い日は書かない)。数行だけ。phase243 が直す settle_orphans・_manual_buy・冒頭の説明には触らない。
- `tests/test_ipat_buy.py`: 呼べるファイルの許可リストに ipat_period.py(ipat_buy・ipat_auto を読む)。ipat_period を呼べるのは ipat_auto.py だけ。
- `OPERATIONS_LIVE.md` 10 章、`STATUS.md`、`reports/README.md`(1 行)。

## 3. リスク

- 毎日の「本物のお金を使ってよい」の確かめが、期間に 1 回になる。期間の中は、係の不具合で変な計画が書かれても上限まで買いうる。歯止めは 1 日 day_cap・1 点 auto.bet_max(100 円)・計画の形の確かめ・戦い方の限り・期間の終わり・入金(週の損の上限)。
- phase243(買えたか分からない結果で STOP を書かない)と合わさると、期間の中は手で止めるまで止まらない。受け付けと不明の通知を見る前提。
- 係の件数のファイルを鼓動に使う。係の書き方が変われば、封をしない側に倒れる。
- 同じ PC の他のプロセスが期間のファイルを書ける(日の印と同じ信頼の形)。Claude は arm を起こさない決まりのまま。

## 4. 検証

- `tests/test_ipat_period.py`: 門(CLAUDECODE・端末でない・y でない)、期間の形(過去・逆・32 日・上限の外)、前もって作った印を外し同じ日の印は残す、封の 7 条件ごとに作らない、作る(by=period・plan_lines が今の行数)、disarm の後に作り直さない、手の印を上書きしない、seal の例外で送り手が止まらない、run から呼ばれて本番で送る(place の偽物)。
- 関係するテスト: test_ipat_auto・test_ipat_buy・test_plan_up_wide・test_late_drop・test_notify_*。本物の印・送りは作らない(Claude は起こさない)。

## 5. reviewer

| # | 指摘 | 対応 |
|---|---|---|

## 今の状態

- 11/08 設計 v1。reviewer はこれから。
