# STATUS(作業の入口。これだけ読めば始められる)

- 更新: 2026-10-26(phase115 横断の点検の対応を反映)。**3KB 前後に保つ**。終わった phase の要約は書き足さず、`reports/status_archive.md`(2026-10-24 までの旧 STATUS の全文)と各 `reports/phaseNN_*` に置く。
- 本体 `C:\Users\kudou\競馬AI`(`code` ブランチ)。ai-docs は文書の鏡(`main` は文書、`code` はコードの写し)。修正は本体に入れてから同期する。
- 読まないファイルは CLAUDE.md の「トークンの節約」。phase の索引は `reports/README.md`(phase49 まで)、以降は `git log --oneline`。

## 1. いま動いている物

- 予想の本命: A1(影で v2)。自動運用は `scripts/live_launcher.py` 常駐(OPERATIONS_LIVE.md)。
- 地方の補正: 隣の馬番の組の並びの確率 ×1.10(phase93、`config/nar_adjacent_adj.json`)、転入 × シルバーステート −2pt(phase84、`config/nar_lore_adj.json`)。**お試し: 10/24〜10/28 は馬単の規則を止める**(`config/nar_plan_trial.json`、期間の外は自動で戻る)。
- 調教の取得の試行: 11/20 まで。
- 研究: research_policy v3。仮説は `reports/hypothesis_registry.md`、期間の使用は `reports/oos_ledger.md`、ローダーは `scripts/db_window.load_window`。
- 印の重なり(phase105、2026-10-25〜): サイトの各馬に「印 +n −m」、発走前の値を `data/signals/YYYY-MM.jsonl` に記録。2027-03 に見るのは H003 の系統(前走逃げ勝ち・予想で前・H069/H045/H070)**以外**だけ、系統は 2027-05-07 以降(phase105 8 章)。成績はサイトに出さない。
- 平場の影の記録(phase107・H076、2026-10-31〜2027-03-31): H068 の合わせ方(M1 なし)を中央の重賞以外に当て、発走前の値を `data/shadow_special/` に記録。サイトに出さない。固定 `reports/phase107_logs/fixed.json`。
- `data/signals/`・`data/shadow_special/` は DB と同じく手元だけ(.gitignore、2026-10-26)。**消さない**。
- phase100(地方の当日の偏り × 予想の位置): S1-6 で一区切り(2026-10-25、V2-a)。新しい項に上積みが見えず、正式な評価・記録は行わない。設計 3.6。
- 重賞: `keiba_graded.db`(2000〜、名前の対応 `config/graded_aliases.json`)。表示は `scripts/graded_display.py`。
- 重賞の消し条件(2026-10-26): phase119(H092)の探索では、人気の帯を引くと巷の消し条件の差は −1〜−4pt で、前向きの記録は始めない(案 P-低、設計 6 章)。phase120 で「0-0-0-N」の掛け合わせ(過去の同じ回・出走 25 頭以上・3着内 0)を重賞の欄に**表示だけ**(`scripts/graded_fade.py`、記録・評価なし)。
- phase116 配当特化(2026-10-26、Issue #49): 地方は人気薄ほど買われすぎ(単勝回収 1 番人気 80%・11 番人気 46%)。1 番人気の危険度 R(H090)は単調だが回収率は動かず、1 番人気を外す買い目V(H091)は対照と区別できない。**影の記録は始めない**。確定: H089 P-終了・H090 P-待機・H091 P-低。Issue #49 は H090 の待機として残す(2027-04 の α の配分の材料)。設計 7 章。
- 平場の消し候補(phase117、2026-10-26〜): 1〜3 番人気で危険度 R ≥ 2 の馬に「消し候補 R=n」のタグ(`scripts/site_fade.py`、判定は phase116 の `r_flags`)。**表示だけ**、記録・成績なし。評価は 2027-03 以降に phase116 のスクリプトを前向きに当てる。
- 2027-03/04 の配分の材料(2026-10-26、記述だけ): H088 の重なり(phase114 8 章: 転入初戦 42%・休み明け 19%、全部抜くと −2.6pt、印の本数で単調)。H078 C2 は H003 の形に乗る(phase109 8 章: 4角先頭を抜くと 0 を含む、検出力 1 年 11%)→ 別には登録しない案。phase116 の R5 は向きを H088 にそろえて訂正(9 章、explore.json は旧定義のまま)。危険度の束ね方(phase121、R5 訂正後): 1〜3 番人気の R ≥ 2 − R ≤ 1 は地方 −3.1pt・中央 −3.2pt、本数で単調、検出力 1 年 地方 88%・中央 16% → **確定: 地方 P-有望・中央 P-待機**(2026-10-26)。2027-04 の地方の配分で危険度 1 本(M の案 −1.5pt)の登録を相談。
- phase118(2026-10-26、Issue #36): 隣の組は馬連・3連複でも割安でない(H094、案 P-終了)。穴バイアスは地方の 3 種類(船橋 13 頭+ ≤1400・川崎 11〜12 頭 ≤1400・金沢 11〜12 頭 1401+)が形式上の条件に当たるが単勝では再現せず(H095)。確定: H094 P-終了・H095 P-待機(記述だけ、買い方は作らない)。設計 6 章。

## 2. 触ってはいけない物(凍結・取り置き・固定)

- `reports/model_freeze.json` の main 区分: コード model.py / model_v2.py / pace.py / features.py / probabilities.py / recommend.py / calibration.py / train_v2.py、config の betting_rules.json / betting_rules_v2.json / calibration.json / model_v2.json。ハッシュが変わると predict が止まる。
- 同 display 区分: plan_b.py / jockey_adj.py、`scripts/track_bias_live.py` / `track_bias_check.py`、config の course_master / model_scenario / model_simulation / pace_accuracy / track_bias_live / track_bias_a1_ref。
- `src/keiba_ai/cli.py` は T3(オッズ記録)の基準として変えない。
- 期間 2026-01〜09 は取り置き。v3 の参考の評価(1 回)で使用済み(2026-10-24)。過去走として読む以外に使わない。
- 事前登録・台帳・oos_ledger の既存の行は書き換えない(追記のみ)。
- v3 の Forward の登録の対象(`reports/v3_forward_registration.json` の modules と fixed_files。config/model_v3.json・uv.lock・Python 3.12.10 を含む。10/26 に 2 回登録し直し: 段1 の守り(旧 `_20261025.json`)、phase115 の副・血統・指紋の守り(旧 `_20261026.json`))。変えると段1・段2 が止まる。
- 固定のハッシュに入るファイル: phase95・96(`graded_trends.py`・`graded_candidates.py`・`graded_special.py`・`config/graded_aliases.json`・両計画書)、phase78 段 B のコード、H003・H009b の Forward。

## 3. 期日のある予定(それまで結果を見ない物を含む)

- 10/29: 地方の判定の基準の見直し(馬単のお試しを続けるか。phase94)。手順と材料は `reports/phase94_trial_review.md`(`scripts/phase94_trial_review.py --run` を 1 回。λ2・λ3 は開発期間で当てはめ済みで変えない)。phase80 の地方の値はこの後に確認してから出す。
- 11/21 以降: 調教 `scripts/training/trial_report.py` を 1 回 → 事前登録の準備(phase76 10・11 章)。`provision_desc.py` を 1 回(承認済み、先に台帳に記入)。
- 11/28 以降: A1 の判定を 1 回(`scripts/confirm_report.py --judge`。合格 / 判定できない / 逆向き、300R 未満は判定不能。v2 の⑤も同時。preregistration 修正 2。v3 の切り替えは判断しない)。phase80 の中央の値はこの後。11 月末に phase89 の再点検。
- v3: Forward は 10/25 に登録済み(phase104、方式 F2 で影の予想は作らない)。2026-10-31〜2027-03-31、**終了後に 1 回判定**(L > 0 かつ点推定 ≥ 0.03、途中で見ない)。
- 12/28 より後: `track_bias_check` の前向き判定を 1 回。
- 2027-03-31 以降(各 1 回): phase78 段 B `--evaluate`、`phase95_evaluate.py`。(`phase96_evaluate.py`・`phase107_evaluate.py` は 2027-05-07 以降、H003・H009b の Forward の後。2026-10-25 の決定)共通の見直し(P-待機・E-1・H037 H-b/H-c・K2b/K3/K4/K6、phase78 統合計画 9.2)。2027-03 に α の配分 → 04 から前向きの登録の候補(H044・H045・H056・phase91 の案。相談の材料に phase97 H069・H070「買いかぶりは前走で前の馬に集まる」と H003 との重なり。phase96 の評価では H003 と H056 の量の重なりを 1 つ抜いた版で見る)。
- 2027-04-01 以降: v3 の Forward(phase104、登録 `reports/v3_forward_registration.json`)。`v3_forward.py fingerprint` → `backfill_pedigree.py run`(確認)→ `counts`(段1)→ ユーザーの確認 → 台帳に段2 の開始の行 → `run` を 1 回(指紋の不一致があれば台帳の受け入れの行と `--accept-digest`)。期間 2026-10-31〜2027-03-31 は途中で見ない。採用 = v3 を影に昇格(本命の切替は Stage 3 の別登録)。
- 2027-05-07 以降: H003・H009b の `--forward` を各 1 回。
- 2027-07-31 まで: H035 の保留の見直し((a)/(b)/(c)、prereg_h035・phase75_history)。
- 凍結の解除のとき: 中央へ連番の補正(phase93)と phase94 4 章の点検(ユーザーの決定 2026-10-23)。前走が障害 × 芝 +2pt(phase101、2026-10-24。今はサイトの印だけ)。

## 4. 作業の種類ごとに読む文書(これ以外は必要になってから)

| 作業 | 読む物 |
|---|---|
| 予想を出す・運用する | `使い方.md`、`OPERATIONS_LIVE.md` |
| 予想の出力・買い目・見送りを変える | `docs/prompt_spec.md`、該当の `reports/phaseNN_*design.md` の決定の節 |
| 研究(仮説の検証)を始める | `reports/research_policy.md` の 0章(要約)と必要な章、`hypothesis_registry.md`、`oos_ledger.md` |
| データ取得・スクレイピング | `docs/scraping_design.md`、オッズは phase48 の 1〜6 章、地方は phase14 |
| 予想サイト | `scripts/build_site.py` の該当関数、phase20 |
| 経緯・過去の結果を調べる | `reports/status_archive.md` → その phase の設計書 |
