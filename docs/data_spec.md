# データ設計書 (data_spec.md v0.1)

> 2026-09-30 時点の初期の設計。実際の DB の構造は `src/keiba_ai/storage.py`(中央)・`src/keiba_ai/nar.py`(地方)・`keiba_odds.db`(phase48)・`keiba_graded.db`(phase82)を見る(2026-10-26 注記)。

> 調査結果の一次ソース: サブエージェントによる構造調査(2026-09-30実施、JRA公式サイト3ページ・
> netkeiba 5ページを目視構造確認)。詳細ログはリポジトリメモリ(`/memories/repo/keiba-ai.md`)参照。

## 1. データソースの役割分担
| ソース | 役割 | 理由 |
|---|---|---|
| netkeiba | **主データソース**(レース結果・馬プロフィール・払戻) | HTML構造が安定・機械的抽出可能 |
| JRA公式サイト | 補助・検証用(重賞索引の裏付け) | 個別成績は主にPDFで機械的抽出コストが高い |

JRA公式サイトは「robots.txt全許可」という利用可否の裏付けとしての価値は高いが、
Phase1で必要な全レース詳細データの主力ソースにはしない(PDF解析は将来検討事項とする)。

## 2. 収集フィールド一覧

### 2.1 レース単位 (`races`)
| フィールド | 型 | 出典 | 備考 |
|---|---|---|---|
| race_id | str (PK) | netkeiba | 12桁: 年4+場2+回2+日2+R2 |
| date | date | netkeiba | |
| track_code / track_name | str | netkeiba | 05東京 06中山 08京都 09阪神(確認済み) |
| race_number | int | netkeiba | |
| race_name | str | netkeiba | |
| grade | str, nullable | netkeiba | G1/G2/G3/リステッド/条件戦 |
| surface | enum(芝/ダート/障害) | netkeiba | |
| distance_m | int | netkeiba | |
| direction | str, nullable | netkeiba | 右/左/直線 |
| weather | str | netkeiba | |
| track_condition | enum(良/稍重/重/不良) | netkeiba | |
| head_count | int | netkeiba | 出走頭数 |

### 2.2 出走馬単位 (`entries`, レース×馬)
| フィールド | 型 | 出典 | 備考 |
|---|---|---|---|
| race_id | FK | | |
| horse_id | FK | netkeiba | 馬プロフィールページのID |
| post_position | int | netkeiba | 枠番 |
| horse_number | int | netkeiba | 馬番 |
| horse_name | str | netkeiba | |
| sex_age | str | netkeiba | 性齢 |
| weight_carried | float | netkeiba | 斤量 |
| jockey_name | str | netkeiba | 姓省略表記の場合あり→**jockey_idでの同一性判定を必須とする**
  (GPT-Terraレビュー: 同姓異人物の混同が4.2.1の「騎手×条件」パターンを直接汚染するため優先度を上げる) |
| trainer_name / affiliation | str | netkeiba | 所属(東/西)+調教師名 |
| body_weight / body_weight_diff | int, nullable | netkeiba | `**`マスクの場合は欠損扱い |
| finish_position | int, nullable | netkeiba | 結果確定前はnull |
| time | float, nullable | netkeiba | 秒に正規化して保存 |
| margin | str, nullable | netkeiba | 着差 |
| passing_order | str, nullable | netkeiba | コーナー通過順位 |
| final_3f | float, nullable | netkeiba | 上がり3ハロン |
| win_odds | float, nullable | netkeiba | 単勝オッズ(確定値) |
| popularity | int, nullable | netkeiba | 人気順位 |

### 2.3 馬プロフィール単位 (`horses`, マスタ・蓄積型)
| フィールド | 型 | 出典 | 備考 |
|---|---|---|---|
| horse_id | str (PK) | netkeiba | |
| horse_name | str | netkeiba | |
| birth_date | date, nullable | netkeiba | |
| sex | str | netkeiba | |
| trainer_id / owner_name / breeder_name | str | netkeiba | |
| origin | str | netkeiba | 産地 |
| career_record | str | netkeiba | 着別度数(通算) |
| sire / dam | str, nullable | netkeiba | 血統。Phase2以降で特徴量化 |

### 2.4 オッズ履歴 (`odds_history`, 将来拡張・EV検証用)
| フィールド | 型 | 備考 |
|---|---|---|
| race_id | FK | |
| horse_id または combination | str | 単勝は馬番、連系は組番号 |
| captured_at | timestamp | 取得時刻(発走前複数時点を想定) |
| bet_type | str | 単勝/複勝/馬連/ワイド/三連複 等 |
| odds_value | float | |

MVPでは最終オッズ(結果確定時に得られる値)に加え、**発走直前1時点のオッズスナップショットも
最低限取得する**(GPT-Terraレビュー反映)。理由: 4.2.1のバイアス検出はクロージングライン
(確定オッズ)基準で行うが、実運用の買い目推奨は発走前の未確定オッズに適用するため、
基準のズレ(train/serve skew)を検証できるようにする必要がある。発走前の時系列オッズ追跡
(複数時点)自体はPhase2以降で拡張を検討する。

### 2.5 払戻確定 (`payouts`, モデル検証用)
| フィールド | 型 | 備考 |
|---|---|---|
| race_id | FK | |
| bet_type | str | |
| combination | str | 組番号 |
| payout_yen | int | |
| popularity_rank | int, nullable | |

### 2.6 バイアスパターン (`bias_patterns`, requirements.md 4.2.1対応)
| フィールド | 型 | 備考 |
|---|---|---|
| pattern_id | str (PK) | |
| condition | json | 例: `{"track_condition": "重", "running_style": "逃げ"}` |
| sample_size | int | レース件数n。最低閾値(例: n≥30)未満でも**記録は残し**status=pendingとする |
| unique_horse_count | int | 異なる馬の頭数。疑似反復対策としてn≥30と併せてunique_horse_count≥20も要求 |
| observed_win_rate | float | |
| market_implied_win_rate | float | オッズ由来。favorite-longshot bias補正(Shin's method等)を適用した値 |
| edge | float | observed - implied |
| p_value | float | 二項検定 or Wilson score interval |
| fdr_adjusted | bool | FDR(Benjamini-Hochberg)補正後も有意かどうか |
| valid_from / valid_until | date | 再検証サイクル管理(四半期ごと) |
| status | enum(pending/rejected/active/expired) | pending=閾値未達,rejected=非有意,active=採用中,expired=陳腐化 |

閾値未満・非有意なパターンも`status`付きで**全評価対象条件を記録**する(削除しない)。
後の四半期でサンプルが閾値を超えたかの追跡や、発見→適用→検証サイクル(requirements.md 4.2.1)
の監査に必要なため。

## 3. データ品質・欠損値の扱い
- `**` マスク列: 欠損値(null)として扱い、発生率をログに記録する。特徴量生成時は
  「欠損フラグ」を別途立て、モデルに欠損情報自体も渡せるようにする。
- 走行データ(歩幅・ピッチ等): レース翌週金曜18時公開のため、**当日予想の特徴量には使用しない**。
  Phase2以降、事後分析(バイアス検出の追加軸)としてのみ利用を検討。
- 馬場情報欄(指数/コメント/バイアス): 空欄の場合が多いことを確認済み。存在すれば追加特徴量、
  欠損時はNoneとしてスキップ。

## 4. 更新頻度・取得タイミング
- レース結果: レース確定当日〜翌日に `result.html` が更新され次第取得。
- 出走表(事前予想用): 発走前日〜数日前の `shutuba.html` を取得(枠番確定後)。
- 馬プロフィール: 新規馬登場時に初回取得、以後は月次程度で再取得し新規レース分を反映。
- オッズ: MVPでは結果確定後の最終オッズのみ(payoutsと合わせて取得)。

## 5. ストレージ(MVP実装方針)
- ローカル SQLite(ゼロコンフィグ、`pandas.DataFrame.to_sql` で書き込み可能)から開始。
- スキーマは本書の5テーブル(+bias_patterns)に対応するテーブルを作成。
- 生HTML/PDFなど元データそのものは**リポジトリに含めない**(.gitignoreで除外済み)。
  再配布禁止の利用規約に配慮し、保存するのは本書で定義した構造化フィールドのみとする。

## 6. 変更履歴
- v0.1 (2026-09-30): 初版。サブエージェント調査結果を反映。
- v0.2 (2026-09-30): GPT-Terraレビュー反映。発走前オッズスナップショット追加、
  bias_patternsへのunique_horse_count/fdr_adjusted/statusの拡充、jockey_id必須化。
