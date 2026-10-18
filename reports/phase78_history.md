# phase78 の実施記録(計画の正本は reports/phase78_integrated_plan.md、詳細は reports/phase78_v1_power_estimation_plan.md)

## 1. 文書の版
| 日 | ファイル | 中身 | コミット |
|---|---|---|---|
| 2026-10-17 | phase78_jockey_adj_expansion_plan.md | 騎手補正の拡張の調査と案 V1〜V3 | 25bd1d3 |
| 2026-10-17〜18 | phase78_v1_power_estimation_plan.md | V1 の件数・検出力の見積もりの計画。改訂 7 回(K2a 確定・K7 保留・K1・N9・K5・K6/K4 の選択肢) | 25bd1d3・0dd2995・(K5 以降は未コミット) |
| 2026-10-18 | phase78_integrated_plan.md | K2〜K7 の統合と、未確定の仮説の横断の整理 | 未コミット |
| 2026-10-18 | phase78_jockey_trial_plan.md | 騎手補正の仮組み込み実験の計画(候補の横断・段 A/B・評価・漏洩のリスク)。数値は phase24 result.json・phase25 hist_recheck.json の既存の値の書き写し | 未コミット |

## 2. 実行した集計・計算
| 日 | 何を | 入力 | 出力 | 再現 | 台帳 |
|---|---|---|---|---|---|
| 2026-10-18 | K1 3 仮説の件数だけ(1 回) | keiba.db の races・entries(db_window で 2021〜2024) | reports/phase78_logs/k1_counts.json | `python scripts/phase78_k1_counts.py`(出力があれば止まる) | oos_ledger 2.4 |
| 2026-10-18 | N9 予測の時点の騎手の保存の確認 | コード(tracking.py・jra_live.py)と logs/jra_live/meta のファイルの数・日時 | V1 計画書 5.7.2 | — | oos_ledger 2.3 |
| 2026-10-18 | K5 検出力(960 行) | k1_counts.json だけ | reports/phase78_logs/k5_power.json | `python scripts/phase78_k5_power.py` | なし(新しい期間・成績を見ていない) |
| 2026-10-18 | K5 の補足(α 0.0125・0.0083、保守の仮定) | k1_counts.json だけ | reports/phase78_logs/k5_supplement.json | `python scripts/phase78_k5_supplement.py` | なし |
| 2026-10-18 | 仮組み込み実験の項目 10: M003 の土台の再現と、予想の記録の R1〜R3 の混入の確認 | m003_logs・keiba.db(読み取り専用) | scratchpad だけ(結果は仮組み込み実験の計画書 8.1) | 一時スクリプト(scratchpad の m003_repro.py・adj_check.py) | oos_ledger 2.4・2.3 |
| 2026-10-18 | 段 A の実装(実行はしていない) | — | — | `python scripts/phase78_jockey_trial.py --stage-a`(1 回だけ) | 実行のときに 2.4 |
- テスト: tests/test_phase78_jockey_trial.py 6 件。tests/test_phase78_k1_counts.py 3 件・test_phase78_k5_power.py 7 件・test_phase78_k5_supplement.py 1 件(計 11 件、通過)。
- K6・K4 の選択肢の表(V1 計画書 5.9)は k5_power.json の既存の値の抜き出しで、再計算していない。

## 3. 実施していないこと
- X1(Forward の予想の件数のクエリ)・X2(jockey_id の記録のコード変更)・X4(人気帯ごとの校正)・X5 の確認。
- 台帳・Issue への反映(統合計画 10 章は差分案だけ)。事前登録。プッシュ。
- 各仮説の設計書の全文と Issue の本文の照合(registry の記載に頼った)。

## 4. 判断の経緯(要点だけ)
- K2a: ユーザーの確定 2026-10-18。
- K7: 2026-10-18 に第一候補「市場 + A1」で保留(ユーザー)→ 同日の統合で「市場 + v2 の 41」を推奨し直した(統合計画 2.6。STATUS の研究の優先順位・H030・X4)。ユーザーの判断待ち。
- V1 の 3 仮説: K5 と補足の計算から、α を使う登録は今は勧めない(統合計画 0 章)。
