# フェーズ1 解析レポート

- 作成日時: 2026-10-02 深夜(夜間自動作業)
- 作業者: Claude(上位モデル)/ 一覧化・テスト実行は worker(下位モデル)
- **既存コード・データ・設定は一切変更していない。** keiba.db は読み取り専用(`mode=ro`)で開いた。
- 調査で作成したファイル: `reports/` 配下のみ(本書、`reports/phase1_logs/*.log`)。調査用スクリプトはセッション用一時フォルダ(プロジェクト外のスクラッチ領域)に置いた。
- 外部アクセス: netkeiba のオッズページ描画 3回(Playwright)、robots.txt 1回。いずれも5秒以上の間隔を空けた。

---

## 1. 結論(先に要点)

**「オッズが取得できず期待値計算に失敗している」現象の正体は、単一の不具合ではなく次の5つの問題の組み合わせ。**
2026-10-02 01:46 の実行では、単勝オッズの取得自体は **17頭中17頭とも成功** した。ただし、取得できたのは **実際の市場オッズではなかった**。

| # | 原因 | 影響 | 根拠 |
|---|---|---|---|
| R1 | **馬連・ワイドのEVは設計上いつも計算されない。** `predict_race` が `build_race_prediction` に組番オッズ(`quinella_odds`/`wide_odds`)を一度も渡していない | 買い目3つのうち2つは常に「オッズ未取得のためEV計算不可」 | `cli.py:225-227`、ログ `repro_predict_202605040211.log` の `SUGGESTION 馬連 ... EV=None` |
| R2 | **発売前に取れているのは netkeiba 独自AIの「予想オッズ」で、実オッズではない。** コードはこれを区別せず、実オッズとしてEVに使っている | 発売前のEVは「推定値でEVを計算」した状態になり、仕様の禁止事項(架空のオッズ・推定値での代用)に該当する | APIの応答が `"status":"yoso"` / `"reason":"empty free odds schedule"`。ページ注記は「予想オッズは…netkeibaが独自に開発したAIによって算出」。表の見出しも「予想オッズ」 |
| R3 | **取得に失敗しても静かに `{}` を返す経路がある。** JS描画前・表が空・表が見つからない場合はログが一切出ない。出力も「オッズ未取得」だけで、原因が分からない | 「取れない」の原因を利用者が調べられない | `odds_fetcher.py:77-78, 87-88`。`offline_checks.log` の 2a(WARNINGが0件) |
| R4 | **勝率の推定が校正されておらず、ほぼ一様。** EV = p×オッズ−1 が、人気薄ほど大きくなる | 17頭立てで勝率が 4.2%〜6.9% に収まる(一様なら5.9%)。予想オッズ999.9倍の馬が EV=+40.6、1番人気が EV=−0.76 になる。EV計算が成功しても数値に意味がない | `model.py` のスコアは0〜1の重み付き和で、それをそのまま softmax(温度1) に入れている(`betting.py:14-21`)。`offline_checks.log` の 1) |
| R5 | **出馬表キャッシュが更新されない。** `predict_race` は shutuba.html を `page_cache` から読み、一度保存したら再取得しない | 取消・騎手変更・枠順・馬体重が反映されず、オッズとの突合も古い出走馬リストで行われる | `cli.py:149-155`。keiba.db の `page_cache` に shutuba.html(202605040211)が `provisional` のまま残っており、再現時もそれが使われた |

このほか、`--odds` による手動指定、取消馬の黙った除外、999.9 の採用、馬番が未確定の馬のキー衝突なども気になる点として 6章 に挙げた。

**ユーザーが見た「オッズ未取得のためEV計算不可」は、次の2通りで説明できる。**
1. 馬連・ワイドの行(R1)。単勝が取れていても、この2行は必ずこの表示になる。OPERATIONS.md 5.4.1節にも既知の制約として書かれている。
2. 単勝の行が出た場合は、R3の経路(描画前の空の表、予想オッズの公開前、Playwright/ネットワークの例外)。

どちらだったかは、当時のログが残っていない(ログファイル出力の仕組みがない)ため、**確認できない**。

---

## 2. ディレクトリ構成と各ファイルの役割

| パス | 役割 |
|---|---|
| `CLAUDE.md` / `指示書.md` | 作業ルールと改造指示 |
| `OPERATIONS.md` | 手動運用手順(セットアップ、テスト、backfill、backtest、optimize、predict、EV) |
| `pyproject.toml` / `uv.lock` | 依存定義(Python ≥3.11。requests, bs4, lxml, pandas, scikit-learn, playwright, 開発用に pytest, requests-mock) |
| `docs/prompt_spec.md` | 改造の目標仕様(LLM向けのプロンプト全文。STEP1〜20、出力形式など) |
| `docs/requirements.md` / `mvp_spec.md` / `data_spec.md` / `scraping_design.md` / `model_candidates.md` | 既存MVPの要件・設計(EVベースの買い目提示、礼儀正しいスクレイピング、層1/層2のモデル分離) |
| `src/keiba_ai/fetcher.py` | requests ベースの PoliteFetcher(UA明示、robots.txt、3秒間隔、429/503 のリトライ、403 の Bot検知、1日500件の上限) |
| `src/keiba_ai/cache.py` | SQLite の `page_cache`(二段階キャッシュ。ただし confirm 処理はどこからも呼ばれていない) |
| `src/keiba_ai/parser.py` | 結果ページ・出馬表・馬プロフィールのパーサ(合成フィクスチャと実サイトの二段構え) |
| `src/keiba_ai/storage.py` | SQLite スキーマ(races / entries / horses / odds_history / payouts / bias_patterns)と upsert |
| `src/keiba_ai/features.py` | FeatureHistory(recent_form、track_score、jockey_score、time_index、track_bias、course_aptitude、track_condition_aptitude、pace_style、weight_burden。逐次更新でリークを防ぐ設計) |
| `src/keiba_ai/model.py` | 候補A1: 人手で決めた重みの線形スコア(汎用と中距離特化) |
| `src/keiba_ai/rating.py` | Elo レーティング |
| `src/keiba_ai/optimize.py` | 候補A2: ロジスティック回帰で重みを学習(時系列分割) |
| `src/keiba_ai/betting.py` | softmax による勝率、Harville による連対・複勝・馬連・ワイド・三連複・三連単の確率、`expected_value = p×odds−1` |
| `src/keiba_ai/bias.py` | バイアス検出(Wilson、二項検定、BH-FDR) |
| `src/keiba_ai/pipeline.py` | `build_race_prediction`(印付け、単勝・馬連・ワイドの買い目とEV) |
| `src/keiba_ai/backtest.py` | walk-forward バックテスト(単勝・馬連・ワイドの的中率、単勝回収率、順位相関、選択的賭け) |
| `src/keiba_ai/odds_fetcher.py` | **Playwright でオッズページ(type=b1)を描画し、単勝オッズを馬名キーで抽出** |
| `src/keiba_ai/cli.py` | CLI(fetch-race / predict / backfill / backtest / optimize) |
| `tests/` | pytest 13ファイル、合成HTMLフィクスチャ3件(オッズページのフィクスチャはない) |
| `keiba.db` | 776MB。races 5,939件、entries 82,131件(2023-10-01〜2026-09-27)。**odds_history 0件、payouts 0件**。page_cache 5,944件(すべて provisional) |
| `keiba-ai-handoff/` | 以前のセッションの引き継ぎ用の複製(内容は今回未精査) |
| `.claude/agents/` | reviewer / worker サブエージェントの定義 |

ログファイル・ログディレクトリは存在しない(ログは標準出力のみ)。設定ファイル(.env 等)もない。

## 3. 処理の流れ

```
[backfill] race_list_sub.html → race_id → result.html(requests) → parser → storage(keiba.db)
[backtest/optimize] keiba.db → FeatureHistory(時系列で逐次更新) → A1/Elo/A2 スコア → softmax → 的中率・単勝回収率
[predict]
  shutuba.html(★ page_cache 優先。一度保存したら再取得しない)→ parse_shutuba
  → build_feature_history(keiba.db の全レースを再生)→ A1 スコア → softmax 勝率
  → odds_fetcher.fetch_win_odds(Playwright で odds/index.html?type=b1 を描画 → 単勝のみ、馬名キー)
  → --odds の手動上書き → build_race_prediction(単勝EVのみ計算可。馬連・ワイドは組番オッズが渡されずEV=None)
  → 標準出力に表示
```

- 言語は Python 3.12.10(.venv)。LLM・外部APIキーは使っていない(prompt_spec.md はLLM向けの仕様だが、それを実行するコードは**存在しない**)。
- データソースは netkeiba のみ(race.netkeiba.com)。JRA公式・NAR公式からの取得はない。
- 予測ロジックは A1 の線形スコア → softmax → Harville。STEP1〜20 のような定性分析・展開予測・LLM判断はない。
- 注意: `uv` は今回のシェルの PATH に無かった(OPERATIONS.md は `uv run` 前提)。今回は `.venv\Scripts\python.exe` を直接使った。

## 4. オッズ取得の詳細(R1〜R3 の裏付け)

### 4.1 取得コードと取得元

- コード: `src/keiba_ai/odds_fetcher.py:28-94` `fetch_win_odds()`。呼び出し元は `cli.py:198-215`。
- URL: `https://race.netkeiba.com/odds/index.html?race_id={race_id}&type=b1`
- 方法: ヘッドレスChromium で `load` まで待ち、さらに固定で5秒待ってから DOM の `table.RaceOdds_HorseList_Table` の `.Horse_Name` と `.Odds` を読む。
- 実体: ページ内のJSが `/api/api_get_jra_odds.html?pid=api_get_jra_odds&type=1&action=init&compress=1&output=jsonp` を呼び、zlib 圧縮された JSON で描画する(今回の描画で実際の通信を確認)。

### 4.2 実行結果(ログ: `reports/phase1_logs/`)

| 対象 | 実行 | APIの status | 結果 |
|---|---|---|---|
| 202605040211 毎日王冠(10/4。調査時点は発売前) | `repro_predict_202605040211.log`(本物の `fetch_win_odds` を使い `predict_race` を再現) | `yoso`(reason: `empty free odds schedule`) | 17/17頭の値を取得し、馬名の突合も17/17一致。**ただし見出しは「予想オッズ」**。単勝EV=−0.76。馬連・ワイドは EV=None |
| 202605040211 毎日王冠(10/4) | 診断用の描画(type=b1) | `yoso` | 上と同じ値。最下位人気は 999.9 |
| 202606040911 スプリンターズS(9/27、確定済み) | 診断用の描画(type=b1) | `result` | 単勝表と複勝表(「9.2 - 13.8」形式)の2つを描画。単勝16頭は **keiba.db の確定オッズと全頭一致**。コードは先頭の表(単勝)だけを読むので正しい |

→ **確定後の実オッズは正しく取れる。発売前は「予想オッズ」を実オッズとして扱ってしまう(R2)。発売中(status が別の値になると推測)の挙動は、今回の時間帯では確認できない。**

### 4.3 失敗する経路の確認(`offline_checks.log`。ネットワークなし、Playwright を差し替えて実施)

- 2a: JS描画前の静的HTML(表の中身が空)が返った場合は `{}` を返す。**WARNINGは0件**(R3)。
- 2b: Playwright の起動で例外が出た場合は `{}` を返す。WARNING とトレースバックは出る。ただし利用者向けの出力は「オッズ未取得のためEV計算不可」だけ。
- 2c: 取消馬の「取り消し」は float への変換に失敗し、**黙って除外**される。999.9 は**そのまま数値として採用**される。

### 4.4 指示書 2章の「想定される原因の例」の切り分け

| 想定原因 | 判定 | 根拠 |
|---|---|---|
| 取得元サイトの仕様・HTML構造の変更 | 現時点では該当しない | 表の class 名は現行サイトと一致し、描画できた |
| URL・パラメータの誤り | 部分的に該当 | type=b1 は人気順の表示。発売前は予想オッズに切り替わる仕様をコードが考慮していない |
| 取得タイミング(発売前でオッズ未確定) | **該当(R2/R3)** | `status: yoso`。予想オッズの公開前は空の表になる |
| アクセス制限・ブロック | 今回は該当せず | 3回とも HTTP 200。robots.txt は 404(未設置) |
| タイムアウト・例外の握りつぶし | **該当(R3)** | 例外も空の結果もすべて `{}` になり、呼び出し側では区別できない |
| 文字コード・パースの誤り | 該当せず | 馬名の文字化けはなく、突合は17/17一致 |
| 馬番・馬名の突合ミス | 現状は該当しないが、潜在リスクあり | 馬名キー。同名馬は同一レースでは原則ないが、表記揺れには未対策。horse_id と馬番の両方がない行は `"None"` キーで衝突する(`cli.py:170`) |
| オッズの種類の取り違え | **該当(R1/R2)** | 単勝しか取っていない(馬連・ワイドは未取得)。予想オッズと実オッズを区別していない |
| 数値型への変換ミス | 軽微 | 「取り消し」を黙って除外、999.9 を採用 |
| 欠損値が期待値計算に流れ込む | 部分的に該当 | None は除外されるが、0 や 999.9、取消馬の扱いが定義されていない |
| **計算式の誤り** | **式は正しいが、入力が不適切(R4)** | EV = p×odds−1 は正しい(純期待値。指示書の「推定確率×オッズ」は回収率ベースで、表現が異なるだけ)。問題は p が校正されていないこと |

## 5. 期待値計算の流れ(R4 の詳細)

`features → model.HorseRaceAdvisor.score()`(0〜1程度の重み付き和) → `betting.scores_to_win_probabilities()`(**温度1の softmax**) → `pipeline.build_race_prediction()` → `betting.expected_value(p, odds) = p*odds − 1`

- スコアの幅がおよそ 0〜1 なので、exp を取っても最大と最小の比は約 e ≒ 2.7 倍にしかならない。17頭では勝率が 0.042〜0.069 に圧縮される(市場の示唆確率は 0.001〜0.229)。
- そのため EV は「オッズが高いほど大きい」状態になる(offline_checks.log 1)。仕様の「的中率重視の場合は、期待値だけを理由に極端な穴馬を本命にしてはいけない」に構造的に反する。
- バックテストは ◎ の単勝回収率しか見ておらず、**確率の校正(予測確率と実際の勝率の一致)を評価していない**。そのため、この問題は検出されていなかった。
- 複勝・馬連・ワイドの確率は Harville モデルで計算している。全馬の連対率の合計は2、複勝率の合計は3 になり、整合はとれている。ただし入力の勝率が一様に近いので、出力も同じように平坦になる。

## 6. その他の気になる点

**バグ・仕様違反の疑い**
1. `predict_race` が使う出馬表キャッシュは一度保存すると更新されない(R5)。prompt_spec の「古い出馬表を使用」禁止に反する。
2. `parse_shutuba` は発走前の race.date が None になる。その場合は features に `date.today()` が渡される(`cli.py:166,177`)。track_bias の当日キーが実際の開催日と食い違う。
3. 取消・除外の馬は、出馬表(キャッシュ)に残ったまま確率計算に含まれる。
4. `odds_fetcher` は robots チェックも PoliteFetcher との共通のレート制限も通らない(固定で3秒の sleep のみ)。プロセス内で連続して呼ぶと、PoliteFetcher の間隔管理と合算されない。
5. 取得したオッズに取得時刻・取得元・種類(予想か実か)が付いていない。`odds_history` テーブルはあるが、一度も書き込まれていない(0件)。
6. `payouts` も0件。馬連・ワイド・複勝の回収率はバックテストで計算できない。
7. backtest は finish_position に欠損(取消・除外・中止)が1頭でもあるレースを丸ごとスキップしている(5,939件中583件)。スキップによる偏りが出る可能性がある。
8. `cache.confirm()` はどこからも呼ばれず、全キャッシュが provisional のまま。結果ページの審議後の着順訂正を拾えない(scraping_design.md の意図と食い違う)。

**保守性・ハードコード**
- URL、待機秒数、UA がコードに直書きされている(秘密情報はない)。ログはファイルに残らない。
- `OPERATIONS.md` 6節の「オッズページの取得・パースは未実装」は、5.4.1節と矛盾していて記述が古い。
- `prompt_spec.md` の大半(STEP1〜17 の定性分析、3系統の買い目、見送り判断、最終出力形式、自己検証)は、コードにまったく実装されていない(詳細はフェーズ2のギャップ表)。

**データリーク**
- features と backtest は「予想してから更新する」順序になっており、明確なリークは見つからなかった。track_bias は同日・同場の、race_id 順で前にあるレースだけを使う。
- 気になる点: backtest の回収率は**確定オッズ**で計算しているが、実運用で使えるのは発走前のオッズ(requirements.md でも train/serve skew として指摘済み)。

## 7. 既存テスト

worker が実行し、**166件すべて成功**した(失敗0、スキップ0。詳細は `reports/phase1_logs/pytest_summary.md`)。オッズ取得について、実際のレスポンスを使ったフィクスチャのテストはない。odds_fetcher は差し替え関数でモックされているだけで、パースのロジック自体はテストされていない。

## 8. ログ一覧

- `reports/phase1_logs/repro_predict_202605040211.log`: predict_race の再現(本物のオッズ取得あり、DBは読み取り専用)
- `reports/phase1_logs/offline_checks.log`: 校正状態の確認と失敗経路の再現(ネットワークなし)
- `reports/phase1_logs/diag_render_summary.md`: 診断用の描画(API の status、表の内容)の要約
