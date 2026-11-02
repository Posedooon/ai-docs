# フェーズ51: 地方競馬の予想の実用化(出馬表の取得 → 予想 → 保存 → サイト) 設計 v1

- 作成: 2026-10-10(ユーザーの依頼「地方競馬の予想を実用化し、HTMLサイトで閲覧できるようにする」)
- 状態: 設計(レビュー前)。レビューの後に実装する(メモリの決まり: 設計 → レビューの後は実装へ進んでよい。1回だけの検定・不可逆の操作は確認)。

## 0. 調査の結果(2026-10-10、読み取りと出馬表 1 ページの取得で確認)
| 項目 | 現状 |
|---|---|
| モデル | src/keiba_ai/nar_model.py・config/nar_model.json(nar_v1、2026-10-05 学習、方法2 = harville_lambda_logistic)。**状態は「保留」**(phase28 14.5): 勝率の校正と情報量(対数損失、基準モデルより +0.261)は満たすが、**予測の一番低い群の3着内率が過大**(方法1〜5 のどれも両方の向きで合わない)。合否の判定(2026-07〜09、1回だけ)は**未実行のまま残してある**。凍結の記録 reports/nar_model_freeze.json は無い |
| 予想の仕組み | **無い**(phase28 1章「予想の仕組みは合格した後の別の設計」)。学習・評価(train_nar.py)だけ |
| 地方の DB | keiba_nar.db: races・entries・payouts・page_cache(結果のページから)。2023-10-01〜**2026-09-30**、45,983 レース。10-01 以降は未取得。predictions 表は空(storage.init_db が作る中央と同じ形) |
| 結果の取得 | scripts/backfill_nar.py(Runner: robots・間隔・Bot 対策で停止・一時停止ファイル・キャッシュ、`--from/--to/--interval/--jra-pause`)。nar.fetch_and_store_nar_race(結果のページ → races/entries/payouts) |
| 出馬表の取得・解析 | **無い**。中央の parser.parse_shutuba は地方の出馬表を読めない(表の class が `RaceTable01 ShutubaTable` で、最初の `<table>` を拾って 2 行の空の行になる)。レースの見出し(_parse_race_header)は読める(距離・回り・条件・本賞金・日付)。行は中央と同じ `tr.HorseList`、枠 `Waku{n}`・馬番 `Umaban{枠}`(文字が馬番)、性齢 `span.Age`、斤量はその次の `td`、騎手・厩舎のリンクの ID は英数字(例 a06c0)。地方の DB の騎手 ID・厩舎の名前と同じ形(確認済み) |
| サイト | scripts/build_site.py(keiba.db を読み取り専用、viz/site/ に静的 HTML、中央だけ)。テスト tests/test_build_site.py |
| 未解決の issue | 地方に関するものは無い(ai-docs #1〜13 は中央の研究) |
| 取得の決まり | 3 秒間隔、JRA の開催時間帯も止めない(一括処理の間は一時停止)、Bot 対策・403 で停止。私的利用のみ |

## 1. 方針(大事な決まり)
1. **予想の生成・保存・表示と、モデルの性能の評価を分ける**。今回つくるのは前者。モデルは「保留(未承認)」のまま使い、サイトと DB に**「暫定版(未承認モデル)」**と必ず出す。正式運用の扱いにしない。
2. **合否の判定の期間(2026-07〜09)は読まない・評価しない**(phase28 の決まり。使うかはユーザーの判断)。性能は phase28 の検証期間(2026-01〜06)の既存の結果を載せる(この期間は開発で何度も使ったので、独立した検証ではないことも書く)。
3. 中央のコード(凍結の対象・cli・parser の中央の関数)は変えない。build_site.py は地方の部分を足すだけで、中央の出力の中身は変えない(ヘッダーに「地方」へのリンクを足すことだけが中央のページの差)。
4. 予想に使う特徴量は**学習と同じ計算**(nar_model.NarHistory)。履歴は前日まで(当日の先のレースは使わない)。今回のレースのオッズは使わない。
5. 取得の決まりは既存どおり(Runner をそのまま使う)。

## 2. 処理の流れ(scripts/nar_predict.py run --date D)
1. **前日までの結果を補う**(任意で飛ばせる `--skip-history`): keiba_nar.db の最終日の翌日〜D−1 を backfill_nar.run_all で取得(既存の関数を呼ぶ。間隔 3 秒、JRA の時間帯で止めない、一時停止ファイル・停止ファイル・Bot 対策の停止は既存のまま)。
2. **その日のレース**: 一覧(NAR_RACE_LIST_URL、キャッシュしない)→ discover_nar_race_ids。ばんえい(65)は除く。`--tracks 44,45` で場を絞れる。
3. **出馬表**: 各レースの `https://nar.netkeiba.com/race/shutuba.html?race_id=` を Runner.get(cache=False)で取得。本文は keiba_nar.db の新しい表 nar_shutuba に保存(圧縮、sha256。同じ本文は1回だけ)。
4. **解析**: 新しい関数 nar.parse_nar_shutuba(html, race_id)(2.1)。
5. **履歴**: nar_model.build_history(D, extra_horse_ids)(3章)で、D より前の全レースを学習と同じ順で walk して NarHistory を作る(1回の実行で1回)。
6. **予想**: features_for_race(race, entries) → X(FEATURES の並び)→ ConditionalLogit(model).win_probabilities → τ → finish_probs(win, calibration) → 連対率・3着内率。本命 = honmei_index。
7. **保存**: nar_predictions(4章)。同じ入力なら追記しない。
8. 要約を表示し、終了コードで失敗を返す(5章)。

### 2.1 地方の出馬表の解析(nar.parse_nar_shutuba)
- レースの情報: parser._parse_race_header(中央と同じ。地方の見出しで読めることを確認済み)+ 日付は `<title>` から(parse_shutuba と同じ)。発走時刻は RaceData01 の「HH:MM発走」。
- 表: `table.ShutubaTable`(無ければ `tr.HorseList` を持つ最初の表)。行は `tr.HorseList`。
- 枠・馬番: parser._shutuba_frame_and_number と _validate_shutuba_frames(中央と同じ規則。枠を推定しない)。
- 馬: `HorseInfo` の中の `/horse/{id}` のリンク(nar._ID_PATTERN と同じく英数字を許す)、馬名。性齢: `span.Age`(無ければ `Barei`)。斤量: 性齢のセルの次の `td`。騎手: `td.Jockey` のリンクの ID・名前。厩舎: `td.Trainer` のリンクの文字(所属のラベル `LabelGray` は affiliation)。馬体重: `td.Weight`(使わないが保存の対象)。
- **取消・除外**: 行の class に `Cancel` を含む、または行の中に「取消」「除外」「中止」の表示があれば scratched = True とし、確率の計算から外す(馬名は表示)。**実際の取消のページでは未確認**(確かめられたら記録を直す)。
- 予想オッズ・人気の列は**読まない**(取得時点・種類が分からない。中央の RV-01 と同じ)。

## 3. 履歴(学習と同じ計算であることの保証)
- nar_model.build_dataset のレースの読み込みと日ごとの更新を、内部の関数 `_iter_days(conn, end)`(日付ごとに [(race, runners)] を返す)に切り出し、build_dataset と新しい build_history の**両方**がそれを使う(build_dataset の出力は変えない。既存のテストと 3.1 の確認)。
- build_history(before, extra_horse_ids=(), nar_db, jra_dbs) → (NarHistory, info)。date < before のレースだけで update_day する。中央の成績は load_jra_runs(地方の DB の馬 ∪ extra_horse_ids)。info = 最終日・レース数・keiba_nar.db の races の件数。
- **3.1 確認**: 実データで、過去のある日 D0(2026-06 の中、検証期間の中。判定の期間は使わない)について「build_dataset(end=D0) の D0 の行の X」と「build_history(D0) + その日の DB の出走馬で features_for_race」の X が一致することを確かめる(テストは合成の DB、実データは1回の確認として記録)。

## 4. 保存(keiba_nar.db に新しい表を2つ。既存の表は変えない)
```sql
CREATE TABLE IF NOT EXISTS nar_shutuba (race_id TEXT NOT NULL, fetched_at TEXT NOT NULL, sha256 TEXT NOT NULL, body BLOB NOT NULL,
                                       PRIMARY KEY (race_id, sha256));
CREATE TABLE IF NOT EXISTS nar_predictions (
  prediction_id INTEGER PRIMARY KEY AUTOINCREMENT,
  race_id TEXT NOT NULL, race_date TEXT NOT NULL, track_code TEXT, race_number INTEGER, post_time TEXT,
  predicted_at TEXT NOT NULL, status TEXT NOT NULL,          -- ok / failed / no_entries
  reason TEXT,
  model_kind TEXT, model_sha256 TEXT, model_fitted_at TEXT, model_status TEXT,   -- model_status: provisional / approved
  code_commit TEXT, code_dirty INTEGER,
  shutuba_fetched_at TEXT, shutuba_sha256 TEXT, history_through TEXT, history_races INTEGER,
  input_sha256 TEXT,                                          -- モデルに入れた入力(解析した出馬表の項目・履歴の最終日と件数)のハッシュ
  race_json TEXT, horses_json TEXT, missing_json TEXT, notes_json TEXT,
  UNIQUE (race_id, model_sha256, input_sha256));
```
- horses_json: 馬ごとに {horse_number, post_position, horse_name, horse_id, jockey, trainer, sex_age, weight_carried, scratched, win, top2, top3}(取消の馬は確率なし)。**モデルが出す勝率・連対率・3着内率だけ**を保存する(期待値・買い目などは作らない)。
- 重複の防止: input_sha256 は出馬表の本文ではなく**解析した項目**(馬の ID・馬番・枠・騎手 ID・厩舎・斤量・性齢・取消、レースの距離・条件・馬場)と履歴の最終日・件数から作る(本文には変わる予想オッズが入るため)。同じなら INSERT OR IGNORE で追記しない。違えば新しい行を追加し、古い行は残す(上書きしない)。
- 表示に使うのは、レースごとに status = ok の最新の行(無ければ最新の失敗の行)。
- 失敗の行は input_sha256 = NULL(UNIQUE に当たらない = 記録として残る)。
- model_sha256 = config/nar_model.json の sha256。model_status = reports/nar_model_freeze.json があり合格の記録があれば approved、それ以外は provisional(今は provisional)。code_commit は git の HEAD、code_dirty は作業ツリーの変更の有無。
- 予想の結果(着順)は別に保存しない: 翌日の実行の 2章-1 で結果のページを取り込むので、サイトは keiba_nar.db の entries から着順を出す。

## 5. 欠け・失敗の扱い
| 場合 | 扱い |
|---|---|
| モデルのファイルが無い・読めない | 何も取得せず終了(終了コード 3) |
| Bot 対策・403・HTTP エラーの連続・通信の不調 | backfill_nar の Stop と同じ(その時点で止める。終了コード = Stop.code)。それまでの保存は残る |
| 一覧にレースが無い(開催なし) | 「予想の対象なし」と表示して正常終了(終了コード 0、行は作らない) |
| 出馬表の行が 0 / 馬番の無い馬がいる / 取消を除いて 2 頭未満 | status = no_entries または failed(理由つき)。そのレースだけ飛ばす |
| 馬の ID が無い | その馬は履歴なし(no_history = 1)として予想し、missing_json に数える |
| 騎手・厩舎・斤量・枠が無い | 学習と同じ中立の値(features_for_race の既定)。missing_json に数える |
| 予想の計算の例外 | status = failed(例外の種類と文)。そのレースだけ飛ばす |
| 履歴が古い(D−1 まで取れていない) | 予想はする。history_through を保存し、サイトに「履歴は ○日まで」と出す |
| 1 レースでも failed | 終了コード 1(要約に件数) |

## 6. サイト(build_site.py に地方を足す)
- `build(db_path, out, viz, nar_db=None)`。中央の部分は今のまま。地方の部分は別の関数(新しいファイル scripts/site_nar.py。build_site の CSS・page・pct・waku を使う)で作り、**例外を build の中で受け止めて、中央の生成は続ける**(地方の一覧ページにエラーを表示)。nar_db が無い・表が無い・行が無いときは「地方の予想はまだありません」。
- ヘッダー: 「中央」(index.html)・「地方」(nar_index.html)・成績・予想の見方。
- 地方のページ:
  - nar_index.html: 開催日ごとに 場・レース数・予想済み/失敗の数。
  - nar_day_YYYYMMDD.html: 場ごとの表(R・発走・レース名・距離・頭数・本命(3着内率)・状態・結果)。
  - nar_race_{race_id}.html: 全馬の表(印・枠・馬番・馬名・騎手・**勝率・連対率・3着内率**・着順)。上に「暫定版(未承認モデル)」の注意、モデル(kind・sha256 の先頭・学習日)、予想の作成時刻、出馬表の取得時刻、履歴の最終日、欠けの数。取消の馬は「取消」。
  - 注意の文(固定): 「勝率・連対率・3着内率はモデルの推定。このモデルは合否の判定前(保留)で、**予測の低い馬の3着内率は高めに出る傾向**がある(phase28 14.5)。買い目・判定は出しません。」
- 予想が無いレースは出さない(一覧にも出さない)。失敗のレースは理由を出す。結果は keiba_nar.db の entries に着順があれば出す。
- 表示はスマートフォンの幅でも横にあふれない(既存の .scroll と同じ)。

## 7. 性能の評価(今回の範囲)
- phase28 の検証期間(2026-01〜06)の結果を、予想の見方のページ(地方)と報告に載せる: 対数損失 モデル 1.721 / 基準(過去の人気+前走着順)1.982 / 市場 1.529、勝率の校正は合格、3着内の一番低い群 0.779(範囲外)、本命の3着内率 70.3% / 1番人気 76.4%。**この期間は開発で何度も使ったので独立した検証ではない**と書く。
- 判定の期間(2026-07〜09)での1回だけの評価は、**ユーザーの判断が要る**(報告で聞く)。今回は実行しない。
- 予想を始めた後の前向きの評価(10 月以降)は、別の設計で決める(phase28 14.5 で「今後の作り直しは 2026-10 以降の前向きの期間で判定」としているため、評価の方法を事前に決める前に結果を集計しない)。今回はサイトにレースごとの着順を出すだけで、的中率などの集計は出さない。

## 8. テスト(tests/test_nar_predict.py ほか。外部へのアクセスはしない)
1. parse_nar_shutuba: 合成の HTML(実ページと同じ構造)で、枠・馬番・馬の ID(数字)・騎手の ID(英数字)・性齢・斤量・厩舎・取消の検出。中央の表の HTML では使わない(中央の parse_shutuba は変えない)。
2. input_sha256: 予想オッズだけ違う本文で同じ、馬番が変われば違う。
3. 保存: 同じ入力の2回目は行が増えない、入力が変われば行が増え古い行が残る、失敗の行の記録。
4. 履歴: 合成の DB で build_dataset の X と build_history + features_for_race の X が一致、before の日のレースを使わない。
5. 予想: 取消の馬を除いて合計 1・2・3(3頭以下の規則も)、win ≤ top2 ≤ top3。モデルが無いときの終了。
6. 一覧に対象なし → 行を作らず終了コード 0。出馬表 0 行 → no_entries。
7. サイト: nar_db なし・表なし・行なしでも中央のページが今までどおりでき、地方の一覧に「まだありません」。地方の予想があるとページに勝率・3着内率と「暫定版」が出る。地方の部分の例外で中央が止まらない。
8. 既存のテストすべて(回帰)と、中央の凍結のハッシュが変わらないこと(既存)。

## 9. 実データでの確認(実装の後、1回)
- 2026-10-11(日)の地方の数レース(`--tracks` で1場)で run(履歴は `--skip-history` で 09-30 まで、または 10-01〜10-10 を取得してから)→ 保存 → サイトの生成 → 表示を確かめる。取得は 3 秒間隔。10-01〜10-10 の結果の取り込みは約 1,500 ページ(約 75 分)かかるので、別に実行する。
- 3.1 の一致の確認(D0 = 2026-06 の日)。

## 10. 使い方(scripts/README.md に追記)
```
python scripts/nar_predict.py run --date 2026-10-11 [--tracks 44,45] [--skip-history]
python scripts/nar_predict.py status --date 2026-10-11
python scripts/build_site.py
```

## 11. 日常の運用に残る作業(今回は作らない)
- 毎朝の自動実行(OS のスケジューラーは使わない決まり。T3 の launcher のような Claude のタスクとして起動するか、ユーザーが手で実行するかの判断が要る)。
- 取消の表示の実ページでの確認。
- モデルの判定(2026-07〜09)を使うかの判断と、前向きの評価の設計。

## 12. レビュー(reviewer、2026-10-10)と対応 → v2(実装はこちら)
指摘はすべて採用する。上の章と違うところは、この章が優先する。
### 重大
- **重大1(Runner の JRA の時間帯の停止)**→ nar_predict は Runner のサブクラス(LiveRunner)を使う: 間隔 3 秒を必ず渡す、JRA の時間帯で止めない、JRA のカレンダーを取らない(refresh_jra_days_daily を何もしない)。一時停止ファイル・停止ファイルは backfill と**同じ**(logs/backfill_nar.pause・.stop。weekend_batch・朝の予想が置く一時停止に従う = netkeiba への同時アクセスを避ける)。テスト: 時刻を JRA の時間帯にしても止まらない。
- **重大2(過去の日付・判定の期間)**→ `--date` は今日(JST)以降だけ。判定の期間(2026-07-01〜09-30)と keiba_nar.db の最大の日付以前は例外で止める(終了コード 11)。post_time は日付つき ISO で保存し、`predicted_at >= post_time` または出馬表に「中止」の表示があれば post_hoc = 1。サイトは発走前の最新の行を出し、発走後の行しか無ければ「発走後に作成」と出す。
- **重大3(出馬表の解析 → 特徴量の一致)**→ 実データで確かめる: 10-01〜10-09 の取り込み済みのレース(判定の期間の外)から約 20 レースの出馬表を取得・解析し、keiba_nar.db の entries と項目ごとの一致率、「出馬表で作った X」と「DB の entries で作った X」の差の最大を記録する(reports/phase51_logs/)。その出馬表は nar_shutuba に保存し、テストは保存した実ページを tests/fixtures/(git の外ではなく、私的利用のリポジトリの中。外部に出さない)に置いて使う。※ ai-docs への送信はしない(データのため)。
- **重大4(履歴が欠けた予想)**→ 履歴の欠け = 地方のカレンダーの開催日のうち、(DB の最大の日付, D) の間で keiba_nar.db に無い日がある。欠けがあれば既定で止める(終了コード 12)。`--allow-stale` のときだけ実行し、status = ok_stale。サイトに注意を出し、後の評価の対象から外す印とする。実データでの確認は 10-01〜10-09 を取り込んだ後。
### 中
- 中1 → 1章-2 を「07〜09 は**特徴量の履歴としてだけ**読み、予想・集計・表示の対象にしない(重大2の日付の制限で保証)」に改める。ユーザーの了承を報告で確かめる。
- 中2 → サイトはレースごとの着順だけを出し、集計しない。作り直したモデルの判定の期間は「作り直しの設計を固定した日の翌日から」とする案を報告でユーザーに確かめる。
- 中3 → 重複の防止のキーを UNIQUE(race_id, model_sha256, code_sha256, features_sha256) にする。features_sha256 = 馬の並び(馬番・馬の ID)と X(小数点以下 10 桁に丸め)のハッシュ。code_sha256 = nar_model.py・nar.py・parser.py・nar_predict.py の sha。X は features_json に保存する(再現・監査用)。input の項目のハッシュ(input_sha256)は記録用に残す。
- 中4 → `INSERT ... ON CONFLICT DO NOTHING`。追記・重複・失敗の件数を要約に出す。NOT NULL 違反は例外。
- 中5 → 終了コード: 0 完了 / 1 一部のレースが失敗 / 10 モデル無し / 11 日付の拒否 / 12 履歴の欠け / 13 二重の起動 / 20 + Stop.code 取得の停止(停止ファイルによる停止も 20)。backfill_nar.run_all は開催日が無いとき 0 で戻るようにする(既定の動きは変えない)。start > end なら呼ばない。
- 中6 → (a) 馬の ID の無い馬(取消を除く)がいれば failed。(b) 取消を除いて 3 頭未満は no_entries。(c) scratched は「取消」「除外」だけ。「中止」は post_hoc の印。(d) build_history の db_start はモデルの periods.warmup[0](2023-10-01)に固定し、DB の最小の日付と違えば notes に記録。(e) nar_model.apply_tau(clip 1e-12 → べき乗 → 正規化)を作り、train_nar.probs_of もこれを呼ぶ(値は同じ。テスト)。(f) レースの日付は `--date`。title の日付とずれたら failed。
- 中7 → 切り出しの前後で build_dataset(end=2026-06-30, rows_from=2024-01-01) の全行の X・keys・finish のハッシュが一致することを実データで記録する。build_history は最終日まで update_day する点が build_dataset と違うことをテストで明示する。
- 中8 → 性能の数値は config/nar_model.json の metrics.valid から読む。「表示中のモデルは検証期間も学習に使っている(当てはめ直し)」と明記。「本命」ではなく「3着内率が最大の馬(◎)」と書き、その馬の3着内率が1番人気より低かった(70.3% 対 76.4%)ことを地方の見方のページと各レースの注意に出す。連対率は「参考(校正は未確認)」。地方用の nar_guide.html を作り、地方のページのヘッダーは「中央・地方・地方の見方」にする。
- 中9 → netkeiba への同時アクセス: T3 は JRA、調教は JV-Link なので netkeiba は使わない。weekend_batch・朝の予想は weekend_batch.lock と backfill_nar.pause を置くので、LiveRunner はその間待つ。nar_predict 自身の二重の起動は logs/nar_predict.lock で防ぐ。
- 中10 → 欠けのしきい値: レースの中で騎手の ID の欠けが 20% を超えたら failed。実行全体で failed が半分を超えたら要約で警告し終了コード 1。取消の検出は、取消を除いてから枠の検証をする。翌日以降の照合(出馬表で出走 → 結果で取消)の集計は status コマンドで出す。
### 軽微
- 1 → approved は「reports/phase28_logs/judge.json の合格」かつ「reports/nar_model_freeze.json の sha が今の config/nar_model.json と一致」のときだけ。それ以外は provisional。
- 2 → nar_shutuba は実行のたびに増える前提(1 ページ約 200KB、圧縮で約 30KB。1日 150 レースで約 4.5MB/回)。
- 3 → 表示・status はレースごとの最新の失敗に絞る。
- 4 → post_time は ISO(JST)。
- 5 → build_site の main は ROOT/keiba_nar.db を渡し、mode=ro で開く。地方のページは out を作り直した後に同じ流れで作る。
- 6 → 中央のページの差はヘッダーの1行だけ。
- 7 → 結果の表示は「着順あり / 結果の取り込みなし(中止のレースは取り込まれない)」。
- 8 → keiba_nar.db は busy_timeout 30 秒。
- 9 → ログ logs/nar_predict.log。status はその日のレースごとの最新の行(状態・作成時刻・post_hoc・理由)と件数。
- 10 → 実ページのテストデータで parser の非公開関数への依存を守る。

## 13. 実装と確認の記録(2026-10-10)
### 13.1 変更・追加したファイル
- 追加: scripts/nar_predict.py(run・status)、scripts/site_nar.py(地方のページ)、scripts/nar_shutuba_check.py(1回だけの確認)、tests/test_nar_predict.py(22 件)、tests/fixtures/nar_shutuba_sample.html・.json(実ページ1件。私的利用、ai-docs には送らない)。
- 変更: src/keiba_ai/nar.py(parse_nar_shutuba・NAR_SHUTUBA_URL を追加。結果の解析は変えない)、src/keiba_ai/nar_model.py(_races_until・_iter_races に切り出し、build_history・apply_tau を追加)、scripts/train_nar.py(probs_of が apply_tau を呼ぶ。値は同じ)、scripts/backfill_nar.py(開催日が無いとき 0 で戻る)、scripts/build_site.py(ヘッダーに「地方」、build に nar_db、地方の部分の例外を受け止める)、scripts/README.md。
- keiba_nar.db に表 nar_shutuba・nar_predictions を追加(CREATE TABLE IF NOT EXISTS。既存の表は変えない)。中央のモデル・凍結の対象・parser の中央の関数は変えていない(中央の凍結のテストは通る)。
- 12章との差: 履歴の欠けの判定に「予想の日の前日が今日で、23 時より前なら、今日のレース(ナイター)が終わっていないので欠け」を足した(途中までの取り込みを「そろった」と数えないため。テストあり)。結果の取り込みも同じく今日の分は 23 時より前は取らない。

### 13.2 確認の結果(実データ)
| 確認 | 結果 |
|---|---|
| 切り出しの前後の build_dataset(end=2026-06-30, rows_from=2024-01-01) | 33,546 行、X・keys・finish のハッシュが一致(a197c3f8…) |
| build_history + DB の出走馬の X と build_dataset の X(D0 = 2026-06-30、60 レース) | 差の最大 0(reports/phase51_logs/history_check.json。確認のスクリプトは一時的なもの) |
| 出馬表の解析と DB の項目(10-08・10-09 の 20 レース、判定の期間の外) | 馬の ID・枠・騎手の ID・厩舎・斤量・性齢・距離・本賞金 すべて 100% 一致。出馬表で作った X と DB で作った X は 20 レースすべて同じ(差の最大 0)(reports/phase51_logs/shutuba_check.json) |
| 10-01〜10-09 の結果の取り込み | 402 レース、失敗 0(backfill_nar、3 秒間隔) |
| 本番の取得(10-11 の盛岡 12 レース、`--allow-stale`) | 履歴の欠け(今日 10-10 のレースが途中)で、まず終了コード 12 で止まった → `--allow-stale` で 12 レースを予想・保存(ok_stale)。同じ実行の2回目は追記 0・重複 12 |
| サイト | 中央 72 レース・3 日(今までどおり)+ 地方 12 レース。スマートフォンの幅で表が横に動く(馬名がつぶれない)ことを確かめた |
| テスト | 全体 735 件通過 |

### 13.3 確認できていないこと
- 取消・除外の表示の読み取り(実際の取消のページで未確認)。
- 「発走後に作成」の印が実際の運用で正しく付くか(合成のテストだけ)。
- 23 時の区切りが全場のナイターの終わりに合うか(高知・佐賀などの最終レースの時刻は確かめていない)。
- モデルの性能: 判定の期間(2026-07〜09)は使っていない。前向きの評価は未設計。
