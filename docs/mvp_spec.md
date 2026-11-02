# 競馬AI MVP仕様書 (v0.1)

> 2026-09-30 時点の初期の設計。以後の決定は反映していない。いまの状態は `STATUS.md`、各決定は `reports/phaseNN_*design.md` を見る(2026-10-26 注記)。

> 本書は [requirements.md](./requirements.md) の要件定義を実装者向けに具体化したものです。
> ビジネス要件・方針の一次情報は requirements.md を参照し、本書はインターフェース仕様を定めます。

## 1. MVPのゴール
3か月で「JRA東京・京都・阪神・中山の出走馬に対し、期待値ベースの買い目候補を提示できる」
最小構成を完成させる。自動購入は行わない。

## 2. スコープ外(Non-goals)
- 自動購入・資金管理
- JRA以外の競馬場(地方競馬はPhase2で検討)
- リアルタイム(発走直前秒単位)のオッズ追跡
- モバイルアプリ化(Webアプリは将来検討、MVPはCLI/ローカル実行)

## 3. システム構成(論理コンポーネント)

```mermaid
flowchart LR
    A[スクレイパー\nscraping_design.md] --> B[(ローカルDB\ndata_spec.md)]
    B --> C[特徴量生成]
    C --> D[基本スコアモデル\nmodel_candidates.md]
    D --> E[バイアス補正レイヤー\nrequirements.md 4.2.1]
    E --> F[Harville/Plackett-Luce\n変換 requirements.md 4.3]
    F --> G[EVランキング\n買い目提示]
```

## 4. コアインターフェース仕様

### 4.1 `HorseRaceAdvisor.predict_top_horses`
現在 TDD で先行実装しているエントリポイント(`tests/test_model.py`)。

```python
class HorseRaceAdvisor:
    def predict_top_horses(
        self,
        races: list[dict],
        top_n: int = 3,
    ) -> list[dict]:
        """
        races: [{"race_id": str, "horses": [{"name": str, "recent_form": float,
                 "track_score": float, "jockey_score": float, ...}, ...]}]
        戻り値: races[0]["horses"] を予想スコア降順に並べ替えたリスト(上位top_n件)。
                各要素に "score" キーを付与する。
        """
```

- **入力**: 現状は簡略化された特徴量(recent_form, track_score, jockey_score)。
  実データ連携時は data_spec.md の `entries` テーブル由来の特徴量に拡張する。
- **出力契約**: スコア降順ソート。同点時は入力順を保持(安定ソート)。
- **将来拡張**: `predict_bet_recommendations(race, odds) -> BetRecommendation` を追加し、
  4.3節の出力形式(◎単勝xx% ◎-〇馬連vv% ◎-△ワイドzz%)を返す。本MVPでは
  `predict_top_horses` を土台として段階的に拡張する。

### 4.2 買い目推奨の出力スキーマ(将来インターフェース、設計メモ)
```python
@dataclass
class BetSuggestion:
    bet_type: str          # "単勝" | "複勝" | "馬連" | "ワイド" | "三連複" 等
    combination: list[str] # 馬名 or 馬番のリスト
    probability: float     # 的中確率
    expected_value: float | None  # オッズ既知時のみ。EV = probability * odds - 1
    mark: str              # "◎" | "〇" | "▲" | "△" 等の印

@dataclass
class RacePrediction:
    race_id: str
    horse_scores: list[dict]     # 各馬のwin/top2/top3確率(バイアス補正後)
    suggestions: list[BetSuggestion]
```

## 5. 受け入れ基準(MVP完了の定義)
1. `tests/test_model.py` の既存テストが通過する(基本スコアモデルの土台)。
2. data_spec.md 記載のスキーマで、netkeiba由来のレース結果を最低1開催分ローカルDBに保存できる。
3. 保存したデータから4.1のインターフェースを用いてスコアリングが実行できる。
4. バイアス検出レイヤー(4.2.1)が最低1パターンを統計的有意性検定付きで検出できる
   (パターンが見つからない場合も「検定ロジックが正しく動作すること」を確認できればよい)。
5. 単勝・複勝・馬連・ワイド・三連複のいずれかについて、EVベースのランキング出力ができる。

## 6. 開発プロセス(マルチロール運用)
- **設計対話・レビュー役**: 上位モデルによる要件定義・設計妥当性レビュー(本セッションの主担当)。
- **単純作業・情報収集役**: サブエージェントに委任(サイト構造調査、定型コード生成、データ一覧の下調べ等)。
- 両役の実体は同一基盤だが、役割を分離して運用することで設計の見落としを減らす。
- 疑問点・重要な意思決定はユーザーに確認する。

## 7. 変更履歴
- v0.1 (2026-09-30): 初版。requirements.md の内容を実装者向けに具体化。
