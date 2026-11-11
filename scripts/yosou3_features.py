"""phase268 予想3(人気との差のモデル)の材料。学ぶときと当日で同じ関数を使う(設計 reports/phase268_central_yosou3_design.md 1.2・1.4)。

- 純粋関数(DB を開かない): static_features(1 頭の市場以外の列)・market_block(その時点のオッズ → 市場の列)・
  assemble(1 レースの X。レースの平均との差と斤量の差は、市場の時点で生きている馬の中で取る)。
- 学ぶときの読み込み(読むだけ): load_learning。keiba_jv.db(2020-01〜2025-12)・keiba_jv_odds.db(発走 60/90/120 分前
  以前の中間オッズだけ。jvodds/db.as_of が SQL の段で時刻を絞る)・keiba_training.db(TARGET の表、h014.load_training)・
  セリ(TARGET の HS、phase214)・前走の相手のその後(site_race_level.compute を日ごとに)。
- 着順・タイム・通過順は過去走の材料として読む。答え(3着内)と払戻は results=True のときだけ作る(counts では作らない)。
- 使わない: 予想1・予想2・v3 の出力、騎手、当日の売れ方。2026-01〜09 の取り置き(読む上限 2025-12-31、holdout の行があれば止まる)。
"""
from __future__ import annotations

import math
import re
import sqlite3
import sys
import unicodedata
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h014_training_explore as h14  # noqa: E402  (phase233 の登録で固定。呼ぶだけ)
import phase214_sale_price as s14  # noqa: E402  (同上)
import site_race_level as srl  # noqa: E402  (phase255 の札。呼ぶだけ)
from keiba_ai.model_v2 import class_bucket  # noqa: E402  (凍結 main。呼ぶだけ)

JST = timezone(timedelta(hours=9))
JV_DB, TRAIN_DB = ROOT / "keiba_jv.db", ROOT / "keiba_training.db"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"

# ---- 期間(設計 1.3 案 a。ユーザーの決定 2026-11-11、研究方針 15.6) --------------------------------
HIST_FROM = "2020-01-01"               # 過去走の始め(2020〜2021 は過去走だけ)
FIT = ("2022-01-01", "2024-06-30")     # 木の本数を決めるときの当てはめ
VAL = ("2024-07-01", "2024-12-31")     # 木の本数を決める検証(学ぶ期間の最後の 6 か月)
LEARN = ("2022-01-01", "2024-12-31")   # 学ぶ期間(最後のモデルはここだけで当てはめる)
SELECT = ("2025-01-01", "2025-12-31")  # 選ぶ年(8 本からの選択と門だけ)
HI = "2025-12-31"                      # 読む日付の上限(越えたら止まる)

T_MAIN, T_ALT = 60, (90, 120)          # 発走の何分前以前のオッズか(門 4 は 90・120)
WINDOW = 60                            # どの時点も、その時点から 60 分前までの発表だけ使う(それより古ければ欠け)
MAX_AGE = T_MAIN + WINDOW              # = 120。発走の 120 分前より古い発表は使わない(学ぶときと当日で同じ)
MIN_RUNNERS = 5
NOT_STARTED = ("取消", "競走除外", "発走除外")
VALID_FINISH = (None, "降着", "再騎乗")  # この印の行だけ着順を使う(中止・失格は着外)
ALIVE_FLAGS = ("ok", "cap")
CLASS_RANK = {"debut": 0, "maiden": 0, "c1": 1, "c2": 2, "c3": 3, "open": 4}
HIST_DAYS, PREV_MAX_DAYS = 730, 365

# ---- 列(run の前に固定。設計 1.4) ---------------------------------------------------------------
MARKET = ("logq", "pop_rel", "n", "dirt")
RACE = ("dist", "cls_rank", "is_debut", "handicap")
HORSE = ("age", "female", "days", "starts730")
PREV = ("prev_fin", "prev_dnf", "prev_margin", "prev_pass", "w_diff_prev", "w_rel")
TRAIN = ("T1", "T2", "T3", "T4", "T5", "T6", "T8", "slope_cov", "wood_cov")
SALE = ("sale_logp", "sale_age", "sale_none", "foreign")
LEVEL = ("lv_s", "lv_k")
CLASS = ("runs_cls730", "cls_diff")
CENTER_CTX = ("prev_fin", "prev_margin", "prev_pass", "days")
CENTER_NEW = ("T1", "T2", "T4", "T8", "sale_logp", "lv_s", "runs_cls730")
BASE = MARKET + RACE + HORSE + PREV + TRAIN + SALE + LEVEL + CLASS
FEATURES = BASE + tuple("c_" + c for c in CENTER_CTX + CENTER_NEW)
NEW = TRAIN + SALE + LEVEL + CLASS + tuple("c_" + c for c in CENTER_NEW)   # 新しい材料(比べる相手「材料なし」は外す)
CONTEXT = tuple(f for f in FEATURES if f not in NEW)
NAN = float("nan")


# ---- 小さな部品(テストあり) ----------------------------------------------------------------------
def norm(s: str | None) -> str:
    return unicodedata.normalize("NFKC", s or "")


def race_class(conditions: str | None) -> tuple[int | None, int]:
    """(クラスの順位 0〜4、新馬戦か)。新馬・未勝利は 0(phase231 と同じ)、その他は None。"""
    b = class_bucket(conditions)
    return CLASS_RANK.get(b), int(b == "debut")


def is_handicap(conditions: str | None) -> int:
    """条件の文字に「ハンデ」(keiba.db・keiba_jv.db とも重量の種類の言葉が入る。site_handicap と同じ)。"""
    return int("ハンデ" in norm(conditions))


def parse_sex_age(s: str | None) -> tuple[float, float]:
    """「牡3」「牝4」「セ5」→ (年齢, 牝なら 1)。読めなければ NaN。"""
    t = norm(s)
    m = re.search(r"(\d+)", t)
    if not t:
        return NAN, NAN
    return (float(m.group(1)) if m else NAN), (1.0 if "牝" in t else 0.0)


def first_pass(passing: str | None) -> int | None:
    m = re.match(r"\s*(\d+)", norm(passing))
    return int(m.group(1)) if m else None


def iso_post(date: str, hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{date}T{hhmm}:00").replace(tzinfo=JST)


def _f(v) -> float:
    return NAN if v is None else float(v)


# ---- 馬の履歴 ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Run:
    date: str
    rid: str
    cls_rank: int | None
    fin: int | None          # 着順(中止・失格は None)
    dnf: bool                # 中止・失格
    margin: float | None     # 勝ち馬とのタイム差(秒、1600m あたり)
    pass_rel: float | None   # 最初の通過順 ÷ 出走頭数
    w: float | None          # 斤量


def build_history(rows) -> dict[str, list[Run]]:
    """出走の行 [(rid, date, conditions, dist, hid, num, fin, started, valid, time, passing, w)] → 馬 → [Run](日付順)。
    started = 出走した(取消・除外でない)、valid = 着順を使う。馬 1 頭は 1 日 1 走まで(先に並んだ行)。"""
    by_race: dict[str, list] = defaultdict(list)
    for r in rows:
        if r[7]:
            by_race[r[0]].append(r)
    runs: dict[str, list[Run]] = defaultdict(list)
    seen: set = set()
    for rid in sorted(by_race, key=lambda x: (by_race[x][0][1], x)):
        lst = by_race[rid]
        n = len(lst)
        wins = [x[9] for x in lst if x[8] and x[6] == 1 and x[9]]
        t_win = min(wins) if wins else None
        rank, _deb = race_class(lst[0][2])
        dist = lst[0][3]
        for (_rid, d, _c, _dist, hid, _num, fin, _st, valid, tm, passing, w) in lst:
            if not hid or (hid, d) in seen:
                continue
            seen.add((hid, d))
            ok = bool(valid and fin and int(fin) > 0)
            margin = ((float(tm) - t_win) * 1600.0 / float(dist)) if (ok and tm and t_win and dist) else None
            fp = first_pass(passing)
            runs[hid].append(Run(d, rid, rank, int(fin) if ok else None, not ok, margin,
                                 (fp / n) if (fp and n) else None, float(w) if w is not None else None))
    for lst in runs.values():
        lst.sort(key=lambda r: (r.date, r.rid))
    return dict(runs)


def prior_runs(hist: dict[str, list[Run]], hid: str | None, D: str) -> list[Run]:
    """D より前(同じ日は含めない)の走。"""
    lst = hist.get(hid or "") or []
    return lst[:bisect_left([r.date for r in lst], D)]


def history_features(prior: list[Run], D: str, cur_rank: int | None, cur_w: float | None) -> dict:
    d = _date.fromisoformat(D)
    lo = (d - timedelta(days=HIST_DAYS)).isoformat()
    recent = [r for r in prior if r.date >= lo]
    prev = prior[-1] if prior and (d - _date.fromisoformat(prior[-1].date)).days <= PREV_MAX_DAYS else None
    out = {"starts730": float(len(recent)),
           "runs_cls730": float(sum(1 for r in recent if r.cls_rank == cur_rank)) if cur_rank is not None else NAN,
           "days": NAN, "cls_diff": NAN, "prev_fin": NAN, "prev_dnf": NAN, "prev_margin": NAN, "prev_pass": NAN, "w_diff_prev": NAN}
    if prev is not None:
        out.update({"days": float((d - _date.fromisoformat(prev.date)).days),
                    "cls_diff": float(cur_rank - prev.cls_rank) if (cur_rank is not None and prev.cls_rank is not None) else NAN,
                    "prev_fin": _f(prev.fin), "prev_dnf": float(prev.dnf), "prev_margin": _f(prev.margin), "prev_pass": _f(prev.pass_rel),
                    "w_diff_prev": float(cur_w - prev.w) if (cur_w is not None and prev.w is not None) else NAN})
    return out


# ---- 調教・セリ・前走の相手のその後 ----------------------------------------------------------------------
def training_features(recs: list | None, D: _date) -> dict:
    """h014.features(D−1 まで)の T1〜T8 と、記録の無い期間の印(1 = 記録がありうる期間)。"""
    f = h14.features(recs or [], D)
    ce = f.get("center")
    out = {k: _f(f.get(k)) for k in ("T1", "T2", "T3", "T4", "T5", "T6", "T8")}
    out["slope_cov"] = float(h14.slope_ok(ce, D - timedelta(days=7), D - timedelta(days=1)))
    out["wood_cov"] = float(h14.wood_ok(ce, D - timedelta(days=14)))
    return out


def sale_features(sales: list | None, origin: str | None, D: str) -> dict:
    """D より前に終わったセリの最後の取引(phase214)。価格は log10(円)。"""
    s = s14.last_sale_before(sales or [], D)
    foreign = bool(s14.is_foreign(origin))
    if s is None:
        return {"sale_logp": NAN, "sale_age": NAN, "sale_none": float(not foreign), "foreign": float(foreign)}
    return {"sale_logp": math.log10(s.price) if s.price and s.price > 0 else NAN, "sale_age": float(s.age), "sale_none": 0.0,
            "foreign": float(foreign)}


def level_features(h: dict | None) -> dict:
    """site_race_level.horse_level の行 → (s, K)。守りが ok でなければ両方欠け。前走が無い馬は K = 0・s は欠け。"""
    if not h or h.get("guard") != "ok":
        return {"lv_s": NAN, "lv_k": NAN}
    return {"lv_s": _f(h.get("s")), "lv_k": float(h.get("K") or 0)}


def static_features(D: str, conditions: str | None, dist, horse: dict, prior: list[Run], recs, sales, origin, level) -> dict:
    """1 頭の市場以外の列(+ 今回の斤量 w)。horse = {"sex_age", "w"}。"""
    rank, debut = race_class(conditions)
    age, female = parse_sex_age(horse.get("sex_age"))
    w = horse.get("w")
    out = {"dist": _f(dist), "cls_rank": _f(rank), "is_debut": float(debut), "handicap": float(is_handicap(conditions)),
           "age": age, "female": female, "w": _f(w)}
    out.update(history_features(prior, D, rank, float(w) if w is not None else None))
    out.update(training_features(recs, _date.fromisoformat(D)))
    out.update(sale_features(sales, origin, D))
    out.update(level_features(level))
    return out


# ---- 市場 ------------------------------------------------------------------------------------------
def alive_from_asof(res, post: datetime, t_min: int, max_age: int | None = None) -> tuple[dict[int, float] | None, str | None, str]:
    """jvodds.db.as_of(conn, rid, 発走 − t_min 分) の戻り値 → (その時点で生きている馬の単勝, 発表時刻, 理由 ok / no_odds / stale)。
    max_age を渡さなければ t_min + WINDOW(60 分前の時点なら発走の 120 分前まで)。"""
    max_age = t_min + WINDOW if max_age is None else max_age
    if res is None:
        return None, None, "no_odds"
    at, horses = res
    t_at = datetime.fromisoformat(at)
    if t_at > post - timedelta(minutes=t_min):
        raise ValueError(f"判断の時点より後の発表: {at}")
    if t_at < post - timedelta(minutes=max_age):
        return None, at, "stale"
    alive = {int(n): float(h["win"]) for n, h in horses.items()
             if h.get("win_flag") in ALIVE_FLAGS and h.get("win") is not None and h["win"] > 0}
    return alive, at, "ok"


def market_block(alive: dict[int, float], dirt: int) -> dict[int, dict]:
    """生きている馬の単勝 → 馬番ごとの q・log q・人気・人気 ÷ 頭数・頭数・ダート。q は生きている馬で割る。"""
    nums = sorted(alive)
    inv = np.array([1.0 / alive[n] for n in nums], dtype=float)
    q = inv / inv.sum()
    rank = {n: i + 1 for i, n in enumerate(sorted(nums, key=lambda x: (alive[x], x)))}
    N = len(nums)
    return {n: {"q": float(q[i]), "logq": float(np.log(q[i])), "pop": rank[n], "pop_rel": rank[n] / N, "n": float(N), "dirt": float(dirt)}
            for i, n in enumerate(nums)}


def assemble(nums: list[int], static: dict[int, dict], market: dict[int, dict]) -> np.ndarray:
    """1 レースの X(nums の順、FEATURES の列)。斤量の差・レースの平均との差は nums の中で(欠けは除いて平均、全部欠けなら欠け)。"""
    rows = []
    for n in nums:
        r = {k: market[n][k] for k in MARKET}
        r.update({k: v for k, v in static[n].items() if k != "w"})
        rows.append(r)
    ws = np.array([static[n].get("w", NAN) for n in nums], dtype=float)
    wm = float(np.nanmean(ws)) if np.isfinite(ws).any() else NAN
    for r, w in zip(rows, ws):
        r["w_rel"] = float(w - wm) if np.isfinite(w) and np.isfinite(wm) else NAN
    for c in CENTER_CTX + CENTER_NEW:
        v = np.array([r[c] for r in rows], dtype=float)
        m = float(np.nanmean(v)) if np.isfinite(v).any() else NAN
        for r, x in zip(rows, v):
            r["c_" + c] = float(x - m) if np.isfinite(x) and np.isfinite(m) else NAN
    return np.array([[r[f] for f in FEATURES] for r in rows], dtype=float)


# ---- 学ぶときの読み込み(読むだけ) --------------------------------------------------------------------
@dataclass
class LRace:
    rid: str
    date: str
    post: datetime
    dist: int | None
    dirt: int
    conditions: str
    entries: dict = field(default_factory=dict)   # 馬番 → {hid, sex_age, w, started, valid, fin}
    snaps: dict = field(default_factory=dict)     # t_min → (生きている馬の単勝, 発表時刻, 理由)
    static: dict = field(default_factory=dict)    # 馬番 → static_features
    place_pay: dict = field(default_factory=dict)  # 馬番 → 複勝の払戻(円)。results=True のときだけ


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=30)


def check_lock() -> None:
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK})。取得中なので DB を開かない")


def in_period(d: str, period: tuple[str, str]) -> bool:
    return period[0] <= d <= period[1]


def _rows_jv(conn, lo: str, hi: str) -> tuple[dict, list]:
    """(レース, 出走の行)。平地だけ。holdout の行・hi より後の日付があれば止まる。"""
    races = {}
    for rid, d, cond, dist, surf, post, hold, canc in conn.execute(
            "SELECT r.race_id, r.date, r.conditions, r.distance_m, r.surface, j.post_time, j.holdout, j.cancelled FROM races r "
            "JOIN races_jv j ON j.race_id = r.race_id WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')", (lo, hi)):
        if hold:
            raise SystemExit(f"取り置きの印のあるレースを読もうとした: {rid} {d}")
        if d > HI:
            raise SystemExit(f"読む上限 {HI} を越えた: {d}")
        races[rid] = {"date": d, "conditions": cond or "", "dist": dist, "dirt": int(surf == "ダート"), "post": post, "cancelled": canc}
    rows = []
    for rid, num, hid, sa, w, fin, tm, passing, ab in conn.execute(
            "SELECT e.race_id, e.horse_number, e.horse_id, e.sex_age, e.weight_carried, e.finish_position, e.time, e.passing_order, j.abnormal "
            "FROM entries e JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number JOIN races r ON r.race_id = e.race_id "
            "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')", (lo, hi)):
        r = races.get(rid)
        if r is None or num is None:
            continue
        started = ab not in NOT_STARTED
        valid = ab in VALID_FINISH
        rows.append((rid, r["date"], r["conditions"], r["dist"], hid or None, int(num), fin, started, valid, tm, passing, w, sa, ab))
    return races, rows


def load_learning(periods: tuple[tuple[str, str], ...] = (LEARN, SELECT), results: bool = False,
                  points: tuple[int, ...] = (T_MAIN, *T_ALT), log=print) -> dict:
    """学ぶ期間と選ぶ年のレース(LRace)と、件数の材料。results=False は答え(3着内)と払戻を作らない。"""
    from jvodds import db as jdb
    from keiba_ai import sources

    lo = min(p[0] for p in periods)
    hi = max(p[1] for p in periods)
    if hi > HI:
        raise SystemExit(f"読む上限 {HI} を越えた期間: {hi}")
    if any(t < T_MAIN for t in points):
        raise ValueError("発走 60 分前より後のオッズは読まない(研究方針 15.6)")
    check_lock()
    ch = sources.central_db("research", until=hi)
    conn = ro(ch.path)
    try:
        races, rows = _rows_jv(conn, HIST_FROM, hi)
        origins = {str(h): o for h, o in conn.execute("SELECT horse_id, origin FROM horses_jv")}
        pay: dict = defaultdict(dict)
        if results:
            for rid, comb, yen in conn.execute(
                    "SELECT p.race_id, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id "
                    "WHERE r.date BETWEEN ? AND ? AND p.bet_type = '複勝'", (lo, hi)):
                if str(comb).strip().isdigit():
                    pay[rid][int(comb)] = pay[rid].get(int(comb), 0) + int(yen or 0)
    finally:
        conn.close()
    log(f"keiba_jv.db: レース {len(races)}・出走の行 {len(rows)}")
    hist = build_history([r[:12] for r in rows])
    # 学ぶ期間と選ぶ年のレース
    lr: dict[str, LRace] = {}
    why: dict = defaultdict(int)
    for rid, r in races.items():
        d = r["date"]
        if not any(in_period(d, p) for p in periods):
            continue
        if r["cancelled"]:
            why["cancelled"] += 1
            continue
        if not r["post"] or len(r["post"]) != 5:
            why["no_post"] += 1
            continue
        lr[rid] = LRace(rid, d, iso_post(d, r["post"]), r["dist"], r["dirt"], r["conditions"])
    for (rid, d, _c, _dist, hid, num, fin, started, valid, _tm, _p, w, sa, _ab) in rows:
        x = lr.get(rid)
        if x is None:
            continue
        x.entries[num] = {"hid": hid, "sex_age": sa, "w": w, "started": started, "valid": valid,
                          "fin": (int(fin) if (results and valid and fin and int(fin) > 0) else None)}
        if results and rid in pay:
            x.place_pay = pay[rid]
    # オッズ(発走 60・90・120 分前以前だけ。SQL の段で時刻を絞る)
    check_lock()
    jv = jdb.connect_ro()
    try:
        for i, x in enumerate(sorted(lr.values(), key=lambda z: (z.date, z.rid))):
            if i % 500 == 0:
                check_lock()
            for t in points:
                res = jdb.as_of(jv, x.rid, (x.post - timedelta(minutes=t)).isoformat(timespec="seconds"))
                x.snaps[t] = alive_from_asof(res, x.post, t)
    finally:
        jv.close()
    log("オッズ: 済み")
    # 前走の相手のその後 → セリ → 調教(TARGET の表、D−1 まで。いちばん大きいので最後に読み、static を作ったらすぐ捨てる)
    lv_cfg = srl.load_config()
    lv_rows = sorted(((r[0], r[1], r[4], r[5], r[6], r[13]) for r in rows), key=lambda t: t[1])
    lv_dates = [t[1] for t in lv_rows]
    by_day: dict = defaultdict(list)
    for x in lr.values():
        by_day[x.date].append(x)
    levels: dict = {}
    for D in sorted(by_day):
        lo_d = (_date.fromisoformat(D) - timedelta(days=int(lv_cfg["max_days"]))).isoformat()
        sl = lv_rows[bisect_left(lv_dates, lo_d):bisect_left(lv_dates, D)]
        cards = {e["hid"] for x in by_day[D] for e in x.entries.values() if e["hid"]}
        lv = srl.compute(D, {"jv": sl, "nk": []}, lv_cfg, cards=cards)
        levels[D] = lv
        if lv.get("day_guard"):
            why["level_day_guard"] += 1
    del lv_rows, lv_dates
    log("前走の相手のその後: 済み")
    sales_list, sale_meta = s14.load_hs()
    sales: dict = defaultdict(list)
    for s in sales_list:
        sales[s.hid].append(s)
    del sales_list
    train = h14.load_training(TRAIN_DB, last=hi)
    log(f"調教: 馬 {len(train)}")
    for x in lr.values():
        D = x.date
        lvh = levels[D]["horses"]
        for num, e in x.entries.items():
            hid = e["hid"]
            x.static[num] = static_features(D, x.conditions, x.dist, e, prior_runs(hist, hid, D), train.get(hid) if hid else None,
                                            sales.get(hid) if hid else None, origins.get(hid) if hid else None, lvh.get(hid) if hid else None)
    del train
    return {"races": sorted(lr.values(), key=lambda z: (z.date, z.rid)), "why": dict(why), "db": ch.record(),
            "sale_meta": {k: v for k, v in sale_meta.items() if not isinstance(v, (list, dict))} if isinstance(sale_meta, dict) else None,
            "level_config_sha": lv_cfg.get("_sha256"), "n_rows": len(rows)}


def race_arrays(x: LRace, t: int = T_MAIN) -> dict | None:
    """1 レースの行列。市場の時点で生きていて出走した馬だけ(後の取消は損失から外す)。5 頭未満・オッズの欠けは None。
    y・place は load_learning(results=True) のときだけ意味を持つ(results=False では全部 0)。"""
    alive, at, why = x.snaps.get(t, (None, None, "no_snap"))
    if alive is None or len(alive) < MIN_RUNNERS:
        return None
    mk = market_block(alive, x.dirt)
    nums = [n for n in sorted(alive) if n in x.entries and x.entries[n]["started"] and n in x.static]
    if len(nums) < MIN_RUNNERS:
        return None
    X = assemble(nums, x.static, mk)
    fin = [x.entries[n]["fin"] for n in nums]
    return {"rid": x.rid, "date": x.date, "nums": nums, "X": X, "logq": np.array([mk[n]["logq"] for n in nums]),
            "n_alive": len(alive), "dirt": x.dirt, "at": at,
            "y": np.array([1.0 if (f is not None and f <= 3) else 0.0 for f in fin]),
            "place": np.array([float(x.place_pay.get(n, 0)) for n in nums])}
