"""候補A1(model.py)向けの特徴量エンジニアリング。

storageに蓄積された過去レース結果から、HorseRaceAdvisorが要求する
recent_form/track_score/jockey_score/time_index/track_bias を算出する。
walk-forwardバックテスト(backtest.py)でのルックアヘッドバイアス防止のため、
get_features()は「現時点までに確定した過去レースの蓄積」のみを参照し、
update()でレース結果確定後に初めて反映する(rating.EloRatingSystemと同じ運用順序)。

スコアの定義 (docs/mvp_spec.md 4.1 「実データ連携時はentriesテーブル由来の
特徴量に拡張する」に対応):
- recent_form: 直近N走の着順を0(最下位)〜1(1着)に正規化した平均値
- track_score: 同一競馬場(track_code)での正規化着順の平均値
  (同競馬場での実績が無い馬はrecent_formで代替する)
- jockey_score: その騎手の直近N走(騎乗馬を問わない)の正規化着順の平均値
- time_index: 通称「タイム指数」の簡易版。同条件(surface×distance_m×
  track_condition)での走研時間の平均・標準偏差(蓄積済みデータのみ使用)に対する
  その馬の走研時間のZスコア(速いほど高くなるよう符号反転)を0-1にスケーリングした直近
  N走の平均値。同条件の蓄積がまだ少ない(count<2)場合は比較基準が作れないため
  その走研はスコア化しない
- track_bias: その日の「トラックバイアス」(馬場の状態・加減・コース取りにより
  特定の枠番が有利/不利になる現象)を、同日・同競馬場・同コースですでに確定した
  レースの結果(枠番を内/中/外の3群に分けた値ごとの勝率)から推定した特徴量。
  その馬の枠番が属する群がその日これまでにどれだけ勝っているか(勝率)を返す。
  同日・同条件の蓄積がまだ少ない(最低サンプル数未満)場合は中立値を返す
  (その日の最初の数レースは必ず中立値になる)。
- course_aptitude: 「コース適性」(requirements.md 4.2「特徴量: 近走成績、コース適性、
  騎手成績、斤量、馬場状態等」で当初から計画されていたが未実装だった特徴量)。
  track_score が競馬場(track_code)単位の実績なのに対し、course_aptitudeは
  コース形態(surface×distance_bucket×direction、例: 芝・マイル・右回り)単位の
  その馬自身の正規化着順平均値。競馬場をまたいでも同じコース形態なら実績を
  参照できる(例: 東京芝マイルの実績が無くても中山芝マイルの実績があれば使える)。
  同コース形態での実績が無い馬はrecent_formで代替する。
- track_condition_aptitude: 「馬場適性」(距離区分別モデルの第1弾=中距離向け、
  2026-10-02追加)。同一の馬場状態(良/稍重/重/不良)でのその馬自身の正規化着順
  平均値。time_indexは集団(同条件の全馬)のベースラインとの比較なのに対し、
  こちらはその馬自身がその馬場状態を得意とするかを直接表す。同馬場状態での実績が
  無い馬はrecent_formで代替する。
- pace_style: 「脚質」(ペース配分能力、中距離モデル向け追加)。過去走のpassing_order
  (通過順位、ハイフン区切りの文字列)から、最初のコーナーから最終コーナーまでの
  順位向上度(差し足の強さ)を頭数に対する割合で正規化し、0-1にスケーリングした
  直近N走平均(0.5=位置維持、高いほど差し足タイプ)。passing_orderが未知の馬は
  中立値(DEFAULT_SCORE)。
- weight_burden: 「斤量負担」(requirements.md当初計画の「斤量」、中距離モデル向け追加)。
  その馬自身の過去の斤量(weight_carried)平均と比べ、今回の斤量が軽いほど高く
  (重いほど低く)なるスコア。斤量は発走前に公表されるため、get_features()の
  入力として与えてよい(ルックアハッドにはならない)。履歴が無い馬は中立値。
初出走の馬・騎手・初データの条件は中立値(DEFAULT_SCORE)を返す
(未知のため有利/不利どちらにも倒さない)。

**既知の簡略化**: 実際の「タイム指数」(JRA-VAN等)は競馬場ごとのコース特性も
考慮するが、本実装は track_code を含めず surface×distance_m×track_conditionのみで
条件を区切る(Phase1が4場のみでサンプルが分散しすぎないようにするための割り切り)。
トラックバイアスは枠番のみを考慮し(脱走・元人気などの脱質情報は未対応)、
日をまたいだ持越し(前日以前の影響)も考慮しない(日単位でリセット)。
pace_styleは通過順位のコーナー数(2〜4)の違いを正規化で吸収しているが、
途中の順位変動(ペース配分)の詳細は捕捉しない(最初→最終の差分のみ)。
"""

from __future__ import annotations

from collections import defaultdict

DEFAULT_SCORE = 0.5
_RECENT_FORM_WINDOW = 5
_MIN_TRACK_BIAS_SAMPLE = 3


def _normalized_position_score(finish_position: int, head_count: int) -> float:
    """着順を0(最下位)〜1(1着)の範囲に正規化する。"""
    if head_count <= 1:
        return 1.0
    return max(0.0, (head_count - finish_position) / (head_count - 1))


def distance_bucket(distance_m: int | None) -> str:
    """距離区分 (requirements.md 4.2.1「馬体重・増減×距離区分」の距離側)。
    bias.py条件抽出・course_aptitude算出用の細かい4区分(sprint/mile/intermediate/long)。
    distance_category()とは区分境界も用途も異なるので混同しないこと。"""
    if distance_m is None:
        return "unknown"
    if distance_m <= 1400:
        return "sprint"
    if distance_m <= 1800:
        return "mile"
    if distance_m <= 2200:
        return "intermediate"
    return "long"


def distance_category(distance_m: int | None) -> str:
    """距離区分別モデル(2026-10-02〜)用の粗い3区分。

    短距離〜マイル(short_mile, 〜1600m)/中距離(middle, 1601〜2400m)/
    長距離(long, 2401m〜)。ユーザー指定の区分に対応し、distance_bucket()の
    4区分(bias.py/course_aptitude用)とは目的も境界値も異なる独立した分類器。
    """
    if distance_m is None:
        return "unknown"
    if distance_m <= 1600:
        return "short_mile"
    if distance_m <= 2400:
        return "middle"
    return "long"


def post_position_group(post_position: int | None, head_count: int | None) -> str:
    """頭数に対する相対位置で枠番を内/中/外の3群に分ける
    (requirements.md 4.2.1「枠番・馬番×頭数×コース」に対応)。"""
    if post_position is None or not head_count or head_count <= 1:
        return "unknown"
    ratio = (post_position - 1) / (head_count - 1)
    if ratio <= 1 / 3:
        return "inner"
    if ratio >= 2 / 3:
        return "outer"
    return "middle"


def body_weight_diff_bucket(diff: int | None) -> str:
    """馬体重増減の区分 (requirements.md 4.2.1「馬体重・増減×距離区分」の増減側)。"""
    if diff is None:
        return "unknown"
    if diff >= 3:
        return "increase"
    if diff <= -3:
        return "decrease"
    return "stable"


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _position_gain_score(passing_order: str | None, head_count: int | None) -> float | None:
    """通過順位(例: "7-6-5-3")から最初→最終コーナーの順位向上度を0-1に正規化する。

    0.5=順位維持、1.0に近いほど終盤で大きく差を詰めた(差し/追込タイプ)、
    0.0に近いほど終盤で順位を落とした(前が止まった/スタミナ切れ)ことを示す。
    passing_orderが無い・解析できない・頭数が2未満の場合はNoneを返す。
    """
    if not passing_order or not head_count or head_count <= 1:
        return None
    try:
        positions = [int(p) for p in passing_order.split("-") if p]
    except ValueError:
        return None
    if not positions:
        return None
    first, last = positions[0], positions[-1]
    gain = (first - last) / (head_count - 1)
    gain = max(-1.0, min(1.0, gain))
    return 0.5 + gain / 2.0


def _weight_burden_score(weight_carried: float, history: list[float]) -> float:
    """今回の斤量を、その馬の過去の平均斤量と比較し0-1に正規化する。

    平均より軽いほど高いスコア(+5kg以上重い→0.0、同じ→0.5、-5kg以上軽い→1.0)。
    履歴が無い場合はDEFAULT_SCORE(呼び出し側で判定)。
    """
    baseline = _mean(history)
    diff = max(-5.0, min(5.0, weight_carried - baseline))
    return 0.5 - diff / 10.0


def _welford_update(stats: dict[str, float], value: float) -> None:
    """Welfordのオンラインアルゴリズムで平均・分散を逐次更新する
    (全データを保持せずに数値的に安定した平均・分散を計算できる)。"""
    stats["count"] += 1
    delta = value - stats["mean"]
    stats["mean"] += delta / stats["count"]
    delta2 = value - stats["mean"]
    stats["m2"] += delta * delta2


def _time_index_from_z(time_seconds: float, stats: dict[str, float] | None) -> float | None:
    """走研時間を同条件の蓄積(平均・標準偏差)と比較し。0-1の指数に変換する。

    蓄積が無い(stats is None)か2件未満(分散が計算できない)の場合はNoneを返す
    (呼び出し側はその走研をtime_index履歴に含めない)。
    """
    if stats is None or stats["count"] < 2:
        return None
    variance = stats["m2"] / stats["count"]
    std = variance**0.5
    if std == 0:
        return None
    z = (stats["mean"] - time_seconds) / std  # 速い(time_secondsが小さい)ほどzが大きくなる
    scaled = 0.5 + z / 6.0  # ±3標準偏差をおおむね0〜1の範囲に割り当てる
    return max(0.0, min(1.0, scaled))


class FeatureHistory:
    """horse_id/jockey_name/track_codeごとの過去成績を蓄積し、特徴量を算出する。"""

    def __init__(self, recent_form_window: int = _RECENT_FORM_WINDOW) -> None:
        self._window = recent_form_window
        self._horse_history: dict[str, list[float]] = defaultdict(list)
        self._horse_track_history: dict[tuple[str, str], list[float]] = defaultdict(list)
        self._jockey_history: dict[str, list[float]] = defaultdict(list)
        self._horse_time_index_history: dict[str, list[float]] = defaultdict(list)
        self._time_condition_stats: dict[tuple, dict[str, float]] = {}
        # (track_code, surface, date) -> {post_position_group: {"wins": n, "total": n}}
        self._track_bias_stats: dict[tuple, dict[str, dict[str, int]]] = {}
        # (horse_id, surface, distance_bucket, direction) -> 正規化着順のリスト
        self._horse_course_history: dict[tuple, list[float]] = defaultdict(list)
        # (horse_id, track_condition) -> 正規化着順のリスト
        self._horse_track_condition_history: dict[tuple, list[float]] = defaultdict(list)
        # horse_id -> pace_styleスコア(0-1)のリスト
        self._horse_pace_style_history: dict[str, list[float]] = defaultdict(list)
        # horse_id -> 過去の斤量(weight_carried)のリスト
        self._horse_weight_carried_history: dict[str, list[float]] = defaultdict(list)

    def condition_run_count(self, horse_id: str, track_condition: str | None) -> int:
        """その馬場状態での過去の出走数(馬場切替の表示用、phase8 3.3)。"""
        if not track_condition:
            return 0
        return len(self._horse_track_condition_history.get((horse_id, track_condition), ()))

    def get_features(
        self,
        horse_id: str,
        jockey_name: str | None,
        track_code: str | None,
        *,
        post_position: int | None = None,
        surface: str | None = None,
        date: str | None = None,
        head_count: int | None = None,
        distance_m: int | None = None,
        direction: str | None = None,
        track_condition: str | None = None,
        weight_carried: float | None = None,
    ) -> dict[str, float]:
        """評価対象レースより前の蓄積のみから各特徴量を算出する。

        post_position/surface/date/head_countはtrack_bias算出用のキーワード専用引数
        (省略時はtrack_biasが中立値になる)。distance_m/directionはsurfaceと合わせて
        course_aptitude算出用(省略時はcourse_aptitudeがrecent_formと同値になる)。
        track_conditionはtrack_condition_aptitude算出用、weight_carried(今回の
        申告斤量、発走前に公表済みのため入力として与えてよい)はweight_burden算出用
        (いずれも省略時は中立値)。
        """
        recent = self._horse_history.get(horse_id)
        recent_form = _mean(recent[-self._window:]) if recent else DEFAULT_SCORE

        track_history = self._horse_track_history.get((horse_id, track_code)) if track_code else None
        track_score = _mean(track_history) if track_history else recent_form

        jockey_history = self._jockey_history.get(jockey_name) if jockey_name else None
        jockey_score = _mean(jockey_history[-self._window:]) if jockey_history else DEFAULT_SCORE

        time_history = self._horse_time_index_history.get(horse_id)
        time_index = _mean(time_history[-self._window:]) if time_history else DEFAULT_SCORE

        track_bias = DEFAULT_SCORE
        if track_code and surface and date and head_count:
            day_stats = self._track_bias_stats.get((track_code, surface, date))
            if day_stats:
                group = post_position_group(post_position, head_count)
                group_stats = day_stats.get(group)
                if group_stats and group_stats["total"] >= _MIN_TRACK_BIAS_SAMPLE:
                    track_bias = group_stats["wins"] / group_stats["total"]

        course_aptitude = recent_form
        if surface and direction:
            course_history = self._horse_course_history.get(
                (horse_id, surface, distance_bucket(distance_m), direction)
            )
            if course_history:
                course_aptitude = _mean(course_history)

        track_condition_aptitude = recent_form
        if track_condition:
            condition_history = self._horse_track_condition_history.get((horse_id, track_condition))
            if condition_history:
                track_condition_aptitude = _mean(condition_history)

        pace_style_history = self._horse_pace_style_history.get(horse_id)
        pace_style = _mean(pace_style_history[-self._window:]) if pace_style_history else DEFAULT_SCORE

        weight_burden = DEFAULT_SCORE
        if weight_carried is not None:
            weight_history = self._horse_weight_carried_history.get(horse_id)
            if weight_history:
                weight_burden = _weight_burden_score(weight_carried, weight_history)

        return {
            "recent_form": recent_form,
            "track_score": track_score,
            "jockey_score": jockey_score,
            "time_index": time_index,
            "track_bias": track_bias,
            "course_aptitude": course_aptitude,
            "track_condition_aptitude": track_condition_aptitude,
            "pace_style": pace_style,
            "weight_burden": weight_burden,
        }

    def has_history(self, horse_id: str) -> bool:
        """この馬の過去走が蓄積に存在するか(見送り判断の「過去データ不足」判定用)。"""
        return bool(self._horse_history.get(horse_id))

    def update(
        self,
        horse_id: str,
        jockey_name: str | None,
        track_code: str | None,
        finish_position: int,
        head_count: int,
        *,
        time_seconds: float | None = None,
        surface: str | None = None,
        distance_m: int | None = None,
        track_condition: str | None = None,
        date: str | None = None,
        post_position: int | None = None,
        direction: str | None = None,
        passing_order: str | None = None,
        weight_carried: float | None = None,
    ) -> None:
        """レース結果確定後に呼び出し、蓄積へ反映する(以降のget_featuresに影響する)。

        time_seconds/surface/distance_m/track_conditionはtime_index用、
        date/post_position(+surface/head_count)はtrack_bias用、
        surface/distance_m/directionはcourse_aptitude用、track_conditionは
        track_condition_aptitude用、passing_orderはpace_style用、weight_carriedは
        weight_burden用(いずれも省略可)。
        """
        score = _normalized_position_score(finish_position, head_count)
        self._horse_history[horse_id].append(score)
        if track_code:
            self._horse_track_history[(horse_id, track_code)].append(score)
        if jockey_name:
            self._jockey_history[jockey_name].append(score)

        if time_seconds is not None and surface is not None and distance_m is not None:
            bucket_key = (surface, distance_m, track_condition)
            stats = self._time_condition_stats.get(bucket_key)
            time_index = _time_index_from_z(time_seconds, stats)
            if time_index is not None:
                self._horse_time_index_history[horse_id].append(time_index)
            if stats is None:
                stats = {"count": 0, "mean": 0.0, "m2": 0.0}
                self._time_condition_stats[bucket_key] = stats
            _welford_update(stats, time_seconds)

        if track_code and surface and date:
            day_stats = self._track_bias_stats.setdefault((track_code, surface, date), {})
            group = post_position_group(post_position, head_count)
            group_stats = day_stats.setdefault(group, {"wins": 0, "total": 0})
            group_stats["total"] += 1
            if finish_position == 1:
                group_stats["wins"] += 1

        if surface and direction:
            course_key = (horse_id, surface, distance_bucket(distance_m), direction)
            self._horse_course_history[course_key].append(score)

        if track_condition:
            self._horse_track_condition_history[(horse_id, track_condition)].append(score)

        pace_score = _position_gain_score(passing_order, head_count)
        if pace_score is not None:
            self._horse_pace_style_history[horse_id].append(pace_score)

        if weight_carried is not None:
            self._horse_weight_carried_history[horse_id].append(weight_carried)
