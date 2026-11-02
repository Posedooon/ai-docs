"""地方競馬モデル(reports/phase28_nar_model_design.md v2)。

- 地方の平地(帯広を除く)。keiba_nar.db は読み取りのみ。中央の成績は keiba.db・keiba_hist.db を読み取りのみで、
  レースの日付より前の分だけ使う(転入前の成績)。
- 中央の model_v2 の条件付きロジット(fit_conditional_logit)・RaceRow は呼ぶだけで編集しない。保存・読み込みは専用
  (config/nar_model.json)。fit_conditional_logit には必ず feature_names を渡す。
- 特徴量は walk-forward。統計(基準タイム・騎手・調教師・枠・場の先行有利)は前日までのデータで作り、日付が変わるときに更新する。
  馬の履歴は直近 365 日だけを見る(学習と判定で履歴の厚さをそろえる)。今回のレースのオッズは入力に使わない。
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import date as _date
from pathlib import Path

import numpy as np

from keiba_ai.model_v2 import DNF_POSITION, RaceRow

ROOT = Path(__file__).resolve().parents[2]
NAR_DB = ROOT / "keiba_nar.db"
JRA_DBS = (ROOT / "keiba.db", ROOT / "keiba_hist.db")
MODEL_PATH = ROOT / "config" / "nar_model.json"
BANEI = "65"
WINDOW_DAYS = 365
REGION = {"30": "北海道", "35": "岩手", "36": "岩手", "42": "南関東", "43": "南関東", "44": "南関東", "45": "南関東",
          "46": "北陸", "47": "東海", "48": "東海", "50": "兵庫", "51": "兵庫", "54": "高知", "55": "佐賀"}
_PRIZE = re.compile(r"本賞金[:：]\s*([\d.]+)")
PRIZE_DIFF_CAP = 1.6
JOCKEY_WINDOW = 300
SHRINK_K = 30.0
TRACK_SHRINK_K = 100.0
MIN_TIME_N = 30

FEATURES = (
    "finish_mean5", "finish_best5", "finish_last", "dnf_rate5",
    "time_z_mean3", "time_z_best3", "time_missing", "l3f_rank_mean3",
    "pop_norm_mean3", "odds_log_mean3", "mkt_missing",
    "prize_diff", "prize_missing",
    "days_since_log", "runs_365_log", "dist_change_km",
    "transfer_first", "jra_runs_log", "jra_finish_mean",
    "jockey_top3", "jockey_track_top3", "trainer_top3",
    "waku_bias", "umaban_rel",
    "front", "style_fit", "pace_x_style",
    "weight_dev", "is_female", "age",
    "no_history", "outside_db",
)
BASELINE_FEATURES = ("pop_norm_mean3", "odds_log_mean3", "mkt_missing", "finish_last", "finish_mean5", "no_history")


def prize_log(conditions: str | None) -> float | None:
    """条件の文字列の「本賞金:55.0、19.3、…万円」から1着賞金(万円)の対数。読めなければ None。"""
    m = _PRIZE.search(conditions or "")
    if not m:
        return None
    try:
        return math.log1p(float(m.group(1)))
    except ValueError:
        return None


def last_corner_ratio(passing: str | None, head_count: int) -> float | None:
    """通過順位の最後の値(4角)÷ 頭数。最初の値はコースによって何角か違うので使わない。"""
    if not passing or head_count <= 1:
        return None
    vals = [x for x in str(passing).split("-") if x.strip().isdigit()]
    return (int(vals[-1]) - 1) / (head_count - 1) if vals else None


def _age_female(sex_age: str | None) -> tuple[float, float]:
    s = sex_age or ""
    m = re.search(r"(\d+)", s)
    return (1.0 if s.startswith("牝") else 0.0), (float(m.group(1)) if m else 4.0)


@dataclass
class Run:
    date: str
    source: str  # "nar" / "jra"
    finish_norm: float
    dnf: int
    l3f_norm: float | None
    pop_norm: float | None
    odds_log: float | None
    corner4: float | None
    distance: int | None
    time_z: float | None = None
    prize: float | None = None
    region: str | None = None


def _finish_norm(fin, head) -> tuple[float, int]:
    if not fin:
        return 1.0, 1
    return ((fin - 1) / (head - 1) if head > 1 else 0.0), 0


def load_jra_runs(horse_ids: set[str], dbs=JRA_DBS) -> dict[str, list[Run]]:
    """中央の走(転入前の成績)。地方に出走した馬の分だけ。読み取りのみ。"""
    out: dict[str, list[Run]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    for db in dbs:
        if not db.exists():
            continue
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        q = ("SELECT e.horse_id, r.race_id, r.date, r.distance_m, e.finish_position, e.final_3f, e.popularity, e.win_odds, "
             "e.passing_order FROM entries e JOIN races r USING(race_id) WHERE e.win_odds IS NOT NULL AND r.date IS NOT NULL")
        by_race = defaultdict(list)
        for row in conn.execute(q):
            by_race[row[1]].append(row)  # 頭数・上がりの順位のため、レースの全馬を読む
        for rid, rows in by_race.items():
            if not any(r[0] in horse_ids for r in rows):
                continue
            head = len(rows)
            f3s = sorted(r[5] for r in rows if r[5] is not None)
            for hid, _rid, d, dist, fin, f3, pop, odds, passing in rows:
                if hid not in horse_ids or (hid, rid) in seen:
                    continue
                seen.add((hid, rid))
                fn, dnf = _finish_norm(fin, head)
                l3 = ((sum(1 for x in f3s if x < f3)) / max(len(f3s) - 1, 1)) if f3 is not None else None
                pn = ((pop - 1) / (head - 1)) if pop and head > 1 and pop <= head else None
                out[hid].append(Run(d, "jra", fn, dnf, l3, pn, math.log(odds) if odds else None,
                                    last_corner_ratio(passing, head), dist))
        conn.close()
    for v in out.values():
        v.sort(key=lambda r: r.date)
    return out


class _Rolling:
    """直近 n 件の 0/1 の合計(縮小推定つきの率)。"""

    def __init__(self, n: int):
        self.n = n
        self.data: dict[str, deque] = defaultdict(lambda: deque(maxlen=n))

    def rate(self, key, prior: float, k: float = SHRINK_K) -> float:
        d = self.data.get(key)
        if not d:
            return prior
        return (sum(d) + k * prior) / (len(d) + k)

    def add(self, key, v: int) -> None:
        self.data[key].append(v)


class _Dated:
    """直近 365 日の (日付, 値) の率。"""

    def __init__(self):
        self.data: dict = defaultdict(deque)

    def add(self, key, d: str, v: int) -> None:
        self.data[key].append((d, v))

    def prune(self, today: str) -> None:
        cut = (_date.fromisoformat(today).toordinal() - WINDOW_DAYS)
        for dq in self.data.values():
            while dq and _date.fromisoformat(dq[0][0]).toordinal() < cut:
                dq.popleft()

    def stats(self, key) -> tuple[int, int]:
        dq = self.data.get(key)
        if not dq:
            return 0, 0
        return sum(v for _, v in dq), len(dq)


class NarHistory:
    def __init__(self, jra_runs: dict[str, list[Run]], db_start: str):
        self.jra = jra_runs
        self.db_start = db_start
        self.runs: dict[str, list[Run]] = defaultdict(list)
        self.first_seen: dict[str, tuple[str, float]] = {}
        self.time_stats: dict[tuple, list[float]] = {}  # key -> [n, mean, m2]
        self.jockey = _Rolling(JOCKEY_WINDOW)
        self.jockey_track = _Rolling(JOCKEY_WINDOW)
        self.trainer = _Rolling(JOCKEY_WINDOW)
        self.waku = _Dated()
        self.track_all = _Dated()
        self.track_front = _Dated()
        self.top3_total = [0, 0]

    # --- 特徴量 ---
    def _window(self, hid: str, d: str) -> list[Run]:
        cut = _date.fromisoformat(d).toordinal() - WINDOW_DAYS
        nar = [r for r in self.runs.get(hid, ()) if _date.fromisoformat(r.date).toordinal() >= cut]
        jra = [r for r in self.jra.get(hid, ()) if r.date < d and _date.fromisoformat(r.date).toordinal() >= cut]
        return sorted(nar + jra, key=lambda r: r.date)

    def _track_rate(self, store: _Dated, key, base_key) -> float:
        s, n = store.stats(key)
        bs, bn = self.track_all.stats(base_key)
        base = (bs + 0.3 * 50) / (bn + 50)
        rate = (s + TRACK_SHRINK_K * base) / (n + TRACK_SHRINK_K)
        return math.log(rate / base) if base > 0 else 0.0

    def features_for_race(self, race: dict, entries: list[dict]) -> list[dict[str, float]]:
        d = race["date"]
        tc = race["track_code"]
        region = REGION.get(tc)
        head = len(entries)
        prize = prize_log(race.get("conditions"))
        prior = (self.top3_total[0] + 0.3 * 100) / (self.top3_total[1] + 100)
        weights = [e.get("weight_carried") for e in entries if e.get("weight_carried") is not None]
        mean_w = sum(weights) / len(weights) if weights else None
        windows = [self._window(e["horse_id"], d) for e in entries]
        fronts = []
        for w in windows:
            c = [r.corner4 for r in w[-3:] if r.corner4 is not None]
            fronts.append(1 - sum(c) / len(c) if c else None)
        front_share = sum(1 for f in fronts if f is not None and f >= 0.67) / head
        track_front = self._track_rate(self.track_front, tc, tc)
        out = []
        for e, w, front in zip(entries, windows, fronts):
            hid = e["horse_id"]
            last5, last3 = w[-5:], w[-3:]
            f = {}
            f["no_history"] = 0.0 if w else 1.0
            f["finish_mean5"] = float(np.mean([r.finish_norm for r in last5])) if last5 else 0.5
            f["finish_best5"] = min((r.finish_norm for r in last5), default=0.5)
            f["finish_last"] = w[-1].finish_norm if w else 0.5
            f["dnf_rate5"] = float(np.mean([r.dnf for r in last5])) if last5 else 0.0
            tz = [r.time_z for r in w if r.time_z is not None][-3:]
            f["time_z_mean3"] = float(np.mean(tz)) if tz else 0.0
            f["time_z_best3"] = max(tz) if tz else 0.0
            f["time_missing"] = 0.0 if tz else 1.0
            l3 = [r.l3f_norm for r in last3 if r.l3f_norm is not None]
            f["l3f_rank_mean3"] = float(np.mean(l3)) if l3 else 0.5
            pn = [r.pop_norm for r in last3 if r.pop_norm is not None]
            ol = [r.odds_log for r in last3 if r.odds_log is not None]
            f["pop_norm_mean3"] = float(np.mean(pn)) if pn else 0.5
            f["odds_log_mean3"] = float(np.mean(ol)) if ol else math.log(20)
            f["mkt_missing"] = 0.0 if pn else 1.0
            pz = [r.prize for r in w if r.source == "nar" and r.prize is not None][-3:]
            if prize is not None and pz:
                f["prize_diff"] = max(-PRIZE_DIFF_CAP, min(PRIZE_DIFF_CAP, prize - float(np.mean(pz))))
                f["prize_missing"] = 0.0
            else:
                f["prize_diff"], f["prize_missing"] = 0.0, 1.0
            if w:
                f["days_since_log"] = math.log1p(_date.fromisoformat(d).toordinal() - _date.fromisoformat(w[-1].date).toordinal())
                prev = w[-1]
                f["dist_change_km"] = ((race.get("distance_m") or 0) - (prev.distance or 0)) / 1000 if race.get("distance_m") and prev.distance else 0.0
                f["transfer_first"] = 1.0 if prev.source == "jra" or (prev.region and region and prev.region != region) else 0.0
            else:
                f["days_since_log"], f["dist_change_km"], f["transfer_first"] = 0.0, 0.0, 0.0
            f["runs_365_log"] = math.log1p(len(w))
            jr = [r for r in w if r.source == "jra"]
            f["jra_runs_log"] = math.log1p(len(jr))
            f["jra_finish_mean"] = float(np.mean([r.finish_norm for r in jr[-5:]])) if jr else 0.5
            jid = e.get("jockey_id")
            f["jockey_top3"] = self.jockey.rate(jid, prior) if jid else prior
            f["jockey_track_top3"] = self.jockey_track.rate((jid, tc), f["jockey_top3"]) if jid else prior
            tn = e.get("trainer_name")
            f["trainer_top3"] = self.trainer.rate(tn, prior) if tn else prior
            f["waku_bias"] = self._track_rate(self.waku, (tc, e.get("post_position")), tc) if e.get("post_position") else 0.0
            num = e.get("horse_number") or 1
            f["umaban_rel"] = (num - 1) / (head - 1) if head > 1 else 0.0
            fc = (front - 0.5) if front is not None else 0.0
            f["front"] = front if front is not None else 0.5
            f["style_fit"] = fc * track_front
            f["pace_x_style"] = fc * front_share
            f["weight_dev"] = (e["weight_carried"] - mean_w) if mean_w is not None and e.get("weight_carried") is not None else 0.0
            f["is_female"], f["age"] = _age_female(e.get("sex_age"))
            fs = self.first_seen.get(hid)
            f["outside_db"] = 1.0 if (fs and (_date.fromisoformat(fs[0]) - _date.fromisoformat(self.db_start)).days <= 120 and fs[1] >= 3) or (not fs and f["age"] >= 4 and not jr) else 0.0
            out.append(f)
        return out

    # --- 日付が変わるときの更新(前日までのデータだけを使うため) ---
    def update_day(self, day: list[tuple[dict, list[dict]]]) -> None:
        if not day:
            return
        today = day[0][0]["date"]
        time_updates = []
        for race, entries in day:
            tc = race["track_code"]
            head = len(entries)
            prize = prize_log(race.get("conditions"))
            key = (tc, race.get("distance_m"), race.get("track_condition"))
            st = self.time_stats.get(key)
            f3s = sorted(e["final_3f"] for e in entries if e.get("final_3f") is not None)
            for e in entries:
                hid, fin = e["horse_id"], e.get("finish_position")
                fn, dnf = _finish_norm(fin, head)
                tz = None
                t = e.get("time")
                if st and st[0] >= MIN_TIME_N and t:
                    sd = math.sqrt(st[2] / (st[0] - 1)) if st[0] > 1 else 0
                    tz = -(t - st[1]) / sd if sd > 0 else None
                if t and fin:
                    time_updates.append((key, t))
                f3 = e.get("final_3f")
                l3 = ((sum(1 for x in f3s if x < f3)) / max(len(f3s) - 1, 1)) if f3 is not None else None
                pop = e.get("popularity")
                pn = ((pop - 1) / (head - 1)) if pop and head > 1 and pop <= head else None
                odds = e.get("win_odds")
                c4 = last_corner_ratio(e.get("passing_order"), head)
                self.runs[hid].append(Run(today, "nar", fn, dnf, l3, pn, math.log(odds) if odds else None, c4,
                                          race.get("distance_m"), tz, prize, REGION.get(tc)))
                if hid not in self.first_seen:
                    self.first_seen[hid] = (today, _age_female(e.get("sex_age"))[1])
                top3 = int(bool(fin) and fin <= 3)
                self.top3_total[0] += top3
                self.top3_total[1] += 1
                if e.get("jockey_id"):
                    self.jockey.add(e["jockey_id"], top3)
                    self.jockey_track.add((e["jockey_id"], tc), top3)
                if e.get("trainer_name"):
                    self.trainer.add(e["trainer_name"], top3)
                if e.get("post_position"):
                    self.waku.add((tc, e["post_position"]), today, top3)
                self.track_all.add(tc, today, top3)
                if c4 is not None and c4 <= 0.33:
                    self.track_front.add(tc, today, top3)
        for key, t in time_updates:
            st = self.time_stats.setdefault(key, [0, 0.0, 0.0])
            st[0] += 1
            delta = t - st[1]
            st[1] += delta / st[0]
            st[2] += delta * (t - st[1])
        for store in (self.waku, self.track_all, self.track_front):
            store.prune(today)
        cut = _date.fromisoformat(today).toordinal() - WINDOW_DAYS - 1
        for hid, runs in self.runs.items():
            while runs and _date.fromisoformat(runs[0].date).toordinal() < cut:
                runs.pop(0)


ENTRY_COLS = ("horse_id", "horse_number", "post_position", "jockey_id", "trainer_name", "weight_carried", "finish_position",
              "passing_order", "final_3f", "win_odds", "popularity", "sex_age", "time")


def _races_until(conn, end: str, before: bool = False) -> list:
    op = "<" if before else "<="
    return conn.execute("SELECT race_id, date, track_code, distance_m, track_condition, conditions, race_name FROM races "
                        f"WHERE date IS NOT NULL AND date {op} ? AND substr(race_id,5,2) <> ? ORDER BY date, race_id",
                        (end, BANEI)).fetchall()


def _iter_races(conn, races):
    """学習と予想で同じ読み方(phase51 3章): レースごとに (race, runners)。runners は単勝オッズと馬の ID がある馬(取消を除く)、2頭未満は飛ばす。"""
    cols = ",".join(ENTRY_COLS)
    for rid, d, tc, dist, cond, conds, rname in races:
        ents = [dict(zip(ENTRY_COLS, r)) for r in conn.execute(f"SELECT {cols} FROM entries WHERE race_id=?", (rid,))]
        runners = [e for e in ents if e["win_odds"] and e["horse_id"]]  # 単勝オッズが無い = 発走前の取消
        if len(runners) < 2:
            continue
        yield ({"race_id": rid, "date": d, "track_code": tc or rid[4:6], "distance_m": dist, "track_condition": cond,
                "conditions": conds, "race_name": rname}, runners)


def build_history(before: str, extra_horse_ids=(), nar_db: Path = NAR_DB, jra_dbs=JRA_DBS,
                  db_start: str | None = None) -> tuple[NarHistory, dict]:
    """予想用(phase51 3章): before より前の全レースで NarHistory を作る(最終日まで update_day する点が build_dataset と違う)。
    db_start はモデルの慣らしの開始日に固定する(DB の最小の日付と違えば info に記録)。"""
    conn = sqlite3.connect(f"file:{nar_db.as_posix()}?mode=ro", uri=True)
    races = _races_until(conn, before, before=True)
    horse_ids = {r[0] for r in conn.execute("SELECT DISTINCT horse_id FROM entries WHERE horse_id IS NOT NULL")} | set(extra_horse_ids)
    first = races[0][1] if races else None
    hist = NarHistory(load_jra_runs(horse_ids, jra_dbs), db_start or first or before)
    day: list[tuple[dict, list[dict]]] = []
    cur = None
    n = 0
    for race, runners in _iter_races(conn, races):
        if race["date"] != cur:
            hist.update_day(day)
            day, cur = [], race["date"]
        day.append((race, runners))
        n += 1
    hist.update_day(day)
    total = conn.execute("SELECT count(*) FROM races").fetchone()[0]
    conn.close()
    return hist, {"history_through": races[-1][1] if races else None, "history_races": n, "db_races": total,
                  "db_first_date": first, "db_start": hist.db_start}


def apply_tau(p: np.ndarray, tau: float) -> np.ndarray:
    """勝率の温度(train_nar.probs_of と同じ: 下限 1e-12 → べき乗 → 正規化。phase51 12章 中6e)。"""
    p = np.asarray(p, dtype=float)
    if tau == 1.0:
        return p
    p = np.power(np.clip(p, 1e-12, None), tau)
    return p / p.sum()


def build_dataset(end: str, nar_db: Path = NAR_DB, jra_dbs=JRA_DBS, rows_from: str | None = None) -> list[RaceRow]:
    """walk-forward のデータセット(end までのレースだけを読む。合否の判定の期間を読まないよう呼び出し側で end を決める)。"""
    conn = sqlite3.connect(f"file:{nar_db.as_posix()}?mode=ro", uri=True)
    races = _races_until(conn, end)
    if not races:
        return []
    horse_ids = {r[0] for r in conn.execute("SELECT DISTINCT horse_id FROM entries WHERE horse_id IS NOT NULL")}
    hist = NarHistory(load_jra_runs(horse_ids, jra_dbs), races[0][1])
    rows: list[RaceRow] = []
    day: list[tuple[dict, list[dict]]] = []
    cur = None
    for race, runners in _iter_races(conn, races):
        rid, d, dist, conds, rname = race["race_id"], race["date"], race["distance_m"], race["conditions"], race["race_name"]
        if d != cur:
            hist.update_day(day)
            day, cur = [], d
        day.append((race, runners))
        if rows_from and d < rows_from:
            continue
        finish = [e["finish_position"] or DNF_POSITION for e in runners]
        keys = [e["horse_id"] for e in runners]
        if len(runners) < 3 or finish.count(1) != 1 or len(set(keys)) != len(keys) or not all(e["horse_number"] for e in runners):
            continue
        feats = hist.features_for_race(race, runners)
        rows.append(RaceRow(
            race_id=rid, date=d, keys=keys, X=np.array([[f[n] for n in FEATURES] for f in feats], dtype=float),
            finish=dict(zip(keys, finish)), horse_numbers={e["horse_id"]: e["horse_number"] for e in runners},
            win_odds={e["horse_id"]: e["win_odds"] for e in runners}, conditions=conds, race_name=rname,
            no_history_share=float(np.mean([f["no_history"] for f in feats])), a1_scores=[],
            course=f"{race['track_code']}|{dist}"))
    return rows


def subset(rows: list[RaceRow], names) -> list[RaceRow]:
    idx = [FEATURES.index(n) for n in names]
    out = []
    for r in rows:
        c = RaceRow(**{**r.__dict__})
        c.X = r.X[:, idx]
        out.append(c)
    return out


@dataclass
class NarArtifact:
    model: dict
    calibration: dict
    periods: dict
    fitted_at: str
    data: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    kind: str = "nar_v1"


def save_artifact(a: NarArtifact, path: Path = MODEL_PATH) -> None:
    if path.resolve() == (ROOT / "config" / "model_v2.json").resolve():
        raise ValueError("中央の凍結モデルの場所には保存しない")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(a), ensure_ascii=False, indent=1), encoding="utf-8")


def load_artifact(path: Path = MODEL_PATH) -> NarArtifact | None:
    try:
        return NarArtifact(**json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


# ---- 勝率 → 3着内率の変換(phase28 11章 v2。評価・判定・予想はすべてこれを使う) -------------------------------
METHOD_LAMBDA = "harville_lambda"  # 方法1: Harville(λ は2着内・3着内の 0/1 の対数損失で選ぶ)
METHOD_LOGISTIC = "harville_lambda_logistic"  # 方法2: 方法1 + ロジスティック補正 + 合計3・上限・連対率の下限
METHOD_PLACE = "place_model"  # 方法3(12章 v2): 2・3着の強さを場所のモデル(2・3着だけを学ぶ条件付きロジット)で別に学ぶ
METHOD_ISOTONIC = "place_model_isotonic"  # 方法5(14章 v3): 方法3の3着内率に isotonic の写像 g(学習期間の窓で作る)
_PLACE_METHODS = (METHOD_PLACE, METHOD_ISOTONIC)
_LAM_BOUNDS = (0.2, 3.0)
_CAP = 0.999


def _harville(win: np.ndarray, lam2: float, lam3: float) -> tuple[np.ndarray, np.ndarray]:
    from keiba_ai.probabilities import compute_finish_probabilities

    fp = compute_finish_probabilities({i: float(x) for i, x in enumerate(win)}, lam2, lam3)
    top2 = np.array([fp.top2[i] for i in range(len(win))])
    top3 = np.array([(fp.top3 or fp.top2)[i] for i in range(len(win))])
    return top2, top3


def _sum_to(p: np.ndarray, total: float, cap: float = _CAP) -> np.ndarray:
    """合計を total にそろえる。上限で止めた馬を除いて残りに配り直す(繰り返し)。"""
    p = p.astype(float).copy()
    fixed = np.zeros(len(p), dtype=bool)
    for _ in range(len(p) + 1):
        free = ~fixed
        rest = total - p[fixed].sum()
        s = p[free].sum()
        if s <= 0:
            break
        p[free] = p[free] * rest / s
        over = free & (p > cap)
        if not over.any():
            break
        p[over] = cap
        fixed |= over
    return p


def _lse(a: np.ndarray, axis: int) -> np.ndarray:
    m = np.max(a, axis=axis, keepdims=True)
    m = np.where(np.isfinite(m), m, 0.0)
    with np.errstate(divide="ignore"):
        return np.squeeze(m, axis) + np.log(np.exp(a - m).sum(axis=axis))


def place_finish_probs(win: np.ndarray, s: np.ndarray, lam2: float, lam3: float) -> tuple[np.ndarray, np.ndarray]:
    """方法3(12章 v2 中7): 1着は勝率 win、2・3着は残りの馬から softmax(λ·s) で選ぶとしたときの連対率・3着内率(正確な計算)。
    s は場所のモデルのスコア。「その馬たちを除いた残りの合計」は log-sum-exp で直接出す(弱い馬でも値がゆがまない)。"""
    win = np.asarray(win, dtype=float)
    n = len(win)
    a2, a3 = lam2 * np.asarray(s, dtype=float), lam3 * np.asarray(s, dtype=float)
    eye = np.eye(n, dtype=bool)
    m1 = np.where(eye, -np.inf, a2[None, :])  # [j, i]: j を除いた中の i
    q = np.where(eye, 0.0, np.exp(a2[None, :] - _lse(m1, 1)[:, None]))  # q[j, i] = P(2着 i | 1着 j)
    gone = eye[:, None, :] | eye[None, :, :]  # [j, k, i]: i が j か k
    m2 = np.where(gone, -np.inf, a3[None, None, :])
    l2 = _lse(m2, 2)  # [j, k]
    with np.errstate(invalid="ignore"):
        r = np.where(gone, 0.0, np.exp(a3[None, None, :] - l2[:, :, None]))  # r[j, k, i] = P(3着 i | j, k)
    r[eye] = 0.0
    p2 = win @ q
    w = win[:, None] * q  # P(1着 j, 2着 k)
    p3 = np.einsum("jk,jki->i", w, r)
    return win + p2, win + p2 + p3


def place_scores(X: np.ndarray, place_model: dict) -> np.ndarray:
    """場所のモデルのスコア。X の列は FEATURES の並び(12章 v2 中8: 合わなければ例外)。"""
    names = list(place_model["feature_names"])
    if names != list(FEATURES) or X.shape[1] != len(names):
        raise ValueError(f"場所のモデルの特徴量の列が合いません(X の列数 {X.shape[1]}、モデル {len(names)})")
    return ((X - np.array(place_model["mean"])) / np.array(place_model["std"])) @ np.array(place_model["coef"])


def fit_place_model(rows: list[RaceRow], l2: float = 0.001) -> dict:
    """方法3の場所のモデル: 2着・3着の選ばれ方だけを学ぶ条件付きロジット(stage_weights=(0,1,1))。rows は FEATURES の並び。"""
    from dataclasses import asdict as _asdict

    from keiba_ai.model_v2 import fit_conditional_logit

    if rows and rows[0].X.shape[1] != len(FEATURES):
        raise ValueError("場所のモデルは FEATURES の並びの行で当てはめる")
    return _asdict(fit_conditional_logit(rows, l2, feature_names=list(FEATURES), stage_weights=(0.0, 1.0, 1.0)))


def iso_hash(x, y) -> str:
    """g の表のハッシュ(14章 v3 軽微2: 小数点以下 10 桁に丸め、sort_keys の JSON の sha256)。"""
    import hashlib

    s = json.dumps({"x": [round(float(v), 10) for v in x], "y": [round(float(v), 10) for v in y]}, sort_keys=True)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def fit_iso(p3: np.ndarray, act: np.ndarray) -> dict:
    """方法5の g: 3着内率 → 実際の率の単調に増える写像。IsotonicRegression の X_thresholds_・y_thresholds_ を保存する。"""
    from sklearn.isotonic import IsotonicRegression

    ir = IsotonicRegression(increasing=True, y_min=0.001, y_max=0.999, out_of_bounds="clip").fit(np.asarray(p3), np.asarray(act))
    x = [round(float(v), 10) for v in ir.X_thresholds_]
    y = [round(float(v), 10) for v in ir.y_thresholds_]
    return {"x": x, "y": y, "sha256": iso_hash(x, y), "n_points": int(len(p3)), "n_thresholds": len(x)}


def apply_iso(p: np.ndarray, iso: dict) -> np.ndarray:
    """g を点の間の線でつないで使う(範囲の外は端の値)。"""
    return np.interp(np.asarray(p, dtype=float), np.array(iso["x"]), np.array(iso["y"]))


def honmei_index(t3: np.ndarray, win: np.ndarray) -> int:
    """本命 = 3着内率が最大の馬。同じ値なら勝率の高い馬(14章 v2: 平らな区間で馬番の順に決まるのを防ぐ)。"""
    t3, win = np.asarray(t3), np.asarray(win)
    idx = np.flatnonzero(t3 == t3.max())
    return int(idx[np.argmax(win[idx])])


def finish_probs(win: np.ndarray, calib: dict, X: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """勝率 → (連対率, 3着内率)。3頭以下は 3着内率が全馬 1。方法3は X(FEATURES の並び)が必要。"""
    win = np.asarray(win, dtype=float)
    n = len(win)
    method = calib.get("method", METHOD_LAMBDA)
    if method in _PLACE_METHODS:
        if X is None:
            raise ValueError("方法3・5には特徴量 X が必要です")
        s = place_scores(X, calib["place_model"])
        if n <= 3:
            return place_finish_probs(win, s, calib["lam2"], 1.0)[0] if n == 3 else np.ones(n), np.ones(n)
        top2, top3 = place_finish_probs(win, s, calib["lam2"], calib["lam3"])
        if method == METHOD_ISOTONIC:  # 14章 v3 中1: 下限は勝率だけ、連対率は3着内率で上を止める
            top3 = np.minimum(np.maximum(apply_iso(top3, calib["iso"]), win), _CAP)
            top2 = np.maximum(win, np.minimum(top2, top3))
        return top2, top3
    if n <= 3:
        return _harville(win, calib.get("lam2", 1.0), 1.0)[0] if n == 3 else np.ones(n), np.ones(n)
    top2, top3 = _harville(win, calib.get("lam2", 1.0), calib.get("lam3", 1.0))
    if method == METHOD_LOGISTIC:
        top3 = top3_from_win(win, calib)
    return top2, top3


def top3_from_win(win: np.ndarray, calib: dict, X: np.ndarray | None = None) -> np.ndarray:
    """勝率(レース内の合計1)→ 3着内率。calib = {"method", "lam2", "lam3", ("a", "b"), ("place_model")}。
    3頭以下は全馬 1(3着内は全員)。方法3は X(FEATURES の並び)が必要。"""
    win = np.asarray(win, dtype=float)
    n = len(win)
    if calib.get("method") in _PLACE_METHODS:
        return finish_probs(win, calib, X)[1]
    if n <= 3:
        return np.ones(n)
    top2, top3 = _harville(win, calib.get("lam2", 1.0), calib.get("lam3", 1.0))
    if calib.get("method", METHOD_LAMBDA) != METHOD_LOGISTIC:
        return top3
    z = np.log(np.clip(top3, 1e-6, 1 - 1e-6) / (1 - np.clip(top3, 1e-6, 1 - 1e-6)))
    p = 1 / (1 + np.exp(-(calib["a"] + calib["b"] * z)))
    p = _sum_to(p, 3.0)
    return np.maximum(p, np.minimum(top2, _CAP))  # 3着内率は連対率を下回らない(合計はわずかに 3 を超えうる)


def _binary_ll(pred: np.ndarray, act: np.ndarray) -> float:
    pred = np.clip(pred, 1e-9, 1 - 1e-9)
    return float(-(act * np.log(pred) + (1 - act) * np.log(1 - pred)).mean())


def fit_top3_calibration(win_probs: list[np.ndarray], rows: list[RaceRow], method: str = METHOD_LAMBDA,
                         place_model: dict | None = None) -> dict:
    """方法1: λ2 を2着内の、続けて λ3 を3着内の 0/1 の対数損失で選ぶ。方法2: さらに a・b を最終の出力の3着内の対数損失で選ぶ。
    方法3: 場所のモデル(place_model)のスコアで、λ2・λ3 を方法1と同じ順・同じ損失で選ぶ(rows は FEATURES の並び)。"""
    from scipy.optimize import minimize, minimize_scalar

    act2 = np.concatenate([[1.0 if r.finish[k] <= 2 else 0.0 for k in r.keys] for r in rows])
    act3 = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    if method == METHOD_PLACE:
        if place_model is None:
            raise ValueError("方法3には場所のモデルが必要です")
        ss = [place_scores(r.X, place_model) for r in rows]

        def pt(lam2, lam3, which):
            return np.concatenate([place_finish_probs(w, s, lam2, lam3)[which] if len(w) > 3
                                   else (place_finish_probs(w, s, lam2, 1.0)[0] if (len(w) == 3 and which == 0) else np.ones(len(w)))
                                   for w, s in zip(win_probs, ss)])

        lam2 = float(minimize_scalar(lambda x: _binary_ll(pt(x, 1.0, 0), act2), bounds=_LAM_BOUNDS, method="bounded").x)
        lam3 = float(minimize_scalar(lambda x: _binary_ll(pt(lam2, x, 1), act3), bounds=_LAM_BOUNDS, method="bounded").x)
        return {"method": METHOD_PLACE, "lam2": lam2, "lam3": lam3, "place_model": place_model}

    def t2(lam2):
        return np.concatenate([_harville(w, lam2, 1.0)[0] if len(w) > 3 else np.ones(len(w)) for w in win_probs])

    lam2 = float(minimize_scalar(lambda x: _binary_ll(t2(x), act2), bounds=_LAM_BOUNDS, method="bounded").x)

    def t3(cal):
        return np.concatenate([top3_from_win(w, cal) for w in win_probs])

    lam3 = float(minimize_scalar(lambda x: _binary_ll(t3({"method": METHOD_LAMBDA, "lam2": lam2, "lam3": x}), act3),
                                 bounds=_LAM_BOUNDS, method="bounded").x)
    calib = {"method": METHOD_LAMBDA, "lam2": lam2, "lam3": lam3}
    if method == METHOD_LOGISTIC:
        res = minimize(lambda ab: _binary_ll(t3({**calib, "method": METHOD_LOGISTIC, "a": ab[0], "b": ab[1]}), act3),
                       x0=np.array([0.0, 1.0]), method="Nelder-Mead", options={"xatol": 1e-4, "fatol": 1e-7})
        calib = {**calib, "method": METHOD_LOGISTIC, "a": float(res.x[0]), "b": float(res.x[1])}
    return calib
