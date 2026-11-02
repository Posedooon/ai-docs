"""確率モデル v2: 条件付きロジット(レース内softmax)+ 拡張特徴量
(reports/phase4_model_design.md v1)。

要点:
- 特徴量は「対象レースの開催日より前」の情報のみ。履歴は**日付単位**で更新し、
  同日の他レースの結果は使わない(predictと同条件、R3/R5)。
- 障害レースは学習・評価・履歴から除外(R6)。
- DB開始後 WARMUP_DAYS 日は学習・評価対象外(履歴の蓄積には使う、R2)。
- 出走回数は直近365日窓。horses.career_record は使わない(取得時点の通算成績でリーク、R2)。
- 過去の市場評価は、過去レース内で正規化した市場確率×頭数(平均1)の対数で使う(R9)。
- 期待値は使わない(ユーザー方針)。オッズは「過去レースの市場評価」としてのみ使い、
  今回レースのオッズは入力しない。
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import unicodedata
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date as _date
from pathlib import Path

import numpy as np

from keiba_ai import storage
from keiba_ai.features import FeatureHistory
from keiba_ai.pace import PACE_FEATURES, PaceState, corner_positions

logger = logging.getLogger(__name__)

WARMUP_DAYS = 180
RUN_WINDOW_DAYS = 365
MARGIN_CAP_PER_KM = 3.0
PRIOR_STRENGTH = 20.0
DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / "config" / "model_v2.json"

# A1由来の特徴量(track_biasは日付単位更新で常に中立値になるため除外、R3)
A1_FEATURES = (
    "recent_form", "track_score", "jockey_score", "time_index", "course_aptitude",
    "track_condition_aptitude", "pace_style", "weight_burden",
)
V2_FEATURES = (
    "mkt_log_mean3", "pop_norm_mean3", "mkt_missing",
    "margin_mean3", "margin_missing", "l3f_rank_mean3",
    "finish_mean5", "finish_best5",
    "prize_log", "prize_diff",
    "runs_365_log", "days_since_log", "dist_change_km",
    "jockey_top3", "trainer_top3",
    "weight_dev", "is_female", "age",
    "umaban_rel", "umaban_missing",
    "no_history", "no_history_outside_db", "dnf_rate5",
)
# 馬場差補正タイム指数(reports/phase5_speed_figure_design.md)
FIG_FEATURES = ("fig_last", "fig_best3", "fig_mean3", "fig_missing")
BASE_FEATURE_NAMES: tuple[str, ...] = V2_FEATURES + A1_FEATURES
FIG_FEATURE_NAMES: tuple[str, ...] = BASE_FEATURE_NAMES + FIG_FEATURES
# 展開(隊列・ペース)の特徴量(reports/phase7_pace_design.md)
FEATURE_NAMES: tuple[str, ...] = FIG_FEATURE_NAMES + PACE_FEATURES
PAR_MIN_COUNT = 30
VARIANT_MIN_RACES = 3
VARIANT_SHRINK = 2.0

_PRIZE_PATTERN = re.compile(r"本賞金[:：]\s*([\d.]+)")


def normalize_text(text: str | None) -> str:
    return unicodedata.normalize("NFKC", text or "")


def is_jump_race(conditions: str | None, surface: str | None = None) -> bool:
    return "障害" in normalize_text(conditions)


def is_debut_race(conditions: str | None) -> bool:
    return "新馬" in normalize_text(conditions)


def extract_prize_log(conditions: str | None) -> float | None:
    """1着本賞金(万円)の log1p。取れなければ None(確認できない)。"""
    match = _PRIZE_PATTERN.search(normalize_text(conditions))
    if not match:
        return None
    try:
        return math.log1p(float(match.group(1)))
    except ValueError:
        return None


def split_runners(entries: list[dict]) -> tuple[list[dict], list[dict]]:
    """(出走馬, 取消・除外馬) に分ける(phase4 7章 必須D)。

    着順なし かつ 単勝オッズなし → 取消・除外(頭数から除外)。
    着順なし かつ オッズあり → 競走中止(出走馬として残し、最下位扱い)。
    """
    runners, scratched = [], []
    for e in entries:
        (scratched if (e.get("finish_position") is None and e.get("win_odds") is None) else runners).append(e)
    return runners, scratched


DNF_POSITION = 99


def class_bucket(conditions: str | None) -> str:
    """条件文字列からクラス区分を判定する(タイム指数のクラス補正用)。"""
    t = normalize_text(conditions)
    if "新馬" in t:
        return "debut"
    if "未勝利" in t:
        return "maiden"
    for label, key in (("1勝", "c1"), ("500万", "c1"), ("2勝", "c2"), ("1000万", "c2"), ("3勝", "c3"), ("1600万", "c3")):
        if label in t:
            return key
    if "オープン" in t or re.search(r"G[1-3IⅠⅡⅢ]|\(L\)|リステッド", t):
        return "open"
    return "other"


def soft_clip(x: float) -> float:
    """なめらかな飽和変換 2·tanh(x/2)(外れ値の影響を抑える、設計7章-5)。"""
    return 2.0 * math.tanh(x / 2.0)


def _parse_sex_age(sex_age: str | None) -> tuple[float, float | None]:
    text = normalize_text(sex_age)
    female = 1.0 if text.startswith("牝") else 0.0
    digits = re.findall(r"\d+", text)
    return female, (float(digits[0]) if digits else None)


@dataclass
class PastRun:
    date: str
    finish_norm: float | None
    market_log: float | None  # log(市場確率×頭数)
    pop_norm: float | None
    margin_per_km: float | None
    l3f_rank_norm: float | None
    prize_log: float | None
    distance_m: int | None
    dnf: bool
    fig: float | None = None  # 馬場差補正タイム指数(1000mあたり秒、大きいほど速い)
    pos3: float | None = None  # 3角の正規化位置(0=先頭)
    pos4: float | None = None  # 4角の正規化位置
    pace_z: float | None = None  # そのレースの実際のペース指数(大きいほどハイペース)
    top3: bool = False


class HorseHistoryV2:
    """日付単位で更新する履歴(馬・騎手・調教師)。"""

    def __init__(self) -> None:
        self.runs: dict[str, list[PastRun]] = defaultdict(list)
        self.jockey: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [3着内, 出走]
        self.trainer: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        self.global_top3 = [0, 0]
        self.a1 = FeatureHistory()
        self.par_times: dict[tuple, list[float]] = defaultdict(list)  # (競馬場, 芝/ダ, 距離) -> 1000mあたり秒
        self.class_offset: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])  # クラス -> [残差合計, 件数]
        self.fig_log: list[float] = []  # 分位点の報告用
        self.pace = PaceState()

    # --- 特徴量 ---------------------------------------------------------------
    def _rate(self, table: dict, name: str | None) -> float:
        prior = (self.global_top3[0] / self.global_top3[1]) if self.global_top3[1] else 0.3
        if not name or name not in table:
            return prior
        top3, n = table[name]
        return (top3 + PRIOR_STRENGTH * prior) / (n + PRIOR_STRENGTH)

    def features_for_race(self, race: dict, entries: list[dict], keys: list[str]) -> list[dict[str, float]]:
        race_date = race.get("date")
        distance = race.get("distance_m")
        prize = extract_prize_log(race.get("conditions"))
        n = len(entries)
        weights = [e.get("weight_carried") for e in entries]
        valid_w = [w for w in weights if w is not None]
        mean_w = sum(valid_w) / len(valid_w) if valid_w else None
        rows = []
        runs_list = [[r for r in self.runs.get(k, []) if race_date is None or r.date < race_date] for k in keys]
        pace_rows = self.pace.features(race, entries, runs_list)
        for idx, (key, entry, w) in enumerate(zip(keys, entries, weights)):
            runs = runs_list[idx]
            last3, last5 = runs[-3:], runs[-5:]

            def mean(values, default):
                vals = [v for v in values if v is not None]
                return (sum(vals) / len(vals)) if vals else default

            mkt = [r.market_log for r in last3 if r.market_log is not None]
            margins = [r.margin_per_km for r in last3 if r.margin_per_km is not None]
            finishes5 = [r.finish_norm for r in last5 if r.finish_norm is not None]
            prev_prizes = [r.prize_log for r in last3 if r.prize_log is not None]
            recent_runs = 0
            days_since = None
            if race_date and runs:
                d0 = _date.fromisoformat(race_date)
                recent_runs = sum(1 for r in runs if (d0 - _date.fromisoformat(r.date)).days <= RUN_WINDOW_DAYS)
                days_since = (d0 - _date.fromisoformat(runs[-1].date)).days
            female, age = _parse_sex_age(entry.get("sex_age"))
            umaban = entry.get("horse_number")
            a1 = self.a1.get_features(
                key, entry.get("jockey_name"), race.get("track_code"),
                surface=race.get("surface"), date=None, head_count=n, distance_m=distance,
                direction=race.get("direction"), track_condition=race.get("track_condition"),
                weight_carried=w,
            )
            row = {
                "mkt_log_mean3": sum(mkt) / len(mkt) if mkt else 0.0,
                "pop_norm_mean3": mean([r.pop_norm for r in last3], 0.5),
                "mkt_missing": 0.0 if mkt else 1.0,
                "margin_mean3": sum(margins) / len(margins) if margins else 1.0,
                "margin_missing": 0.0 if margins else 1.0,
                "l3f_rank_mean3": mean([r.l3f_rank_norm for r in last3], 0.5),
                "finish_mean5": sum(finishes5) / len(finishes5) if finishes5 else 0.5,
                "finish_best5": max(finishes5) if finishes5 else 0.5,
                "prize_log": prize if prize is not None else 0.0,
                "prize_diff": (prize - sum(prev_prizes) / len(prev_prizes)) if (prize is not None and prev_prizes) else 0.0,
                "runs_365_log": math.log1p(recent_runs),
                "days_since_log": math.log1p(min(days_since, 365)) if days_since is not None else math.log1p(365),
                "dist_change_km": ((distance - runs[-1].distance_m) / 1000.0)
                if (distance and runs and runs[-1].distance_m) else 0.0,
                "jockey_top3": self._rate(self.jockey, entry.get("jockey_name")),
                "trainer_top3": self._rate(self.trainer, entry.get("trainer_name")),
                "weight_dev": (w - mean_w) if (w is not None and mean_w is not None) else 0.0,
                "is_female": female,
                "age": age if age is not None else 4.0,
                "umaban_rel": (umaban / n) if (umaban and n) else 0.5,
                "umaban_missing": 0.0 if umaban else 1.0,
                "no_history": 0.0 if runs else 1.0,
                "no_history_outside_db": 1.0 if (not runs and not is_debut_race(race.get("conditions"))) else 0.0,
                "dnf_rate5": (sum(1 for r in last5 if r.dnf) / len(last5)) if last5 else 0.0,
            }
            figs = [soft_clip(r.fig) for r in last3 if r.fig is not None]
            last_fig = runs[-1].fig if runs else None
            row["fig_last"] = soft_clip(last_fig) if last_fig is not None else 0.0
            row["fig_best3"] = max(figs) if figs else 0.0
            row["fig_mean3"] = sum(figs) / len(figs) if figs else 0.0
            row["fig_missing"] = 0.0 if figs else 1.0
            for name in A1_FEATURES:
                row[name] = a1[name]
            row.update(pace_rows[idx])
            rows.append(row)
        return rows

    # --- 更新(日付単位で、その日の全レースの特徴量を作った後に呼ぶ) ----------------------
    def _par(self, race: dict) -> float | None:
        key = (race.get("track_code"), race.get("surface"), race.get("distance_m"))
        values = self.par_times.get(key)
        if not race.get("track_code") or not values or len(values) < PAR_MIN_COUNT:
            return None  # 件数不足は欠損(全競馬場での代用はしない、設計7章-3)
        return float(np.median(values))

    def update_day(self, day_races: list[tuple[dict, list[dict], list[str]]]) -> None:
        """その日の全レースの結果で履歴を更新する(馬場差補正タイム指数を含む、設計7章)。

        順序: 残差計算 → クラス補正 c で当日の馬場差 v を推定 → fig 記録 → par・c を更新。
        """
        per_race = []  # (race, runners, keys, par, km, race_resid, cls)
        groups: dict[tuple, list[float]] = defaultdict(list)
        for race, entries, keys in day_races:
            if is_jump_race(race.get("conditions"), race.get("surface")):
                continue
            runners, _ = split_runners(entries)
            rkeys = [k for k, e in zip(keys, entries) if e in runners]
            distance = race.get("distance_m")
            par = self._par(race) if distance else None
            km = distance / 1000.0 if distance else None
            resid = None
            if par is not None:
                per_km = [e["time"] / km - par for e in runners if e.get("time") is not None and e.get("finish_position")]
                if per_km:
                    resid = float(np.median(per_km))
            cls = class_bucket(race.get("conditions"))
            per_race.append((race, runners, rkeys, par, km, resid, cls))
            if resid is not None:
                total, n = self.class_offset[cls]
                c = total / n if n else 0.0
                groups[(race.get("track_code"), race.get("surface"))].append(resid - c)
        # 展開: その日の更新より前の状態で、予想ペース(pressure)・実際のペース・位置を計算
        pace_info = []
        for race, runners, rkeys, par, km, resid, cls in per_race:
            n_run = len(runners)
            runs_list = [list(self.runs.get(k, [])) for k in rkeys]
            pressure = self.pace.expectations(race, runners, runs_list).pressure if runners else None
            raw_pace, pace_z = self.pace.race_pace_z(race, runners)
            positions = [corner_positions(e.get("passing_order"), n_run) if e.get("finish_position") else (None, None)
                         for e in runners]
            pace_info.append((pressure, raw_pace, pace_z, positions))
        variant = {}
        for g, values in groups.items():
            variant[g] = float(np.median(values)) if len(values) >= VARIANT_MIN_RACES else sum(values) / (len(values) + VARIANT_SHRINK)
        for (race, runners, rkeys, par, km, resid, cls), (pressure, raw_pace, pace_z, positions) in zip(per_race, pace_info):
            v = variant.get((race.get("track_code"), race.get("surface")))
            extra = {k: (p3, p4, pace_z, bool(e.get("finish_position") and e["finish_position"] <= 3))
                     for k, e, (p3, p4) in zip(rkeys, runners, positions)}
            figs = {}
            if par is not None and v is not None:
                for k, e in zip(rkeys, runners):
                    if e.get("time") is not None and e.get("finish_position"):
                        figs[k] = -((e["time"] / km - par) - v)
                        self.fig_log.append(figs[k])
            self.update_race(race, runners, rkeys, figs, extra)
            if resid is not None and v is not None:
                self.class_offset[cls][0] += resid - v
                self.class_offset[cls][1] += 1
        for (race, runners, rkeys, par, km, resid, cls), (pressure, raw_pace, pace_z, positions) in zip(per_race, pace_info):
            self.pace.update(race, runners, positions, raw_pace, pressure)  # 展開の状態もその日の後に更新
        for race, runners, rkeys, par, km, resid, cls in per_race:  # par はその日の後に更新(同日リーク防止)
            if km and race.get("track_code"):
                key = (race.get("track_code"), race.get("surface"), race.get("distance_m"))
                self.par_times[key].extend(e["time"] / km for e in runners if e.get("time") is not None and e.get("finish_position"))

    def update_race(self, race: dict, entries: list[dict], keys: list[str], figs: dict | None = None,
                    extra: dict | None = None) -> None:
        if is_jump_race(race.get("conditions"), race.get("surface")):
            return
        runners, _scratched = split_runners(entries)
        keys = [k for k, e in zip(keys, entries) if e in runners]
        entries = runners
        n = len(entries)
        distance = race.get("distance_m")
        prize = extract_prize_log(race.get("conditions"))
        odds = [e.get("win_odds") for e in entries]
        inv = [1.0 / o for o in odds if o]
        market_total = sum(inv) if len(inv) == n and n else None
        times = [e.get("time") for e in entries if e.get("time") is not None]
        best_time = min(times) if times else None
        l3f = sorted(e.get("final_3f") for e in entries if e.get("final_3f") is not None)
        for key, e in zip(keys, entries):
            pos = e.get("finish_position")
            t = e.get("time")
            dnf = t is None or pos is None
            margin = None
            if not dnf and best_time is not None and distance:
                margin = min(max(0.0, t - best_time) / (distance / 1000.0), MARGIN_CAP_PER_KM)
            f3 = e.get("final_3f")
            self.runs[key].append(PastRun(
                date=race.get("date") or "",
                finish_norm=(1.0 - (pos - 1) / (n - 1)) if (pos is not None and n > 1) else None,
                market_log=(math.log((1.0 / e["win_odds"]) / market_total * n)) if (market_total and e.get("win_odds")) else None,
                pop_norm=(e["popularity"] / n) if (e.get("popularity") and e["popularity"] <= n) else None,
                margin_per_km=margin,
                l3f_rank_norm=((l3f.index(f3)) / max(1, len(l3f) - 1)) if f3 is not None and len(l3f) > 1 else None,
                prize_log=prize, distance_m=distance, dnf=dnf, fig=(figs or {}).get(key),
                **dict(zip(("pos3", "pos4", "pace_z", "top3"), (extra or {}).get(key, (None, None, None, False)))),
            ))
            top3 = 1 if (pos is not None and pos <= 3) else 0
            for table, name in ((self.jockey, e.get("jockey_name")), (self.trainer, e.get("trainer_name"))):
                if name:
                    table[name][0] += top3
                    table[name][1] += 1
            self.global_top3[0] += top3
            self.global_top3[1] += 1
            if pos is not None:
                self.a1.update(
                    key, e.get("jockey_name"), race.get("track_code"), pos, n,
                    time_seconds=t, surface=race.get("surface"), distance_m=distance,
                    track_condition=race.get("track_condition"), date=race.get("date"),
                    post_position=e.get("post_position"), direction=race.get("direction"),
                    passing_order=e.get("passing_order"), weight_carried=e.get("weight_carried"),
                )


@dataclass
class RaceRow:
    race_id: str
    date: str
    keys: list[str]
    X: np.ndarray  # (頭数, 特徴量数)
    finish: dict[str, int]
    horse_numbers: dict[str, int]
    win_odds: dict[str, float | None]
    conditions: str | None
    race_name: str | None
    no_history_share: float
    a1_scores: list[float]
    # シナリオモデル用(build_dataset(with_pace_parts=True) のときのみ、phase8 4.2)
    actual_pz: float | None = None  # そのレースの実際のペース指数(レース後の値。通常予想には使わない)
    pace_parts: np.ndarray | None = None  # (頭数, 3): 予想3角位置・ペース適性・近3走の上がり順位
    actual_pos3: np.ndarray | None = None  # (頭数,) 実際の3角の位置(0=先頭、レース後の値。欠けた馬は nan。phase11)
    course: str | None = None  # "競馬場|芝/ダート|距離"(ペースの経験分布用。phase11)


def _races_by_date(conn: sqlite3.Connection) -> list[tuple[str, list[str]]]:
    rows = conn.execute("SELECT date, race_id FROM races WHERE date IS NOT NULL ORDER BY date, race_id").fetchall()
    grouped: dict[str, list[str]] = defaultdict(list)
    for d, rid in rows:
        grouped[d].append(rid)
    return sorted(grouped.items())


def build_history(conn: sqlite3.Connection, before_date: str | None, exclude_race_ids=frozenset()) -> HorseHistoryV2:
    """predict用: before_date より前の全レースで履歴を構築する(日付単位)。"""
    history = HorseHistoryV2()
    for d, race_ids in _races_by_date(conn):
        if before_date is not None and d >= before_date:
            break
        day = []
        for rid in race_ids:
            if rid in exclude_race_ids:
                continue
            race = storage.get_race(conn, rid) or {}
            entries = storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            day.append((race, entries, keys))
        history.update_day(day)
    return history


PACE_PART_NAMES = ("pos3_pred", "style_fit_raw", "l3f_rank_mean3")


def build_dataset(conn: sqlite3.Connection, score_a1, with_pace_parts: bool = False) -> list[RaceRow]:
    """学習・評価用データセット(walk-forward、日付単位更新、障害除外、ウォームアップ除外)。

    with_pace_parts=True のとき、シナリオモデル用に実際のペース指数(actual_pz)とペース相互作用の
    元の値(pace_parts)も記録する。actual_pz は update_day と同じく「その日の更新前の状態」で計算する
    (同日の他レースを含まない)。
    """
    history = HorseHistoryV2()
    dated = _races_by_date(conn)
    if not dated:
        return []
    start = _date.fromisoformat(dated[0][0])
    rows: list[RaceRow] = []
    for d, race_ids in dated:
        loaded = []
        for rid in race_ids:
            race = storage.get_race(conn, rid) or {}
            entries = storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
        in_window = (_date.fromisoformat(d) - start).days >= WARMUP_DAYS
        for rid, race, all_entries, all_keys in loaded:
            if not in_window or is_jump_race(race.get("conditions"), race.get("surface")):
                continue
            runners, _scratched = split_runners(all_entries)
            keys = [k for k, e in zip(all_keys, all_entries) if e in runners]
            entries = runners
            if len(entries) < 3:
                continue
            finish = [e.get("finish_position") or DNF_POSITION for e in entries]  # 競走中止は最下位扱い
            if len(set(keys)) != len(keys) or finish.count(1) != 1:
                continue
            if not all(e.get("horse_number") for e in entries):
                continue
            feats = history.features_for_race(race, entries, keys)
            extra = {}
            if with_pace_parts:
                pos3 = [corner_positions(e.get("passing_order"), len(entries))[0] if e.get("finish_position") else None
                        for e in entries]
                extra = {"actual_pz": history.pace.race_pace_z(race, entries)[1],
                         "pace_parts": np.array([[f[n] for n in PACE_PART_NAMES] for f in feats], dtype=float),
                         "actual_pos3": np.array([np.nan if p is None else p for p in pos3], dtype=float),
                         "course": f"{race.get('track_code') or rid[4:6]}|{race.get('surface')}|{race.get('distance_m')}"}
            rows.append(RaceRow(
                race_id=rid, date=d, keys=keys,
                X=np.array([[f[name] for name in FEATURE_NAMES] for f in feats], dtype=float),
                finish=dict(zip(keys, finish)),
                horse_numbers={k: e["horse_number"] for k, e in zip(keys, entries)},
                win_odds={k: e.get("win_odds") for k, e in zip(keys, entries)},
                conditions=race.get("conditions"), race_name=race.get("race_name"),
                no_history_share=sum(f["no_history"] for f in feats) / len(feats),
                a1_scores=[score_a1({n: f[n] for n in A1_FEATURES}) for f in feats],
                **extra,
            ))
        # その日の全レースを処理した後に更新(同日リーク防止)
        history.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
    return rows


# --- 条件付きロジット ------------------------------------------------------------------


@dataclass
class ConditionalLogit:
    coef: list[float]
    mean: list[float]
    std: list[float]
    feature_names: list[str]
    l2: float

    def scores(self, X: np.ndarray) -> np.ndarray:
        Z = (X - np.array(self.mean)) / np.array(self.std)
        return Z @ np.array(self.coef)

    def win_probabilities(self, X: np.ndarray) -> np.ndarray:
        s = self.scores(X)
        s = s - s.max()
        e = np.exp(s)
        return e / e.sum()


def _stack(races: list[RaceRow]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    X = np.vstack([r.X for r in races])
    sizes = np.array([len(r.keys) for r in races])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    winners = np.array([s + r.keys.index(next(k for k in r.keys if r.finish[k] == 1)) for s, r in zip(starts, races)])
    return X, starts, winners


def _top3_positions(races: list[RaceRow], starts: np.ndarray) -> np.ndarray:
    """各レースの1〜3着の全体インデックス(N×3、存在しない着は -1)。

    同着は着順→馬番の順で並べる。競走中止(DNF_POSITION)は上位3着に含めない(phase6 7章-5)。
    """
    out = np.full((len(races), 3), -1, dtype=int)
    for i, (s, r) in enumerate(zip(starts, races)):
        order = sorted((k for k in r.keys if r.finish[k] < DNF_POSITION), key=lambda k: (r.finish[k], r.horse_numbers.get(k, 0)))
        for j, k in enumerate(order[:3]):
            out[i, j] = s + r.keys.index(k)
    return out


def fit_conditional_logit(
    races: list[RaceRow], l2: float, feature_names=FEATURE_NAMES, stage_weights: tuple[float, float, float] = (1.0, 0.0, 0.0)
) -> ConditionalLogit:
    """上位3着の Plackett-Luce 尤度(着ごとの重み付き)を最大化する(phase6 ★2)。

    損失 = Σ_j w_j·[log Σ_{残り} exp(s) − s_{h_j}] / Σ(有効な w_j) + l2·||w||²。
    重みの合計で割ることで、L2 の実効強度が重みの選び方に依存しないようにする(7章-5)。
    stage_weights=(1,0,0) は従来の「勝ち馬のみ」の条件付きロジットと一致する。
    標準化は訓練データで行う。
    """
    from scipy.optimize import minimize

    X, starts, _winners = _stack(races)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std < 1e-9] = 1.0
    Z = (X - mean) / std
    sizes = np.diff(np.append(starts, len(Z)))
    race_of = np.repeat(np.arange(len(races)), sizes)
    top = _top3_positions(races, starts)
    stages = [(j, w) for j, w in enumerate(stage_weights) if w > 0]
    normalizer = sum(w * int((top[:, j] >= 0).sum()) for j, w in stages)

    def loss_grad(w):
        s = Z @ w
        mx = np.maximum.reduceat(s, starts)
        e = np.exp(s - mx[race_of])
        denom_full = np.add.reduceat(e, starts)
        loss = 0.0
        coef = np.zeros(len(s))
        target_sum = np.zeros(Z.shape[1])
        removed = np.zeros(len(races))  # その段階までに除いた馬の exp の合計
        for j in range(3):
            if j > 0:
                prev = top[:, j - 1]
                ok = prev >= 0
                removed[ok] += e[prev[ok]]
            wj = stage_weights[j]
            if wj <= 0:
                continue
            idx = top[:, j]
            valid = idx >= 0
            denom = np.clip(denom_full - removed, 1e-300, None)
            loss += wj * (np.log(denom[valid]) + mx[valid] - s[idx[valid]]).sum()
            # 残っている馬の確率(除外済みの馬は 0)
            p = e / denom[race_of] * valid[race_of]
            for jj in range(j):
                gone = top[:, jj]
                okg = (gone >= 0) & valid
                p[gone[okg]] = 0.0
            coef += wj * p
            target_sum += wj * Z[idx[valid]].sum(axis=0)
        loss = loss / normalizer + l2 * w @ w
        grad = (Z.T @ coef - target_sum) / normalizer + 2 * l2 * w
        return loss, grad

    result = minimize(loss_grad, np.zeros(Z.shape[1]), jac=True, method="L-BFGS-B")
    return ConditionalLogit(coef=result.x.tolist(), mean=mean.tolist(), std=std.tolist(),
                            feature_names=list(feature_names), l2=l2)


def race_logloss(probs_by_race: list[np.ndarray], races: list[RaceRow]) -> float:
    total = 0.0
    for p, r in zip(probs_by_race, races):
        w = r.keys.index(next(k for k in r.keys if r.finish[k] == 1))
        total -= math.log(max(float(p[w]), 1e-12))
    return total / len(races)


@dataclass
class ModelV2Artifact:
    model: dict
    adopted: bool
    train_period: tuple[str, str]
    test_period: tuple[str, str]
    fitted_at: str
    metrics: dict = field(default_factory=dict)
    adoption_checks: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    # 確率補正(OOFで推定): {"tau": 勝率の温度, "lam2": 2着補正, "lam3": 3着補正}
    calibration: dict = field(default_factory=lambda: {"tau": 1.0, "lam2": 1.0, "lam3": 1.0})
    # 確認期間(この日付以降のレースは学習・調整に一切使っていない。⑤の本判定に使う)
    confirm_from: str | None = None
    provisional: bool = True


def save_artifact(artifact: ModelV2Artifact, path: Path = DEFAULT_MODEL_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(artifact), ensure_ascii=False, indent=1), encoding="utf-8")


def load_artifact(path: Path = DEFAULT_MODEL_PATH) -> ModelV2Artifact | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("kind") in ("scenario", "simulation") or any(n.endswith("_scn") for n in data.get("model", {}).get("feature_names", [])):
            # シナリオモデルはレース後の情報(実際のペース)で学習しているため通常予想に使わない(phase8 M5)
            logger.warning("%s はシナリオモデルのため、通常予想には読み込みません", path)
            return None
        data["train_period"] = tuple(data["train_period"])
        data["test_period"] = tuple(data["test_period"])
        return ModelV2Artifact(**data)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def model_from_artifact(artifact: ModelV2Artifact) -> ConditionalLogit:
    return ConditionalLogit(**artifact.model)
