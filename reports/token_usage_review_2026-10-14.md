# 競馬AI リポジトリ: トークン消費が大きい原因の整理と改善案

- 作成: 2026-10-14。対象: `E:\Claude\k\ai-docs`(main)と `E:\Claude\k\ai-docs-code`(worktree、`feature/ui-spec-v1`)。
- 注意: これは「文書とルールが何を強制しているか」の構造的な分析で、実際のセッションの消費量を測ったものではない(本体のセッションは `C:\Users\kudou\競馬AI` 側で動いており、その記録は見えない)。
- このフォルダは本体リポジトリの鏡(handoff_2026-10-07.md 参照)。改善は本体側(競馬AI)に入れて同期しないと、次の同期で元に戻る。

## 0. 結論(要点)

トークンが減らない原因は、ファイルが大きいこと以上に **CLAUDE.md のルールが「毎回・全部・上位モデルで」を強制していること**にある。原因は4系統に分かれる。

| 系統 | 何が起きるか | 1回あたりの概算 |
|---|---|---|
| A. 起動時の必読 | CLAUDE.md が `指示書.md` と `docs/prompt_spec.md` を毎セッション読ませる | 約 10k |
| B. 工程の強制 | 設計書を書く → reviewer(Opus)が全文を読む → 指摘を反映して v2 → 再レビュー、が全フェーズで必須 | 中規模の設計書(約 12k)で 1 往復 約 40k。phase48 級(約 44k)なら 1 往復 約 130k |
| C. 現状把握 | 「今どこか」を知るのに README・research_policy・台帳・ledger・OPERATIONS を読む | 約 40k |
| D. 事故的な大量読込 | fixture の HTML(最大 300KB)、`config/model_simulation.json`(128KB)、`cli.py`(84KB)を Read/Grep で踏む | 1 ファイルで 25k〜85k |

(トークンは「日本語 1.1 tok/字、ASCII 0.28 tok/字」での粗い概算)

## 1. 系統A: 起動時に読まされる文書が古い・大きい

### 事実
- `CLAUDE.md` 4 行目: 「作業開始時に必ず `指示書.md` と `docs/prompt_spec.md` を読むこと」。
- `指示書.md`(約 3.6k tok)は、初期の「オッズ取得と期待値計算の不具合」を直すためのフェーズ1〜4 の指示。その課題は phase3a で「期待値は使わない方針」になって終了しており(reports/README.md)、現在の phase49〜61(研究・自動運用)とは無関係。
- `docs/prompt_spec.md`(約 6.1k tok)は予想出力の品質仕様。予想の出力形式を触らないフェーズ(データ取得、サイト、ledger の記入など)でも毎回読まれる。
- `CLAUDE.md`・`使い方.md`・`OPERATIONS_LIVE.md` のパスはすべて `C:\Users\kudou\競馬AI`。この checkout(`E:\Claude\k`)では存在しないため、エージェントが食い違いを調べる無駄が出る。
- `OPERATIONS.md`(約 10k tok)は自ら「古い記述を含む」と書いており、最新手順は `使い方.md`・`OPERATIONS_LIVE.md` に分散している。

### 改善
1. CLAUDE.md の必読指定をやめ、「作業の種類ごとに読む文書」を 1 行ずつ書く(例: 予想の出力を変えるときだけ prompt_spec.md、運用は OPERATIONS_LIVE.md)。
2. `指示書.md` は `reports/archive/` などに移し、CLAUDE.md からの参照を消す。
3. ルート直下に **`STATUS.md`(1〜2KB)** を置く。内容は「現在のフェーズ番号と1行の状態」「凍結中の物(触ってはいけないファイル)」「作業種別ごとの読む文書 3 つまで」「本体と鏡の関係」だけ。これを CLAUDE.md が唯一の入口として指す。
4. パスは相対パス(リポジトリ直下基準)に統一し、絶対パスは `使い方.md` の冒頭 1 か所だけに残す。
5. OPERATIONS.md は「現行」と「履歴(5.0〜5.4 の実績・変更履歴)」に分け、履歴は reports 側へ。

## 2. 系統B: 工程の強制(最大の要因)

### 事実
- CLAUDE.md ルール2: 「設計内容は実装前に必ず reviewer サブエージェントにレビューさせ、指摘事項と対応結果を記録する」。reviewer は `model: opus`。
- git log(302 コミット / 12 日、phase61 まで)のほぼ全フェーズに「reviewer の指摘(重大N・中N・軽微N)を N章で反映」「設計 v2 / v3.1 / v5 / 差分案 v6」の記録がある。つまり設計書 1 本あたり 2〜6 往復。
- 設計書は 1 本 12k〜44k tok(phase59: 約 12k、phase54: 約 30k、phase48: 約 44k)。1 往復は「本体が書く + reviewer が全文を読む + 指摘を出す + 本体が読み直して書き直す」で、設計書の 3〜4 倍のトークンを消費する。
- 設計書は追記式で、「経緯と対応表」「判断の記録」「実装の記録」「付録」が同じファイルに積まれる(phase48 は 67 見出し、19 章 + 付録)。後から参照するたびに履歴ごと全部払う。
- ルール1: 単純作業は worker(Haiku)に委任。ファイル一覧や grep 程度だと、依頼文 + 報告 + 本体の読み直しで、自分でやるより高くつく。
- 1 コミットのメッセージが 300〜500 字。`git log` を読むだけで数千トークン。

### 改善
1. **レビュー必須の範囲を絞る**。「凍結したモデル・事前登録・DB スキーマ・外部サイトへのアクセス方針に触る設計」だけ必須、それ以外は本体の自己チェックで可、とルールを書き換える。
2. **reviewer に渡すのは全文ではなく要約**(決定事項・変更するファイル・リスク、1〜2KB)。指摘も「重大のみ、最大 5 件」に上限を付ける。reviewer.md にその制約を書く。
3. **設計書を「現在の決定」と「履歴」に分割**。`phaseNN_design.md` は決定と手順だけ(目安 5KB 以内)、経緯・対応表・レビュー往復は `phaseNN_history.md` に出す。README の索引は決定側だけを指す。
4. reviewer のモデルを sonnet に落とす選択肢を用意する(重大な設計だけ opus)。
5. worker 委任は「並列で動かせる長い作業(複数ファイルのテスト実行、大量の fixture 検査など)」に限定し、1〜2 回のツール呼び出しで終わる作業は委任しないと明記する。
6. コミットメッセージは 1 行 + 本文 3 行以内。詳細は設計書の履歴側に書く。

## 3. 系統C: 「今どこにいるか」を知るコストが高い

### 事実
- `reports/README.md`(約 3.8k tok、35 回改訂)は索引であると同時に 49 個の phase 文書を相互参照している。
- 研究の決まりは `research_policy.md`(約 16k tok)、仮説の状態は `hypothesis_registry.md`(22 回改訂)、期間の使用は `oos_ledger.md`(11 回改訂)に分散。研究フェーズの着手には最低この 3 つ + README が要る。
- 直近の phase53〜58 の設計書は各 11〜22 個の他フェーズを参照しており、芋づる式に読む構造になっている。
- `SUMMARY.md` は phase12 時点で「古い」と明記されているが残っている。

### 改善
1. 1 節の `STATUS.md` にまとめる(現在の研究の段階、Forward の期間ブロック、α の残り、次にやる 1 件)。
2. `research_policy.md` の冒頭に「要約 1 ページ(やってよい/だめの箇条書き 10 行)」を置き、本文は根拠として残す。
3. README の索引は「状態・結論(1行)」列を 60 字以内に制限する(今は 1 行が 200〜400 字で、索引だけで 3.8k tok)。
4. `SUMMARY.md`、`status_2026-10-07.md`、`handoff_2026-10-07.md` など日付付きの文書は `reports/archive/` に移す。

## 4. 系統D: 大きいファイルを事故で読む

### 事実
- `tests/` 約 69 万 tok のうち大半が fixture の HTML(`tests/fixtures/regression/shutuba_202605021211.html` 300KB ≒ 85k tok など、70KB 超が 26 本中 16 本)。
- `config/model_simulation.json` 128KB(約 34k tok)、`src/keiba_ai/cli.py` 84KB(約 25k tok)、`scripts/build_site.py` 52KB、`uv.lock` 250KB。
- `.venv/` と `.pytest_cache/` が worktree の中にある。Grep(ripgrep)は .gitignore で飛ばすが、Read や Glob は飛ばさない。
- 「読んではいけないファイル」の指定が CLAUDE.md にも `.claude/settings.json` にも無い(`.claude/` には agents の 2 ファイルだけ)。
- `E:\Claude\k` の親から作業すると、`ai-docs` と `ai-docs-code` の両方に同じ reports/src/tests があるため、検索結果が全部 2 重になる。
- worktree のブランチ `feature/ui-spec-v1` は `main` と merge base が無い(`git diff main...HEAD` が失敗する)。差分を見ようとしたエージェントが探索を始める。

### 改善
1. `.claude/settings.json` に deny を入れる:
   `Read(./tests/fixtures/**)`, `Read(./config/model_simulation.json)`, `Read(./uv.lock)`, `Read(./.venv/**)`, `Read(./viz/predict_*.html)`, `Read(./viz/site*/**)`。
2. CLAUDE.md に 1 行: 「fixture・model_simulation.json・uv.lock は読まない。中身が必要なときは行範囲か grep の結果だけを使う」。
3. `cli.py`(84KB)と `build_site.py`(52KB)はサブコマンド単位で分割する。設計変更ではなく、読む単位を小さくするのが目的。
4. セッションは必ずどちらか一方のツリーの中で始める(親フォルダで始めない)。
5. worktree は main から切り直すか、ブランチの由来を STATUS.md に書く。

## 5. 優先順位(効果の大きい順)

1. **レビュー工程の見直し**(系統B-1〜3)。フェーズごとに数十万 tok 規模の差が出る。
2. **起動時必読の廃止と STATUS.md の新設**(系統A-1〜3、C-1)。毎セッション 10k〜40k の固定費が消える。
3. **deny リストと「読まないファイル」の明記**(系統D-1〜2)。1 回の事故で 30k〜85k を失うのを防ぐ。
4. **パスの修正と worktree の整理**(系統A-4、D-4〜5)。小さいが毎回効く。
5. 設計書・索引・コミットメッセージの短縮(系統B-6、C-3)。徐々に。

## 6. 変更しないもの

- 研究の決まり(research_policy.md の内容)、凍結、事前登録の仕組みそのものは変えない。変えるのは「どの文書を、誰が、どの長さで読むか」だけ。
- 本案に合わせた `STATUS.md` と改訂版 `CLAUDE.md` の下書きを同じ PR に入れた(系統A-1〜3、B-1〜2・5〜6、C-1、D-2 に対応)。`.claude/settings.json` の Read deny(D-1)と `reviewer.md` の短縮(B-2)も同じ PR に入れた。文書の移動・分割も同じ PR で実施: 指示書.md と日付付き文書を `reports/archive/` へ(A-2、C-4)、OPERATIONS.md の実績・変更履歴を分離(A-5)、phase48 の 17章を `phase48_history.md` へ(B-3)、索引の結論の列を短縮し全文を archive に保存(C-3)、research_policy に 0章の要約(C-2)。
- 既存の他の設計書(phase2・13・14・28・39・42・43 など)は分割していない。「レビューと対応 → v2(1〜N章より優先)」の章が拘束力のある決定を含み、章番号で他の文書から参照されているため、機械的に分けると決定と設計が離れる。分割の決まりは新しい設計書から適用する(CLAUDE.md)。
