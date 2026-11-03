# 運用手順書 (OPERATIONS.md)

> **注意(2026-10-26)**: 本書は 2026-10-02 ごろまでの手順で、古い記述を含む(期待値(EV)は廃止、地方・v3・自動運用はここに無い)。普段の操作は `使い方.md`、常駐の自動運用は `OPERATIONS_LIVE.md`、いまの状態は `STATUS.md` を見る。本書は環境の準備・テスト・バックフィル・凍結のハッシュ(6.1 節)の参考として残す。

本書は、AIエージェントの自動実行に頼らず、開発者自身がターミナルから
手動でセットアップ・テスト・データ取得(バックフィル)を実行するための手順書です。

対象リポジトリ: 競馬AI (keiba-ai)
関連設計文書: [docs/requirements.md](docs/requirements.md) / [docs/scraping_design.md](docs/scraping_design.md) /
[docs/data_spec.md](docs/data_spec.md)

---

## 1. 前提条件

- OS: Windows (PowerShell)
- Python: 3.11以上 (開発時は3.12.10で検証済み)
- パッケージ管理: [uv](https://docs.astral.sh/uv/) (未インストールの場合は後述)

### uvのインストール確認

```powershell
uv --version
```

エラーになる場合は [uv公式サイト](https://docs.astral.sh/uv/getting-started/installation/) の手順でインストールしてください。

---

## 2. 環境セットアップ

リポジトリのルートディレクトリ(`競馬AI`フォルダ)で実行します。

```powershell
cd "c:\Users\kudou\競馬AI"
uv sync --extra dev
```

- `.venv` フォルダに仮想環境が作成され、依存パッケージ(requests, beautifulsoup4, lxml,
  pandas, scikit-learn, playwright, pytest, requests-mock)がインストールされます。
- 2回目以降、依存関係に変更がなければ再実行は不要です(高速にスキップされます)。
- `predict`コマンドでオッズを自動取得する場合(5.4.1節)は、初回のみ以下も
  実行してブラウザバイナリを導入してください(数百MBのダウンロードが発生します)。

```powershell
uv run playwright install chromium
```

---

## 3. テストの実行

コードを変更した場合や、正常に動作するか確認したい場合は必ずテストを実行してください。

```powershell
uv run pytest -v
```

- 2026-11-03 時点で約 1,770 件(閉じた phase のテストは scripts/archive/tests に移して対象外)。全体を回すのは共通のコードを変えたときと、実データで 1 回だけ動かす処理の前。
- 実ネットワークアクセスは一切行いません(全て`requests_mock`等でモック済み)。

特定のファイルだけテストしたい場合:

```powershell
uv run pytest tests/test_cli.py -v
```

---

## 4. データ取得(スクレイピング)の手動実行

**重要な注意事項(必ず読んでください)**

- 本機能は実際にnetkeiba( https://www.netkeiba.com/ )へHTTPアクセスを行います。
- [docs/requirements.md](docs/requirements.md) 3節の方針(レート制限・私的利用・
  再配布禁止)を遵守した実装になっていますが、**短時間に大量実行しないでください**。
- 既定のレート制限は「同一ドメイングループに対し最低3秒間隔・逐次実行のみ」です。
  コード側で強制されますが、`--db`オプションで複数プロセスを並行実行するなど
  意図的にレート制限を回避する使い方はしないでください。
- 1日あたりのリクエスト数上限(既定500件)が設定されています。

### 4.1 単一レースの取得

netkeibaの race_id (12桁、例: `202606040911`) を指定して1レース分を取得・保存します。

```powershell
uv run python -m keiba_ai.cli --db keiba.db fetch-race 202606040911
```

- `keiba.db` という名前でSQLiteデータベースファイルがカレントディレクトリに作成されます
  (既に存在する場合は追記・更新されます)。
- 実行結果として、保存した出走頭数が表示されます。

### 4.2 日付範囲を指定したバックフィル

指定した期間の、Phase1対象4競馬場(東京・中山・京都・阪神)のレース結果を
まとめて取得します。

```powershell
uv run python -m keiba_ai.cli --db keiba.db backfill --from-date 2026-09-27 --to-date 2026-09-27
```

- 内部では以下の流れで処理します:
  1. 指定日の開催レース一覧ページを取得し、対象競馬場のrace_idを発見する
  2. 各race_idについて結果ページを取得・パースし、SQLiteに保存する
- **中断しても安全です**: 同じコマンドを再実行すると、既にデータベースに
  保存済みのレースは自動的にスキップされ、未取得分だけが処理されます
  (チェックポイント機能、docs/scraping_design.md 3.5節参照)。
- 全競馬場を対象にしたい場合は `--all-tracks` を追加してください:

```powershell
uv run python -m keiba_ai.cli --db keiba.db backfill --from-date 2026-09-27 --to-date 2026-09-27 --all-tracks
```

- 複数日にまたがる期間を指定する場合、日数分のレート制限待機が発生するため、
  実行に時間がかかります(目安: 1レースあたり数秒 × レース数)。長期間を
  指定する場合は、小さい範囲に区切って複数回に分けて実行することを推奨します。

### 4.3 取得したデータの確認

SQLiteファイルの中身は、Python標準の `sqlite3` コマンドラインツールや、
以下のようにPythonから確認できます。

```powershell
uv run python -c "import sqlite3; conn = sqlite3.connect('keiba.db'); print(conn.execute('SELECT race_id, race_name, date FROM races').fetchall())"
```

---

## 5. 性能検証(バックテスト)

バックフィルで蓄積したデータに対し、walk-forward方式(未来の情報を使わず、
処理時点までのレースだけでモデルを学習しながら評価する方式)でモデルの
予想精度・回収率を検証できます。

```powershell
uv run python -m keiba_ai.cli --db keiba.db backtest
```

`--model` オプションで強さ推定モデルを切り替えられます(既定は `elo`)。

```powershell
# 候補A1(特徴量ベース: recent_form/track_score/jockey_score、model_candidates.md 2節)
uv run python -m keiba_ai.cli --db keiba.db backtest --model a1
```

出力例:

```
モデル: elo
評価対象レース数: 120 (スキップ: 3)
単勝的中率(◎): 32.5%
馬連的中率(◎-〇): 18.3%
ワイド的中率(◎-△): 45.0%
単勝回収率: 78.2% (賭金 120単位)
予想順位の妥当性(平均順位相関): 0.412
```

- **的中率**: ◎(予想1位)が実際に1着になった割合(単勝)、◎-〇が実際に1-2着を
  占めた割合(馬連、着順不問)、◎-△が実際に1-3着に両方入った割合(ワイド)。
- **回収率**: ◎単勝馬券を1単位ずつ買い続けた場合の払戻÷賭金(100%が収支
  トントン、100%未満はマイナス収支)。単勝オッズが記録されているレースのみ集計対象。
- **順位相関**: 予想順位(スコア降順)と実際の着順の相関係数(-1〜1)。
  高いほど「予想順位がそのまま実際の強さを反映している」ことを示す。
- 評価対象は「出走馬が2頭以上」かつ「全馬のfinish_positionが判明している」
  レースのみです。データ不備のレースは自動的にスキップされます
  (スキップ件数は出力の「スキップ」に表示されます)。
- **モデルの違い**:
  - `elo`(既定): rating.py のEloレーティング。同一馬が複数レースに出走する
    ほど予想精度が上がる(対戦記録の蓄積が必要、コールドスタートに弱い)。
  - `a1`: model.py の候補A1(ヒューリスティック) + features.py で算出した
    recent_form(直近成績)/track_score(同競馬場実績)/jockey_score(騎手実績)
    を使う。馬自身の出走履歴が無くても、騎手の実績等から多少の予想材料が
    得られる点がEloとの違い。ただしデータ蓄積が少ないうちは両モデルとも
    ほぼ初見の馬ばかりになるため、指標に大きな差は出ません。
  - いずれのモデルも、レース数が少ないうちは指標が不安定になりやすいため、
    ある程度の期間・レース数を蓄積してから実行することを推奨します
    (目安: 最低でも数十レース以上)。

### 5.0 実績(2026-10-01 時点)・5.0.1 追加特徴量

- 当時の指標・バグの記録は `reports/archive/OPERATIONS_history_2026-10-14.md` 1節へ移した(2026-10-14)。

### 5.1 バイアス検出レイヤー統合バックテスト(選択的賭け)

`--selective` を付けると、bias.py の統計的検定(Wilson score interval/二項検定/
FDR補正、docs/requirements.md 4.2.1)を使い、「◎(モデルの単勝1位予想)自身の
属性が、市場推定確率(単勝オッズ由来)を統計的に有意に上回るエッジを持つ
レースだけ」賭けた場合の収益性を検証します。

条件は以下の3種類(requirements.md 4.2.1が例示する属性のうち、現行の
entries/racesスキーマから直接算出できるもの)を独立に評価します:
- 枠番(頭数に対する相対位置: 内/中/外)× コース(芝/ダート)
- 馬体重増減(増加/減少/変化なし)× 距離区分(短距離/マイル/中距離/長距離)
- 騎手(jockey_id)

```powershell
uv run python -m keiba_ai.cli --db keiba.db backtest --model a1 --selective
```

出力例:

```
モデル: a1 (バイアスフィルタ有効)
バイアス評価対象レース数(単勝オッズ判明分): 563
エッジ検出で賭けたレース数: 0
  的中率: 0.0%
  回収率: 0.0% (賭金 0単位)
参考: 同じ563レースを全て賭けた場合 → 的中率15.8% / 回収率74.0%
```

- 2026-10-01 時点の結果と解釈(賭けは発生せず)は `reports/archive/OPERATIONS_history_2026-10-14.md` 2節へ移した(2026-10-14)。

### 5.2 距離区分別モデル(2026-10-02追加、第1弾: 中距離特化)

短距離〜マイル(short_mile, 〜1600m)/中距離(middle, 1601〜2400m)/
長距離(long, 2401m〜)それぞれに特化したモデルを作る取り組みの第1弾として、
中距離向けの追加特徴量(track_condition_aptitude/pace_style/weight_burden、
features.py参照)と専用重みプロファイル(model.DISTANCE_CATEGORY_FEATURE_WEIGHTS
["middle"])を用意した。`--distance-category`で対象区分のレースのみを
評価対象にし、`--weights`で重みプロファイルを切り替えられる。

```powershell
# 中距離レースのみを対象に、中距離特化重みで評価する
uv run python -m keiba_ai.cli --db keiba.db backtest --model a1 --weights middle --distance-category middle
```

短距離(short_mile)・長距離(long)向けの専用重みは未整備(今後の課題、
指定した場合は汎用重みにフォールバックする)。

### 5.3 候補A2(ロジスティック回帰)による重み最適化(2026-10-02追加)

候補A1の人手重みに対し、同じ特徴量セットを入力に実際の勝敗を目的変数とした
ロジスティック回帰(scikit-learn)で重みをデータから学習できる
(`src/keiba_ai/optimize.py`)。過学習(in-sample evaluationによる見かけの
改善の誤判定)を防ぐため、**時系列で訓練/検証期間を分割し、検証期間のみで
性能評価する**運用を必須とする。

```powershell
uv run python -m keiba_ai.cli --db keiba.db optimize --distance-category middle
```

2026-10-02 時点の出力例と検証結果は `reports/archive/OPERATIONS_history_2026-10-14.md` 3節へ移した(2026-10-14)。

### 5.4 実際のレース予想(predict、2026-10-02追加)

`backtest`/`optimize`は過去データでの性能検証用ですが、`predict`は**まだ結果が
確定していない実際の次走**の予想を生成します。出馬表(shutuba.html)を取得し、
これまでkeiba.dbに蓄積した全レースからFeatureHistoryを構築した上で、候補A1の
スコアから買い目候補(単勝・馬連・ワイド)を出力します(storageへの保存はしません)。

```powershell
# race_idは12桁(年4桁+競馬場2桁+開催回2桁+開催日次2桁+R番号2桁)
uv run python -m keiba_ai.cli --db keiba.db predict 202605040211

# 中距離特化重み(重みプロファイルはbacktest/optimizeと共通)で予想する
uv run python -m keiba_ai.cli --db keiba.db predict 202605040211 --weights middle
```

race_idが分からない場合は、対象日のレース一覧ページ
(`https://race.netkeiba.com/top/race_list_sub.html?kaisai_date=YYYYMMDD`)
または対象レースのnetkeibaページURLの`race_id=`パラメータを確認してください。

出力例(2026-10-04 東京11R 毎日王冠、実データで検証済み):

```
レース: 毎日王冠 (芝1800m, 17頭, 重み: general)
予想順位:
   ◎ リアライズシリウス: 勝率6.9%
   〇 レイニング: 勝率6.8%
   ▲ アドマイヤクワッズ: 勝率6.6%
   ...(以下、出走馬全頭を勝率降順で表示)
買い目候補:
  ◎ 単勝: リアライズシリウス 確率6.9%(オッズ未取得のためEV計算不可)
  ◎-〇 馬連: リアライズシリウス-レイニング 確率1.0%(オッズ未取得のためEV計算不可)
  ◎-△ ワイド: リアライズシリウス-サトノシャイニング 確率2.9%(オッズ未取得のためEV計算不可)
```

**既知の制約(2026-10-02、実ページ1件を取得し構造検証済み)**:
- 出馬表ページ(shutuba.html)は**枠番・馬番・馬体重・人気**がJavaScript/APIに
  よる後からの差し込み表示のため、静的HTML取得の時点では多くの場合まだ
  確定しておらず値が取得できない(枠順抽選前等)。該当する特徴量
  (track_bias/track_condition_aptitude等)は中立値にフォールバックするため
  予想自体は可能だが、その分精度はやや落ちる。
- 単勝オッズは既定で自動取得を試みます(5.4.1節参照)。自動取得に失敗した
  場合のみ「オッズ未取得のためEV計算不可」と表示されます。
- `RaceData01 の形式を一部解析できませんでした` という警告ログが出ることが
  あるが、これは天候・馬場状態が発走前にはまだ公表されていないための
  既知の挙動でありバグではない(surface/distance_m/directionは正しく
  抽出できている)。
- 予想はkeiba.dbに**蓄積済みのデータのみ**を根拠にする。蓄積データの最終日
  より後の情報(直近の調教・馬体重等)は反映されないため、実際の馬券購入の
  唯一の判断材料にはしないこと(あくまで参考情報)。

#### 5.4.0 【2026-10-02 改修】予想の出力・推奨買い目・見送り判断(最新。5.4.1節の旧記述より優先)

- 詳細: `reports/phase3b_design.md`、`reports/archive/phase3b_report.md`。
- **期待値(EV)は使わない**(2026-10-02 のユーザー決定)。
  - EV のコードは削除した。5.4.1節の EV の説明は古い記述。

**predict の出力**

- 結論: 印は3着内率の順(◎○▲△)。
- 推奨買い目 A(的中率最優先): 券種、買い目、点数、モデル推定の的中率、最有力1点。
- 全馬の推定確率: 勝率 / 連対率 / 3着内率。
- 確率チェック(合計が1/2/3になること、各馬で勝率≦連対率≦3着内率であること)。
- 見送り判断(買い/少額/見送り)と理由。
- レース信頼度(S〜D)。
- 最終結論ブロック。

**オッズ**

- 状態(確定 / 予想 / 手動 / 確認できない)、取得元、取得時刻を必ず表示する。
- 人気(単勝人気)は、**実オッズ(確定または `--odds` の手動入力)のときだけ**表示する。netkeiba の予想オッズは使わない。
- 発売中のオッズは、まだ status を確認できていないため「確認できない」として扱う。

**初回の準備**(どちらも DB を使う。2026-10-02 に実行済み)

```powershell
# キャッシュから払戻・レース条件を構築する(ネットワーク不要。DB に書き込む)
uv run python -m keiba_ai.cli --db keiba.db build-payouts
# 勝率の温度βを推定する(config/calibration.json)
uv run python -m keiba_ai.cli --db keiba.db calibrate --weights general
# 推奨買い目と見送りのバックテスト。見送り・信頼度の基準を config/betting_rules.json に保存する
uv run python -m keiba_ai.cli --db keiba.db backtest-bets
```

**予想の実行**

```powershell
uv run python -m keiba_ai.cli --db keiba.db predict 202605040211
```

**その他**

- 出馬表はキャッシュを使わず、毎回取得する(取消・騎手変更を反映するため)。
- 特徴量は開催日より前のレースだけで作る。開催日は出馬表のタイトルから取る。`--as-of YYYY-MM-DD` で指定することもできる。
- 取消・除外の馬は、オッズ表示から判明したものを確率計算から除く。
- 実行ログは `logs/keiba_ai_YYYYMMDD.log` に出力される。
- アクセス間隔は3秒(出馬表とオッズ描画で共有)。
- git は `%LOCALAPPDATA%\Programs\MinGit\cmd\git.exe` にある(ポータブル版。PATH には入れていない)。

#### 5.4.1 期待値(EV)計算を行うには(2026-10-02追加、2026-10-02に自動化) ※旧記述(EVは2026-10-02に廃止)。5.4.0を優先

EVは `モデルの推定勝率 × 単勝オッズ − 1` で計算します(`betting.expected_value`)。
計算には**単勝オッズ**が必須です。netkeibaは単勝オッズを出馬表
(shutuba.html)・オッズページ(odds/index.html)のどちらも**静的HTMLには含めず、
JavaScript/APIで後から差し込んで表示する**ため(実ページ2種類で検証済み)、
通常のHTTP取得(requests)だけではオッズを取得できません。

**対処(自動・既定で有効)**: `predict`コマンドは既定で、ヘッドレスブラウザ
(Playwright + Chromium)でオッズページ(`odds/index.html`)を実際に描画し、
JS実行後のDOMから単勝オッズを自動抽出します(`src/keiba_ai/odds_fetcher.py`)。
特に追加の操作は不要です。

```powershell
uv run python -m keiba_ai.cli --db keiba.db predict 202605040211
```

出力例(自動オッズ取得が成功した場合):

```
買い目候補:
  ◎ 単勝: リアライズシリウス 確率6.9% EV=-0.76
  ◎-〇 馬連: リアライズシリウス-レイニング 確率1.0%(オッズ未取得のためEV計算不可)
```

- **初回セットアップ**: Playwright本体は`uv sync`で導入されますが、ブラウザ
  バイナリ(Chromium)は別途1回だけダウンロードが必要です。

```powershell
uv run playwright install chromium
```

- 自動取得は出馬表取得(3秒待機)の後にさらに描画待機(数秒)が必要なため、
  `predict`コマンドの実行に10〜20秒程度かかります(`fetch-race`や`backtest`
  より時間がかかるのは正常です)。
- 自動取得に失敗した場合(Playwright未導入、ネットワークエラー、ページ構造
  変化等)は警告ログを出し、EVなしで予想は継続されます。そのような場合や、
  自動取得の値を上書きしたい場合は、`--odds`オプションで人間が別途確認した
  値を手動指定できます(馬番ではなく**馬名**をキーにします。馬番は枠順抽選前
  は未確定になるため)。

```powershell
uv run python -m keiba_ai.cli --db keiba.db predict 202605040211 --odds "リアライズシリウス=6.5"
```

- 自動取得を無効化したい場合(Playwright未導入の環境、起動を速くしたい場合等)
  は `--no-auto-odds` を指定してください。
- `--odds`・自動取得いずれも**単勝のEVのみ**に反映されます(馬連・ワイドの
  EVには該当する組番オッズを与える仕組みがまだ無いため、現状は「オッズ未取得
  のためEV計算不可」のままです。今後の拡張候補)。
- 入力した馬名(`--odds`)が出走馬の中に見つからない場合は警告ログが出ますが、
  処理は継続されます(スペルミス等のチェックに利用してください)。
- ヘッドレスブラウザによるページ描画も、PoliteFetcherと同じ礼儀正しさの方針
  (レート制限・User-Agent明示)を踏襲しています。1回の予想につき1ページの
  描画のみに留めてください(ループでの連続実行等は避けること)。

---

## 6. 既知の制約

> 2026-11-03: この節の箇条は 10/02 ごろの記述。オッズ(発売中・時系列 0B41)の取得、A1・v2・v3 のモデル、当日の偏りはその後に作った(`reports/README.md`)。

- `parse_race_result` で抽出される `race["date"]` は、実際のレース結果ページの
  構造上、常にNoneになります(ページ内に明示的な日付表記が見当たらなかったため)。
  `backfill`コマンド経由で取得した場合は処理対象日付で自動補完されるため問題
  ありませんが、`fetch-race` で単発取得した場合は日付が未設定になります。
- 馬プロフィールページ(`parse_horse_profile`)は、実際のnetkeibaページでの
  動作検証がまだ完了していません(合成フィクスチャでのみ検証済み)。
- オッズページ(`odds/index.html`)の取得・パースは未実装です。
- バックテストの強さ推定モデルはEloレーティングのみ(候補A1ヒューリスティックや
  GBMとの比較はdocs/model_candidates.mdの条件付きゲートに従い今後検討)。
- バイアス検出レイヤー(requirements.md 4.2.1)はバックテストにまだ組み込まれて
  いません(統計ロジック自体はsrc/keiba_ai/bias.pyで実装・テスト済み)。

### 6.1 ブランチの切り替えと凍結のハッシュ(2026-10-15 追加、phase65)

- **本体の作業ツリー(`C:\Users\kudou\競馬AI`)では、ファイルの集合が違うブランチ(`docs-only`・`docs-main` など)へ切り替えない。**
  GitHub に送るときは、別の worktree(`git worktree add <別のフォルダ> <ブランチ>`)か一時のクローンで行う。
- **2026-11-03 の追記(phase188)**: 今は `.gitattributes` に `* -text` を入れ、git は改行を変換しない(作業ツリーのバイトのまま)。
  下の「`.gitattributes` は無い」「git の設定で直すことはしない」は phase188 より前の記述。固定のハッシュの見張りは
  `uv run python scripts/pin_guard.py check`(コミット前のフックでも動く)。別のブランチへの切り替えを避ける決まりはそのまま。
- 理由(phase188 より前): git の設定が `core.autocrlf=true`(MinGit の system の設定)で、`.gitattributes` は無い。
  切り替えで消えたファイルを git が作り直すと CRLF で書かれる。凍結の記録(`reports/model_freeze.json`)は
  作業ツリーの生のバイトのハッシュで、LF と CRLF のファイルが混ざっているため、作り直されると中身が同じでもハッシュが変わる。
  - main の区分の `src/keiba_ai/pace.py`・`probabilities.py`・`calibration.py` は LF。作り直されると `weekend_batch.py` の照合で一括の予想が中止される。
  - H006 の判定の `scripts/track_bias_check.py`(ハッシュを事前登録)も LF。
- 2026-10-14 00:27 の `docs-only` ⇔ `main` の切り替えで `config/course_master.json`・`pace_accuracy.json` が CRLF になった
  (中身は同じ)。2026-10-15 に LF に戻し、凍結の記録のハッシュと一致することを確かめた(凍結の記録は変えていない)。
- git の設定(`core.autocrlf` の変更・`.gitattributes` の追加)で直すことはしない(混在しているので、どちらにそろえても反対側のハッシュが崩れる)。

---

## 7. トラブルシューティング

| 症状 | 対処 |
|---|---|
| `uv: コマンドが見つかりません` | uvをインストールしてください(1節参照) |
| `uv sync` が失敗する | `.venv` フォルダを削除してから再実行してください |
| テストが失敗する | `uv run pytest -v` の出力を確認し、変更したコードを見直してください |
| バックフィルが途中で止まる | エラーログを確認の上、同じコマンドを再実行してください(取得済み分はスキップされ、続きから再開します) |
| 取得したデータの件数が0件 | 指定した日付に対象競馬場のレース開催がなかった可能性があります(平日や開催がない週末等) |
| バックテストの評価対象レース数が0件 | バックフィルを先に実行してデータを蓄積してください |

---

## 8. 変更履歴

- v0.1〜v0.2(2026-10-01)は `reports/archive/OPERATIONS_history_2026-10-14.md` 4節。以後の変更は git log と各フェーズの設計書を見る。
