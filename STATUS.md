# STATUS(作業の入口。これだけ読めば始められる)

- 更新: 2026-10-15。フェーズが終わるたびに、この 1 ファイルだけを直す(目安 2KB 以内)。
- このリポジトリ(ai-docs)は本体 `C:\Users\kudou\競馬AI` の文書の鏡。`main` は文書、`code` はコードの写し。修正は本体に入れてから同期する。
- 以下の事実とファイル名は本体(`code` ブランチ、2026-10-14 時点)のもの。ai-docs の `main` は部分的な鏡で、索引は phase48 まで、`OPERATIONS_LIVE.md`・`config/`・`reports/model_freeze.json` などは無い。

## 1. いま

- 最新(2026-10-15): phase64 M003(群の比較: G3 速さ・G2 近走 P-待機、期限 2027-03-31)、phase65(凍結のハッシュと改行。本体でブランチを切り替えない、OPERATIONS.md 6.1)、phase67(H016・H018 Stage 1 → P-不安定。出力は reports/h016_logs。地方の別作業も phase67 の番号を使用)。索引 `reports/README.md` は phase49 まで、以降は `git log --oneline`。
- 研究(2026-10-15、phase69〜72、開発の期間の探索): 重みの調整 H030・H031 は P-低。タイム指数の集計 H032 は V1(同じ芝ダの走りだけで集計)と V2 が P-待機。指数の補正 H033(斤量)は P-低、H034(ペース)は P-待機。P-待機の見直しの期限は 2027-03-31。詳細は hypothesis_registry。
- サイト(2026-10-16、phase74): スマホ向けに作り直し(カード・下部ナビ・展開とバイアスの欄・トラックバイアスと過去予想のページ)。地方の回収率を参考で出す(phase51 12章 中2 を変更)。記録は phase74_history.md。
- 研究(2026-10-16、phase75・H035): 展開シミュレーションの連動(3 連複の組の確率)の Stage 1 の設計と事前登録の文書を確定(`reports/prereg_h035.md` が正本、`reports/phase75_race_shape_sim_design.md`)。仮説の登録・oos_ledger の記入は済み(039188e)。**仕様改訂済み・実行前の確認待ち**(3 回目の改訂 f1ce198): 当日の偏り・開催日目の構成を外しペース・ハナ・隊列の 1 構成に(偏りは別研究の未登録の候補、phase75_history.md)。結果は記述の結果だけで Stage 2 に進まない。**2022 は未実行・保留、2023・2024 は計算せず保持**(それぞれ明示の承認が要り、2022 の結果を承認の理由にしない)。**保留の見直しの期限 2027-07-31**(別研究の候補の登録を相談するときが先ならそのとき。選ぶまで自動では変えない)。registry・台帳は追記で訂正済み。実装・計算は未実施(それぞれ別の承認)。
- サイト(2026-10-22、phase81): 重賞のレース詳細に「重賞の傾向(参考)」の欄とタグ。同じレース名の 2020〜2025 の回の記述の集計だけ(検定なし・予想は変えない)。格付けは page_cache の結果のページから(`scripts/graded_master.py`)。
- 研究のローダー: 期間を絞る `scripts/db_window.load_window`(materialize は使わない)。
- H003・H009b の Forward: 承認 2026-10-15、期間 2026-10-17〜2027-04-16(固定済み)。判定は 2027-05-07 以降に各 `--forward` を 1 回。
- 調教(H014-T6): 取得の試行は 11/20 まで。11/21 以降に `scripts/training/trial_report.py` を 1 回 → 版の条件と窓 → 事前登録(α 0.025、開始 2027-03-31 まで)。同じ時期に `scripts/training/provision_desc.py --out reports/h014_logs/provision_desc_6w.json` を 1 回(承認済み。実行の前に台帳に期間・データ・出力先を書く)→ 網羅の規則の最終案を提示してユーザーが判断。準備の状態と登録を妨げる条件は `reports/phase76_t6_forward_prep_design.md` 10・11 章。
- 未解決: なし(2026-10-15 に通過順位の全頭空を 0 に、地方のテストの時刻の依存を修正。reports/confirm/data_notes.md)。
- 予想の本命: A1(影で v2)。確認期間 2026-10-03〜、判定は 2026-11-28 ごろ。
- 自動運用: `scripts/live_launcher.py` 常駐(OPERATIONS_LIVE.md)。T3(オッズ記録)の評価日は 2026-10-10〜12 に固定。
- 研究: research_policy v3(Stage 1〜3)。仮説の状態は `reports/hypothesis_registry.md`、期間の使用は `reports/oos_ledger.md`。

## 2. 触ってはいけない物(凍結・取り置き)

- `reports/model_freeze.json` の main 区分: コード model.py / model_v2.py / pace.py / features.py / probabilities.py / recommend.py / calibration.py / train_v2.py、config の betting_rules.json / betting_rules_v2.json / calibration.json / model_v2.json。ハッシュが変わると predict が止まる。
- 同 display 区分(表示だけ。本命の確率・買い目・見送りには入らない): plan_b.py / jockey_adj.py、`scripts/track_bias_live.py` / `track_bias_check.py`(前向き判定は 2026-12-28 より後に 1 回、ハッシュは事前登録済み)、config の course_master / model_scenario / model_simulation / pace_accuracy / track_bias_live / track_bias_a1_ref。
- `src/keiba_ai/cli.py` は T3(オッズ記録)の基準として変えていない。
- 期間 2026-01〜09 は取り置き(v3 の最終検証用)。過去走として読む以外に使わない。
- 事前登録・台帳・oos_ledger の既存の行は書き換えない(追記のみ)。

## 3. 作業の種類ごとに読む文書(これ以外は必要になってから)

| 作業 | 読む物 |
|---|---|
| 予想を出す・運用する | `使い方.md`、`OPERATIONS_LIVE.md` |
| 予想の出力・買い目・見送りを変える | `docs/prompt_spec.md`、該当の `reports/phaseNN_*design.md` の決定の節 |
| 研究(仮説の検証)を始める | `reports/research_policy.md` の 0章(要約)と、必要な章だけ、`hypothesis_registry.md`、`oos_ledger.md` |
| データ取得・スクレイピング | `docs/scraping_design.md`、オッズは phase48 の 1〜6 章、地方は phase14 |
| 予想サイト | `scripts/build_site.py` の該当関数、phase20 |
| 経緯を調べる | `reports/README.md` の該当行 → その設計書の末尾の章 |

## 4. 読まないファイル(大きい。必要なら grep か行範囲だけ)

`tests/fixtures/**`(最大 300KB の HTML)、`config/model_simulation.json`(128KB)、`uv.lock`、`.venv/**`、`viz/predict_*.html`、`viz/site*/**`。
全文が 80KB 超: `src/keiba_ai/cli.py`、`reports/phase48_odds_capture_design.md`。見出しから節を選んで読む。

## 5. 次にやる 1 件

- H003・H009b の判定は 2027-05-07 以降(それまで Forward の値は見ない)。
- phase78 騎手補正の仮組み込み実験の段 B(α なしの探索): 期間 2026-10-19〜2027-03-10、`scripts/phase78_stage_b.py --evaluate` を 2027-03-31 以降に 1 回(それまで結果を見ない)。計画 `reports/phase78_jockey_trial_plan.md`、上位の計画 `reports/phase78_integrated_plan.md`。
- 2027-03-31 の共通の見直しの議題(2026-10-22 のユーザーの判断、phase78 統合計画 9.2): E-1(P-待機の束の候補モデル。設計・実装・検定の開始は別の判断)、H037 の H-b・H-c の再評価(H-a は件数不足で中止)、K2b・K3・K4・K6 の再判断(正式登録のときの案)。
- phase78 段 B(2026-10-22 決定、仮組み込み計画 8.9.1): 土台は人気の印なしのまま。収益の参考は 2027-03-31 の評価の後に別のスクリプトで 1 回(中身は 8.9.1 で固定済み、固定のコードは変えない)。
- phase80(2026-10-22): 買い・見送りの遡及評価は定義を固定し件数だけ(中央 192R・地方 478R、見送りも全部に買い目あり)。値は中央 11-28 の判定の後・地方 10-29 の見直しの後に、確認してから出す。経験則の件数: 9・12・11 は 300 以上、13(32)・14(134)は不足。X5 の設計効果は開催日 0.90〜0.99(K5 の 1.2 は保守)。reports/phase80_counts_deff_design.md 6 章。
- phase83(2026-10-22): 経験則 9・12・13・11・14 の探索(H038〜H042)。どれも主の版で次に進む条件を満たさない。13・14 は件数不足で記述だけ。H041(山本聡哉)は記録だけで、地方の α の配分の時に相談できる。
- phase84(2026-10-22): 体重の閾値 470・460kg(H043)は差が大きくならず記録だけ。**転入 × シルバーステート産駒(H044)は探索の条件を満たした**(−1.96pt、95% −3.60〜−0.32、182 頭、主に 1〜3 番人気)。2027-04 以降の地方の α の配分で前向きの事前登録の候補。**ユーザーの判断で 2026-10-23 以降の地方の予想の表示・判定に反映**(3着内率 −2pt、config/nar_lore_adj.json、記録済みの予想は変えない。phase84 7 章)。
- phase85(2026-10-22): 地方の隊列予想(表示だけ)。中央の pace.PaceState を読み込むだけで地方の過去走に当てた(地方の走が無い転入馬だけ中央の走)。地方の 2024-01〜2026-06 で 3角の順位相関 0.57・4角 0.52・先頭の的中 38%(馬番の順は −0.07)。基準(0.30 以上)を満たし、地方のレース詳細の図の横と前・中・後に表示。確率・判定・買い目・地方モデルには入れない。
- H035 の保留の見直し: 2027-07-31 まで((a) 2022 の計算を承認 / (b) 判定なしで閉じ 2023・2024 の保持を解く / (c) 保留を続ける。期日を過ぎたら要確認としてユーザーに確認する)。
- 研究の優先順位(2026-10-15): 重みの調整より特徴量の改良を先に。タイム指数の探索は phase72 で終了。次は調教データの評価の準備(評価は 11/21 以降)。主の比べる相手は「市場 + v2 の 41」とし、A1 への上積みは補助とする案(評価の設計で決める)。
