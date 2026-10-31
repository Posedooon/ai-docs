"""ペースの見込み(phase173、表示だけ。reports/phase173_pace_prob_design.md)。

- 答え: JV-Data RA の前半 3F(手元の TARGET の写し dev_target_2021〜2024 の 4 本だけ)。標準(コース + 馬場 + クラス + 頭数の
  加法の最小二乗)からの残差 e を、当てはめの期間の 3 分位で 速め(e ≤ t1)・平均・遅め(e > t2)に分ける。負 = 速い。
- 見込み: 発走前に分かる 6 つの手掛かり(FEATURES)の最小二乗 ê と残差の標準偏差 σ から、正規分布で 3 区分の確率。
  手掛かりは運用と同じ本体の DB の過去走(ハナの見込み phase137 と同じ履歴、走破時計・上がり 3F)から作る。
確率・判定・買い目には入れない。中央だけ(地方は RA のラップが無い)。
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

from keiba_ai import hana
from keiba_ai.pace import raw_pace_value

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "pace_prob.json"
FIRST_CORNER = ROOT / "config" / "first_corner_est.json"
GROUPS = ("速め", "平均", "遅め")
FEATURES = ("n15", "hmax", "front", "lead_sum", "past_pace", "front_short")
CONTEST_FLOOR = 0.15  # ハナ争いの境(phase168 と同じ)
N15_CAP = 4
MIN_HEADS = 6
MIN_COURSE = 20  # コースの当てはめのレースがこれ未満なら芝ダ × 距離の 200m 帯に寄せる
MIN_PACE_STATS = 30  # 過去走のペースの z を作るコースの最小のレース数
BAND_M = 200
GOINGS = ("良", "稍重", "重", "不良")
CLASSES = ("新馬", "未勝利", "1勝", "2勝", "3勝", "OP")
CLASS_RULES = (("新馬", "新馬"), ("未出走", "新馬"), ("未勝利", "未勝利"), ("1勝", "1勝"), ("１勝", "1勝"), ("500万", "1勝"),
               ("2勝", "2勝"), ("２勝", "2勝"), ("1000万", "2勝"), ("3勝", "3勝"), ("３勝", "3勝"), ("1600万", "3勝"))
LOOKBACK = hana.LOOKBACK
N_RUNS = hana.N_RUNS


# ---- レースの条件 ----------------------------------------------------------------------------------

def race_class(race_name: str | None, conditions: str | None) -> str:
    text = f"{race_name or ''} {conditions or ''}"
    for key, label in CLASS_RULES:
        if key in text:
            return label
    return "OP"


def going(track_condition: str | None) -> str:
    """馬場状態。発表が無ければ良(設計 3 章)。"""
    t = (track_condition or "").strip()
    return t if t in GOINGS else "良"


def surface_key(surface: str | None) -> str | None:
    s = surface or ""
    return "芝" if s.startswith("芝") else ("ダ" if s.startswith("ダ") else None)


def course_key(track_code: str, surface: str | None, dist) -> str | None:
    sf = surface_key(surface)
    return f"{track_code}|{sf}|{int(dist)}" if sf and dist else None


def band_key(surface: str | None, dist) -> str | None:
    sf = surface_key(surface)
    return f"band|{sf}|{int(dist) // BAND_M * BAND_M}" if sf and dist else None


def first_corner_short(path: Path = FIRST_CORNER) -> dict[str, float]:
    """{場|芝ダ|距離: 1.0 / 0.0}。中央の 3 分位の短なら 1。芝の内外で区分が割れる組は 0(内外はページの解析が要るので使わない)。"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    edge = d["tertile_edges_m"]["jra"][0]
    seen: dict[str, set] = {}
    for k, v in d["table"].items():
        parts = k.split("|")
        if parts[0] != "jra" or v.get("m") is None:
            continue
        seen.setdefault(f"{parts[1]}|{parts[2]}|{parts[4]}", set()).add(v["m"] < edge)
    return {k: float(s == {True}) for k, s in seen.items()}


# ---- 標準(コース + 馬場 + クラス + 頭数) ------------------------------------------------------------

def std_level(row: dict, levels: set[str]) -> str | None:
    c = course_key(row["track_code"], row["surface"], row["dist"])
    if c in levels:
        return c
    b = band_key(row["surface"], row["dist"])
    return b if b in levels else None


def _std_cols(row: dict, std: dict) -> dict[str, float] | None:
    lv = std_level(row, set(std["levels"]))
    if lv is None:
        return None
    cols = {f"L:{lv}": 1.0, "heads": float(row["heads"]) - std["heads_center"]}
    g = f"G:{surface_key(row['surface'])}|{going(row.get('going'))}"
    if not g.endswith("|良"):
        cols[g] = 1.0
    cl = race_class(row.get("race_name"), row.get("conditions"))
    if cl != "未勝利":
        cols[f"C:{cl}"] = 1.0
    return cols


def fit_standard(rows: list[dict], y: list[float]) -> dict:
    """前半 3F の標準の加法の最小二乗。rows は {track_code, surface, dist, heads, going, race_name, conditions}。"""
    import numpy as np

    count: dict[str, int] = {}
    for r in rows:
        c = course_key(r["track_code"], r["surface"], r["dist"])
        count[c] = count.get(c, 0) + 1
    levels = set()
    for r in rows:
        c = course_key(r["track_code"], r["surface"], r["dist"])
        levels.add(c if count[c] >= MIN_COURSE else band_key(r["surface"], r["dist"]))
    std = {"levels": sorted(levels), "heads_center": float(np.mean([r["heads"] for r in rows]))}
    cols = [_std_cols(r, std) for r in rows]
    names = sorted({k for c in cols for k in c})
    idx = {n: i for i, n in enumerate(names)}
    X = np.zeros((len(rows), len(names)))
    for i, c in enumerate(cols):
        for k, v in c.items():
            X[i, idx[k]] = v
    b, *_ = np.linalg.lstsq(X, np.array(y, dtype=float), rcond=None)
    std["coef"] = {n: float(v) for n, v in zip(names, b)}
    return std


def standard_value(row: dict, std: dict) -> float | None:
    cols = _std_cols(row, std)
    if cols is None:
        return None
    return sum(std["coef"].get(k, 0.0) * v for k, v in cols.items())


# ---- 手掛かり --------------------------------------------------------------------------------------

def pace_z(raw: float | None, track_code: str, surface: str | None, dist, stats: dict) -> float | None:
    """過去走のレースの前半の速さ(pace.raw_pace_value)を、当てはめの期間のコースの平均・標準偏差で z に(小さい = 速い)。"""
    if raw is None:
        return None
    for k in (course_key(track_code, surface, dist), band_key(surface, dist)):
        s = stats.get(k)
        if s and s[2] >= MIN_PACE_STATS and s[1] > 0:
            return (raw - s[0]) / s[1]
    return None


def pace_stats(values: list[tuple[str, str | None, int, float]]) -> dict[str, tuple[float, float, int]]:
    """[(場, 芝ダ, 距離, raw)] → {コース・帯の鍵: (平均, 標準偏差, 件数)}。"""
    acc: dict[str, list[float]] = {}
    for tc, sf, d, v in values:
        for k in (course_key(tc, sf, d), band_key(sf, d)):
            if k:
                acc.setdefault(k, []).append(v)
    out = {}
    for k, xs in acc.items():
        m = sum(xs) / len(xs)
        out[k] = (m, math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs)), len(xs))
    return out


def horse_pace(zs: list[tuple[str, float]], date: str) -> float | None:
    """[(日付, z)](古い順)のうち、date より前の 365 日の直近 5 つの平均。無ければ None。"""
    lo = hana.days_before(date, LOOKBACK)
    v = [z for d, z in zs if lo <= d < date][-N_RUNS:]
    return sum(v) / len(v) if v else None


def race_features(hana_rows: list[list[float]], hana_p: list[float], horse_z: list[float | None], short: float) -> list[float]:
    """FEATURES の順の 6 つ。hana_rows は hana.horse_features の行(0 = exp3、3 = lead_rate)。"""
    n15 = min(N15_CAP, sum(p >= CONTEST_FLOOR for p in hana_p))
    e3 = sorted(r[0] for r in hana_rows)[:3]
    front = 1.0 - sum(e3) / len(e3)
    top = sorted(range(len(hana_p)), key=lambda i: -hana_p[i])[:3]
    zs = [horse_z[i] for i in top if horse_z[i] is not None]
    return [float(n15), max(hana_p), front, sum(r[3] for r in hana_rows), sum(zs) / len(zs) if zs else 0.0, front * short]


def predict(feats: list[float], model: dict) -> float:
    return model["b0"] + sum(model["coef"][n] * x for n, x in zip(FEATURES, feats))


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def group_probs(ehat: float, sigma: float, t1: float, t2: float) -> tuple[float, float, float]:
    """(速め, 平均, 遅め) の確率。e ~ N(ê, σ²)。"""
    pf = _phi((t1 - ehat) / sigma)
    ps = 1.0 - _phi((t2 - ehat) / sigma)
    return pf, max(0.0, 1.0 - pf - ps), ps


# ---- サイト用 ---------------------------------------------------------------------------------------

def load_config(path: Path = CONFIG) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_pace_history(conn: sqlite3.Connection, horse_ids: list[str], date: str, stats: dict) -> dict[str, list[tuple[str, float]]]:
    """{horse_id: [(日付, z)](古い順)}。前日までの 365 日の走のレースの前半の速さの z。"""
    hs = sorted({h for h in horse_ids if h})
    if not hs:
        return {}
    sql = (f"SELECT e.horse_id, r.race_id, r.date, r.track_code, r.surface, r.distance_m FROM entries e JOIN races r "
           f"USING(race_id) WHERE e.horse_id IN ({','.join('?' * len(hs))}) AND r.date >= ? AND r.date < ? "
           f"AND e.finish_position IS NOT NULL AND {hana.eligible_sql(False)} ORDER BY r.date, r.race_id")
    runs = conn.execute(sql, (*hs, hana.days_before(date, LOOKBACK), date)).fetchall()
    rids = sorted({x[1] for x in runs})
    ents: dict[str, list[dict]] = {}
    for i in range(0, len(rids), 500):
        part = rids[i:i + 500]
        for rid, t, f3, fin in conn.execute(f"SELECT race_id, time, final_3f, finish_position FROM entries WHERE race_id IN "
                                            f"({','.join('?' * len(part))})", part):
            ents.setdefault(rid, []).append({"time": t, "final_3f": f3, "finish_position": fin})
    zcache: dict[str, float | None] = {}
    out: dict[str, list[tuple[str, float]]] = {}
    for hid, rid, d, tc, sf, dist in runs:
        if rid not in zcache:
            zcache[rid] = pace_z(raw_pace_value(ents.get(rid, []), dist), tc, sf, dist, stats)
        if zcache[rid] is not None:
            out.setdefault(hid, []).append((d, zcache[rid]))
    return out


def day_probs(conn: sqlite3.Connection, races: dict[str, dict], date: str, cfg: dict | None = None,
              hana_cfg: dict | None = None) -> dict[str, tuple[float, float, float]]:
    """同じ日の中央のレースをまとめて。races = {race_id: {"horses": [{horse_number, horse_id, jockey_id}](走る馬だけ),
    "dist", "track_code", "surface", "going", "race_name", "conditions"}}。返り値 {race_id: (速め, 平均, 遅め)}。表示しない設定なら空。"""
    cfg = cfg if cfg is not None else load_config()
    part = (cfg or {}).get("jra") or {}
    hpart = ((hana_cfg if hana_cfg is not None else hana.load_config()) or {}).get("jra")
    if not part.get("show") or not hpart:
        return {}
    todo = {rid: [h for h in r.get("horses") or [] if h.get("horse_number")] for rid, r in races.items()}
    todo = {rid: hs for rid, hs in todo.items() if len(hs) >= MIN_HEADS}
    if not todo:
        return {}
    allh = [h for hs in todo.values() for h in hs]
    runs, jst = hana.load_history(conn, [h.get("horse_id") for h in allh], [h.get("jockey_id") for h in allh], date, False)
    stats = {k: tuple(v) for k, v in part["pace_stats"].items()}
    zs = load_pace_history(conn, [h.get("horse_id") for h in allh], date, stats)
    short = first_corner_short()
    out = {}
    for rid, hs in todo.items():
        r = races[rid]
        row = {"track_code": r["track_code"], "surface": r["surface"], "dist": r["dist"], "heads": len(hs),
               "going": r.get("going"), "race_name": r.get("race_name"), "conditions": r.get("conditions")}
        if standard_value(row, part["std"]) is None:
            continue
        rows = []
        for h in hs:
            rides, leads = jst.get(h.get("jockey_id"), (0, 0))
            rows.append(hana.horse_features(hana.recent(runs.get(h.get("horse_id"), []), date), int(h["horse_number"]), len(hs),
                                            r["dist"], hana.jockey_rate(rides, leads, hpart["p0"])))
        hp = hana.softmax_probs(rows, hpart["coef"])
        hz = [horse_pace(zs.get(h.get("horse_id"), []), date) for h in hs]
        sk = f"{r['track_code']}|{surface_key(r['surface'])}|{int(r['dist'])}" if r.get("dist") else ""
        feats = race_features(rows, hp, hz, short.get(sk, 0.0))
        out[rid] = group_probs(predict(feats, part["model"]), part["model"]["sigma"], part["t1"], part["t2"])
    return out


def line_text(p: tuple[float, float, float]) -> str:
    """「速め 45% · 平均 35% · 遅め 20%」。"""
    return " · ".join(f"{g} {x * 100:.0f}%" for g, x in zip(GROUPS, p))


def note(cfg: dict | None = None) -> str:
    part = ((cfg if cfg is not None else load_config()) or {}).get("jra") or {}
    t = part.get("test") or {}
    corr = f"、試しの年の相関 {t['corr']:.2f}" if t.get("corr") is not None else ""
    return (f"ペースの見込み(phase173、表示だけ): 前半 600m の速さが、このコース・距離・クラス・馬場のいつもと比べてどうなるか。"
            f"ハナ争いの頭数・前に行く馬の数・その馬たちの過去のレースの速さから計算({part.get('fit', ['?', '?'])[0]}〜"
            f"{part.get('fit', ['?', '?'])[1]} で当てはめ{corr})。馬場の発表が無いときは良で計算。確率・判定・買い目には入っていない。")
