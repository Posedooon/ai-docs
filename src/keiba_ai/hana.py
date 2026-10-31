"""phase137 ハナのモデル(表示だけ。reports/phase137_hana_model_design.md)。

各馬が最初のコーナーで先頭に立つ確率を、条件付きロジット(レースの中で合計 1)で出す。中央・地方で別の係数。
特徴は phase13 A4 と同じ 10 個の形。当てはめ(scripts/phase137_hana_fit.py)とサイトの計算は、ここの同じ関数を使う。
確率・判定・買い目・記録には入れない。逃げ候補の頭数(pace.FRONT_THRESHOLD)とは別の量。
"""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "hana_model.json"
NAMES = ("exp3", "gate", "jlead", "lead_rate", "sd3", "best3", "exp1", "nohist", "dshort", "dlong")
N_RUNS = 5  # 直近の過去走の数
LOOKBACK = 365  # 過去走・騎手の率を読む日数
PRIOR_A = 30.0  # 騎手のハナの率の縮め(事前の騎乗数)
DIST_STEP = 100  # 距離短縮・延長の境(m)
BANEI = "65"


@dataclass(frozen=True)
class Run:
    date: str
    first: float  # 最初のコーナーの位置(0 = 先頭、1 = 最後方)
    third: float  # 3 角(通過順の後ろから 2 つ目。1 つだけならそれ)
    led: bool  # 最初のコーナーで 1 番手
    dist: int | None
    last: float = 0.5  # 最後のコーナー(通過順の最後の値。phase168 の 4 角の土台。ハナの特徴には使わない)


def passing_values(passing: str | None) -> list[int]:
    return [int(v) for v in str(passing or "").split("-") if v.strip().isdigit()]


def parse_run(date: str, passing: str | None, heads: int | None, dist) -> Run | None:
    """1 走の位置。通過順が無い・頭数が 2 未満なら None。"""
    vals = passing_values(passing)
    if not vals or not heads or heads < 2:
        return None

    def rel(p: int) -> float:
        return min(1.0, max(0.0, (p - 1) / (heads - 1)))

    return Run(date, rel(vals[0]), rel(vals[-2] if len(vals) >= 2 else vals[0]), vals[0] == 1,
               int(dist) if dist else None, rel(vals[-1]))


def days_before(date: str, n: int) -> str:
    return (dt.date.fromisoformat(date) - dt.timedelta(days=n)).isoformat()


def recent(runs: list[Run], date: str) -> list[Run]:
    """runs は日付の古い順。date より前で 365 日以内の直近 5 走を新しい順に。"""
    lo = days_before(date, LOOKBACK)
    return [r for r in runs if lo <= r.date < date][-N_RUNS:][::-1]


def jockey_rate(rides: int, leads: int, p0: float, a: float = PRIOR_A) -> float:
    return (leads + a * p0) / (rides + a)


def horse_features(past: list[Run], number: int, heads: int, dist, jrate: float) -> list[float]:
    """NAMES の順の 10 個。past は recent() の結果(新しい順)。"""
    gate = number / heads - 0.5
    if not past:
        return [0.5, gate, jrate, 0.0, 0.0, 0.5, 0.5, 1.0, 0.0, 0.0]
    t = [r.third for r in past]
    m3 = sum(t) / len(t)
    sd3 = math.sqrt(sum((x - m3) ** 2 for x in t) / len(t))
    prev = past[0].dist
    ds = dl = 0.0
    if dist and prev:
        ds = float(int(dist) - prev <= -DIST_STEP)
        dl = float(int(dist) - prev >= DIST_STEP)
    return [m3, gate, jrate, sum(r.led for r in past) / len(past), sd3, min(t),
            sum(r.first for r in past) / len(past), 0.0, ds, dl]


def softmax_probs(rows: list[list[float]], coef: dict[str, float]) -> list[float]:
    u = [sum(coef[n] * x for n, x in zip(NAMES, r)) for r in rows]
    m = max(u)
    e = [math.exp(v - m) for v in u]
    s = sum(e)
    return [v / s for v in e]


def load_config(path: Path = CONFIG) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---- DB からの読み込み(サイト用。当てはめと同じ定義) -------------------------------------------

def eligible_sql(nar: bool) -> str:
    """過去走・目的変数に使うレース: 中央は障害(surface 空)を除く、地方はばんえいを除く。"""
    return f"r.track_code != '{BANEI}'" if nar else "r.surface IS NOT NULL"


HEADS_SQL = ("COALESCE(r.head_count, (SELECT count(*) FROM entries x WHERE x.race_id = r.race_id "
             "AND x.finish_position IS NOT NULL))")


def load_history(conn: sqlite3.Connection, horse_ids: list[str], jockey_ids: list[str], date: str,
                 nar: bool) -> tuple[dict[str, list[Run]], dict[str, tuple[int, int]]]:
    """前日までの 365 日の走。({horse_id: [Run](古い順)}, {jockey_id: (騎乗数, ハナの数)})。"""
    hs = sorted({h for h in horse_ids if h})
    js = sorted({j for j in jockey_ids if j})
    runs: dict[str, list[Run]] = {h: [] for h in hs}
    jst: dict[str, list[int]] = {j: [0, 0] for j in js}
    if not hs and not js:
        return runs, {}
    cond = " OR ".join(x for x in (f"e.horse_id IN ({','.join('?' * len(hs))})" if hs else "",
                                   f"e.jockey_id IN ({','.join('?' * len(js))})" if js else "") if x)
    sql = (f"SELECT e.horse_id, e.jockey_id, r.date, e.passing_order, r.distance_m, {HEADS_SQL} "
           f"FROM entries e JOIN races r USING(race_id) WHERE ({cond}) AND r.date >= ? AND r.date < ? "
           f"AND e.finish_position IS NOT NULL AND {eligible_sql(nar)} ORDER BY r.date, r.race_id")
    for hid, jid, d, po, dist, heads in conn.execute(sql, (*hs, *js, days_before(date, LOOKBACK), date)):
        run = parse_run(d, po, heads, dist)
        if run is None:
            continue
        if hid in runs:
            runs[hid].append(run)
        if jid in jst:
            jst[jid][0] += 1
            jst[jid][1] += int(run.led)
    return runs, {j: (v[0], v[1]) for j, v in jst.items()}


def day_probs(conn: sqlite3.Connection, races: dict[str, dict], date: str, nar: bool,
              cfg: dict | None = None) -> dict[str, dict[int, float]]:
    """同じ日のレースをまとめて(DB を 1 回だけ読む)。races = {race_id: {"horses": [{horse_number, horse_id, jockey_id}](走る馬だけ),
    "dist": 距離}}。返り値 {race_id: {馬番: ハナの確率}}。係数が無い・表示しない系なら空。"""
    cfg = cfg if cfg is not None else load_config()
    part = (cfg or {}).get("nar" if nar else "jra")
    if not part or not part.get("show"):
        return {}
    todo = {rid: [h for h in r.get("horses") or [] if h.get("horse_number")] for rid, r in races.items()}
    todo = {rid: hs for rid, hs in todo.items() if len(hs) >= 2}
    if not todo:
        return {}
    allh = [h for hs in todo.values() for h in hs]
    runs, jst = load_history(conn, [h.get("horse_id") for h in allh], [h.get("jockey_id") for h in allh], date, nar)
    out = {}
    for rid, hs in todo.items():
        rows = []
        for h in hs:
            rides, leads = jst.get(h.get("jockey_id"), (0, 0))
            rows.append(horse_features(recent(runs.get(h.get("horse_id"), []), date), int(h["horse_number"]), len(hs),
                                       races[rid].get("dist"), jockey_rate(rides, leads, part["p0"])))
        out[rid] = {int(h["horse_number"]): p for h, p in zip(hs, softmax_probs(rows, part["coef"]))}
    return out


def race_probs(conn: sqlite3.Connection, horses: list[dict], date: str, dist, nar: bool,
               cfg: dict | None = None) -> dict[int, float]:
    """1 レースだけ。{馬番: ハナの確率}。"""
    return day_probs(conn, {"_": {"horses": horses, "dist": dist}}, date, nar, cfg).get("_", {})


def top_line(probs: dict[int, float], k: int = 3, floor: float = 0.05) -> list[tuple[int, float]]:
    """表示する馬: 確率の上位 k 頭のうち floor 以上(同じ確率は馬番の小さい順)。"""
    return [(n, p) for n, p in sorted(probs.items(), key=lambda x: (-x[1], x[0]))[:k] if p >= floor]


def note(nar: bool, cfg: dict | None = None) -> str:
    part = ((cfg if cfg is not None else load_config()) or {}).get("nar" if nar else "jra") or {}
    t = part.get("test") or {}
    hit = f"、予想 1 位がハナを切った割合 {t['top1_hit']:.0%}" if t.get("top1_hit") is not None else ""
    return (f"ハナの見込み(phase137、表示だけ): 最初のコーナーで先頭に立つ確率。直近 5 走の位置・逃げた割合・枠・騎手・距離の変化から"
            f"計算({part.get('fit', ['?', '?'])[0]}〜{part.get('fit', ['?', '?'])[1]} で当てはめ{hit})。"
            "確率・判定・買い目には入っていない。逃げ候補の頭数とは別の量。")
