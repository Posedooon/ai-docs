"""候補A2: ロジスティック回帰による特徴量重みのデータ駆動最適化。

候補A1(model.py)の重み(_FEATURE_WEIGHTS/_MIDDLE_DISTANCE_FEATURE_WEIGHTS等)は
人手で設定しており最適化を行っていない(候補A1の設計方針どおり)。本モジュールは
docs/model_candidates.md 3節の候補A2として、同じ特徴量セット
(features.FeatureHistory.get_features()が返す9特徴量)を入力に、実際の勝敗
(1着=1/それ以外=0)を目的変数としたロジスティック回帰で重みを学習する。

**重要な設計上の注意(過学習・winner's curseの防止)**:
学習データの生成はwalk-forward方式(各レースの特徴量は、そのレースより前の
蓄積のみを使うfeatures.FeatureHistory.get_features())のため、特徴量自体に
ルックアヘッドバイアスは無い。しかし「学習に使ったのと同じ期間のデータで
性能評価する」と、ロジスティック回帰がそのデータのノイズに適合しただけの
見かけの改善(過学習)を「効果あり」と誤判定するリスクがある
(docs/model_candidates.md 9節、GPT-Terraレビュー指摘の"winner's curse"と同根)。
そのため、build_training_rows()で生成した行は必ずsplit_rows_chronologically()
で時系列の訓練/検証期間に分割し、**訓練期間のみ**でfit_logistic_regression_advisor()
を学習し、**検証期間のみ**でevaluate_advisor_on_rows()による性能評価を行うこと。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from keiba_ai import storage
from keiba_ai.features import FeatureHistory
from keiba_ai.features import distance_category as _distance_category
from keiba_ai.model import HorseRaceAdvisor

# features.FeatureHistory.get_features()が返す特徴量名(固定順序でベクトル化するため)。
FEATURE_NAMES: tuple[str, ...] = (
    "recent_form",
    "track_score",
    "jockey_score",
    "time_index",
    "track_bias",
    "course_aptitude",
    "track_condition_aptitude",
    "pace_style",
    "weight_burden",
)


@dataclass
class TrainingRow:
    """1頭・1レース分の学習データ行(pre-race特徴量 + 実際の勝敗)。"""

    race_id: str
    date: str | None
    horse_key: str
    features: dict[str, float]
    label: int
    win_odds: float | None
    finish_position: int | None = None  # calibration.py の3着内確率の評価用


def _fetch_races_ordered(conn: sqlite3.Connection) -> list[str]:
    """backtest._fetch_races_orderedと同じ並び順(日付順、未設定は末尾)。"""
    conn.row_factory = sqlite3.Row
    with_date = conn.execute(
        "SELECT race_id FROM races WHERE date IS NOT NULL ORDER BY date, race_id"
    ).fetchall()
    without_date = conn.execute(
        "SELECT race_id FROM races WHERE date IS NULL ORDER BY race_id"
    ).fetchall()
    return [row["race_id"] for row in (*with_date, *without_date)]


def build_training_rows(
    conn: sqlite3.Connection, distance_category: str | None = None
) -> list[TrainingRow]:
    """walk-forward方式で各レース・各出走馬のpre-race特徴量と実際の勝敗を収集する。

    backtest.run_walk_forward_backtestのa1分岐と同じ特徴量算出・履歴更新ロジックを
    用いる(ルックアヘッド防止のため、特徴量はそのレースより前の蓄積のみを参照)。
    distance_categoryを指定すると、該当区分のレースの行のみ収集するが、
    履歴蓄積(feature_history.update)は対象外のレースも含め全レースで実施する
    (recent_form等は距離を問わず学習するため、backtest.pyと同じ設計)。
    戻り値はレース処理順(≒時系列順)に並んでいるため、split_rows_chronologically()
    でそのままスライスして訓練/検証期間に分割できる。
    """
    feature_history = FeatureHistory()
    rows: list[TrainingRow] = []

    for race_id in _fetch_races_ordered(conn):
        entries = storage.get_entries_for_race(conn, race_id)
        if len(entries) < 2:
            continue

        horse_keys = [entry.get("horse_id") or str(entry.get("horse_number")) for entry in entries]
        finish_positions = [entry.get("finish_position") for entry in entries]
        if any(fp is None for fp in finish_positions) or len(set(horse_keys)) != len(horse_keys):
            continue

        race = storage.get_race(conn, race_id)
        track_code = race.get("track_code") if race else None
        surface = race.get("surface") if race else None
        race_date = race.get("date") if race else None
        distance_m = race.get("distance_m") if race else None
        direction = race.get("direction") if race else None
        track_condition = race.get("track_condition") if race else None
        head_count = len(entries)

        matches_category = (
            distance_category is None or _distance_category(distance_m) == distance_category
        )

        features_by_key = {
            key: feature_history.get_features(
                key,
                entry.get("jockey_name"),
                track_code,
                post_position=entry.get("post_position"),
                surface=surface,
                date=race_date,
                head_count=head_count,
                distance_m=distance_m,
                direction=direction,
                track_condition=track_condition,
                weight_carried=entry.get("weight_carried"),
            )
            for key, entry in zip(horse_keys, entries)
        }

        if matches_category:
            for key, entry, finish_position in zip(horse_keys, entries, finish_positions):
                rows.append(
                    TrainingRow(
                        race_id=race_id,
                        date=race_date,
                        horse_key=key,
                        features=features_by_key[key],
                        label=1 if finish_position == 1 else 0,
                        win_odds=entry.get("win_odds"),
                        finish_position=finish_position,
                    )
                )

        for key, entry, finish_position in zip(horse_keys, entries, finish_positions):
            feature_history.update(
                key,
                entry.get("jockey_name"),
                track_code,
                finish_position,
                head_count,
                time_seconds=entry.get("time"),
                surface=surface,
                distance_m=distance_m,
                track_condition=track_condition,
                date=race_date,
                post_position=entry.get("post_position"),
                direction=direction,
                passing_order=entry.get("passing_order"),
                weight_carried=entry.get("weight_carried"),
            )

    return rows


def split_rows_chronologically(
    rows: list[TrainingRow], train_fraction: float = 0.7
) -> tuple[list[TrainingRow], list[TrainingRow]]:
    """rowsを前半train_fraction/後半(1-train_fraction)の時系列2分割にする。

    build_training_rows()の戻り値は既にレース処理順(≒時系列順)なので、
    並べ替えずそのままインデックスでスライスするだけでよい
    (docs/model_candidates.md 6節の時系列CVの簡易版、開催単位ではなく件数単位)。
    """
    if not 0.0 < train_fraction < 1.0:
        raise ValueError(f"train_fraction must be in (0, 1), got {train_fraction!r}")
    split_index = int(len(rows) * train_fraction)
    return rows[:split_index], rows[split_index:]


class LogisticRegressionAdvisor(HorseRaceAdvisor):
    """候補A2: ロジスティック回帰で学習した重みによるスコアリング。

    HorseRaceAdvisor._score()をオーバーライドするため、backtest.pyの
    advisor引数(HorseRaceAdvisor互換のduck typing)にそのまま渡せる。
    """

    def __init__(self, sk_model, feature_names: tuple[str, ...] = FEATURE_NAMES) -> None:
        super().__init__(feature_weights={})  # 未使用(_scoreをオーバーライドするため)
        self._model = sk_model
        self._feature_names = feature_names

    def _score(self, horse: dict) -> float:
        from keiba_ai.features import DEFAULT_SCORE

        vector = [[horse.get(name, DEFAULT_SCORE) for name in self._feature_names]]
        return float(self._model.predict_proba(vector)[0][1])

    def coefficients(self) -> dict[str, float]:
        """学習された係数(解釈用、重み付き線形和とは異なりそのまま合計1にはならない)。"""
        return dict(zip(self._feature_names, self._model.coef_[0]))


def fit_logistic_regression_advisor(
    train_rows: list[TrainingRow], feature_names: tuple[str, ...] = FEATURE_NAMES
) -> LogisticRegressionAdvisor:
    """訓練期間のTrainingRowからロジスティック回帰モデルを学習する。

    scikit-learnが未インストールの場合はImportErrorを送出する(pyproject.tomlの
    依存関係にscikit-learnを追加済み、uv syncで導入される)。
    """
    from sklearn.linear_model import LogisticRegression

    x = [[row.features.get(name, 0.5) for name in feature_names] for row in train_rows]
    y = [row.label for row in train_rows]
    sk_model = LogisticRegression(max_iter=1000)
    sk_model.fit(x, y)
    return LogisticRegressionAdvisor(sk_model, feature_names)


@dataclass
class RowEvaluationReport:
    """TrainingRowの集合に対するadvisorの性能評価(race_idでグルーピングして集計)。"""

    races_evaluated: int = 0
    win_hits: int = 0
    win_stake: float = 0.0
    win_payout: float = 0.0

    @property
    def win_hit_rate(self) -> float:
        return self.win_hits / self.races_evaluated if self.races_evaluated else 0.0

    @property
    def win_roi(self) -> float:
        return self.win_payout / self.win_stake if self.win_stake else 0.0


def evaluate_advisor_on_rows(rows: list[TrainingRow], advisor: HorseRaceAdvisor) -> RowEvaluationReport:
    """同一race_idの行をまとめ、advisorのスコアが最も高い馬(◎)の単勝的中率・回収率を集計する。

    rowsはbuild_training_rows()が生成したpre-race特徴量なのでルックアヘッドは無い。
    """
    report = RowEvaluationReport()
    races: dict[str, list[TrainingRow]] = {}
    for row in rows:
        races.setdefault(row.race_id, []).append(row)

    for race_rows in races.values():
        if len(race_rows) < 2:
            continue
        scored = [(row, advisor.score(row.features)) for row in race_rows]
        top_row, _ = max(scored, key=lambda pair: pair[1])

        report.races_evaluated += 1
        if top_row.label == 1:
            report.win_hits += 1
        if top_row.win_odds is not None:
            report.win_stake += 1.0
            if top_row.label == 1:
                report.win_payout += top_row.win_odds

    return report
