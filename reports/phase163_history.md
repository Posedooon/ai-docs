# phase163 history(設計 v1.3 は登録で固定。以後の経緯・結果はここと台帳に書く)

## 2026-10-31

- 17:35 JV-Link `fetch.py dev` は -1。fromtime は「提供された時刻」で、option 1 には提供 2025 以降の差分しか無い(設計 D5''-結果)。
- 17:5x TARGET の手元 `C:\TFJV\SE_DATA`(RA・SE・HR 成績版、1954〜2026)を見つけ、経路を替える案 → reviewer 4 件 → v1.2 §8(コミット 0d1bec1)。
- 18:xx 部品 `scripts/jvhist/target_src.py`、records.py の長さをデータ長に、登録の直後の写し(d6ef98e)。
- 19:04 form(2012・2013)通過(8c015bb)。19:23〜19:28 dev と match_check。ES_DATA が地方・海外の走と分かり D8 を訂正して読む対象に(0800108)。
- 19:41 h116_dev_effect: 印 468、−9.46pt [−13.6, −5.3]、見込み n 650 で検出力 74%(caf06ad)。
- 20:0x v1.3 §9 の固定、SPEC、登録スクリプト、台帳 2.5、仮説台帳 H115・H116(dd2a7ee)。
- **20:08:33 登録**(`scripts/h115_h116_register.py --version t10 --confirm 登録する`、ユーザーの決定「登録する」): `reports/phase163_logs/registration.json`、HEAD dd2a7ee、Python 3.12.10、版 t10、モジュール 9 本 + uv.lock + 設計書の sha、混入 13,958(`mix_race_ids.txt`)、写し `data/raw/jravan/target_snapshot/{se,es}/2012〜2019` 3,150 ファイル(sha256 とサイズだけ。開いていない)。
- **20:42 main**(`target_src.py main`、写しから、ユーザーの承認、42 秒、`reports/phase163_logs/target_main_20261031204238.json`): `keiba_jv_hist.db`(207MB)に 2012〜2019 の中央 27,628R(平地 3,321・3,324・3,326・3,326・3,326・3,329・3,328・3,325)・SE 395,861、地方 A 23,148R・239,266 行、海外 B 370R・915 行。bad 0、読めない行 0、runs の無いレース 0、払戻の無い中央のレース 0。着順・払戻の値は読んでいない(件数だけ)。
- 0B41 backfill の準備: `scripts/jvodds/fetch.py list_races` が keiba_jv_hist.db(中央の成績版だけ)からも race_id・date を列挙するように広げた(設計 §4「backfill の期間の引数を広げるだけ」の範囲)。
- **20:5x 0B41 backfill を起こした**(ユーザーの承認「タスク登録して起こす」): Windows のタスク `keiba_jv_odds_backfill`(トリガーなし、時間の上限なし、二重起動は無視、作業フォルダは本体)から `fetch.py backfill --from 2014-06-07 --to 2019-12-28`、ログ `logs/jvodds/odds_backfill_task.log`。対象 19,259R(2014 1,990・2015〜2019 各 3,45x)、5 秒間隔で約 27 時間 + 調教の枠の待ち。最初の 3R は ok(区分 1 が 148〜160 時点)。**取得中は `keiba_jv_odds.db` を開かない**。止まっていたら `Start-ScheduledTask -TaskName keiba_jv_odds_backfill`(取れたレースは飛ばす)。
- **21:10〜21:18 容量の確保**(ユーザーの指示「続けて、先に場所を空ける」): backfill の後の空きの見込みが約 7 GB(0B41 の DB は 1R 0.76 MB → +14.7 GB、生 +2.8 GB)で、fetch.py には空きの守りが無いため、`scripts/jvodds/gz_raw.py`(gz の読み戻しの sha256 が一致してから元を消す、更新 60 分以内は触らない)で既存の生を gz にした: 0B41 `odds_ts` 23,606 本 3,625 → 635 MB(取得中の 74 本は飛ばした)、`race_hist` 28 本 780 → 100 MB、`phase49_verify` 2 本 71 → 12 MB。約 3.7 GB。`target_snapshot`(登録の写し、sha が登録に入る)は触らない。要約 `reports/phase163_logs/gz_raw_*.json`。backfill の終了の後に `odds_ts` をもう 1 回 gz にする。
- 21:2x ユーザーの決定「消す」で、古いキャッシュ `data/cache/phase42_rows_2024-12-31.pkl`・`phase43_rows_2023-12-31_fixed.pkl`・`phase43_rows_2024-12-31_fixed.pkl`・`phase44_rows_2024-12-31_fit.pkl`・`phase45_rows_2024-12-31.pkl`(546 MB、h004/h009/h009c/h010/h012 のスクリプトが無ければ作り直す)と `keiba_jv_hist_form.db`(53 MB、形の検査だけに使った。結果は D11-結果と台帳 2.4 に残る)を消した。v3 のキャッシュ(271 MB)・v2(13 MB)・phase47(2 MB)は残す。DB 8 本は空きページ 0 で VACUUM では縮まない。
- 21:25 backfill の速さ: 直近 20R で 6.4 秒/R(5 秒の間隔 + JV-Link の呼び出し)、失敗 0。19,259R で約 35 時間 + 調教の枠の待ち → **終わりは 11/2 の午前の見込み**。
- 21:25 **counts の dry-run(dev、確定版、件数だけ)**: H115 は S1 577R・印(R ≤ 1)571・対照(R ≥ 2)6・欠け 1(0.01%)、門を通過。H116 は 12,799R・印 468・対照 37,929・欠け 1、通過(`reports/phase163_logs/h115/counts_dry.json`・`h116/counts_dry.json`)。
  - **読み方の注記 1(run の前に固定)**: H115 の対照(S1 で R ≥ 2)は dev 4 年で 6 件しかなく、ブロックでも 10 件前後の見込み。「印 − 対照 の差の下限 > 0」はほぼ満たせず、差の部分の答えは「区別できない」になる。答えになるのは §3 どおり「100% の排除 / 確認」の軸(印 ≈ 700 頭)。差が「区別できない」でも印の回収率の読みは変えない。登録は変えない。
  - **読み方の注記 2**: 前走逃げ勝ち(R2)と前走大敗(R3)は同じ前走で両立しないので、H116 の「R ≥ 2」は実質「休み明け ≥ 90 日(R4)かつ(R2 または R3)」(dev の印 468 は全部 R4 を含む、R2 177・R3 291)。副の「R の本数ごと」「材料ごと」はこの前提で読む。
- 21:3x **間隔を 5 秒 → 3 秒に**(ユーザーの決定「3 秒にする」。一括取得の基本の 3 秒): STOP で 221R の後に止め(lock 解放)、タスクの中身に `--interval 3` を足して起こし直した(取れた 221R は飛ばす)。見込みは 1R 約 4.4 秒、残り約 23 時間 + 調教の枠の待ち → 11/1 深夜。10/27 昼のような −413 の固まりが出ても、90 秒待って後回し・1 日 3 回・翌日に持ち越しで自動で続く。
- 2026-11-01 ユーザーの決定「3はい」: backfill の終了の後の `gz_raw.py` と counts(件数と欠けだけ、着順・払戻は読まない)は確認なしで進める。台帳の開始の行と run は今までどおり各 1 回の確認。

## 2026-11-02

- **00:27 0B41 backfill の終了**(タスクの結果 0): 19,259R が全部 ok(要約 attempted 19,042・skipped_ok 221・temp 4 は後回しで ok、no_data 0)。一時の失敗は -301 が 3 回・-413 が 1 回。keiba_jv_odds.db は 32.7 GB。
- 00:28〜00:36 `gz_raw.py data/raw/jravan/odds_ts --min-age-min 5`(取得は終わっていて書き手が無いので 60 分を 5 分に): 19,259 本 2,875 → 522 MB、error なし(`gz_raw_20261102003613.json`・`003637.json`)。C: の空き 40 GB(11/1 夜に 14.6 → 38 GB に増えたのはプロジェクトの外。原因は見ていない)。
- **00:37 counts**(T−10 版、件数だけ、各 1 回): H115 対象 17,839R・S1 989・印 985・対照 4・欠け 0、H116 17,839R・印 527・対照 52,990・欠け 0(R2 180・R3 347、印は全部 R4)。両方とも門を通過。欠け 0 で D14 の入れ替えなし。records.jsonl(1.4 MB・26.9 MB)は手元だけ(sha は counts.json に)。台帳 2.5 に 1 行。
- 次(各 1 回・ユーザーの確認): 台帳に「phase163 h115 / h116 run の開始の行」→ コミット → run(H115・H116)→ 結果の行(2.5 の登録の行の result は追記の行で)。
