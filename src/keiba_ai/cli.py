"""CLIエントリポイント (docs/scraping_design.md 3.5/3.6節)。

fetcher/cache/parser/storageを繋ぎ、以下の操作を提供する:
- fetch_and_store_race_result: 指定race_idの結果を取得・パースし保存する
- discover_race_ids_for_date: 指定日の開催レース一覧からrace_idを発見する
- backfill_race_results: 複数race_idを順次取得する(取得済みはスキップ=チェックポイント/再開対応)
- backfill_date_range: 日付範囲を指定して対象競馬場のレースを一括取得する
- predict_race: 出馬表(shutuba.html)を取得し、候補A1で次走予想(RacePrediction)を生成する

実ネットワークアクセスを伴うため、呼び出しは利用者が明示的に行うこと。
手動実行の手順は OPERATIONS.md を参照。
"""

from __future__ import annotations

import argparse
import logging
import re
import sqlite3
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from keiba_ai import parser, storage
from keiba_ai.cache import TwoStageCache
from keiba_ai.jockey_names import calc_entries, unmatched_jockeys

if TYPE_CHECKING:
    from keiba_ai import pipeline

logger = logging.getLogger(__name__)

NETKEIBA_RESULT_URL = "https://race.netkeiba.com/race/result.html?race_id={race_id}"
NETKEIBA_SHUTUBA_URL = "https://race.netkeiba.com/race/shutuba.html?race_id={race_id}"
NETKEIBA_RACE_LIST_URL = "https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={date}"
DEFAULT_USER_AGENT = "keiba-ai-research/0.1 (personal, non-commercial)"

# Phase1対象競馬場 (docs/requirements.md 2節): 東京・中山・京都・阪神
TARGET_TRACK_CODES: frozenset[str] = frozenset({"05", "06", "08", "09"})

_RACE_ID_PATTERN = re.compile(r"race_id=(\d{12})")

# predict_race の calibration 引数の「省略」を None(=未校正を明示)と区別するための番兵
_DEFAULT = object()


class _Response(Protocol):
    text: str


class _Fetcher(Protocol):
    def get(self, url: str) -> _Response: ...


def fetch_and_store_race_result(
    race_id: str,
    fetcher: _Fetcher,
    cache: TwoStageCache,
    conn: sqlite3.Connection,
    known_date: str | None = None,
) -> dict[str, object]:
    """1レース分の結果を取得(キャッシュ優先)し、パースしてstorageに保存する。

    戻り値は parser.parse_race_result の戻り値 ({"race": {...}, "entries": [...]})。
    known_date(YYYY-MM-DD): 実ページは日付を含まないためparse結果のdateは常にNoneになる
    (既知の制約、parser.pyドックストリング参照)。呼び出し元(backfill_date_range等)が
    日付を既知の場合はここで补完する(backtest.pyの時系列順並べに必須)。
    """
    url = NETKEIBA_RESULT_URL.format(race_id=race_id)
    cached_html = cache.get(url)
    if cached_html is None:
        response = fetcher.get(url)
        html = response.text
        cache.put_provisional(url, html)
    else:
        html = cached_html

    result = parser.parse_race_result(html, race_id=race_id)

    if result["race"].get("date") is None and known_date is not None:
        result["race"]["date"] = known_date

    if result["race"].get("track_code") is None:
        # parser.pyは実ページからtrack_codeを抽出しない(既知の制約)。race_idの
        # 5-6桁目(競馬場コード)から補完する(discover_race_ids_for_dateのフィルタと
        # 同じ規則、docs/data_spec.md参照)。
        result["race"]["track_code"] = race_id[4:6]

    finish_missing_rate_exceeded = parser.check_missing_field_rate(
        result["entries"], "finish_position", threshold=0.5
    )
    if finish_missing_rate_exceeded:
        logger.warning(
            "race_id=%s: finish_position の欠損率が閾値を超えています。"
            "サイト構造変化の疑いがあります。", race_id,
        )

    storage.insert_race(conn, result["race"])
    for entry in result["entries"]:
        storage.insert_entry(conn, entry)

    from keiba_ai.payouts import parse_payouts, replace_payouts_for_race

    payout_rows = parse_payouts(html, race_id)
    if payout_rows:
        replace_payouts_for_race(conn, race_id, payout_rows)

    return result


def predict_race(
    race_id: str,
    fetcher: _Fetcher,
    cache: TwoStageCache,
    conn: sqlite3.Connection,
    feature_weights: str = "general",
    manual_win_odds: dict[str, float] | None = None,
    auto_fetch_odds: bool = True,
    odds_fetcher=None,
    calibration=_DEFAULT,
    as_of: str | None = None,
    rate_limiter=None,
    rules=_DEFAULT,
    model_v2=_DEFAULT,
    going: str | None = None,
    scenarios: bool = False,
    scenario_model=_DEFAULT,
    simulate: bool = False,
    simulation_model=_DEFAULT,
    batch_race_date: str | None = None,
    exclude_horse_numbers: frozenset[int] | None = None,
) -> tuple[dict[str, object], pipeline.RacePrediction]:
    """出馬表(shutuba.html)を取得し、候補A1で次走予想(RacePrediction)を生成する。

    storageへの保存は行わない(予想専用、fetch_and_store_race_resultとは異なり
    結果が未確定なため)。戻り値はparse_shutubaのrace情報とRacePredictionの組。

    2026-10-02 改修(reports/phase2_design.md v1.1):
    - 出馬表はキャッシュを読み書きせず毎回取得する(古い出馬表の使用防止、RV-04)。
      引数cacheは互換性のため残しているが出馬表には使わない。
    - 出馬表の静的HTML由来の単勝オッズはEVに使わない(RV-01)。
    - オッズは OddsSnapshot(取得元・時刻・状態付き)で扱い、予想オッズ・取得失敗・
      未校正の確率ではEVを無効にして理由を notices / EVResult.reasons に残す。
    - 特徴量は開催日より前のレースのみで構築する(RV-02)。

    feature_weights: "general"(既定、汎用重み)または
        model.DISTANCE_CATEGORY_FEATURE_WEIGHTSに登録済みの距離区分名
        (例: "middle")。登録の無い区分を指定した場合はValueError。
    auto_fetch_odds: True(既定)の場合、odds_fetcher.fetch_odds_snapshot()で
        Playwrightによる自動オッズ取得を試みる(失敗しても例外にはしない)。
    manual_win_odds: 馬名キーの単勝オッズ辞書。source=manual の Snapshot として
        自動取得より優先する(RV-08)。
    odds_fetcher: Callable[[str], OddsSnapshot] | None。テスト用の差し替えフック。
    calibration: calibration.CalibrationResult | None。省略時は
        config/calibration.json から該当モデルの校正結果を読む。None なら未校正扱い
        (β=1.0、EVゲート不合格)。
    as_of: YYYY-MM-DD。特徴量に使うレースの上限日(この日付より前のみ使う)。
        省略時は出馬表の開催日 → DB上の対象レースの日付の順に決める。
    rate_limiter: fetcher.RateLimiter。オッズ描画にもPoliteFetcherと同じ間隔制御を適用する。
    going: 良/稍重/重/不良。通常予想の馬場を差し替える(phase8 3.3)。指定した予想は記録しない。
    scenarios: True なら 馬場4種×ペース(指定なし/スロー/平均/ハイ)のシナリオを計算し
        prediction.scenarios に入れる(アニメーション・--pace 用)。通常予想・買い目・見送りは変えない。
    scenario_model: scenario.ScenarioArtifact | None。省略時は config/model_scenario.json。
    """
    from keiba_ai import pipeline
    from keiba_ai.backtest import build_feature_history
    from keiba_ai.betting import scores_to_win_probabilities
    from keiba_ai.calibration import load_calibration, model_key_for
    from keiba_ai.model import DISTANCE_CATEGORY_FEATURE_WEIGHTS, HorseRaceAdvisor
    from keiba_ai.odds import BET_TYPE_WIN, REAL_ODDS_STATUSES, SOURCE_JRA, OddsStatus, manual_snapshot
    from keiba_ai.odds import unavailable_snapshot
    from keiba_ai.probabilities import compute_finish_probabilities, validate_finish_probabilities
    from keiba_ai.recommend import build_plan_a, decide_skip, load_rules

    if feature_weights == "general":
        advisor = HorseRaceAdvisor()
    elif feature_weights in DISTANCE_CATEGORY_FEATURE_WEIGHTS:
        advisor = HorseRaceAdvisor(feature_weights=DISTANCE_CATEGORY_FEATURE_WEIGHTS[feature_weights])
    else:
        raise ValueError(
            f"unknown feature_weights: {feature_weights!r} "
            f"(expected 'general' or one of {sorted(DISTANCE_CATEGORY_FEATURE_WEIGHTS)})"
        )

    notices: list[str] = []

    # 出馬表は毎回取得する(キャッシュの読み書きはしない、RV-04)
    url = NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    html = fetcher.get(url).text

    result = parser.parse_shutuba(html, race_id=race_id)
    race = result["race"]
    entries = result["entries"]

    if race.get("track_code") is None:
        race["track_code"] = race_id[4:6]

    # --- 一括処理(phase18): レース後の出馬表に載る市場の値・馬体重は入力に使わない。開催日は引数で固定する ---
    if batch_race_date is not None:
        if race.get("date") not in (None, batch_race_date):
            raise ValueError(f"race_id={race_id}: 出馬表の開催日 {race.get('date')} が指定の {batch_race_date} と食い違います")
        race["date"] = batch_race_date
        for e in entries:
            for key in ("win_odds", "popularity", "body_weight", "body_weight_diff"):
                if key in e:
                    e[key] = None
    dropped: list = []
    if exclude_horse_numbers:
        dropped = [e.get("horse_name") for e in entries if e.get("horse_number") in exclude_horse_numbers]
        entries = [e for e in entries if e.get("horse_number") not in exclude_horse_numbers]
        result["entries"] = entries
        if dropped:
            notices.append("取消・除外(結果より)のため予想から除外: " + "、".join(str(n) for n in dropped))

    # --- 予想時点(特徴量に使うレースの上限日)の決定 (RV-02, 7-2) ---
    db_race = storage.get_race(conn, race_id)
    if as_of is not None:
        date.fromisoformat(as_of)  # YYYY-MM-DD 以外は ValueError
        race_day = race.get("date") or (db_race.get("date") if db_race else None)
        if race_day is not None and as_of > race_day:
            notices.append(f"--as-of {as_of} が開催日 {race_day} より後です(未来のデータが混入します)。")
            logger.warning("race_id=%s: --as-of %s が開催日 %s より後です。", race_id, as_of, race_day)
    before_date = as_of or race.get("date") or (db_race.get("date") if db_race else None)
    if before_date is None:
        notices.append(
            "開催日を確認できないため、DB内の全レースを特徴量に使用しました"
            "(対象レース以降の結果が混入している可能性があります)。"
        )
        logger.warning("race_id=%s: 開催日を確認できません。特徴量のリーク防止が効いていません。", race_id)
    if race.get("date") is None:
        notices.append("開催日: 確認できない(当日バイアス特徴量は中立値)")

    # --- 確率の温度β・見送り基準(期待値は使わない、reports/phase3b_design.md) ---
    model_key = model_key_for("a1", feature_weights)
    # 確率モデルの選択: 採用条件を満たした model_v2 があれば使う(general 指定時のみ)
    from keiba_ai.model_v2 import load_artifact

    if model_v2 is _DEFAULT:
        model_v2 = load_artifact()
    use_v2 = model_v2 is not None and model_v2.adopted and feature_weights == "general"
    profile = "v2" if use_v2 else feature_weights
    notices.append(
        "確率モデル: v2(条件付きロジット、学習期間 "
        f"{model_v2.train_period[0]}〜{model_v2.train_period[1]})" if use_v2 else f"確率モデル: A1(重み {feature_weights})"
    )
    if rules is _DEFAULT:
        rules = load_rules(profile=profile)
    if rules is not None and rules.weights != profile:
        notices.append(
            f"見送り・信頼度の基準は「{rules.weights}」用のため、「{profile}」では使えません(確認できない)。"
        )
        rules = None
    if calibration is _DEFAULT:
        calibration = load_calibration(model_key)
    if rules is not None and rules.beta is not None:
        beta = rules.beta
    elif calibration is not None:
        beta = calibration.beta
    else:
        beta = 1.0
        notices.append(f"確率の校正結果({model_key})がありません(β=1.0。確率は平坦になりがちです)。")
    if rules is None:
        notices.append("見送り・信頼度の基準(config/betting_rules.json)がありません。`backtest-bets` を実行してください。")

    # --- オッズ取得(OddsSnapshot、優先順: 手動 → 自動) ---
    snapshots = []
    if manual_win_odds:
        snapshots.append(manual_snapshot(race_id, manual_win_odds))
    if auto_fetch_odds:
        if odds_fetcher is not None:
            fetch_fn = odds_fetcher
        else:
            from keiba_ai.odds_fetcher import fetch_best_odds

            def fetch_fn(rid: str):  # JRA 公式 → netkeiba(phase17)。開催日・出馬表は closure で渡す
                return fetch_best_odds(rid, race.get("date"), entries, user_agent=DEFAULT_USER_AGENT,
                                       rate_limiter=rate_limiter)

        try:
            snapshots.append(fetch_fn(race_id))
        except Exception as exc:  # noqa: BLE001 - 理由を残して続行する
            logger.warning("race_id=%s: 自動オッズ取得中に予期しないエラーが発生しました。", race_id, exc_info=True)
            snapshots.append(unavailable_snapshot(race_id, f"unexpected_error:{type(exc).__name__}"))
    elif not manual_win_odds:
        snapshots.append(unavailable_snapshot(race_id, "auto_fetch_disabled", source="none"))

    for snapshot in snapshots:
        notices.append(
            f"オッズ: {snapshot.status_label} / 取得元: {snapshot.source_label} / 取得時刻: {snapshot.fetched_at}"
            + (f" / 理由: {snapshot.reason}" if snapshot.reason else "")
        )
        if snapshot.status == OddsStatus.UNAVAILABLE:
            logger.warning("race_id=%s: オッズを確認できません(%s)。人気は表示しません。", race_id, snapshot.reason)
        elif snapshot.status == OddsStatus.FORECAST_ONLY:
            logger.warning("race_id=%s: 予想オッズのみ取得(実オッズではない)。人気は表示しません。", race_id)
        elif snapshot.status == OddsStatus.FINAL:
            notices.append("事後検証モード: 確定オッズを使用しています(発走前の予想としては無効)。")
        elif snapshot.status == OddsStatus.INTERIM:
            notices.append(interim_odds_notice(snapshot))
        if len(getattr(snapshot, "attempts", ())) > 1:
            notices.append("オッズの取得元を順に試した結果: " + " → ".join(snapshot.attempts))
        if snapshot.source == SOURCE_JRA and snapshot.status != OddsStatus.UNAVAILABLE:
            jra_scr = [q.horse_name for q in snapshot.quotes if q.is_scratched and q.bet_type == BET_TYPE_WIN]
            if jra_scr:  # JRA の取消の表示は未確認のため、確率からは外さない(設計 6.2 仕様)
                notices.append("JRA のオッズ表に取消・除外の表示: " + "、".join(jra_scr)
                               + "(表示の形を確認できていないため、確率の計算からは外していません)")
    if manual_win_odds:
        entry_names = {e.get("horse_name") for e in entries}
        for horse_name in manual_win_odds:
            if horse_name not in entry_names:
                logger.warning("--odds で指定された馬名 %r が出走馬に見つかりませんでした", horse_name)

    # --- 取消・除外馬(オッズ表示で判明したもの)は確率計算から除く ---
    from keiba_ai.odds import normalize_horse_name

    scratched_names: set[str] = set()
    for snapshot in snapshots:
        if snapshot.status != OddsStatus.UNAVAILABLE and snapshot.source != SOURCE_JRA:
            scratched_names |= {normalize_horse_name(q.horse_name) for q in snapshot.quotes if q.is_scratched}

    # --- 出馬表との照合率(設計3.4) ---
    entry_name_set = {normalize_horse_name(e.get("horse_name")) for e in entries if e.get("horse_name")}
    for snapshot in snapshots:
        if snapshot.status == OddsStatus.UNAVAILABLE:
            continue
        quoted = set(snapshot.quotes_by_name(BET_TYPE_WIN))
        matched = len(entry_name_set & quoted)
        log_fn = logger.info if matched == len(entry_name_set) else logger.warning
        log_fn(
            "race_id=%s: 単勝オッズ照合(%s) %d/%d頭", race_id, snapshot.source, matched, len(entry_name_set)
        )
        if matched < len(entry_name_set) and snapshot.source != "manual":
            notices.append(
                f"オッズ照合: {matched}/{len(entry_name_set)}頭のみ一致(未一致の馬の人気は確認できない)"
            )

    # --- 馬場(phase8 3.3): 発表値を正規化。未発表・想定外は「確認できない」(良とはみなさない) ---
    from keiba_ai.scenario import GOINGS, normalize_going

    announced_going = normalize_going(race.get("track_condition"))
    if race.get("track_condition") and announced_going is None:
        notices.append(f"馬場: 表記 {race.get('track_condition')!r} を解釈できないため確認できない扱い")
    race["track_condition"] = announced_going
    if going is not None:
        if going not in GOINGS:
            raise ValueError(f"--going は {'/'.join(GOINGS)} のいずれかを指定してください: {going!r}")
        if going != announced_going:
            notices.append(f"馬場を手動で「{going}」に差し替えて計算(発表: {announced_going or '確認できない'})。この予想は記録しません。")
    used_going = going if going is not None else announced_going

    feature_history = build_feature_history(conn, before_date=before_date, exclude_race_ids={race_id})
    head_count = len(entries)

    scores: dict[str, float] = {}
    name_by_key: dict[str, str | None] = {}
    kept_entries: list[dict] = []
    scratched_excluded: list[str] = []
    no_history_v2: float | None = None
    missing_id_rows = 0
    for entry in entries:
        key = entry.get("horse_id") or (
            str(entry["horse_number"]) if entry.get("horse_number") is not None else None
        )
        if key is None:
            missing_id_rows += 1
            logger.warning("race_id=%s: 馬ID・馬番とも不明の行を除外しました(%r)", race_id, entry.get("horse_name"))
            notices.append(f"{entry.get('horse_name')}: 馬ID・馬番を確認できないため予想から除外")
            continue
        if normalize_horse_name(entry.get("horse_name")) in scratched_names:
            notices.append(f"{entry.get('horse_name')}: 取消・除外(オッズ表示より)のため確率計算から除外")
            scratched_excluded.append(entry.get("horse_name"))
            continue
        scores[key] = 0.0  # 並び順の確定用(値は a1_win_probs で計算)
        name_by_key[key] = entry.get("horse_name")
        kept_entries.append(entry)

    def a1_win_probs(track_condition: str | None) -> dict[str, float]:
        a1_scores = {}
        for key, entry in zip(scores, kept_entries):
            features = feature_history.get_features(
                key,
                entry.get("jockey_name"),
                race.get("track_code"),
                post_position=entry.get("post_position"),
                surface=race.get("surface"),
                date=race.get("date"),
                head_count=head_count,
                distance_m=race.get("distance_m"),
                direction=race.get("direction"),
                track_condition=track_condition,
                weight_carried=entry.get("weight_carried"),
            )
            a1_scores[key] = advisor.score(features)
        return scores_to_win_probabilities(a1_scores, beta=beta)

    extra_skip_reasons: list[str] = []
    lam2 = lam3 = 1.0
    history_v2 = None
    v2_active = False
    if use_v2 and scores:
        from keiba_ai.model_v2 import build_history, is_jump_race, model_from_artifact

        if is_jump_race(race.get("conditions")):
            extra_skip_reasons.append("障害レース(確率モデルv2の対象外。A1で参考計算)")
        else:
            v2_active = True
            history_v2 = build_history(conn, before_date, exclude_race_ids={race_id})
            v2_model = model_from_artifact(model_v2)
            lam2 = model_v2.calibration.get("lam2", 1.0)
            lam3 = model_v2.calibration.get("lam3", 1.0)
            if model_v2.provisional:
                notices.append(
                    f"v2は暫定採用です(確認期間 {model_v2.confirm_from} 以降の新しいレースで的中率の校正を本判定予定)。"
                )
        notices.append("当日バイアス(STEP2): 確認できない(当日の先行レース結果は使っていない)")

    # 予想2 で計算する回だけ、計算に渡す写しの騎手名を DB の書き方(印 + 3 文字まで)にそろえる(phase265)。
    # A1 で計算する回(本命が A1・障害の参考計算)と、画面・記録に出す名前は出馬表のまま。
    calc_rows = calc_entries(kept_entries) if v2_active else kept_entries
    if v2_active:
        try:
            for raw_name, db_name in unmatched_jockeys(conn, kept_entries, history_v2.jockey):
                logger.warning("race_id=%s: 騎手名 %r は過去の記録(%r)と書き方が違い、成績を引けません", race_id, raw_name, db_name)
                notices.append(f"騎手 {raw_name}: 名前の書き方が過去の記録と違うため、騎手の成績を使えていない")
        except Exception:  # noqa: BLE001 - 見張りだけ。失敗しても予想は続ける
            logger.warning("race_id=%s: 騎手名の見張りに失敗しました", race_id, exc_info=True)

    def v2_features(track_condition: str | None) -> list[dict[str, float]]:
        return history_v2.features_for_race(dict(race, track_condition=track_condition), calc_rows, list(scores))

    def v2_win_probs(feats: list[dict[str, float]]) -> dict[str, float]:
        import numpy as np

        from keiba_ai.probabilities import apply_temperature

        # 学習時の特徴量の並び(モデルに保存)で入力を作る
        X = np.array([[f[n] for n in v2_model.feature_names] for f in feats], dtype=float)
        raw = dict(zip(scores, v2_model.win_probabilities(X).tolist()))
        return apply_temperature(raw, model_v2.calibration.get("tau", 1.0))

    def main_win_probs(track_condition: str | None) -> dict[str, float]:
        """通常予想の勝率(採用モデル)。馬場シナリオではここに馬場を差し替えて渡す。"""
        if not scores:
            return {}
        return v2_win_probs(v2_features(track_condition)) if v2_active else a1_win_probs(track_condition)

    win_probs = main_win_probs(used_going)
    if v2_active:
        feats_used = v2_features(used_going)
        no_history_v2 = sum(f["no_history"] for f in feats_used) / len(feats_used)
    prediction = pipeline.build_race_prediction(race_id, win_probs)
    prediction.going_info = {"announced": announced_going, "used": used_going, "manual": going is not None}
    prediction.odds_snapshots = snapshots
    prediction.scratched_excluded = scratched_excluded + [f"{n}(結果)" for n in dropped]  # 外した理由: なし=オッズ表示 / (結果)
    prediction.notices = notices
    prediction.horse_names = name_by_key
    prediction.shutuba_html = html  # 影の予想で再取得しないために保持
    if not win_probs:
        return result, prediction

    # --- 1・2・3着率と整合性チェック(違反時は例外=出力しない) ---
    finish = compute_finish_probabilities(win_probs, lam2, lam3)
    validate_finish_probabilities(finish)
    prediction.finish = finish
    prediction.show_probabilities = dict(finish.top3) if finish.top3 is not None else {}

    # --- 人気(実オッズ=確定/中間/手動のみ。予想オッズは使わない。中間は最終更新の時刻が読めた場合のみ、phase16) ---
    real = next((s for s in snapshots if s.status in REAL_ODDS_STATUSES
                 and (s.status != OddsStatus.INTERIM or s.odds_as_of)), None)
    if real is not None:
        prediction.odds_as_of = real.odds_as_of
        prediction.odds_source = real.source
        quotes = real.quotes_by_name(BET_TYPE_WIN)
        odds_by_key = {}
        for key in win_probs:
            quote = quotes.get(normalize_horse_name(name_by_key[key]))
            if quote is not None and quote.usable:
                odds_by_key[key] = quote.odds_low
        ranked = sorted(odds_by_key, key=lambda k: odds_by_key[k])
        prediction.popularity = {k: i + 1 for i, k in enumerate(ranked)}
        prediction.win_odds = odds_by_key

    # --- 騎手補正(参考表示、phase25 A。本命・買い目・見送りには使わない) ---
    try:
        from keiba_ai.jockey_adj import apply_jockey_adj

        adj_pop, adj_note = prediction.popularity, (f"{prediction.odds_source}:{prediction.odds_as_of}" if prediction.popularity else None)
        if batch_race_date is not None and not adj_pop:
            # 一括の予想: 予想の入力には市場の値を使わないが、騎手補正の人気の区分にだけ確定オッズ(DB の結果)の人気を使う
            # (ユーザー指示 2026-10-04「サイトにも出したい」。レース後の人気であることを記録・表示する)
            final = {h: o for h, o in conn.execute("SELECT horse_id, win_odds FROM entries WHERE race_id=? AND win_odds IS NOT NULL",
                                                   (race_id,)).fetchall() if h in win_probs}
            if final:
                ranked_final = sorted(final, key=lambda k: final[k])
                adj_pop, adj_note = {k: i + 1 for i, k in enumerate(ranked_final)}, "final_odds(一括の予想・レース後の確定オッズの人気)"
        prediction.jockey_adj = apply_jockey_adj(
            finish, dict(race, track_code=race.get("track_code") or race_id[4:6]),
            {k: e.get("jockey_id") for k, e in zip(scores, kept_entries)}, adj_pop, name_by_key, odds_note=adj_note)
    except Exception:  # noqa: BLE001 - 参考の表示
        logger.warning("race_id=%s: 騎手補正の計算に失敗しました", race_id, exc_info=True)
        prediction.jockey_adj = None

    # --- レース展開予想(隊列・ペース。表示用、phase7) ---
    try:
        prediction.pace_view = build_pace_view(conn, race, calc_rows, list(win_probs), before_date, race_id, history_v2)
    except Exception:  # noqa: BLE001 - 表示用の補助情報。失敗しても予想は続行する
        logger.warning("race_id=%s: 展開予想の計算に失敗しました", race_id, exc_info=True)
        prediction.pace_view = None

    # --- 馬場・ペースのシナリオ(phase8。通常予想・買い目・見送りには影響しない) ---
    if scenarios:
        from keiba_ai.model_v2 import build_history as _build_history
        from keiba_ai.scenario import load_scenario

        if scenario_model is _DEFAULT:
            scenario_model = load_scenario()
        try:
            prediction.scenarios = build_scenarios(
                main_win_probs, win_probs, announced_going, used_going, lam2, lam3,
                feature_history=feature_history,
                history_fn=lambda: history_v2 if history_v2 is not None else _build_history(conn, before_date, exclude_race_ids={race_id}),
                race=race, entries=calc_rows, base_model="v2" if v2_active else "a1",
                scenario_model=scenario_model,
            )
        except Exception:  # noqa: BLE001 - 表示用の補助情報
            logger.warning("race_id=%s: シナリオの計算に失敗しました", race_id, exc_info=True)
            prediction.scenarios = None

    # --- 展開シミュレーション(phase11。通常予想・買い目・見送り・記録には影響しない) ---
    if simulate and win_probs:
        from keiba_ai.model_v2 import build_history as _build_history2
        from keiba_ai.simulation import load_simulation

        if simulation_model is _DEFAULT:
            simulation_model = load_simulation()
        try:
            hist = history_v2 if history_v2 is not None else _build_history2(conn, before_date, exclude_race_ids={race_id})
            prediction.simulation = build_simulation_view(
                win_probs, race, calc_rows, hist, base_model="v2" if v2_active else "a1",
                artifact=simulation_model, race_id=race_id)
        except Exception:  # noqa: BLE001 - 表示用の補助情報
            logger.warning("race_id=%s: 展開シミュレーションに失敗しました", race_id, exc_info=True)
            prediction.simulation = {"available": False, "reason": "計算に失敗しました"}

    # --- 推奨買い目(A)・見送り判断 ---
    prediction.plan_a = build_plan_a(finish, rules.disabled_rules if rules is not None else ())
    # --- 連系の買い目B(参考、phase21。判定・記録の他の項目には影響しない) ---
    try:
        from keiba_ai.plan_b import build_plan_b

        prediction.plan_b = build_plan_b(finish)
    except Exception:  # noqa: BLE001 - 参考の買い目
        logger.warning("race_id=%s: 買い目Bの計算に失敗しました", race_id, exc_info=True)
        prediction.plan_b = None
    no_history_share = (
        no_history_v2 if no_history_v2 is not None
        else sum(1 for k in win_probs if not feature_history.has_history(k)) / len(win_probs)
    )
    prediction.skip_decision = decide_skip(
        finish,
        conditions=race.get("conditions"),
        race_name=race.get("race_name"),
        race_date_known=race.get("date") is not None,
        missing_id_rows=missing_id_rows,
        no_history_share=no_history_share,
        rules=rules,
    )
    if extra_skip_reasons:
        prediction.skip_decision.verdict = "見送り"
        prediction.skip_decision.reasons = extra_skip_reasons + prediction.skip_decision.reasons
        prediction.skip_decision.grade = "D"
    return result, prediction


PACE_ACCURACY_PATH = Path(__file__).resolve().parents[2] / "config" / "pace_accuracy.json"


def build_pace_view(conn, race: dict, entries: list[dict], keys: list[str], before_date, race_id: str, history=None):
    """予想隊列(3角・4角)、脚質5分類、想定ペース、単騎逃げ候補(reports/phase7_pace_design.md 6章)。"""
    import json

    from keiba_ai.model_v2 import build_history, is_jump_race
    from keiba_ai.pace import _rank_norm, style_label

    if is_jump_race(race.get("conditions")) or len(keys) < 2:
        return None
    if history is None:
        history = build_history(conn, before_date, exclude_race_ids={race_id})
    runs_list = [[r for r in history.runs.get(k, []) if not race.get("date") or r.date < race["date"]] for k in keys]
    exp = history.pace.expectations(race, entries, runs_list)
    pos3 = _rank_norm(exp.adj_pos3)
    top = min(range(len(keys)), key=lambda i: exp.adj_pos3[i])
    order3 = [keys[i] for i in sorted(range(len(keys)), key=lambda i: exp.adj_pos3[i])]
    order4 = [keys[i] for i in sorted(range(len(keys)), key=lambda i: exp.exp_pos4[i])]
    gap = sorted(exp.adj_pos3)
    lone = keys[top] if len(gap) >= 2 and gap[1] - gap[0] >= 0.15 else None
    try:
        accuracy = json.loads(PACE_ACCURACY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        accuracy = None
    return {
        "styles": {keys[i]: style_label(pos3[i], i == top) for i in range(len(keys))},
        "pos3": dict(zip(keys, exp.adj_pos3)), "pos4": dict(zip(keys, exp.exp_pos4)),
        "order3": order3, "order4": order4,
        "pace_label": history.pace.pace_label(exp.pressure), "pressure_z": history.pace.pressure_z(exp.pressure),
        "lone_speed": lone, "no_history": [keys[i] for i in range(len(keys)) if not exp.has_history[i]],
        "accuracy": accuracy,
    }


def build_scenarios(main_win_probs, base_probs: dict, announced_going, used_going, lam2: float, lam3: float, *,
                    feature_history, history_fn, race: dict, entries: list[dict], base_model: str, scenario_model):
    """馬場4種 × ペース(指定なし/スロー/平均/ハイ)の1・2・3着率(phase8 3.3・4.1)。

    - 馬場: 通常予想の入力の馬場を差し替えて再計算(main_win_probs)。基準(発表馬場、未発表なら馬場なし)= 通常予想。
    - ペース: 差分方式。シナリオモデルが無い・基準モデルで不合格・対象外コースのときは無効(確率を出さない)。
    戻り値のキーは "馬場|ペース"("base" = 発表馬場または馬場なし、"none" = ペース指定なし)。
    """
    import numpy as np

    from keiba_ai.probabilities import compute_finish_probabilities, validate_finish_probabilities
    from keiba_ai.scenario import GOINGS, PACES, apply_pace, course_pace_available, max_top3_change, pace_deltas

    keys = list(base_probs)
    going_probs = {"base": base_probs}
    for g in GOINGS:
        going_probs[g] = base_probs if g == used_going else main_win_probs(g)

    pace_reason = None
    deltas = {}
    if scenario_model is None:
        pace_reason = "ペースのシナリオモデルがまだありません(データ拡充後に学習・判定します)"
    elif base_model not in scenario_model.enabled_for:
        pace_reason = f"ペースのシナリオは、通常予想のモデル({base_model.upper()})では判定に合格していません"
    else:
        history = history_fn()
        if not course_pace_available(history, race):
            pace_reason = "このコースは実際のペースを計算できない(1200m未満、または過去データ30件未満)ため対象外"
        else:
            from keiba_ai.model_v2 import ConditionalLogit, PACE_PART_NAMES

            model = ConditionalLogit(**scenario_model.model)
            feats = history.features_for_race(race, entries, keys)
            parts = np.array([[f[n] for n in PACE_PART_NAMES] for f in feats], dtype=float)
            deltas = {p: pace_deltas(model, parts, scenario_model.pace_values[p], scenario_model.base_pz) for p in PACES}

    probs = {}
    for g, wp in going_probs.items():
        variants = {"none": wp}
        for p, d in deltas.items():
            variants[p] = apply_pace(wp, d)
        for p, v in variants.items():
            fp = compute_finish_probabilities(v, lam2, lam3)
            validate_finish_probabilities(fp)
            probs[f"{g}|{p}"] = {"win": dict(fp.win), "top2": dict(fp.top2), "top3": dict(fp.top3)}
    base_top3 = probs["base|none"]["top3"]
    honmei = max(keys, key=lambda k: base_probs[k])
    going_change = max_top3_change(base_top3, [probs[f"{g}|none"]["top3"] for g in GOINGS])
    pace_change = max_top3_change(base_top3, [v["top3"] for k, v in probs.items() if not k.endswith("|none")])
    return {
        "goings": list(GOINGS), "announced_going": announced_going, "used_going": used_going,
        "paces": ["none"] + (list(PACES) if deltas else []), "pace_enabled": bool(deltas), "pace_reason": pace_reason,
        "pace_values": scenario_model.pace_values if deltas else None,
        "provisional": bool(deltas) and scenario_model.provisional,
        "probs": probs,
        "runs_by_going": {g: {k: feature_history.condition_run_count(k, g) for k in keys} for g in GOINGS},
        "going_change": going_change, "pace_change": pace_change,
        "honmei": honmei, "honmei_min_top3": min(v["top3"][honmei] for v in probs.values()),
    }


def build_simulation_view(win_probs: dict, race: dict, entries: list[dict], history, base_model: str, artifact, race_id: str,
                          n: int | None = None) -> dict:
    """展開シミュレーション(1万回)の集計(phase11 9.5)。使えない場合は理由を返す。"""
    import numpy as np

    from keiba_ai.model_v2 import PACE_PART_NAMES, ConditionalLogit, is_jump_race
    from keiba_ai.simulation import N_SIMS, best_worst, course_key_str, race_seed, simulate, summarize

    if artifact is None:
        return {"available": False, "reason": "展開シミュレーションのモデルがまだありません(データ拡充後に学習・判定します)"}
    if base_model not in artifact.enabled_for:
        return {"available": False, "reason": f"展開シミュレーションは、通常予想のモデル({base_model.upper()})では判定に合格していません"}
    if is_jump_race(race.get("conditions")):
        return {"available": False, "reason": "障害レースは対象外"}
    keys = list(win_probs)
    nums = [e.get("horse_number") for e in entries]
    if not all(nums):
        return {"available": False, "reason": "馬番が未確定のため計算できません(逃げ予想の同値の扱いに馬番を使うため)"}
    feats = history.features_for_race(race, entries, keys)
    parts = np.array([[f[k] for k in PACE_PART_NAMES] for f in feats], dtype=float)
    no_hist = np.array([f["no_history"] for f in feats], dtype=float)
    pz_values = artifact.course_pz.get(course_key_str(race.get("track_code"), race.get("surface"), race.get("distance_m")))
    sim = simulate(np.array([win_probs[k] for k in keys]), parts, no_hist, nums, ConditionalLogit(**artifact.model),
                   artifact.sigma, pz_values, artifact.base_pz, artifact.pace_cuts, n=n or N_SIMS, seed=race_seed(race_id),
                   lead_w=artifact.lead_logit)
    summary = summarize(sim, keys)
    return {"available": True, "summary": summary, "best_worst": best_worst(summary, keys), "provisional": artifact.provisional,
            "pace_note": None if summary["pace_sampled"] else "このコースはペースの過去データが少ないため、ペース別には分けていません"}


def format_simulation(view: dict | None, names: dict) -> list[str]:
    if not view:
        return []
    lines = ["", "3c. 展開シミュレーション(1万回。通常予想の印・買い目・見送りは変わりません)"]
    if not view.get("available"):
        lines.append(f"  使えません({view.get('reason')})")
        return lines
    s = view["summary"]
    lines.append(f"  逃げ予想: {names.get(s['lead'], s['lead'])} / ハナを取れる割合 {s['hana_share']:.0%}" + ("(暫定)" if view.get("provisional") else ""))
    if view.get("pace_note"):
        lines.append(f"  {view['pace_note']}")
    for r in s["types"]:
        if "win" not in r:
            lines.append(f"  - {r['name']}({r['share']:.0%}): {UNKNOWN}(回数が少ない)")
            continue
        top = sorted(r["win"], key=lambda k: -r["win"][k])[:3]
        lines.append(f"  - {r['name']}({r['share']:.0%}): " + "、".join(f"{names.get(k, k)} {r['win'][k]:.1%}" for k in top))
    lines.append("  ※ 出現率・勝率は目安。型の効果には、展開だけでなく当日の出来(実際に前に行けたか)も混ざります。"
                 "特にハナの型の勝率差は、出来の良い馬が前に行けた分を含みます。")
    return lines


INTERIM_LAG_WARN_MINUTES = 30


def interim_odds_notice(snapshot) -> str:
    """中間オッズの注意書き(phase16): 値の時点は「オッズ最終更新」で、取得時刻ではない。締切の前後は判別できない。"""
    as_of = snapshot.odds_as_of
    is_jra = snapshot.source == "jra"
    if not as_of:
        return ("中間オッズ: netkeiba の「オッズ最終更新」の時刻を確認できないため、人気・オッズは表示しません"
                f"(取得 {snapshot.fetched_at[11:16]})。")
    if is_jra:  # phase17: JRA 公式は「HH時MM分現在」(取得時は約2分遅れだった)
        text = (f"中間オッズ: JRA 公式 {as_of[11:16]} 現在(取得 {snapshot.fetched_at[11:16]})。"
                "締切の前後は判別できません。人気はこの時点の単勝オッズの順です。")
    else:
        text = (f"中間オッズ: netkeiba の最終更新 {as_of[11:16]} 時点(取得 {snapshot.fetched_at[11:16]})。"
                "無料表示のため最大約1時間遅れ、締切の前後は判別できません。人気はこの時点の単勝オッズの順です。")
    try:
        lag = (datetime.fromisoformat(snapshot.fetched_at) - datetime.fromisoformat(as_of)).total_seconds() / 60
    except ValueError:
        lag = None
    if lag is not None and lag > INTERIM_LAG_WARN_MINUTES:
        text += f" 注意: 取得時刻より {lag:.0f} 分前の値です。"
    post = getattr(snapshot, "post_time", None)
    if post:
        try:
            if datetime.fromisoformat(as_of) >= datetime.fromisoformat(post) - timedelta(minutes=2):
                text += " 注意: 発走時刻の直前・以降の値で、締切後の可能性があります。"
        except ValueError:
            pass
    return text


def discover_race_ids_for_date(
    target_date: str,
    fetcher: _Fetcher,
    track_codes: frozenset[str] | None = TARGET_TRACK_CODES,
) -> list[str]:
    """指定日(YYYYMMDD)の開催レース一覧ページからrace_idを発見する。

    race_idの出現順を保持しつつ重複を除去する。track_codesを指定した場合、
    race_idの5-6桁目(競馬場コード)でフィルタする(Noneの場合は全競馬場)。
    """
    url = NETKEIBA_RACE_LIST_URL.format(date=target_date)
    response = fetcher.get(url)
    race_ids = list(dict.fromkeys(_RACE_ID_PATTERN.findall(response.text)))

    if track_codes is not None:
        race_ids = [rid for rid in race_ids if rid[4:6] in track_codes]

    return race_ids


def backfill_race_results(
    race_ids: Sequence[str],
    fetcher: _Fetcher,
    cache: TwoStageCache,
    conn: sqlite3.Connection,
    skip_existing: bool = True,
    known_dates: dict[str, str] | None = None,
) -> list[dict[str, object]]:
    """複数レースを順次取得・保存する(scraping_design.md 3.5節 backfill-results相当)。

    - 1件失敗しても残りの処理は継続する(scraping_design.md 5節: 1件の失敗で全滅させない)。
    - skip_existing=True(既定)の場合、storageに既に保存済みのrace_idはスキップする。
      これにより、同じrace_idリストで再実行するだけで中断地点から再開できる
      (チェックポイント専用の状態ファイルを別途持つ必要がない)。
    - known_dates: race_id→YYYY-MM-DDの対応表。既知の場合、parserが抽出できない
      dateフィールドを補完する(backtest.pyの時系列順並べに利用)。
    """
    results: list[dict[str, object]] = []
    total = len(race_ids)
    known_dates = known_dates or {}
    for index, race_id in enumerate(race_ids, start=1):
        if skip_existing and storage.get_race(conn, race_id) is not None:
            logger.info("進捗: %d/%d件 (race_id=%s は取得済みのためスキップ)", index, total, race_id)
            continue
        try:
            result = fetch_and_store_race_result(
                race_id, fetcher, cache, conn, known_date=known_dates.get(race_id)
            )
            results.append(result)
        except Exception:
            logger.exception("race_id=%s の取得に失敗しました。スキップして継続します。", race_id)
            continue
        logger.info("進捗: %d/%d件完了 (race_id=%s)", index, total, race_id)
    return results


def iter_date_strings(from_date: str, to_date: str) -> list[str]:
    """YYYY-MM-DD形式の開始日・終了日から、YYYYMMDD形式の日付リストを生成する(両端含む)。"""
    start = date.fromisoformat(from_date)
    end = date.fromisoformat(to_date)
    if end < start:
        raise ValueError(f"to_date({to_date})がfrom_date({from_date})より前です")
    days = (end - start).days
    return [(start + timedelta(days=i)).strftime("%Y%m%d") for i in range(days + 1)]


def backfill_date_range(
    from_date: str,
    to_date: str,
    fetcher: _Fetcher,
    cache: TwoStageCache,
    conn: sqlite3.Connection,
    track_codes: frozenset[str] | None = TARGET_TRACK_CODES,
    skip_existing: bool = True,
) -> list[dict[str, object]]:
    """日付範囲(YYYY-MM-DD)を指定して対象競馬場のレースを一括取得する。

    scraping_design.md 3.5節の `backfill-results --from-date --to-date` に対応。
    日付単位でも中断・再開が可能(その日のレース一覧取得に失敗しても後続の日付は継続する)。
    """
    all_results: list[dict[str, object]] = []
    date_strings = iter_date_strings(from_date, to_date)
    for day_index, target_date in enumerate(date_strings, start=1):
        logger.info("日付 %s を処理中 (%d/%d日目)", target_date, day_index, len(date_strings))
        try:
            race_ids = discover_race_ids_for_date(target_date, fetcher, track_codes)
        except Exception:
            logger.exception("日付 %s のレース一覧取得に失敗しました。スキップして継続します。", target_date)
            continue
        if not race_ids:
            logger.info("日付 %s: 対象競馬場の開催はありませんでした。", target_date)
            continue
        iso_date = f"{target_date[0:4]}-{target_date[4:6]}-{target_date[6:8]}"
        known_dates = {rid: iso_date for rid in race_ids}
        results = backfill_race_results(
            race_ids, fetcher, cache, conn, skip_existing=skip_existing, known_dates=known_dates
        )
        all_results.extend(results)
    return all_results


def build_default_fetcher(
    user_agent: str = DEFAULT_USER_AGENT,
    min_interval_seconds: float = 3.0,
    max_requests_per_day: int = 500,
    rate_limiter=None,
):
    """実運用向けのPoliteFetcherを構築する(実ネットワークアクセスを行う)。

    rate_limiter を渡すと、オッズ描画(odds_fetcher)と間隔制御を共有できる。
    """
    import requests

    from keiba_ai.fetcher import PoliteFetcher, RateLimiter, RobotsChecker

    session = requests.Session()
    return PoliteFetcher(
        user_agent=user_agent,
        rate_limiter=rate_limiter or RateLimiter(min_interval=min_interval_seconds),
        robots_checker=RobotsChecker(session=session),
        session=session,
        max_requests_per_day=max_requests_per_day,
    )


LOG_DIR = Path(__file__).resolve().parents[2] / "logs"


def _configure_logging() -> None:
    """標準出力に加え logs/keiba_ai_YYYYMMDD.log にも記録する(取得失敗の事後確認用)。"""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handlers.append(
            logging.FileHandler(LOG_DIR / f"keiba_ai_{date.today():%Y%m%d}.log", encoding="utf-8")
        )
    except OSError:
        pass  # ログファイルが作れなくても本処理は続行する
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=handlers
    )


PLACE_MARKS = ("◎", "○", "▲", "△", "△")
UNKNOWN = "確認できない"


def _bet_text(bet, names: dict) -> str:
    sep = "→" if bet.bet_type in ("馬単", "3連単") else "-"
    return f"{bet.bet_type} {sep.join(names.get(h, h) for h in bet.horses)}(モデル推定的中率{bet.model_probability:.1%})"


def format_prediction(result: dict, prediction, weights: str, pace: str | None = None) -> list[str]:
    """predictの表示用テキスト(reports/phase3b_design.md 4.2節)。

    期待値は使わない(ユーザー決定 2026-10-02)。確率はすべてモデル推定値。
    取得できない情報は「確認できない」と表示する。
    """
    race = result["race"]
    names = dict(prediction.horse_names) or {
        (entry.get("horse_id") or str(entry.get("horse_number"))): entry.get("horse_name")
        for entry in result["entries"]
    }
    lines: list[str] = []
    finish = prediction.finish
    if not prediction.horse_scores or finish is None:
        lines.append("出走馬情報を取得できませんでした(race_idやページ構造をご確認ください)")
        lines.extend(f"注意: {n}" for n in prediction.notices)
        return lines

    is_final = any(getattr(s, "status", None) is not None and s.status.value == "final" for s in prediction.odds_snapshots)
    title = race.get("race_name") or race.get("race_id")
    lines.append(f"{title} 最終予想 " + ("[事後検証版]" if is_final else "[現時点版]"))
    lines.append(
        f"条件: {race.get('surface') or UNKNOWN}{race.get('distance_m') or '?'}m / "
        f"{race.get('head_count') or finish.head_count}頭 / 開催日: {race.get('date') or UNKNOWN} / "
        f"レース条件: {race.get('conditions') or UNKNOWN} / 重み: {weights}"
    )
    lines.extend(f"注意: {n}" for n in prediction.notices)

    place_p = {k: finish.place_bet_probability(k) for k in finish.win}
    by_place = sorted(finish.win, key=lambda k: (place_p[k], finish.win[k]), reverse=True)
    marks = {k: PLACE_MARKS[i] for i, k in enumerate(by_place[: len(PLACE_MARKS)])}
    has_pop = bool(prediction.popularity)

    lines.append("")
    lines.append("1. 結論(印は3着内率=馬券圏内確率の順)")
    for i, label in enumerate(("◎ 本命", "○ 対抗", "▲ 単穴")):
        if i < len(by_place):
            lines.append(f"  {label}: {names.get(by_place[i])}")
    lines.append("  △ 相手: " + "、".join(names.get(k) for k in by_place[3:5]))
    # 穴馬・危険な人気馬は「人気とのズレ」の有効性を検証してから表示する(設計R1、レビュー指摘5)
    unverified = UNKNOWN + "(人気とのズレによる抽出の有効性が未検証)"
    lines.append("  ☆ 穴: " + unverified)
    lines.append("  消し候補: " + UNKNOWN + "(複数の独立したマイナス要因を判定する材料が未実装)")

    plan = prediction.plan_a
    lines.append("")
    lines.append("2. 最も的中率を重視した買い目(A: 的中率最優先)")
    if plan is None:
        lines.append(f"  {UNKNOWN}(出走頭数不足)")
    else:
        lines.append(f"  判定: {plan.rule}")
        for bet in plan.bets:
            lines.append(f"  - {_bet_text(bet, names)}")
        lines.append(f"  点数: {plan.points}点 / いずれか的中する確率(モデル推定): {plan.hit_probability:.1%}")
        lines.append(f"  最有力1点: {_bet_text(plan.best_bet, names)}")
    lines.append("  B(バランス)・C(穴狙い): 次段階で実装予定(人気とのズレの有効性を検証してから)")

    lines.extend(format_pace_view(prediction.pace_view, names))
    lines.extend(format_scenarios(getattr(prediction, "scenarios", None), names, pace))
    lines.extend(format_simulation(getattr(prediction, "simulation", None), names))
    lines.append("")
    lines.append("10. 推定確率(全馬。モデル推定値)")
    as_of = getattr(prediction, "odds_as_of", None)
    src = getattr(prediction, "odds_source", None)
    src_text = "JRA 公式" if src == "jra" else "netkeiba"
    pop_head = f" / オッズ順(中間オッズ {src_text} {as_of[11:16]} 時点)" if as_of else " / 単勝人気(オッズ)"
    lines.append("   印 馬名  勝率 / 連対率 / 3着内率" + (pop_head if has_pop else ""))
    for k in sorted(finish.win, key=lambda k: finish.win[k], reverse=True):
        top3 = f"{finish.top3[k]:.1%}" if finish.top3 is not None else UNKNOWN
        pop = ""
        if has_pop:
            pop = (f" / {prediction.popularity[k]}番人気({prediction.win_odds[k]:.1f})"
                   if k in prediction.popularity else f" / {UNKNOWN}")
        lines.append(f"   {marks.get(k, '  ')} {names.get(k)}  {finish.win[k]:.1%} / {finish.top2[k]:.1%} / {top3}{pop}")
    from keiba_ai.probabilities import summary_text

    lines.append(f"  確率チェック: OK({summary_text(finish)}、各馬 勝率≦連対率≦3着内率)")

    decision = prediction.skip_decision
    lines.append("")
    lines.append("見送り判断")
    if decision is not None:
        lines.append(f"  判定: {decision.verdict}" + (f"(理由: {'、'.join(decision.reasons)})" if decision.reasons else ""))
        if decision.confidence_score is not None:
            lines.append(f"  自信スコア(◎の馬券圏内確率): {decision.confidence_score:.1%}")
        lines.append("  判定に使えなかった項目: " + "、".join(decision.unknowns))

    lines.append("")
    lines.append("最終結論")
    lines.append(f"  本命: {names.get(by_place[0])}")
    lines.append(f"  最も的中率を重視する1点: {_bet_text(plan.best_bet, names) if plan else UNKNOWN}")
    lines.append(f"  最も狙いたい穴馬: {unverified}")
    lines.append(f"  最も注意したい人気馬: {unverified}")
    grade = decision.grade if decision is not None and decision.grade else UNKNOWN
    lines.append(f"  レース信頼度: {grade}(S=比較的予想しやすい 〜 D=不確定要素が多い)")
    lines.append(f"  見送り判断: {decision.verdict if decision else UNKNOWN}")
    return lines


class _MemoFetcher:
    """1回目に取得したページを再利用する(影の予想で外部アクセスを増やさないため)。"""

    def __init__(self, inner, url: str, text: str) -> None:
        self._inner, self._url, self._text = inner, url, text

    def get(self, url: str):
        if url == self._url:
            return type("R", (), {"text": self._text})()
        return self._inner.get(url)


def record_with_shadow(args, conn, cache, fetcher, result, prediction) -> None:
    """本予想と、もう一方のモデルによる影の予想を predictions に追記する(phase6 7章-7)。

    影の予想は出馬表・オッズを再取得せず、本予想と同じ入力で計算する。
    """
    from dataclasses import replace

    from keiba_ai.model_v2 import load_artifact
    from keiba_ai.tracking import record_prediction

    race = result["race"]
    primary_kind = "v2" if any("確率モデル: v2" in n for n in prediction.notices) else f"a1:{args.weights}"
    record_prediction(conn, race, prediction, primary_kind, True)
    artifact = load_artifact()
    snapshot = prediction.odds_snapshots[0] if prediction.odds_snapshots else None  # 記録(tracking)と同じものを使う(phase16)
    url = NETKEIBA_SHUTUBA_URL.format(race_id=args.race_id)
    memo = _MemoFetcher(fetcher, url, getattr(prediction, "shutuba_html", ""))
    try:
        if primary_kind == "v2":
            shadow_kind, model_v2 = f"a1:{args.weights}", None
        elif artifact is not None and args.weights == "general":
            shadow_kind, model_v2 = "v2", replace(artifact, adopted=True)
        else:
            return
        _r, shadow = predict_race(
            args.race_id, memo, cache, conn, feature_weights=args.weights, auto_fetch_odds=snapshot is not None,
            odds_fetcher=(lambda _rid: snapshot), as_of=args.as_of, model_v2=model_v2,
        )
        if shadow.finish is not None:
            record_prediction(conn, race, shadow, shadow_kind, False)
    except Exception:  # noqa: BLE001 - 影の予想の失敗で本予想を妨げない
        logger.warning("影の予想(%s)の記録に失敗しました", args.race_id, exc_info=True)


PACE_UNKNOWN_TEXT = (f"{UNKNOWN}(自動予想は実際のペースとの相関 0.08 で精度不足のため行わない。"
                     "ペースは手動で選んだシナリオで確認: --pace / --replay)")


def format_scenarios(scn: dict | None, names: dict, pace: str | None) -> list[str]:
    """馬場・ペースのシナリオ(phase8 5.2)。通常予想・買い目・見送りは変わらないことを明記する。"""
    from keiba_ai.scenario import PACE_LABELS, SMALL_CHANGE

    if not scn:
        return []
    lines = ["", "3b. 馬場・ペースのシナリオ(通常予想の印・買い目・見送りは変わりません)"]
    base = scn["probs"]["base|none"]["top3"]
    lines.append(f"  馬場: 発表 {scn['announced_going'] or UNKNOWN} / 計算に使用 {scn['used_going'] or 'なし(確認できない)'}")
    if scn["going_change"] < SMALL_CHANGE:
        lines.append("  馬場による差はほぼない(全馬・全馬場で3着内率の差が1ポイント未満)")
    if pace:
        if not scn["pace_enabled"]:
            lines.append(f"  ペース「{PACE_LABELS[pace]}」: 計算できません({scn['pace_reason']})")
        else:
            key = f"{'base'}|{pace}"
            top3 = scn["probs"][key]["top3"]
            ranked = sorted(top3, key=lambda k: top3[k], reverse=True)[:5]
            lines.append(f"  ペース「{PACE_LABELS[pace]}」のときの3着内率 上位5頭"
                         + ("(暫定:確認期間での確認前)" if scn.get("provisional") else "") + ":")
            for k in ranked:
                diff = (top3[k] - base[k]) * 100
                lines.append(f"    {names.get(k, k)}: {top3[k]:.1%}(通常予想から {diff:+.1f}ポイント)")
            if scn["pace_change"] < SMALL_CHANGE:
                lines.append("  ペースによる差はほぼない(全馬で3着内率の差が1ポイント未満)")
    elif not scn["pace_enabled"]:
        lines.append(f"  ペースのシナリオ: 使えません({scn['pace_reason']})")
    lines.append(f"  本命 {names.get(scn['honmei'], scn['honmei'])} の全シナリオでの3着内率の最小値: {scn['honmei_min_top3']:.1%}")
    return lines


def format_pace_view(view: dict | None, names: dict) -> list[str]:
    """「3. レース展開予想」(STEP6)。予想であり、実測の精度を必ず添える。"""
    lines = ["", "3. レース展開予想(過去の位置取りから計算した予想)"]
    if not view:
        lines.append(f"  {UNKNOWN}(障害レース、または出走馬の情報不足)")
        return lines
    from keiba_ai.pace import STYLE_LABELS

    for label in STYLE_LABELS:
        members = [k for k in view["order3"] if view["styles"].get(k) == label]
        lines.append(f"  {label}: " + ("、".join(names.get(k, k) for k in members) if members else "—"))
    lines.append(f"  想定ペース: {PACE_UNKNOWN_TEXT}")
    if view.get("lone_speed"):
        lines.append(f"  単騎逃げの候補: {names.get(view['lone_speed'])}")
    lines.append("  予想隊列(3角): " + " → ".join(names.get(k, k) for k in view["order3"]))
    lines.append("  予想隊列(4角): " + " → ".join(names.get(k, k) for k in view["order4"]))
    if view.get("no_history"):
        lines.append("  過去の位置取りデータがない馬(位置は中団と仮置き): " + "、".join(names.get(k, k) for k in view["no_history"]))
    lines.append(f"  中盤のペース・仕掛けの位置: {UNKNOWN}(ラップのデータがないため)")
    acc = view.get("accuracy")
    if acc:
        lines.append(
            f"  精度の実測({acc.get('basis', '')}): 3角の順位相関 {acc['rho3']:.2f} / 4角 {acc['rho4']:.2f} / "
            f"先頭の的中 {acc['lead']:.0%} / ペース予想と実際の相関 {acc['pace_corr']:.2f}(ペース予想はほぼ当たらない水準)"
        )
    else:
        lines.append(f"  精度の実測: 未測定")
    return lines


def format_calibration(result) -> list[str]:
    lines = [
        f"校正対象: {result.model_key}",
        f"β(温度の逆数): {result.beta:.3f}",
        f"訓練期間: {result.train_period} ({result.n_train_races}レース) / 検証期間: {result.test_period} ({result.n_test_races}レース)",
    ]
    test = result.metrics.get("test") if result.metrics else None
    base = result.metrics.get("test_beta1") if result.metrics else None
    if test:
        lines.append(
            f"検証 log loss/レース: モデル {test['model_logloss']:.4f} (β=1.0: {base['model_logloss']:.4f}) / "
            f"市場 {test['market_logloss']:.4f} / 一様 {test['uniform_logloss']:.4f} / 差(モデル−市場) {test['logloss_gap_vs_market']:+.4f}"
        )
        for name, band in test["bands"].items():
            ratio = f"{band['ratio']:.2f}" if band["ratio"] is not None else "-"
            market_ratio = f"{band['market_ratio']:.2f}" if band["market_ratio"] is not None else "-"
            lines.append(
                f"  オッズ帯 {name}: 頭数{band['horses']} 勝利{band['wins']} 予測合計{band['predicted']:.1f} "
                f"比(予測/実績) {ratio} (市場: {market_ratio})"
            )
        if test.get("place_cross_entropy_per_horse") is not None:
            lines.append(f"  3着内確率の交差エントロピー/頭: {test['place_cross_entropy_per_horse']:.4f}")
    lines.append(f"市場比較ゲート(参考。期待値は使わない方針): {'合格' if result.gate_passed else '不合格'} {result.gate_details}")
    lines.extend(f"注記: {n}" for n in result.notes)
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    """手動実行用のCLIエントリポイント。詳細は OPERATIONS.md 参照。"""
    parser_arg = argparse.ArgumentParser(
        prog="keiba-ai-cli", description="競馬AI スクレイピング・バックフィルCLI"
    )
    parser_arg.add_argument("--db", default="keiba.db", help="SQLiteデータベースファイルパス")
    subparsers = parser_arg.add_subparsers(dest="command", required=True)

    fetch_parser = subparsers.add_parser("fetch-race", help="単一レースの結果を取得・保存する")
    fetch_parser.add_argument("race_id", help="netkeibaのrace_id(12桁)")

    predict_parser = subparsers.add_parser(
        "predict", help="出馬表(shutuba.html)を取得し、候補A1で次走予想を生成する(保存はしない)"
    )
    predict_parser.add_argument("race_id", help="netkeibaのrace_id(12桁)")
    predict_parser.add_argument(
        "--weights",
        choices=["general", "middle"],
        default="general",
        help="feature_weightsプロファイル: general(既定, 汎用) / middle(中距離特化重み)",
    )
    predict_parser.add_argument(
        "--odds",
        action="append",
        default=[],
        metavar="馬名=オッズ",
        help=(
            "単勝オッズを手動指定する(例: --odds リアライズシリウス=5.4 を出走馬の数だけ"
            "繰り返す)。既定では--no-auto-oddsを付けない限り自動取得を試みるため、"
            "自動取得に失敗した馬や値を上書きしたい場合にのみ指定すればよい。"
        ),
    )
    predict_parser.add_argument(
        "--no-auto-odds",
        action="store_true",
        help=(
            "単勝オッズの自動取得(Playwrightによるヘッドレスブラウザでのオッズページ"
            "描画、OPERATIONS.md 5.4.1節参照)を無効化する。Playwright未導入の環境や、"
            "起動を速くしたい場合に指定する。"
        ),
    )
    predict_parser.add_argument(
        "--replay", action="store_true", help="展開予想のアニメーション(HTML)を viz/predict_<race_id>.html に出力する"
    )
    predict_parser.add_argument(
        "--no-record", action="store_true", help="予想を predictions テーブルに記録しない(既定は記録する)"
    )
    predict_parser.add_argument(
        "--as-of",
        default=None,
        metavar="YYYY-MM-DD",
        help="特徴量に使うレースの上限日(この日付より前のレースのみ使う)。省略時は出馬表の開催日",
    )
    predict_parser.add_argument(
        "--going", default=None, choices=["良", "稍重", "重", "不良"],
        help="馬場を差し替えて通常予想を計算する(指定した予想は記録しない)",
    )
    predict_parser.add_argument(
        "--pace", default=None, choices=["slow", "middle", "high"],
        help="そのペース(スロー/平均/ハイ)のときの参考予想を追加表示する(通常予想・記録は変えない)",
    )
    predict_parser.add_argument(
        "--simulate", action="store_true",
        help="展開シミュレーション(1万回)の展開の型ごとの勝率を表示する(通常予想・記録は変えない)",
    )
    subparsers.add_parser(
        "build-payouts",
        help="キャッシュ済みresult.htmlから払戻(payouts)とレース条件(races.conditions)を構築する(ネットワーク不要)",
    )
    replay_parser = subparsers.add_parser(
        "replay", help="結果の隊列リプレイ(HTML)を作る(DB の通過順位・着差から。ネットワーク不要)"
    )
    replay_parser.add_argument("race_id", help="netkeibaのrace_id(12桁、DBに結果があるレース)")
    replay_parser.add_argument("--out", default=None, help="出力先(既定: viz/replay_<race_id>.html)")
    eval_pred_parser = subparsers.add_parser(
        "evaluate-predictions", help="記録済みの予想(predictions)を確定結果・払戻で答え合わせする"
    )
    eval_pred_parser.add_argument("--model", default=None, help="モデル種別(v2 / a1:general)。省略時は全種別")
    eval_pred_parser.add_argument("--since", default=None, metavar="YYYY-MM-DD", help="この開催日以降のみ(確認期間の評価用)")
    subparsers.add_parser(
        "train-model",
        help="確率モデルv2(条件付きロジット)を学習・評価し、採用条件を満たせば config/model_v2.json と見送り基準を保存する(DBは読み取りのみ)",
    )
    scn_parser = subparsers.add_parser(
        "train-scenario",
        help="ペースのシナリオモデルを学習・採否判定し config/model_scenario.json に保存する(DBは読み取りのみ。phase8)",
    )
    scn_parser.add_argument("--l2", type=float, default=None, help="L2(省略時は config/model_v2.json の選択値)")
    scn_parser.add_argument("--out", default=None, help="保存先(既定: config/model_scenario.json)")
    simp = subparsers.add_parser(
        "train-simulation",
        help="展開シミュレーションのモデルを学習・採否判定し config/model_simulation.json に保存する(DBは読み取りのみ。phase11)",
    )
    simp.add_argument("--l2", type=float, default=None, help="L2(省略時は config/model_v2.json の選択値)")
    simp.add_argument("--out", default=None, help="保存先(既定: config/model_simulation.json)")
    subparsers.add_parser(
        "backtest-bets",
        help="推奨買い目(A)・見送り判断のバックテストを行い、見送り・信頼度の基準を config/betting_rules.json に保存する",
    )

    calibrate_parser = subparsers.add_parser(
        "calibrate",
        help="勝率の温度βを推定し、校正指標を config/calibration.json に保存する(DBは読み取りのみ)",
    )
    calibrate_parser.add_argument(
        "--weights", choices=["general", "middle"], default="general", help="a1モデルの重みプロファイル"
    )
    calibrate_parser.add_argument("--train-fraction", type=float, default=0.7, help="訓練期間の割合(開催日単位)")

    backfill_parser = subparsers.add_parser(
        "backfill", help="日付範囲を指定して対象競馬場のレース結果を一括取得する"
    )
    backfill_parser.add_argument("--from-date", required=True, help="開始日 YYYY-MM-DD")
    backfill_parser.add_argument("--to-date", required=True, help="終了日 YYYY-MM-DD")
    backfill_parser.add_argument(
        "--all-tracks", action="store_true", help="Phase1対象4場に限定せず全競馬場を取得する"
    )

    backtest_parser = subparsers.add_parser(
        "backtest", help="蔵積済みデータにwalk-forwardバックテスト(性能検証)を実行する"
    )
    backtest_parser.add_argument(
        "--model",
        choices=["elo", "a1"],
        default="elo",
        help="強さ推定モデル: elo(既定, レーティング型) / a1(候補A1, 特徴量ベースヒューリスティック)",
    )
    backtest_parser.add_argument(
        "--selective",
        action="store_true",
        help="bias.pyの統計的検定で市場とのエッジが有意と判定されたレースのみ購けた場合の収益性を検証する(requirements.md 4.2.1)",
    )
    backtest_parser.add_argument(
        "--distance-category",
        choices=["short_mile", "middle", "long"],
        default=None,
        help=(
            "指定した距離区分(features.distance_categoryの分類: 短距離〜マイル/中距離/長距離)"
            "に一致するレースのみを評価対象とする(既定: 指定なし=全レース)"
        ),
    )
    backtest_parser.add_argument(
        "--weights",
        choices=["general", "middle"],
        default="general",
        help="a1モデルのfeature_weightsプロファイル: general(既定, 汎用) / middle(中距離特化重み)",
    )

    optimize_parser = subparsers.add_parser(
        "optimize",
        help="候補A2(ロジスティック回帰)で特徴量重みをデータから学習し、手動重み(候補A1)と検証期間で比較する",
    )
    optimize_parser.add_argument(
        "--distance-category",
        choices=["short_mile", "middle", "long"],
        default=None,
        help="指定した距離区分のレースのみを学習・検証対象とする(既定: 指定なし=全レース)",
    )
    optimize_parser.add_argument(
        "--train-fraction",
        type=float,
        default=0.7,
        help="時系列分割における訓練データの割合(既定0.7、残りを検証期間とする)",
    )

    args = parser_arg.parse_args(argv)
    _configure_logging()

    conn = sqlite3.connect(args.db)
    storage.init_db(conn)
    cache = TwoStageCache(conn)
    from keiba_ai.fetcher import RateLimiter

    shared_rate_limiter = RateLimiter(min_interval=3.0)
    fetcher = build_default_fetcher(rate_limiter=shared_rate_limiter)

    if args.command == "fetch-race":
        result = fetch_and_store_race_result(args.race_id, fetcher, cache, conn)
        print(f"保存完了: race_id={args.race_id}, 出走頭数={len(result['entries'])}")
    elif args.command == "predict":
        manual_win_odds: dict[str, float] = {}
        for item in args.odds:
            if "=" not in item:
                parser_arg.error(f"--odds の形式が不正です(馬名=オッズ の形式で指定してください): {item!r}")
            horse_name, _, odds_text = item.partition("=")
            try:
                manual_win_odds[horse_name] = float(odds_text)
            except ValueError:
                parser_arg.error(f"--odds のオッズ値が数値として解釈できません: {item!r}")

        result, prediction = predict_race(
            args.race_id,
            fetcher,
            cache,
            conn,
            feature_weights=args.weights,
            manual_win_odds=manual_win_odds or None,
            auto_fetch_odds=not args.no_auto_odds,
            as_of=args.as_of,
            rate_limiter=shared_rate_limiter,
            going=args.going,
            scenarios=bool(args.replay or args.pace),
            simulate=bool(args.replay or args.simulate),
        )
        for line in format_prediction(result, prediction, args.weights, pace=args.pace):
            print(line)
        if args.replay and prediction.finish is not None:
            from keiba_ai.replay import build_prediction_replay_data, render_html

            out = Path(__file__).resolve().parents[2] / "viz" / f"predict_{args.race_id}.html"
            out.parent.mkdir(parents=True, exist_ok=True)
            try:  # アニメーションを作れないレース(障害など)でも、予想の記録は続ける
                out.write_text(render_html(build_prediction_replay_data(result, prediction)), encoding="utf-8")
                print(f"展開予想のアニメーションを作成しました: {out}")
            except ValueError as exc:
                print(f"展開予想のアニメーションは作成できません({exc})")
        if args.going is not None and not args.no_record:
            print("馬場を手動で指定したため、この予想は記録しません(事後検証の汚染防止)。")
        elif not args.no_record and prediction.finish is not None:
            record_with_shadow(args, conn, cache, fetcher, result, prediction)
    elif args.command == "build-payouts":
        from keiba_ai.payouts import build_payouts_from_cache

        stats = build_payouts_from_cache(conn, NETKEIBA_RESULT_URL)
        print(f"payouts構築: {stats}")
    elif args.command == "replay":
        from keiba_ai.replay import write_replay

        out = Path(args.out) if args.out else Path(__file__).resolve().parents[2] / "viz" / f"replay_{args.race_id}.html"
        print(f"作成しました: {write_replay(conn, args.race_id, out)}")
    elif args.command == "evaluate-predictions":
        import json

        from keiba_ai.tracking import evaluate_predictions

        kinds = [args.model] if args.model else [r[0] for r in conn.execute("SELECT DISTINCT model_kind FROM predictions")]
        for kind in kinds:  # 主指標は一括の予想(batch)、副指標は発走前の予想(reports/confirm/preregistration.md)
            for source in ("batch", "pre_race"):
                print(json.dumps(evaluate_predictions(conn, kind, args.since, source=source), ensure_ascii=False, indent=1))
    elif args.command == "train-model":
        import json

        from keiba_ai.model import HorseRaceAdvisor
        from keiba_ai.model_v2 import save_artifact
        from keiba_ai.recommend import save_rules
        from keiba_ai.train_v2 import train_and_evaluate

        # ★2(上位3着の順序も使う学習)で採用した重み。拡充後の再評価を受け、ユーザー判断(2026-10-02)で維持
        artifact, rules_by_model, metrics = train_and_evaluate(conn, HorseRaceAdvisor().score, stage_weights=(1.0, 0.5, 0.25))
        save_artifact(artifact)  # 不採用でも結果は保存(adopted=False のため predict では使われない)
        save_rules(rules_by_model["v2"])  # v2 用の基準は betting_rules_v2.json(A1 用の基準は上書きしない)
        print(f"採用: {artifact.adopted} {artifact.adoption_checks}")
        print(json.dumps({k: metrics[k]["logloss_test"] for k in ("a1", "v2")}, ensure_ascii=False))
    elif args.command == "train-scenario":
        import json

        from keiba_ai.model import HorseRaceAdvisor
        from keiba_ai.model_v2 import load_artifact
        from keiba_ai.scenario import DEFAULT_SCENARIO_PATH, run_scenario_training, save_scenario

        l2 = args.l2
        if l2 is None:
            art = load_artifact()
            l2 = (art.metrics.get("best_l2") if art is not None else None) or 0.01
        artifact, res = run_scenario_training(conn, HorseRaceAdvisor().score, l2, db_name=str(args.db))
        out = Path(args.out) if args.out else DEFAULT_SCENARIO_PATH
        save_scenario(artifact, out)
        print(f"保存: {out} / 有効な基準モデル: {artifact.enabled_for or 'なし(ペース切替は無効)'}")
        print(json.dumps(res["checks"], ensure_ascii=False, indent=1, default=str))
    elif args.command == "train-simulation":
        import json

        from keiba_ai.model import HorseRaceAdvisor
        from keiba_ai.model_v2 import load_artifact
        from keiba_ai.simulation import DEFAULT_SIM_PATH, run_simulation_training, save_simulation

        l2 = args.l2
        if l2 is None:
            art = load_artifact()
            l2 = (art.metrics.get("best_l2") if art is not None else None) or 0.01
        artifact, res = run_simulation_training(conn, HorseRaceAdvisor().score, l2, db_name=str(args.db))
        out = Path(args.out) if args.out else DEFAULT_SIM_PATH
        save_simulation(artifact, out)
        print(f"保存: {out} / 有効な基準モデル: {artifact.enabled_for or 'なし(展開シミュレーションは表示しない)'}")
        print(json.dumps({k: {"passed": v.get("passed"), "races": v.get("races")} for k, v in res["checks"].items()}, ensure_ascii=False))
    elif args.command == "backtest-bets":
        import json

        from keiba_ai.backtest_bets import run_bet_backtest
        from keiba_ai.model import HorseRaceAdvisor
        from keiba_ai.recommend import save_rules

        report = run_bet_backtest(conn, HorseRaceAdvisor().score, weights="general")
        save_rules(report.rules)
        print(f"β={report.beta:.3f} 訓練{report.train_period} 検証{report.test_period}")
        print(json.dumps(report.results["test"], ensure_ascii=False, indent=1))
    elif args.command == "calibrate":
        from keiba_ai.calibration import (
            DEFAULT_CALIBRATION_PATH,
            load_calibration,
            model_key_for,
            run_calibration,
            save_calibrations,
        )
        from keiba_ai.model import DISTANCE_CATEGORY_FEATURE_WEIGHTS, HorseRaceAdvisor
        from keiba_ai.optimize import build_training_rows

        advisor = (
            HorseRaceAdvisor(feature_weights=DISTANCE_CATEGORY_FEATURE_WEIGHTS[args.weights])
            if args.weights in DISTANCE_CATEGORY_FEATURE_WEIGHTS
            else HorseRaceAdvisor()
        )
        key = model_key_for("a1", args.weights)
        rows = build_training_rows(conn)
        calibration_result = run_calibration(rows, advisor.score, key, train_fraction=args.train_fraction)
        existing = {}
        for other in ("a1:general", "a1:middle"):
            loaded = load_calibration(other)
            if loaded is not None and other != key:
                existing[other] = loaded
        existing[key] = calibration_result
        save_calibrations(existing)
        for line in format_calibration(calibration_result):
            print(line)
        print(f"保存先: {DEFAULT_CALIBRATION_PATH}")
    elif args.command == "backfill":
        track_codes = None if args.all_tracks else TARGET_TRACK_CODES
        results = backfill_date_range(args.from_date, args.to_date, fetcher, cache, conn, track_codes=track_codes)
        print(f"バックフィル完了: {len(results)}レース取得")
    elif args.command == "backtest" and args.selective:
        from keiba_ai.backtest import run_bias_filtered_backtest

        report = run_bias_filtered_backtest(conn, strength_model=args.model)
        print(f"モデル: {args.model} (バイアスフィルタ有効)")
        print(f"バイアス評価対象レース数(単勝オッズ判明分): {report.races_considered}")
        print(f"エッジ検出で賭けたレース数: {report.races_bet}")
        print(f"  的中率: {report.bet_hit_rate:.1%}")
        print(f"  回収率: {report.bet_roi:.1%} (賭金 {report.bet_stake:.0f}単位)")
        print(
            f"参考: 同じ{report.races_considered}レースを全て賭けた場合 → "
            f"的中率{report.baseline_hit_rate:.1%} / 回収率{report.baseline_roi:.1%}"
        )
    elif args.command == "backtest":
        from keiba_ai.backtest import run_walk_forward_backtest

        advisor = None
        if args.model == "a1" and args.weights == "middle":
            from keiba_ai.model import DISTANCE_CATEGORY_FEATURE_WEIGHTS, HorseRaceAdvisor

            advisor = HorseRaceAdvisor(feature_weights=DISTANCE_CATEGORY_FEATURE_WEIGHTS["middle"])

        report = run_walk_forward_backtest(
            conn, strength_model=args.model, advisor=advisor, distance_category=args.distance_category
        )
        print(f"モデル: {args.model} (重み: {args.weights}, 距離区分: {args.distance_category or '全て'})")
        print(f"評価対象レース数: {report.races_evaluated} (スキップ: {report.skipped_races})")
        print(f"単勝的中率(◎): {report.win_hit_rate:.1%}")
        print(f"馬連的中率(◎-〇): {report.quinella_hit_rate:.1%}")
        print(f"ワイド的中率(◎-△): {report.wide_hit_rate:.1%}")
        print(f"単勝回収率: {report.win_roi:.1%} (賭金 {report.win_stake:.0f}単位)")
        print(f"予想順位の妥当性(平均順位相関): {report.mean_rank_correlation:.3f}")
    elif args.command == "optimize":
        from keiba_ai.model import DISTANCE_CATEGORY_FEATURE_WEIGHTS, HorseRaceAdvisor
        from keiba_ai.optimize import (
            build_training_rows,
            evaluate_advisor_on_rows,
            fit_logistic_regression_advisor,
            split_rows_chronologically,
        )

        rows = build_training_rows(conn, distance_category=args.distance_category)
        train_rows, test_rows = split_rows_chronologically(rows, train_fraction=args.train_fraction)
        print(f"距離区分: {args.distance_category or '全て'}")
        print(f"学習データ行数: {len(train_rows)} / 検証データ行数: {len(test_rows)}")

        if not train_rows or not test_rows:
            print("学習・検証データが不足しているため最適化を実行できません。")
        else:
            a2_advisor = fit_logistic_regression_advisor(train_rows)
            print("学習された係数(候補A2、符号・相対的な大きさの目安):")
            for name, coef in a2_advisor.coefficients().items():
                print(f"  {name}: {coef:+.3f}")

            candidates: dict[str, object] = {
                "汎用手動重み(候補A1)": HorseRaceAdvisor(),
                "候補A2(ロジスティック回帰)": a2_advisor,
            }
            if args.distance_category in DISTANCE_CATEGORY_FEATURE_WEIGHTS:
                candidates[f"{args.distance_category}特化手動重み(候補A1)"] = HorseRaceAdvisor(
                    feature_weights=DISTANCE_CATEGORY_FEATURE_WEIGHTS[args.distance_category]
                )

            print("検証期間(学習に使っていないデータ)での性能比較:")
            for label, candidate_advisor in candidates.items():
                eval_report = evaluate_advisor_on_rows(test_rows, candidate_advisor)
                print(
                    f"  {label}: 評価対象{eval_report.races_evaluated}レース "
                    f"単勝的中率{eval_report.win_hit_rate:.1%} 単勝回収率{eval_report.win_roi:.1%}"
                )

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
