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
from datetime import date, timedelta
from typing import TYPE_CHECKING, Protocol

from keiba_ai import parser, storage
from keiba_ai.cache import TwoStageCache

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
) -> tuple[dict[str, object], pipeline.RacePrediction]:
    """出馬表(shutuba.html)を取得し、候補A1で次走予想(RacePrediction)を生成する。

    storageへの保存は行わない(予想専用、fetch_and_store_race_resultとは異なり
    結果が未確定なため)。戦り値はparse_shutubaのrace情報とRacePredictionの組。

    feature_weights: "general"(既定、汎用重み)または
        model.DISTANCE_CATEGORY_FEATURE_WEIGHTSに登録済みの距離区分名
        (例: "middle")。登録の無い区分を指定した場合はValueError。
    auto_fetch_odds: True(既定)の場合、odds_fetcher.fetch_win_odds()で
        Playwright(ヘッドレスChromium)による自動オッズ取得を試みる
        (netkeibaの出馬表/オッズページは単勝オッズをJavaScript経由で後から描画するため、
        通常の静的HTML取得では得られない、OPERATIONS.md 5.4.1節参照)。失敗しても
        例外にはせず結果なしとして続行する。
    manual_win_odds: 馬名キーの単勝オッズ辞書(例: {"リアライズシリウス": 5.4})。
        auto_fetch_oddsの結果より優先される(自動取得の修正/補完用)。
    odds_fetcher: Callable[[str], dict[str, float]] | None。指定しなければ
        odds_fetcher.fetch_win_odds(race_id, user_agent=...)を使う(テスト用の
        差し替えフック)。

    **既知の制約**: parse_shutubaのドックストリング参照。枠番・馬番・馬体重は
    発走前は未確定のことが多く、該当する特徴量は中立値にフォールバックする
    (予想自体は可能だが精度はやや落ちる)。
    """
    from keiba_ai import pipeline
    from keiba_ai.backtest import build_feature_history
    from keiba_ai.betting import scores_to_win_probabilities
    from keiba_ai.model import DISTANCE_CATEGORY_FEATURE_WEIGHTS, HorseRaceAdvisor

    if feature_weights == "general":
        advisor = HorseRaceAdvisor()
    elif feature_weights in DISTANCE_CATEGORY_FEATURE_WEIGHTS:
        advisor = HorseRaceAdvisor(feature_weights=DISTANCE_CATEGORY_FEATURE_WEIGHTS[feature_weights])
    else:
        raise ValueError(
            f"unknown feature_weights: {feature_weights!r} "
            f"(expected 'general' or one of {sorted(DISTANCE_CATEGORY_FEATURE_WEIGHTS)})"
        )

    url = NETKEIBA_SHUTUBA_URL.format(race_id=race_id)
    cached_html = cache.get(url)
    if cached_html is None:
        html = fetcher.get(url).text
        cache.put_provisional(url, html)
    else:
        html = cached_html

    result = parser.parse_shutuba(html, race_id=race_id)
    race = result["race"]
    entries = result["entries"]

    if race.get("track_code") is None:
        race["track_code"] = race_id[4:6]

    feature_history = build_feature_history(conn)
    head_count = len(entries)
    today = date.today().isoformat()

    scores: dict[str, float] = {}
    for entry in entries:
        key = entry.get("horse_id") or str(entry.get("horse_number"))
        features = feature_history.get_features(
            key,
            entry.get("jockey_name"),
            race.get("track_code"),
            post_position=entry.get("post_position"),
            surface=race.get("surface"),
            date=race.get("date") or today,
            head_count=head_count,
            distance_m=race.get("distance_m"),
            direction=race.get("direction"),
            track_condition=race.get("track_condition"),
            weight_carried=entry.get("weight_carried"),
        )
        scores[key] = advisor.score(features)

    win_probs = scores_to_win_probabilities(scores) if scores else {}
    win_odds = {
        (entry.get("horse_id") or str(entry.get("horse_number"))): entry["win_odds"]
        for entry in entries
        if entry.get("win_odds") is not None
    }

    name_to_key = {
        entry.get("horse_name"): (entry.get("horse_id") or str(entry.get("horse_number")))
        for entry in entries
    }

    if auto_fetch_odds:
        if odds_fetcher is not None:
            fetch_fn = odds_fetcher
        else:
            from keiba_ai.odds_fetcher import fetch_win_odds

            def fetch_fn(rid: str) -> dict[str, float]:
                return fetch_win_odds(rid, user_agent=DEFAULT_USER_AGENT)

        try:
            fetched_odds_by_name = fetch_fn(race_id)
        except Exception:
            logger.warning("race_id=%s: 自動オッズ取得中に予期しないエラーが発生しました。", race_id, exc_info=True)
            fetched_odds_by_name = {}
        for horse_name, odds_value in fetched_odds_by_name.items():
            key = name_to_key.get(horse_name)
            if key is not None:
                win_odds[key] = odds_value

    if manual_win_odds:
        for horse_name, odds_value in manual_win_odds.items():
            key = name_to_key.get(horse_name)
            if key is None:
                logger.warning("--odds で指定された馬名 %r が出走馬に見つかりませんでした", horse_name)
                continue
            win_odds[key] = odds_value

    prediction = pipeline.build_race_prediction(
        race_id, win_probs, win_odds=win_odds or None
    )
    return result, prediction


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
):
    """実運用向けのPoliteFetcherを構築する(実ネットワークアクセスを行う)。"""
    import requests

    from keiba_ai.fetcher import PoliteFetcher, RateLimiter, RobotsChecker

    session = requests.Session()
    return PoliteFetcher(
        user_agent=user_agent,
        rate_limiter=RateLimiter(min_interval=min_interval_seconds),
        robots_checker=RobotsChecker(session=session),
        session=session,
        max_requests_per_day=max_requests_per_day,
    )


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
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    conn = sqlite3.connect(args.db)
    storage.init_db(conn)
    cache = TwoStageCache(conn)
    fetcher = build_default_fetcher()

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
        )
        race = result["race"]
        name_by_key = {
            (entry.get("horse_id") or str(entry.get("horse_number"))): entry.get("horse_name")
            for entry in result["entries"]
        }

        if not prediction.horse_scores:
            print("出走馬情報を取得できませんでした(race_idやページ構造をご確認ください)")
        else:
            print(
                f"レース: {race.get('race_name')} "
                f"({race.get('surface') or '?'}{race.get('distance_m') or '?'}m, "
                f"{race.get('head_count') or len(prediction.horse_scores)}頭, 重み: {args.weights})"
            )
            print("予想順位:")
            for item in prediction.horse_scores:
                horse_name = name_by_key.get(item["name"], item["name"])
                print(f"  {item['mark']:>2} {horse_name}: 勝率{item['win_probability']:.1%}")

            print("買い目候補:")
            for suggestion in prediction.suggestions:
                combo_names = "-".join(name_by_key.get(h, h) for h in suggestion.combination)
                ev_text = (
                    f" EV={suggestion.expected_value:.2f}"
                    if suggestion.expected_value is not None
                    else "(オッズ未取得のためEV計算不可)"
                )
                print(
                    f"  {suggestion.mark} {suggestion.bet_type}: {combo_names} "
                    f"確率{suggestion.probability:.1%}{ev_text}"
                )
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
