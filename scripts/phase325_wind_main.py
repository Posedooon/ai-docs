"""phase325 主の量: 直線で強い向かい風・追い風のとき、前に行きそうな馬の 3着内が市場の見込みからずれるか
(設計 reports/phase325_wind_design.md 5 章・7.1・7.3)。記述だけ(研究方針 15 章 A2。α なし・再試なし・「確認」と書かない)。

  uv run python scripts/phase325_wind_main.py counts1     1 段目: 場ごとの風の分布だけ(結果を読まない・何度でも)→ counts1.json
  uv run python scripts/phase325_wind_main.py set-lines --H 3 --L 2 --M1 2 --H-gust 6
                                                          線(1 段目の後・2 段目の前だけ。ユーザーと決めた数)→ lines.json
  uv run python scripts/phase325_wind_main.py counts2     2 段目(結果を読まない。lines.json をコミットしてから)→ counts2.json
  uv run python scripts/phase325_wind_main.py run         1 回だけ(台帳に開始の行・lines と counts2 をコミット済み)→ run.json
  (主の 3 本と副は主の候補 7 場の行だけ、場ごとの表は 10 場。設計 7.1 の 7・7.3)

借りる部品: phase322 の load_copy・own_from・_day_index・Boot(W の写しと日のブロック)、horse_aptitude の load_races・market
(phase37 の固定の M-a)、門の道具の head_wind・class_band・going_band・STRAIGHT_DEG・MAIN(門と同じ帯と風の向き)。
"""

from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import hashlib
import json
import math
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase230_market_map as p230  # noqa: E402  頭数の HEAD_BANDS(7.1 の 1)
import phase322_turn_direction as p322  # noqa: E402  W の写し・5 年前の日・日のブロック・引き直し
import phase325_gate as g  # noqa: E402  門と同じ帯・風の向き・主の候補
import phase325_jma_fetch as jf  # noqa: E402  窓 W・発走時刻の行・観測所

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase325_logs"
COUNTS1, LINES_FILE, COUNTS2 = LOGS / "counts1.json", LOGS / "lines.json", LOGS / "counts2.json"
OUT, PARTIAL = LOGS / "run.json", LOGS / "run.json.partial"
GATE_JSON, GATE_SHA12 = LOGS / "gate.json", "fe4976fed788"  # 台帳の門の結果の行(commit edc03c65)の出力
START_MARK = "phase325 主の run の開始の行"
DEPS = ("scripts/phase322_turn_direction.py", "scripts/phase325_gate.py", "scripts/phase325_jma_fetch.py",
        "scripts/phase230_market_map.py", "scripts/phase222_class_split.py", "scripts/horse_aptitude.py",
        "scripts/track_bias_check.py", "reports/phase37_logs/dev.json", "scripts/db_window.py", "scripts/hist_recheck.py",
        "src/keiba_ai/probabilities.py")
N_BOOT, N_BOOT_WIDTH, SEED, SIM_SEEDS = 10_000, 2_000, 0, (0, 1, 2)
OLD_DB, WIND_CSV = g.OLD_DB, g.WIND_CSV
LEDGER = ROOT / "reports" / "oos_ledger.md"
W_USE_MARK = "phase325 風はレースに影響するかの、古い年の用途の行"  # commit 53530231 の行の印
PAST_FROM = "2012-01-01"  # 過去走の材料の始め(DB にあるのは 2012-01 から。この期間の成績は集計しない)
MIN_MATERIAL = 6  # 材料のある馬がこれ未満のレースは除く(5 章)
MAX_RUNS = 3
SEASON = {12: "冬", 1: "冬", 2: "冬", 3: "春", 4: "春", 5: "春", 6: "夏", 7: "夏", 8: "夏", 9: "秋", 10: "秋", 11: "秋"}
QUANTS = (0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99)


# ---- 風 -----------------------------------------------------------------------------------------------------------
def load_wind_full(path: Path) -> dict[tuple[str, str, str], tuple]:
    """(場, 日, 札) → (風速, 風の来る向き, 静穏, 最大瞬間風速, その向き)。確認できない値は None のまま。"""
    out = {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        rd = csv.reader(fh)
        if next(rd) != g.WIND_HEADER:
            raise SystemExit("風の表の列が思っていた物と違う")
        for venue, _block, day, label, speed, deg, calm, gust, gdeg in rd:
            f = (lambda s: float(s) if s else None)
            out[(venue, day, label)] = (f(speed), f(deg), calm == "1", f(gust), f(gdeg))
    return out


def cross_wind(speed: float, dir_deg: float | None, calm: bool, straight_deg: float) -> float:
    """横風の成分 c(m/s)。符号は直線に対して右から来る風が +。当て馬では |c| だけを使う。静穏は 0。"""
    if calm:
        return 0.0
    return speed * math.sin(math.radians(dir_deg - straight_deg))


# ---- 前に行きそうな馬 ---------------------------------------------------------------------------------------------
def first_corner_share(corners: str | None, n_runners) -> float | None:
    """1 走の値 = 最初の空でないコーナーの位置 ÷ その走の出走頭数(7.3)。作れなければ None。"""
    if not corners or not n_runners:
        return None
    try:
        cs = json.loads(corners)
    except (TypeError, ValueError):
        return None
    first = next((c for c in cs if c), None) if isinstance(cs, list) else None
    return float(first) / float(n_runners) if first else None


def load_past(db: Path, lo: str, hi: str) -> dict[str, tuple[list[str], list[float]]]:
    """馬 → (日付の並び, 値の並び)。lo〜hi の中央の走で、値の作れる走だけ(日付の順)。"""
    sql = ("SELECT e.horse_id, r.date, e.corners, j.n_runners FROM entries_jv e JOIN races r ON r.race_id = e.race_id "
           "JOIN races_jv j ON j.race_id = e.race_id WHERE r.date BETWEEN ? AND ? AND r.track_code BETWEEN '01' AND '10'")
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(sql, (lo, hi)).fetchall()
    finally:
        conn.close()
    by = defaultdict(list)
    for hid, d, corners, n in rows:
        v = first_corner_share(corners, n)
        if hid and v is not None:
            by[str(hid)].append((d, v))
    out = {}
    for hid, xs in by.items():
        xs.sort()
        out[hid] = ([d for d, _ in xs], [v for _, v in xs])
    return out


def past_holdout_guard(db: Path, lo: str, hi: str) -> None:
    """過去走の窓(2012-01-01〜W の終わり)に取り置きの印の行があれば止まる。"""
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        n = conn.execute("SELECT count(*) FROM races_jv j JOIN races r ON r.race_id = j.race_id WHERE r.date BETWEEN ? AND ? "
                         "AND j.holdout != 0", (lo, hi)).fetchone()[0]
    finally:
        conn.close()
    if n:
        raise SystemExit(f"過去走の窓 {lo}〜{hi} に取り置きの印の行が {n} ある")


def material(past: dict, horse_id: str, day: str) -> float | None:
    """評価の日 day の材料 = 5 年前の同じ日〜前日の、値のある走の新しい方から最大 3 つの平均。当日の走は入れない。"""
    ds, vs = past.get(str(horse_id), ([], []))
    lo, hi = bisect.bisect_left(ds, p322.own_from(day)), bisect.bisect_left(ds, day)  # hi は day より前の走の数
    take = vs[max(lo, hi - MAX_RUNS):hi]
    return float(np.mean(take)) if take else None


def front_back(mats: dict) -> tuple[set, set] | None:
    """材料のある馬 → (前に行きそうな馬, 後ろ 1/3 の馬)。順位は同点を小さい方の順位。材料のある馬が 6 頭未満なら None。"""
    m = len(mats)
    if m < MIN_MATERIAL:
        return None
    k = math.ceil(m / 3)
    vals = sorted(mats.values())
    rank = {h: 1 + bisect.bisect_left(vals, v) for h, v in mats.items()}  # 同点は小さい方の順位
    return {h for h, r in rank.items() if r <= k}, {h for h, r in rank.items() if r > m - k}


def season_of(day: str) -> str:
    return SEASON[int(day[5:7])]


def load_attrs(db: Path) -> dict[str, dict]:
    """W のレースの帯・回・発走時刻・出走頭数(races と races_jv の決めた列だけ。上がり・着順・オッズは読まない)。
    門の道具の load_races は頭数の列を持たず、門はもう回したので変えない。取り置きの印の行があれば止まる。"""
    cols = ("race_id", "date", "track_code", "distance_m", "type_code", "cond_code", "grade_code", "turf_cond", "dirt_cond",
            "kai", "post_time", "n_runners", "holdout")
    sql = ("SELECT r.race_id, r.date, r.track_code, r.distance_m, j.type_code, j.cond_code, j.grade_code, j.turf_cond, "
           "j.dirt_cond, j.kai, j.post_time, j.n_runners, j.holdout FROM races r JOIN races_jv j ON j.race_id = r.race_id "
           "WHERE r.date BETWEEN ? AND ? AND r.track_code BETWEEN '01' AND '10'")
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(sql, jf.WIN_W).fetchall()
    finally:
        conn.close()
    out = {r[0]: dict(zip(cols, r)) for r in rows}
    held = [k for k, a in out.items() if a["holdout"]]
    if held:
        raise SystemExit(f"取り置きの印(holdout)の行が W にある: {held[:3]}")
    return out


# ---- 評価の行 -----------------------------------------------------------------------------------------------------
def build_frame(results: bool) -> tuple[list[dict], dict]:
    """評価のレースの前に行きそうな馬・後ろ 1/3 の馬の行と件数(7.3)。results=False は着順を行に入れない。"""
    import horse_aptitude as ha
    import track_bias_check as tb
    t0 = time.monotonic()
    win = jf.WIN_W
    attrs = load_attrs(OLD_DB)  # 帯・回・発走時刻・出走頭数(上がり・着順・オッズは読まない)
    wind = load_wind_full(WIND_CSV)
    past_holdout_guard(OLD_DB, PAST_FROM, win[1])
    past = load_past(OLD_DB, PAST_FROM, win[1])
    conn, winfo = p322.load_copy(OLD_DB, win)
    try:
        races = [r for r in ha.load_races(conn, end=win[1]) if win[0] <= r.date <= win[1]]
    finally:
        conn.close()
    ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
    drop, heads, rows, runners = Counter(), Counter(), [], {}
    for r in races:
        a = attrs.get(r.race_id)
        v = r.track
        if a is None or v not in jf.STATIONS:
            drop["中央の場の行が無い"] += 1
            continue
        if (a["type_code"] or "").strip() in g.JUMP_TYPES:
            drop["障害"] += 1
            continue
        if v == "04" and r.surface == "芝" and a["distance_m"] == 1000:
            drop["新潟の芝 1000m(直線、主から外す)"] += 1
            continue
        dist, going = p230.dist_band(a["distance_m"]), g.going_band(r.surface, a["turf_cond"], a["dirt_cond"])
        cls, heads = g.class_band(a["cond_code"], a["grade_code"]), p230.head_band(a["n_runners"] or 0)
        if dist is None or going is None or cls is None or heads is None:
            drop["帯に入らない"] += 1
            continue
        try:
            label = jf.label_after(a["post_time"] or "")
        except ValueError:
            drop["発走時刻が空か読めない"] += 1
            continue
        w = wind.get((v, r.date, label))
        if w is None or w[0] is None or (not w[2] and w[1] is None):
            drop["風が確認できない"] += 1
            continue
        speed, deg, calm, gust, gdeg = w
        mats = {x.horse_id: m for x in r.runners if (m := material(past, x.horse_id, r.date)) is not None}
        fb = front_back(mats)
        if fb is None:
            drop["材料のある馬が 6 頭未満"] += 1
            heads["6 頭未満で除いたレースの馬"] += len(r.runners)
            continue
        heads["残ったレースの馬"] += len(r.runners)
        heads["残ったレースの材料の無い馬"] += len(r.runners) - len(mats)
        front, back = fb
        sd = g.STRAIGHT_DEG[v]
        h, c = g.head_wind(speed, deg, calm, sd), cross_wind(speed, deg, calm, sd)
        hg = g.head_wind(gust, gdeg, False, sd) if (gust is not None and gdeg is not None) else None
        runners[r.race_id] = ([x.horse_id for x in r.runners], np.array([x.expw for x in r.runners], dtype=float))
        base = {"race_id": r.race_id, "date": r.date, "venue": v, "speed": speed, "h": h, "c": c, "h_gust": hg,
                "cell_kai": (v, r.surface, dist, cls, going, heads, r.date[:4], int(a["kai"])),
                "cell_season": (v, r.surface, dist, cls, going, heads, season_of(r.date)), "cell_raw": (v,), "surface": r.surface}
        for x in r.runners:
            side = "front" if x.horse_id in front else ("back" if x.horse_id in back else None)
            if side is None:
                continue
            row = {**base, "side": side, "horse_id": x.horse_id, "exp3": x.exp3, "expw": x.expw}
            if results:  # 着順とレースの後の 4 角の位置は run だけ(counts は入れない)
                row["top3"] = float(x.top3)
                row["corner4"] = x.corner
            rows.append(row)
    ids = sorted({x["race_id"] for x in rows})
    info = {"window": winfo, "races_loaded": len(races), "dropped": dict(drop.most_common()), "heads": dict(heads), "races": len(ids),
            "race_sha256": hashlib.sha256("\n".join(ids).encode("utf-8")).hexdigest(), "rows": len(rows),
            "elapsed_s": round(time.monotonic() - t0, 1)}
    return rows, info, runners


def wind_distribution(rows: list[dict]) -> dict:
    """場ごとの、評価のレースの風速・h・|c| の分位と件数(1 段目。残る割合・場ごとの割合・幅の見込みは出さない)。"""
    races = {}
    for x in rows:
        races.setdefault(x["race_id"], x)
    out = {}
    for v in sorted(jf.STATIONS):
        rs = [x for x in races.values() if x["venue"] == v]
        if not rs:
            out[v] = {"name": jf.STATIONS[v][0], "races": 0}
            continue
        q = {k: [round(float(z), 2) for z in np.quantile(np.array([abs(x[k]) if k == "c" else x[k] for x in rs]), QUANTS)]
             for k in ("speed", "h", "c")}
        hg = [x["h_gust"] for x in rs if x["h_gust"] is not None]
        out[v] = {"name": jf.STATIONS[v][0], "role": "主の候補" if v in g.MAIN else "副", "races": len(rs),
                  "quantiles": {"at": list(QUANTS), "speed": q["speed"], "h": q["h"], "abs_c": q["c"],
                                "h_gust": [round(float(z), 2) for z in np.quantile(np.array(hg), QUANTS)] if hg else None},
                  "races_with_gust": len(hg)}
    return out


def run_counts1() -> dict:
    if not p322.ledger_has(W_USE_MARK, LEDGER.read_text(encoding="utf-8")):
        raise SystemExit(f"台帳 6 章に「{W_USE_MARK}」の行が無い")
    g.wind_guard()
    rows, info, _runners = build_frame(results=False)
    out = {"made_at": datetime.now(jf.JST).isoformat(timespec="seconds"), "info": info,
           "front_rows": sum(1 for x in rows if x["side"] == "front"), "back_rows": sum(1 for x in rows if x["side"] == "back"),
           "wind_by_venue": wind_distribution(rows)}
    LOGS.mkdir(parents=True, exist_ok=True)
    COUNTS1.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


# ---- 強い風・弱い風と Q -------------------------------------------------------------------------------------------
KINDS = ("head", "tail", "cross")
SIG = ("見込みより来る", "見込みより来ない")
NONE_ = "大きな取りこぼしは無い"
UNDET = "判定できない"


def weak_of(x: dict, lines: dict) -> bool:
    return x["speed"] < lines["L"]


def strong_of(x: dict, kind: str, lines: dict) -> bool:
    """強い風(5 章・7.1 の 3・7.3)。H > L なので主の 3 つは弱い風と重ならない。最大瞬間風速の版は重なる行を強い側から外す。"""
    H = lines["H"]
    if kind == "head":
        return x["h"] >= H
    if kind == "tail":
        return x["h"] <= -H
    if kind == "cross":
        return abs(x["c"]) >= H and abs(x["h"]) < H
    if kind == "head_gust":
        return x["h_gust"] is not None and x["h_gust"] >= lines["H_gust"] and not weak_of(x, lines)
    raise ValueError(kind)


class QInput:
    """1 つの Q の材料: 強い風・弱い風の行の番号・マス・側・日のブロック。"""

    def __init__(self, rows: list[dict], kind: str, lines: dict, cell: str):
        sel, cells, side, days = [], [], [], []
        for i, x in enumerate(rows):
            s = 1 if strong_of(x, kind, lines) else (0 if weak_of(x, lines) else None)
            if s is None:
                continue
            sel.append(i)
            cells.append(x[f"cell_{cell}"])
            side.append(s)
            days.append(x["date"])
        cu, du = sorted(set(cells)), sorted(set(days))
        ci, di = {c: k for k, c in enumerate(cu)}, {d: k for k, d in enumerate(du)}
        self.idx = np.array(sel, dtype=np.int64)
        self.cell = np.array([ci[c] for c in cells], dtype=np.int64)
        self.side = np.array(side, dtype=np.int64)
        self.day = np.array([di[d] for d in days], dtype=np.int64)
        self.cells, self.nc, self.nd = cu, len(cu), len(du)
        self.venue = [rows[i]["venue"] for i in sel]

    def counts(self) -> tuple[np.ndarray, np.ndarray]:
        n1 = np.bincount(self.cell[self.side == 1], minlength=self.nc).astype(float)
        n0 = np.bincount(self.cell[self.side == 0], minlength=self.nc).astype(float)
        return n1, n0


def retention(qi: QInput) -> float | None:
    """強い風の側の前に行きそうな馬のうち、弱い風の側もいるマスに入る割合(7.3)。"""
    n1, n0 = qi.counts()
    return float(n1[n0 > 0].sum() / n1.sum()) if n1.sum() else None


def venue_shares(qi: QInput) -> dict[str, float]:
    """両方の側がいるマスの、強い風の側の頭数(Q の重み)の場ごとの割合(7.1 の 7)。"""
    n1, n0 = qi.counts()
    ok = (n1 > 0) & (n0 > 0)
    tot = n1[ok].sum()
    out = Counter()
    for k, c in enumerate(qi.cells):
        if ok[k]:
            out[c[0]] += n1[k]
    return {v: round(float(n / tot), 4) for v, n in sorted(out.items())} if tot else {}


def q_stat(qi: QInput, resid: np.ndarray, n_boot: int = 10_000, seed: int = 0, chunk: int = 500) -> dict:
    """Q = Σ_マス 強い風の側の頭数 ×(強い側の残差の平均 − 弱い側の平均)÷ Σ 強い側の頭数(両方の側がいるマスだけ、pt)。
    区間は日のブロックを引き直す 95%。引き直しの回ごとに、その回の重みでマスの平均と重みを作り直す。"""
    r = resid[qi.idx].astype(float)
    nb, nc = qi.nd, qi.nc
    mats = {}
    for s in (0, 1):
        m = qi.side == s
        cnt, tot = np.zeros((nb, nc)), np.zeros((nb, nc))
        np.add.at(cnt, (qi.day[m], qi.cell[m]), 1.0)
        np.add.at(tot, (qi.day[m], qi.cell[m]), r[m])
        mats[s] = (cnt, tot)

    def est(wm: np.ndarray) -> np.ndarray:
        n1, s1 = wm @ mats[1][0], wm @ mats[1][1]
        n0, s0 = wm @ mats[0][0], wm @ mats[0][1]
        ok = (n1 > 0) & (n0 > 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            num = np.where(ok, s1 - n1 * s0 / n0, 0.0).sum(axis=1)
            den = np.where(ok, n1, 0.0).sum(axis=1)
            return num / den

    point = float(est(np.ones((1, nb)))[0]) if nb else float("nan")
    out = {"v": round(point * 100, 3) if math.isfinite(point) else None, "ci95": None,
           "n_strong": int((qi.side == 1).sum()), "n_weak": int((qi.side == 0).sum())}
    if nb and n_boot:
        boot = p322.Boot(qi.day, nb, n_boot=n_boot, seed=seed)
        e = np.concatenate([est(boot.W[i:i + chunk].astype(np.float64)) for i in range(0, n_boot, chunk)])
        e = e[np.isfinite(e)]
        if e.size:
            out["ci95"] = [round(float(np.quantile(e, 0.025)) * 100, 3), round(float(np.quantile(e, 0.975)) * 100, 3)]
    return out


# ---- 読み・替え ---------------------------------------------------------------------------------------------------
def read_one(v: float | None, ci, m1: float) -> str:
    """Q ごとの読み(7.1 の 3。phase322 の read と同じ境)。"""
    if v is None or ci is None:
        return UNDET
    lo, hi = ci
    if lo > 0 and v >= m1:
        return SIG[0]
    if hi < 0 and v <= -m1:
        return SIG[1]
    if -m1 <= lo and hi <= m1:
        return NONE_
    return UNDET


def overall(rh: str, rt: str, rc: str, gate_ok: dict[str, bool]) -> dict:
    """全体の読みと次の手(7.1 の 3 の決まり 1〜5 を上から順に)。gate_ok は Q_head・Q_tail ごとに、強い風の側の重みの
    50% 以上が門を通った場にあるか。"""
    if rc in SIG:
        return {"rule": 1, "read": "風の向きの効きと読めない", "next": "区間と並べて相談(札の相談には進まない)"}
    if rh in SIG and rh == rt:
        return {"rule": 2, "read": "風の向きの効きと読めない", "next": "区間と並べて相談(札の相談には進まない)"}
    if (rh in SIG or rt in SIG) and rc == NONE_:
        dirs = [n for n, r in (("向かい風", rh), ("追い風", rt)) if r in SIG]
        return {"rule": 3, "read": "・".join(f"{n}で前に行きそうな馬が{r}" for n, r in (("向かい風", rh), ("追い風", rt)) if r in SIG),
                "next": f"{'・'.join(dirs)}だけで、当日の風を使う札を相談する" + ("(2 本のうち 1 本と断る)" if len(dirs) == 1 else "")}
    if rh == NONE_ and rt == NONE_ and gate_ok.get("head") and gate_ok.get("tail"):
        return {"rule": 4, "read": NONE_, "next": "記録だけで閉じる"}
    if rh == NONE_ and rt == NONE_:
        why = "測れていない場が多い"
    elif rh in SIG or rt in SIG:
        why = "当て馬が判定できない"
    else:
        why = UNDET
    return {"rule": 5, "read": why, "next": "区間と並べて相談"}


def choose_cells(ret: dict) -> dict:
    """7.1 の 2: 場 × 年 × 回 で Q_head・Q_tail の残る割合がどちらも 50% 以上ならそのまま。どちらかが未満なら場 × 季節に
    1 回だけ替え、替えた後も未満なら止めて聞く(選べるのは進むかやめるかだけ)。"""
    ok = (lambda c: all(ret[c][k] is not None and ret[c][k] >= 0.5 for k in ("head", "tail")))
    if ok("kai"):
        return {"cell": "kai", "switched": False, "stop": None}
    if ok("season"):
        return {"cell": "season", "switched": True, "stop": None}
    return {"cell": "season", "switched": True, "stop": "替えた後も残る割合が 50% 未満(止めて聞く。進むかやめるかだけ)"}


def gate_share(qi: QInput, passed: set[str]) -> float | None:
    """両方の側がいるマスの強い風の側の頭数のうち、門を通った場の割合(7.1 の 3 の 4)。"""
    n1, n0 = qi.counts()
    ok = (n1 > 0) & (n0 > 0)
    tot = n1[ok].sum()
    if not tot:
        return None
    return float(sum(n1[k] for k, c in enumerate(qi.cells) if ok[k] and c[0] in passed) / tot)


def sim_resid(rows: list[dict], runners: dict, rng) -> np.ndarray:
    """市場の勝つ見込み(expw)で 1〜3 着を引き直した 3着内 − exp3(phase322 の sim_top3 と同じ引き方。実際の着順は使わない)。"""
    top = set()
    for rid, (hids, pw) in runners.items():
        gum = np.log(np.clip(pw, 1e-300, None)) + rng.gumbel(size=len(pw))
        top.update((rid, hids[j]) for j in np.argsort(-gum)[:3])
    return np.array([(1.0 if (x["race_id"], x["horse_id"]) in top else 0.0) - x["exp3"] for x in rows])


# ---- 守り・線・2 段目・run ----------------------------------------------------------------------------------------
def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def committed(*paths: Path) -> bool:
    """git にあって、作業ツリーに変更が無いか。"""
    names = [rel(p) for p in paths]
    return all(g.git("ls-files", "--", n).stdout.strip() for n in names) and not g.git("status", "--porcelain", "--", *names).stdout.strip()


def code_guard() -> tuple[str, dict[str, str]]:
    if not committed(THIS, *(ROOT / d for d in DEPS)):
        raise SystemExit("道具か部品にコミットしていない変更がある(または git に無い)")
    me = g.file_sha(THIS)
    return me, {rel(THIS): me, **{d: g.file_sha(ROOT / d) for d in DEPS}}


def w_use_guard() -> None:
    if not p322.ledger_has(W_USE_MARK, LEDGER.read_text(encoding="utf-8")):
        raise SystemExit(f"台帳 6 章に「{W_USE_MARK}」の行が無い")


def _write(path: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def set_lines(H: float, L: float, M1: float, H_gust: float) -> dict:
    """H・L・M1・H_gust を lines.json に(1 段目の後・2 段目の前だけ。7.1 の 7・7.3)。"""
    if not COUNTS1.exists():
        raise SystemExit("counts1.json が無い(線は 1 段目の後に決める)")
    if COUNTS2.exists():
        raise SystemExit("counts2.json がある(2 段目を見た後に線を選び直さない)")
    if not (H > L > 0 and M1 > 0 and H_gust > 0):
        raise SystemExit("H > L > 0・M1 > 0・H_gust > 0 でない")
    out = {"H": H, "L": L, "M1": M1, "H_gust": H_gust, "made_at": datetime.now(jf.JST).isoformat(timespec="seconds"),
           "counts1_sha256": g.file_sha(COUNTS1)}
    _write(LINES_FILE, out)
    return out


def main_rows(rows: list[dict], side: str = "front") -> list[dict]:
    """主の 3 本と副(場ごと以外)は、主の候補 7 場の行だけ。"""
    return [x for x in rows if x["side"] == side and x["venue"] in g.MAIN]


def run_counts2() -> dict:
    """2 段目(結果を読まない): 残る割合と季節への替え・場ごとの割合・幅の見込み。lines.json はコミット済みであること。"""
    w_use_guard()
    g.wind_guard()
    if not LINES_FILE.exists() or not committed(LINES_FILE):
        raise SystemExit("lines.json がコミット済みでない(2 段目は線をコミットしてから)")
    lines, lines_sha = json.loads(LINES_FILE.read_text(encoding="utf-8")), g.file_sha(LINES_FILE)
    rows, info, runners = build_frame(results=False)
    front = main_rows(rows)
    ret = {cell: {k: retention(QInput(front, k, lines, cell)) for k in KINDS} for cell in ("kai", "season")}
    choice = choose_cells(ret)
    qis = {k: QInput(front, k, lines, choice["cell"]) for k in KINDS}
    shares = {k: venue_shares(qis[k]) for k in KINDS}
    width = {k: [] for k in KINDS}
    for s in SIM_SEEDS:
        resid = sim_resid(front, runners, np.random.default_rng(s))
        for k in KINDS:
            width[k].append(q_stat(qis[k], resid, n_boot=N_BOOT_WIDTH, seed=SEED)["ci95"])
    wsum = {k: {"ci95": v, "mean_half_width_pt": round(float(np.mean([(c[1] - c[0]) / 2 for c in v if c])), 3) if any(v) else None}
            for k, v in width.items()}
    stops = [choice["stop"]] if choice["stop"] else []
    for k in ("head", "tail"):
        hw = wsum[k]["mean_half_width_pt"]
        if hw is None or hw > lines["M1"]:
            stops.append(f"Q_{k} の幅の見込み(半幅 {hw} pt)が M1 より広い(止めて聞く。進むかやめるかだけ)")
    out = {"made_at": datetime.now(jf.JST).isoformat(timespec="seconds"), "info": info, "lines_sha256": lines_sha,
           "lines": lines, "front_rows_main": len(front), "retention": ret, "cell": choice, "venue_shares": shares,
           "concentrated": {k: [v for v, s in shares[k].items() if s > 0.5] for k in KINDS}, "width": wsum, "stops": stops}
    _write(COUNTS2, out)
    return out


def q_set(rows: list[dict], resid: np.ndarray, lines: dict, cell: str, kinds=KINDS) -> dict:
    return {k: q_stat(QInput(rows, k, lines, cell), resid, N_BOOT, SEED) for k in kinds}


def run_main() -> dict:
    """1 回だけ(7.3 の守り)。印(.partial)は読み始める前に置く。"""
    if OUT.exists() or PARTIAL.exists():
        raise SystemExit("run.json か run.json.partial がある(1 回だけ)")
    me, code = code_guard()
    if len(g.use_rows(LEDGER.read_text(encoding="utf-8"), me[:12], START_MARK)) != 1:
        raise SystemExit(f"台帳 6 章に「**{START_MARK}」でこの道具の sha256 {me[:12]}… を含む行がちょうど 1 つでない")
    if not committed(LINES_FILE, COUNTS2):
        raise SystemExit("lines.json か counts2.json がコミット済みでない")
    lines, c2 = json.loads(LINES_FILE.read_text(encoding="utf-8")), json.loads(COUNTS2.read_text(encoding="utf-8"))
    if g.file_sha(LINES_FILE) != c2["lines_sha256"]:
        raise SystemExit("lines.json が counts2 を作った物と違う(2 段目を見た後に線を選び直さない)")
    gate_sha = g.file_sha(GATE_JSON)
    if not gate_sha.startswith(GATE_SHA12):
        raise SystemExit("gate.json が台帳の門の結果の行の物と違う")
    passed = {v for v, d in json.loads(GATE_JSON.read_text(encoding="utf-8"))["venues"].items() if d["passed"]}
    w_use_guard()
    wind_sha = g.wind_guard()
    _write(PARTIAL, {"started_at": datetime.now(jf.JST).isoformat(timespec="seconds"), "tool_sha256": me})
    rows, info, _runners = build_frame(results=True)
    if info["race_sha256"] != c2["info"]["race_sha256"] or info["rows"] != c2["info"]["rows"]:
        raise SystemExit("counts2 と件数・race_id の集合が違う")
    cell = c2["cell"]["cell"]
    front, back = main_rows(rows), main_rows(rows, "back")
    res = (lambda xs: np.array([x["top3"] - x["exp3"] for x in xs]))
    main = q_set(front, res(front), lines, cell)
    reads = {k: read_one(main[k]["v"], main[k]["ci95"], lines["M1"]) for k in KINDS}
    gate_ok = {k: (gs := gate_share(QInput(front, k, lines, cell), passed)) is not None and gs >= 0.5 for k in ("head", "tail")}
    sub = {"by_venue": {}, "by_surface": {}}
    for v in sorted(jf.STATIONS):
        fv = [x for x in rows if x["side"] == "front" and x["venue"] == v]
        sub["by_venue"][v] = q_set(fv, res(fv), lines, cell) if fv else None
    for sf in ("芝", "ダート"):
        fs = [x for x in front if x["surface"] == sf]
        sub["by_surface"][sf] = q_set(fs, res(fs), lines, cell, ("head", "tail"))
    sub["back_third"] = q_set(back, res(back), lines, cell, ("head", "tail"))
    sub["raw"] = q_set(front, res(front), lines, "raw", ("head", "tail"))
    sub["gust"] = q_set(front, res(front), lines, cell, ("head_gust",))
    fc = [x for x in front if x.get("corner4") is not None]
    sub["corner4"] = q_set(fc, np.array([x["corner4"] for x in fc]), lines, cell, ("head", "tail"))
    out = {"made_at": datetime.now(jf.JST).isoformat(timespec="seconds"), "git_head": g.git("rev-parse", "HEAD").stdout.strip(),
           "code_sha256": code, "lines_sha256": c2["lines_sha256"], "counts2_sha256": g.file_sha(COUNTS2),
           "gate_sha256": gate_sha, "wind_csv_sha256": wind_sha, "info": info, "cell": cell, "lines": lines,
           "main": main, "reads": reads, "gate_ok": gate_ok, "overall": overall(reads["head"], reads["tail"], reads["cross"], gate_ok),
           "sub": sub}
    _write(PARTIAL, out)
    PARTIAL.replace(OUT)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["counts1", "set-lines", "counts2", "run"])
    ap.add_argument("--H", type=float)
    ap.add_argument("--L", type=float)
    ap.add_argument("--M1", type=float)
    ap.add_argument("--H-gust", dest="H_gust", type=float)
    a = ap.parse_args(argv)
    if a.cmd == "counts1":
        out = run_counts1()
        print("1 段目:", rel(COUNTS1), "レース", out["info"]["races"], "前に行きそうな馬", out["front_rows"])
    elif a.cmd == "set-lines":
        print("線:", set_lines(a.H, a.L, a.M1, a.H_gust))
    elif a.cmd == "counts2":
        out = run_counts2()
        print("2 段目:", rel(COUNTS2), "マス", out["cell"], "止め", out["stops"])
    else:
        out = run_main()
        print("run:", rel(OUT), out["overall"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
