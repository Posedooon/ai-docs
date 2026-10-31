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
- 次(各 1 回・承認つき): backfill の終了 → `gz_raw.py data/raw/jravan/odds_ts` → counts(H115・H116、件数と T−10 の欠け。欠け 5% 超なら確定版に替える D14) → 0B41 backfill 2014-06-07〜2019-12-28 → counts → 台帳に run の開始の行 → run(H115・H116 各 1 回)→ 結果の行。
