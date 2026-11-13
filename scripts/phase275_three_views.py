"""phase275 3 つの見方(安定・穴・適性)を組み合わせた指数の見込みを先に確かめる(設計 reports/phase275_three_views_design.md v1.3)。

  uv run python scripts/phase275_three_views.py counts             件数・重なり・見分けられる差・門 → reports/phase275_logs/counts.json
  uv run python scripts/phase275_three_views.py counts --time-only 1 回分の所要秒だけ(何も書かない)
  uv run python scripts/phase275_three_views.py run                1 回だけ(run.json があれば止まる・台帳 6 章に開始の行が無ければ止まる・
                                                                    コードと入力が counts の時と違えば止まる)→ reports/phase275_logs/run.json

- 部品(1.2): 市場 = 0B41 の発走 10 分前 → 3着内の見込み(phase268 の市場の型)、A = 予想2 の 3着内の確率(config/model_v2.json の係数のまま、
  phase264 の主の経路)、B = 予想3 の材料・型・設定で当てはめ直した「人気との差」(60 分前)、C0 = 条件だけの点、C1 = C0 + 血統 × 馬場。
- 塊(1.4): 外 2022・2023・2024。1 段目は暦年で当てはめ(市場・C は 2021 から、2024 は 12-31 まで)、評価と 2 段目の行は 2022-01-01〜2024-03-29。
  2 段目の行の点は「Y とその行の年の両方を外した」1 段目で付ける。
- counts は本物の結果で 1 段目(市場・B・C0)を当てはめるが、当たり具合(損失)は出さない。C1 は本物の結果で当てはめない(乱数の結果だけ)。
- 読む上限 2024-12-31(越えたら止まる)。どの DB にも書かない。書くのは reports/phase275_logs/ だけ。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import yosou3_features as yf  # noqa: E402  (phase268。呼ぶだけ)
import yosou3_model as ym  # noqa: E402  (同上)

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase275_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "run.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase275 run の開始の行"
MODEL_V2 = ROOT / "config" / "model_v2.json"
Y3_CONFIG = ROOT / "config" / "yosou3_model.json"
FREEZE = ROOT / "reports" / "model_freeze.json"
DEPS = ("scripts/phase275_three_views.py", "scripts/yosou3_features.py", "scripts/yosou3_model.py", "scripts/h014_training_explore.py",
        "scripts/phase214_sale_price.py", "scripts/site_race_level.py", "config/race_level.json", "src/keiba_ai/market_d.py",
        "src/keiba_ai/model_v2.py", "src/keiba_ai/model.py", "src/keiba_ai/probabilities.py", "scripts/jvodds/db.py",
        "scripts/db_window.py", "scripts/hist_recheck.py", "scripts/horse_aptitude.py", "scripts/nar_market_base.py",
        "config/model_v2.json", "config/yosou3_model.json")

# ---- 期間(設計 1.3・1.4。run の前に固定) -----------------------------------------------------------
HIST_FROM = "2020-01-01"                 # 過去走と血統の集計の始め
LOAD_HI = "2024-12-31"                   # 読む上限(2025-01-01 以降は開かない。R5・取り置き)
EVAL = ("2022-01-01", "2024-03-29")      # 評価の行・2 段目の行(予想2 の学び 2024-03-30〜 の前まで)
MKT_FROM = "2021-01-01"                  # 市場・C の 1 段目の当てはめの始め
B_FROM = "2022-01-01"                    # B の材料がそろうのは 2022 年から
A_WINDOW = ("2020-01-05", EVAL[1])       # 予想2 の読み込み(phase264 と同じ db_window。2020 は過去走と慣らし)
FIT_YEARS = ("2021", "2022", "2023", "2024")
B_YEARS = ("2022", "2023", "2024")
FOLDS = ("2022", "2023", "2024")

# ---- 部品の数(設計 1.2・1.4) --------------------------------------------------------------------
T_MKT, T_B = 10, yf.T_MAIN               # 市場は発走 10 分前以前、B は 60 分前以前(古さの窓はどちらも 60 分、phase268)
MIN_RUNNERS = yf.MIN_RUNNERS
SHRINK_OWN, SHRINK_PED = 3.0, 200.0
K_DEFAULT, K_MIN_H, K_MIN_G = 1000.0, 20, 20      # 血統 × 馬場の縮める強さ(phase44 の estimate_k と同じ)
WET_MARKET_FIT = ("2020-01-01", "2021-12-31")    # phase44 の市場の物差し(MARKET_FIT)
DEC_EDGES = (0.03, 0.05, 0.07, 0.10, 0.14, 0.20, 0.28, 0.38, 0.52)  # phase44 の期待3着内率の十分位
C_REG, STAGE2_REG = 1.0, 1.0             # sklearn の C(C の 1 段目・2 段目)
TIE = 1e-9
PARTS = ("A", "B", "C")                  # 「一番良い 1 つ」の同点の順
PART_COL = {"A": "A", "B": "B", "C": "C0"}
C0_COLS = ("own_going", "own_band", "own_track", "own_turn", "own_gate", "own_season", "log_runs", "ped_surface", "ped_band")
C1_COL = "ped_wet"
HEAVY = ("重", "不良")

# ---- 区間・見分けられる差・門(設計 1.4・1.6) ----------------------------------------------------------
N_BOOT, SEED = 2000, 0
N_NULL, N_PLANT = 200, 100
PLANT_Q, PLANT_PT = 0.10, 0.01
GATE_MIN = 0.5                           # (iii) の割合がこれ未満なら入れる・入れないの 2 本は run しない
OVERLAP_STOP = 0.9                       # 3 組とも順位相関の中央値がこれ以上なら run しない
SIM_KINDS = {"null": 0, "i": 1, "ii": 2, "iii": 3}
POP_BANDS = (("1-3", 1, 3), ("4-8", 4, 8), ("9-", 9, 99))
MODELS = {"M": (), "M+A": ("A",), "M+B": ("B",), "M+C0": ("C0",), "M+A+B+C0": ("A", "B", "C0"), "M+A+B+C1": ("A", "B", "C1")}
FULL, FULL_C1 = "M+A+B+C0", "M+A+B+C1"


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def deps_sha() -> dict:
    return {d: sha_file(ROOT / d) for d in DEPS}


def sha_arr(a) -> str:
    a = np.asarray(a)
    if a.dtype.kind == "f":
        a = np.round(a, 9)
    return hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()


def sha_lines(lines) -> str:
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


# ---- 守り(テスト 2) ----------------------------------------------------------------------------------
def check_hi(hi: str) -> None:
    """読む期間の終わりが上限を越えるなら、開く前に止まる。"""
    if hi > LOAD_HI:
        raise SystemExit(f"読む上限 {LOAD_HI} を越える期間を読もうとした: {hi}(2025-01-01 以降は開かない)")


def check_loaded(dates) -> None:
    m = max(dates, default=None)
    if m is not None and m > LOAD_HI:
        raise SystemExit(f"読む上限 {LOAD_HI} を越えた行がある: {m}")


def check_eval(dates) -> None:
    bad = [d for d in dates if not (EVAL[0] <= d <= EVAL[1])]
    if bad:
        raise SystemExit(f"評価の行に {EVAL[0]}〜{EVAL[1]} の外がある: {min(bad)}〜{max(bad)}(予想2 の学び 2024-03-30〜 と重なる)")


# ---- 小さな部品 ------------------------------------------------------------------------------------
def going3(cond: str | None) -> str | None:
    return "重不良" if cond in HEAVY else (cond if cond in ("良", "稍重") else None)


def dist_band(dist) -> int | None:
    if dist is None:
        return None
    d = int(dist)
    return 0 if d <= 1400 else 1 if d <= 1800 else 2 if d <= 2200 else 3


def turn_of(direction: str | None) -> str | None:
    """右・左だけ。直線(新潟 1000m)は回りの条件の外。"""
    return direction if direction in ("右", "左") else None


def gate_of(num: int | None, heads: int | None) -> str | None:
    """馬番 ÷ 頭数(登録頭数)が 1/3 以下 = 内、2/3 より上 = 外、間 = 中。"""
    if not num or not heads:
        return None
    return "内" if 3 * num <= heads else ("外" if 3 * num > 2 * heads else "中")


def season_of(month: int) -> str:
    return "夏" if month in (6, 7, 8) else ("冬" if month in (12, 1, 2) else "他")


def finish_score(fin: int | None, m: int) -> float | None:
    """着順の点 s =(頭数 − 着順)÷(頭数 − 1)。頭数は着順のある馬(中止・除外・取消・失格は数えない)。"""
    if fin is None or m < 2:
        return None
    return min(1.0, max(0.0, (m - fin) / (m - 1)))


def pid(x) -> str | None:
    s = str(x).strip() if x is not None else ""
    return s if s and set(s) != {"0"} else None


def logit(p) -> np.ndarray:
    return ym.logit(p)


# ---- C の列(テスト 1) -------------------------------------------------------------------------------
@dataclass(frozen=True)
class CRun:
    rid: str
    date: str
    num: int
    hid: str | None
    surface: str
    going: str | None
    band: int | None
    track: str | None
    turn: str | None
    gate: str | None
    season: str
    started: bool
    s: float | None   # 着順の点(数えない走は None)


def shrink_d(cond: list[float], base: list[float], k: float) -> float:
    """d = n ×(その条件の s の平均 − 全部の s の平均)÷(n + k)。"""
    n = len(cond)
    if n == 0 or not base:
        return 0.0
    return n * (sum(cond) / n - sum(base) / len(base)) / (n + k)


def own_columns(prior: list[CRun], cur: CRun) -> list[float]:
    """馬自身 6 列 + log(1 + 過去走の数)。馬場・距離帯・競馬場は同じ芝ダの中で比べる。prior は今回の日より前の走だけ。
    今回が直線なら回りの列は 0、過去走の直線は回りの条件には入らず、全部の平均には入る(設計 1.9 の 4)。"""
    same = [r for r in prior if r.surface == cur.surface]
    base_same = [r.s for r in same]
    base_all = [r.s for r in prior]
    out = []
    for attr in ("going", "band", "track"):
        v = getattr(cur, attr)
        out.append(0.0 if v is None else shrink_d([r.s for r in same if getattr(r, attr) == v], base_same, SHRINK_OWN))
    for attr in ("turn", "gate", "season"):
        v = getattr(cur, attr)
        out.append(0.0 if v is None else shrink_d([r.s for r in prior if getattr(r, attr) == v], base_all, SHRINK_OWN))
    out.append(math.log1p(len(prior)))
    return out


class PedAgg:
    """親ごとの産駒の s の合計(父・母父の役割は分けない。phase44 の SireStats と同じ鍵)。本人の分を引けるよう馬ごとにも持つ。"""

    def __init__(self):
        self.tot: dict = {}
        self.own: dict = {}

    def add(self, parent: str, surface: str, band, hid: str, s: float) -> None:
        for key in ((parent,), (parent, surface), (parent, surface, band)):
            n, t = self.tot.get(key, (0, 0.0))
            self.tot[key] = (n + 1, t + s)
            n, t = self.own.get(key + (hid,), (0, 0.0))
            self.own[key + (hid,)] = (n + 1, t + s)

    def snapshot(self) -> "PedAgg":
        c = PedAgg()
        c.tot, c.own = dict(self.tot), dict(self.own)
        return c

    def get(self, key: tuple, hid: str) -> tuple[int, float]:
        n, t = self.tot.get(key, (0, 0.0))
        no, to = self.own.get(key + (hid,), (0, 0.0))
        return n - no, t - to

    def columns(self, parent: str, surface: str, band, hid: str) -> tuple[float, float]:
        """(芝ダの d, 同じ芝ダの中の距離帯の d)。本人を除く、縮める数 200。"""
        na, sa = self.get((parent,), hid)
        ns, ss = self.get((parent, surface), hid)
        col_s = ns * (ss / ns - sa / na) / (ns + SHRINK_PED) if (ns > 0 and na > 0) else 0.0
        col_b = 0.0
        if band is not None:
            nb, sb = self.get((parent, surface, band), hid)
            col_b = nb * (sb / nb - ss / ns) / (nb + SHRINK_PED) if (nb > 0 and ns > 0) else 0.0
        return col_s, col_b


def ped_columns(agg: PedAgg, pp, r: CRun) -> list[float]:
    """父・母父の平均(片方だけならその値、両方分からなければ 0)。"""
    vals = [agg.columns(p, r.surface, r.band, r.hid) for p in (pp or ()) if p]
    if not vals:
        return [0.0, 0.0]
    return [float(np.mean([v[0] for v in vals])), float(np.mean([v[1] for v in vals]))]


def build_c(runs: list[CRun], parents: dict) -> dict:
    """(rid, 馬番) → C0 の 9 列。馬自身の列はその日より前の走だけ、血統の列はその行の年の前の年の終わりで固定した集計(本人を除く)。"""
    by_day: dict = defaultdict(list)
    for r in runs:
        by_day[r.date].append(r)
    hist: dict = defaultdict(list)
    ped, frozen, year = PedAgg(), None, None
    out = {}
    for d in sorted(by_day):
        if d[:4] != year:
            year, frozen = d[:4], ped.snapshot()
        day = by_day[d]
        for r in day:
            if r.started and r.hid:
                out[(r.rid, r.num)] = own_columns(hist[r.hid], r) + ped_columns(frozen, parents.get(r.hid), r)
        for r in day:
            if r.hid and r.s is not None:
                hist[r.hid].append(r)
                for p in parents.get(r.hid) or ():
                    if p:
                        ped.add(p, r.surface, r.band, r.hid, r.s)
    return out


# ---- 血統 × 馬場(C1 の 1 列。phase44 の定義と 9 章のユーザーの固定) ---------------------------------------
_G44 = {"良": 0, "稍重": 1, "重不良": 2}


class WetAgg:
    """(親, 芝ダ) → [n良, Σ良, n稍, Σ稍, n重, Σ重](phase44 の SireStats の馬場の部分)。本人の分を引けるよう馬ごとにも持つ。"""

    def __init__(self):
        self.tot: dict = {}
        self.own: dict = {}

    def add(self, parent: str, surface: str, hid: str, going: str, v: float) -> None:
        j = 2 * _G44[going]
        for d, key in ((self.tot, (parent, surface)), (self.own, (parent, surface, hid))):
            a = list(d.get(key, (0, 0.0, 0, 0.0, 0, 0.0)))
            a[j] += 1
            a[j + 1] += v
            d[key] = tuple(a)

    def snapshot(self) -> "WetAgg":
        c = WetAgg()
        c.tot, c.own = dict(self.tot), dict(self.own)
        return c

    def d(self, parent: str, surface: str, hid: str, k: float) -> float:
        """縮めた「重・不良 − 良」(本人を除く)。片方の件数が 0 なら 0。"""
        t = np.array(self.tot.get((parent, surface), (0, 0.0, 0, 0.0, 0, 0.0)), dtype=float)
        t -= np.array(self.own.get((parent, surface, hid), (0, 0.0, 0, 0.0, 0, 0.0)), dtype=float)
        ng, sg, _ns, _ss, nh, sh = t
        return float((sh / nh - sg / ng) * nh / (nh + k)) if (nh > 0 and ng > 0) else 0.0


def estimate_k(rides: list[tuple], end: str) -> dict:
    """phase44 の estimate_k の d の部分。rides: [(日付, 親, 芝ダ, 馬場, 値)]、end までで推定。τ² ≤ 0 なら 1,000。"""
    rides = [r[1:] for r in rides if r[0] <= end]
    by: dict = defaultdict(lambda: {"良": [], "稍重": [], "重不良": []})
    for p, s, g, v in rides:
        by[(p, s)][g].append(v)
    allv = np.array([r[3] for r in rides]) if rides else np.zeros(1)
    sigma2 = float(allv.var()) if len(allv) > 1 else 0.13
    ds, vs = [], []
    for v in by.values():
        h, g = v["重不良"], v["良"]
        if len(h) >= K_MIN_H and len(g) >= K_MIN_G:
            ds.append(np.mean(h) - np.mean(g))
            vs.append(sigma2 * (1 / len(h) + 1 / len(g)))
    if len(ds) < 5:
        return {"k": K_DEFAULT, "tau2": None, "groups": len(ds), "note": "群が少ない"}
    tau2 = float(np.var(ds) - np.mean(vs))
    return {"k": float(sigma2 / tau2) if tau2 > 0 else K_DEFAULT, "tau2": tau2, "groups": len(ds), "sigma2": sigma2,
            "note": None if tau2 > 0 else "本当のばらつきを確認できない(τ² ≤ 0)"}


def build_wet(rows: list[tuple], rides: list[tuple], parents: dict) -> tuple[dict, dict]:
    """rows: [(rid, 馬番, 日付, 馬, 芝ダ, 馬場3)]、rides: [(日付, 馬, 芝ダ, 馬場3, 値)]。
    → ((rid, 馬番) → 血統 × 馬場, 年 → k の推定)。集計と k はその行の年の前の年の終わりで固定。値は今回が重・不良のときだけ。"""
    ev: dict = defaultdict(lambda: ([], []))
    for r in rows:
        ev[r[2]][0].append(r)
    for r in rides:
        ev[r[0]][1].append(r)
    agg, frozen, year, ks = WetAgg(), None, None, {}
    k_rides: list = []
    out = {}
    for d in sorted(ev):
        if d[:4] != year:
            year, frozen = d[:4], agg.snapshot()
            ks[year] = estimate_k(k_rides, f"{int(year) - 1}-12-31")
        want, add = ev[d]
        for rid, num, _d, hid, sf, g in want:
            if g != "重不良":
                out[(rid, num)] = 0.0
                continue
            vals = [frozen.d(p, sf, hid, ks[year]["k"]) for p in (parents.get(hid) or ()) if p]
            out[(rid, num)] = float(np.mean(vals)) if vals else 0.0
        for _d, hid, sf, g, v in add:
            if g is None:
                continue
            for p in parents.get(hid) or ():
                if p:
                    agg.add(p, sf, hid, g, v)
                    k_rides.append((d, p, sf, g, v))
    return out, ks


def phase44_rides(jv: "JV") -> tuple[list[tuple], dict]:
    """phase44 の超過 e = 3着内 − 市場の期待3着内率(確定オッズ、horse_aptitude.market を 2020〜2021 で当てはめ)を、
    前の日までの(芝ダ × 馬場 × 期待の十分位)の平均で中心化した値。新馬・5 頭未満は除く(phase44 の build と同じ)。"""
    import horse_aptitude as ha  # 呼ぶだけ(phase31 の市場の物差し)

    races = []
    for rid, r in sorted(jv.races.items(), key=lambda kv: (kv[1]["date"], kv[0])):
        if "新馬" in (r["conds"] or "") or "新馬" in (r["name"] or ""):
            continue
        runners = [ha.Runner(e["hid"], num, e["fin"], None, None, None, e["odds"])
                   for num, e in sorted(jv.entries.get(rid, {}).items()) if e["odds"] and e["hid"]]
        ids = [x.horse_id for x in runners]
        if len(runners) < 5 or len(set(ids)) != len(ids):
            continue
        races.append(ha.RaceRec(rid, r["date"], r["track"], r["surface"], r["dist"], r["cond"], runners))
    mk = ha.market(races, fit_period=WET_MARKET_FIT)
    cen: dict = {}
    rides = []
    for d, group in groupby(races, key=lambda x: x.date):
        day = []
        for rr in group:
            g = going3(rr.condition) or "良"
            for x in rr.runners:
                e = (1.0 if x.top3 else 0.0) - x.exp3
                day.append((x.horse_id, rr.surface, g, e, int(np.searchsorted(DEC_EDGES, x.exp3))))
        for hid, sf, g, e, dc in day:
            n, s = cen.get((sf, g, dc), (0, 0.0))
            rides.append((d, hid, sf, g, e - (s / n if n else 0.0)))
        for _hid, sf, g, e, dc in day:
            n, s = cen.get((sf, g, dc), (0, 0.0))
            cen[(sf, g, dc)] = (n + 1, s + e)
    return rides, {"races": len(races), "market_fit": list(WET_MARKET_FIT),
                   "market": {k: (list(v) if isinstance(v, tuple) else v) for k, v in mk.items()}}


# ---- 読み込み(読むだけ) ---------------------------------------------------------------------------------
@dataclass
class JV:
    races: dict
    entries: dict
    parents: dict
    place_pay: dict
    db: dict


def load_jv(hi: str = LOAD_HI, payouts: bool = False) -> JV:
    """keiba_jv.db の中央の平地 2020-01〜hi(レース・出走・馬のマスタの父・母父)。payouts は run だけ(評価の期間の複勝の払戻)。"""
    from keiba_ai import sources

    check_hi(hi)
    yf.check_lock()
    ch = sources.central_db("research", until=hi)
    conn = yf.ro(ch.path)
    try:
        races = {}
        for (rid, d, tc, rn, surf, dist, direc, cond, heads, conds, name, post, canc, hold) in conn.execute(
                "SELECT r.race_id, r.date, r.track_code, r.race_number, r.surface, r.distance_m, r.direction, r.track_condition, "
                "r.head_count, r.conditions, r.race_name, j.post_time, j.cancelled, j.holdout FROM races r "
                "JOIN races_jv j ON j.race_id = r.race_id WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')", (HIST_FROM, hi)):
            if hold:
                raise SystemExit(f"取り置きの印のあるレースを読もうとした: {rid} {d}")
            races[rid] = {"date": d, "track": tc or rid[4:6], "rnum": int(rn) if rn is not None else int(rid[10:12]), "surface": surf,
                          "dist": dist, "dir": direc, "cond": cond, "heads": heads, "conds": conds, "name": name, "post": post,
                          "cancelled": canc, "dirt": int(surf == "ダート")}
        check_loaded([r["date"] for r in races.values()])
        entries: dict = defaultdict(dict)
        for rid, num, hid, fin, ab, odds in conn.execute(
                "SELECT e.race_id, e.horse_number, e.horse_id, e.finish_position, j.abnormal, e.win_odds FROM entries e "
                "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number JOIN races r ON r.race_id = e.race_id "
                "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')", (HIST_FROM, hi)):
            if rid not in races or num is None:
                continue
            valid = ab in yf.VALID_FINISH and fin is not None and int(fin) > 0
            entries[rid][int(num)] = {"hid": str(hid) if hid else None, "fin": int(fin) if valid else None,
                                      "started": ab not in yf.NOT_STARTED, "odds": float(odds) if odds and odds > 0 else None}
        parents = {str(h): (pid(s), pid(dd)) for h, s, dd in conn.execute("SELECT horse_id, sire_id, damsire_id FROM horses_jv")}
        pay: dict = defaultdict(dict)
        if payouts:
            for rid, comb, yen in conn.execute(
                    "SELECT p.race_id, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id "
                    "WHERE r.date BETWEEN ? AND ? AND p.bet_type = '複勝'", EVAL):
                if str(comb).strip().isdigit():
                    pay[rid][int(comb)] = pay[rid].get(int(comb), 0) + int(yen or 0)
    finally:
        conn.close()
    return JV(races, dict(entries), parents, dict(pay), ch.record())


def c_runs(jv: JV) -> list[CRun]:
    out = []
    for rid, r in jv.races.items():
        ents = jv.entries.get(rid, {})
        m = sum(1 for e in ents.values() if e["fin"] is not None)
        for num, e in ents.items():
            out.append(CRun(rid, r["date"], num, e["hid"], r["surface"], going3(r["cond"]), dist_band(r["dist"]), r["track"],
                            turn_of(r["dir"]), gate_of(num, r["heads"]), season_of(int(r["date"][5:7])), e["started"],
                            finish_score(e["fin"], m)))
    return out


MKT_WHY = {"cancelled": "中止", "no_post": "発走時刻なし", "no_odds": "10分前のオッズなし", "stale": "10分前のオッズが古い(60分の窓の外)",
           "few": "頭数が足りない(5頭未満)"}


def load_market(jv: JV) -> tuple[list[dict], Counter, dict]:
    """0B41 の発走 10 分前以前で最新の中間オッズ(60 分の窓)。jvodds/db.as_of だけで、全行は走査しない。
    → (行, 理由ごとのレース数(2021〜2024), 評価の期間の落とした理由ごとのレース数・頭数)。"""
    from jvodds import db as jdb

    why: Counter = Counter()
    drop = {"races": Counter(), "horses": Counter()}
    out = []

    def dropped(rid: str, r: dict, w: str) -> None:
        why[w] += 1
        if EVAL[0] <= r["date"] <= EVAL[1]:
            drop["races"][MKT_WHY[w]] += 1
            drop["horses"][MKT_WHY[w]] += sum(1 for e in jv.entries.get(rid, {}).values() if e["started"])
    yf.check_lock()
    conn = jdb.connect_ro()
    try:
        todo = sorted(((k, v) for k, v in jv.races.items() if v["date"] >= MKT_FROM), key=lambda kv: (kv[1]["date"], kv[0]))
        for i, (rid, r) in enumerate(todo):
            if i % 500 == 0:
                yf.check_lock()
            if r["cancelled"]:
                dropped(rid, r, "cancelled")
                continue
            if not r["post"] or len(r["post"]) != 5:
                dropped(rid, r, "no_post")
                continue
            post = yf.iso_post(r["date"], r["post"])
            res = jdb.as_of(conn, rid, (post - timedelta(minutes=T_MKT)).isoformat(timespec="seconds"))
            alive, _at, w = yf.alive_from_asof(res, post, T_MKT)
            if alive is None:
                dropped(rid, r, w)
                continue
            ents = jv.entries.get(rid, {})
            nums = [n for n in sorted(alive) if n in ents and ents[n]["started"]]
            if len(alive) < MIN_RUNNERS or len(nums) < MIN_RUNNERS:
                dropped(rid, r, "few")
                continue
            mk = yf.market_block(alive, r["dirt"])
            fin = [ents[n]["fin"] for n in nums]
            out.append({"rid": rid, "date": r["date"], "nums": nums, "logq": np.array([mk[n]["logq"] for n in nums]),
                        "n_alive": len(alive), "dirt": r["dirt"], "odds": np.array([alive[n] for n in nums]),
                        "y": np.array([1.0 if (f is not None and f <= 3) else 0.0 for f in fin]),
                        "win": np.array([1.0 if f == 1 else 0.0 for f in fin]),
                        "heavy": going3(r["cond"]) == "重不良", "track": r["track"], "rnum": r["rnum"],
                        "hids": [ents[n]["hid"] for n in nums]})
            why["ok"] += 1
    finally:
        conn.close()
    return out, why, {k: dict(v) for k, v in drop.items()}


def b_params() -> dict:
    """予想3 の型の設定(config/yosou3_model.json。読むだけ): 格子の名前 → 葉の数・葉の最小、本数 = 木の数、ν・l2。"""
    cfg = json.loads(Y3_CONFIG.read_text(encoding="utf-8"))
    name = cfg["best"]["name"]
    if not name.startswith("grid") or list(cfg["features"]) != list(yf.FEATURES) or abs(float(cfg["nu"]) - ym.NU) > 1e-12:
        raise SystemExit("config/yosou3_model.json の形が予想3 の道具と合わない")
    return {"name": name, "params": dict(ym.GRID[int(name[4:]) - 1]), "rounds": len(cfg["trees"]), "nu": float(cfg["nu"]), "l2": ym.L2}


def load_b() -> tuple[list[dict], dict]:
    """予想3 の材料(yosou3_features.load_learning、2022-01〜2024-12、60 分前)。"""
    data = yf.load_learning(periods=((B_FROM, LOAD_HI),), results=True, points=(T_B,), log=log)
    check_loaded([x.date for x in data["races"]])
    arrs = [a for a in (yf.race_arrays(x, T_B) for x in data["races"]) if a is not None]
    info = {"why": data["why"], "races_loaded": len(data["races"]), "races_arrays": len(arrs), "db": data["db"],
            "level_config_sha": data["level_config_sha"], "n_rows": data["n_rows"]}
    return arrs, info


def load_a() -> tuple[dict, dict]:
    """予想2 の 3着内の確率(phase264 の主の経路: db_window → model_v2.build_dataset → 凍結の係数・τ・λ)。
    鍵 = (日付, 場, R, 馬番) → (確率, race_id, 馬)。評価の期間の行だけ。"""
    import db_window as dw
    from keiba_ai import model_v2 as m2
    from keiba_ai.model import HorseRaceAdvisor
    from keiba_ai.probabilities import (ProbabilityCheckError, apply_temperature, compute_finish_probabilities,
                                        validate_finish_probabilities)

    check_hi(A_WINDOW[1])
    frozen = json.loads(FREEZE.read_text(encoding="utf-8"))
    want = json.dumps(frozen, ensure_ascii=False)
    got = sha_file(MODEL_V2)
    if got not in want:
        raise SystemExit("config/model_v2.json の sha256 が reports/model_freeze.json に無い。止める")
    art = m2.load_artifact(MODEL_V2)
    model = m2.model_from_artifact(art)
    cols = [m2.FEATURE_NAMES.index(n) for n in model.feature_names]
    cal = art.calibration
    tau, lam2, lam3 = cal.get("tau", 1.0), cal.get("lam2", 1.0), cal.get("lam3", 1.0)
    conn = dw.load_window(*A_WINDOW)
    try:
        window = dw.describe(conn, *A_WINDOW)
        meta = {rid: (d, tc or rid[4:6], int(rn) if rn is not None else int(rid[10:12]))
                for rid, d, tc, rn in conn.execute("SELECT race_id, date, track_code, race_number FROM races")}
        rows = m2.build_dataset(conn, HorseRaceAdvisor().score)
    finally:
        conn.close()
    out, info = {}, Counter()
    for r in rows:
        if not (EVAL[0] <= r.date <= EVAL[1]):
            continue
        raw = dict(zip(r.keys, model.win_probabilities(r.X[:, cols]).tolist()))
        fp = compute_finish_probabilities(apply_temperature(raw, tau), lam2, lam3)
        try:
            validate_finish_probabilities(fp)
        except ProbabilityCheckError:
            info["invalid_prob_races"] += 1
            continue
        if fp.top3 is None:
            info["no_top3_races"] += 1
            continue
        info["races"] += 1
        d, tc, rn = meta[r.race_id]
        for k in r.keys:
            out[(d, tc, rn, int(r.horse_numbers[k]))] = (float(fp.top3[k]), r.race_id, str(k))
            info["horses"] += 1
    return out, {"window": window, "model_v2_sha256": got, "train_period": list(art.train_period), "tau": tau, "lam2": lam2,
                 "lam3": lam3, **dict(info)}


# ---- 行の束 ------------------------------------------------------------------------------------------
def pool_stack(races: list[dict], c0: dict, wet: dict) -> dict:
    """市場・C の 1 段目の行(10 分前の行、2021〜2024)。X = C0 の 9 列 + 血統 × 馬場。"""
    for x in races:
        x["X"] = np.array([c0[(x["rid"], n)] + [wet[(x["rid"], n)]] for n in x["nums"]], dtype=float)
        x["place"] = np.zeros(len(x["nums"]))
    st = ym.stack(races)
    n = st["n"]
    st.update({"year": np.repeat(np.array([x["date"][:4] for x in races]), n),
               "date_row": np.repeat(np.array([x["date"] for x in races]), n),
               "num": np.concatenate([x["nums"] for x in races]).astype(int), "odds": np.concatenate([x["odds"] for x in races]),
               "win": np.concatenate([x["win"] for x in races]), "heavy": np.repeat(np.array([x["heavy"] for x in races]), n),
               "track": [x["track"] for x in races], "rnum": [x["rnum"] for x in races],
               "hid": [h for x in races for h in x["hids"]]})
    return st


def b_stack(arrs: list[dict]) -> dict:
    st = ym.stack(arrs)
    st["year"] = np.repeat(np.array([a["date"][:4] for a in arrs]), st["n"])
    st["num"] = np.concatenate([a["nums"] for a in arrs]).astype(int)
    return st


def sub_stack(st: dict, mask: np.ndarray, y: np.ndarray) -> dict:
    """行の部分(レースごと丸ごと)。gid を詰め直す。"""
    races = np.unique(st["gid"][mask])
    if not np.array_equal(np.isin(st["gid"], races), mask):
        raise ValueError("部分の行がレースの途中で切れている")
    return {"X": st["X"][mask], "y": y[mask], "logq": st["logq"][mask], "gid": np.searchsorted(races, st["gid"][mask]),
            "totals": st["totals"][races], "n_alive": st["n_alive"][races], "dirt": st["dirt"][races]}


def assemble(P: dict, BP: dict, a_map: dict, parents: dict) -> tuple[dict, dict]:
    """評価の行(2022-01-01〜2024-03-29)。全馬に市場・A・B・C がそろうレースだけ(そろわない馬がいればレースごと落とす)。"""
    bidx = {(BP["rids"][g], int(n)): i for i, (g, n) in enumerate(zip(BP["gid"], BP["num"]))}
    starts = np.r_[0, np.cumsum(P["n"])[:-1]]
    keep, why, why_h, horse = [], Counter(), Counter(), Counter()
    for g, (rid, d) in enumerate(zip(P["rids"], P["dates"])):
        if not (EVAL[0] <= d <= EVAL[1]):
            continue
        rows = np.arange(starts[g], starts[g] + P["n"][g])
        has_a = [(d, P["track"][g], P["rnum"][g], int(P["num"][i])) in a_map for i in rows]
        has_b = [(rid, int(P["num"][i])) in bidx for i in rows]
        horse["candidates"] += len(rows)
        horse["with_a"] += sum(has_a)
        horse["with_b"] += sum(has_b)
        horse["with_all"] += sum(a and b for a, b in zip(has_a, has_b))
        w = "予想2なし" if not all(has_a) else ("60分前の行なし(予想3の材料)" if not all(has_b) else None)
        if w:
            why[w] += 1
            why_h[w] += len(rows)
        else:
            keep.append(rows)
    rows = np.concatenate(keep)
    dates = P["date_row"][rows]
    check_eval(sorted(set(dates)))
    gid_p = P["gid"][rows]
    _, gid = np.unique(gid_p, return_inverse=True)
    E = {"pidx": rows, "bidx": np.array([bidx[(P["rids"][P["gid"][i]], int(P["num"][i]))] for i in rows]),
         "a": np.array([a_map[(P["date_row"][i], P["track"][P["gid"][i]], P["rnum"][P["gid"][i]], int(P["num"][i]))][0] for i in rows]),
         "fold": P["year"][rows], "gid": gid, "date_row": dates, "rids": [P["rids"][g] for g in np.unique(gid_p)],
         "race_dates": [P["dates"][g] for g in np.unique(gid_p)], "heavy": P["heavy"][rows],
         "sire": np.array([(parents.get(P["hid"][i]) or (None, None))[0] or f"?{P['hid'][i]}" for i in rows]),
         "num": P["num"][rows], "logq": P["logq"][rows], "odds": P["odds"][rows]}
    E["race_fold"] = np.array([d[:4] for d in E["race_dates"]])
    return E, {"races_dropped": dict(why), "horses_dropped": dict(why_h), "horses": dict(horse)}


# ---- 塊の計画(テスト 3) ----------------------------------------------------------------------------------
def fold_plan(fit_years: tuple[str, ...], folds: tuple[str, ...] = FOLDS) -> dict:
    """外の塊 Y ごとに: score = Y の点を付ける 1 段目の年、rows = 2 段目の当てはめの行の塊、row_fit[Z] = 塊 Z の行に点を付ける 1 段目の年。"""
    plan = {}
    for Y in folds:
        rows = tuple(Z for Z in folds if Z != Y)
        plan[Y] = {"score": tuple(y for y in fit_years if y != Y), "rows": rows,
                   "row_fit": {Z: tuple(y for y in fit_years if y not in (Y, Z)) for Z in rows}}
    return plan


def stage1_scores(fit_fn, score_fn, pool_year: np.ndarray, e2p: np.ndarray, e_fold: np.ndarray, fit_years: tuple[str, ...]) -> dict:
    """1 段目の点。outer = 塊 Y の行の点(Y を外して当てはめ)、inner[Y] = 2 段目の当てはめの行(塊 Z ≠ Y)の点(Y と Z を外して当てはめ)。
    fit_fn(行の印) → 当てはめ、score_fn(当てはめ) → 1 段目の行全部の点。同じ年の組の当てはめは 1 回だけ(結果は同じ)。"""
    plan = fold_plan(fit_years)
    cache: dict = {}

    def scored(ys: tuple) -> np.ndarray:
        if ys not in cache:
            cache[ys] = score_fn(fit_fn(np.isin(pool_year, ys)))
        return cache[ys]

    N = len(e2p)
    outer = np.full(N, np.nan)
    inner = {Y: np.full(N, np.nan) for Y in FOLDS}
    for Y in FOLDS:
        m = e_fold == Y
        outer[m] = scored(plan[Y]["score"])[e2p[m]]
        for Z, ys in plan[Y]["row_fit"].items():
            mz = e_fold == Z
            inner[Y][mz] = scored(ys)[e2p[mz]]
    return {"outer": outer, "inner": inner, "fits": len(cache)}


def fixed_scores(v: np.ndarray) -> dict:
    """当てはめの無い部品(A)。"""
    return {"outer": v, "inner": {Y: v for Y in FOLDS}, "fits": 0}


# ---- 1 段目の部品 -----------------------------------------------------------------------------------------
def fit_mkt(P: dict, mask: np.ndarray, y: np.ndarray):
    from keiba_ai import market_d as md

    sub = sub_stack(P, mask, y)
    knots = md.knots_of([sub["logq"]])
    return knots, ym.fit_market(ym.market_design(sub, knots), sub["y"])


def score_mkt(P: dict, fit) -> np.ndarray:
    """市場の見込みのロジット(レースの中で合計 3 にずらした後)。"""
    knots, m = fit
    return ym.base_logit(P, knots, m)


def fit_c(P: dict, mask: np.ndarray, y: np.ndarray, ncol: int):
    """C の点: 列だけの 3着内のロジスティック(列は当てはめの行で標準化、C = 1.0)。"""
    from sklearn.linear_model import LogisticRegression

    X = P["X"][mask, :ncol]
    mu, sd = X.mean(axis=0), X.std(axis=0)
    sd[sd == 0] = 1.0
    lr = LogisticRegression(C=C_REG, max_iter=2000)
    lr.fit((X - mu) / sd, y[mask].astype(int))
    return mu, sd, lr.coef_.ravel().copy(), float(lr.intercept_[0])


def score_c(P: dict, fit, ncol: int) -> np.ndarray:
    mu, sd, coef, b = fit
    return ((P["X"][:, :ncol] - mu) / sd) @ coef + b


def fit_b(BP: dict, mask: np.ndarray, bpar: dict):
    """予想3 の型: 60 分前の市場の見込み + 木 rounds 本(葉の数・葉の最小・ν・l2 は config のまま、本数で止める)。"""
    from keiba_ai import market_d as md

    sub = sub_stack(BP, mask, BP["y"])
    knots = md.knots_of([sub["logq"]])
    mk = ym.fit_market(ym.market_design(sub, knots), sub["y"])
    s0 = ym.base_logit(sub, knots, mk)
    trees, _ = ym.fit_trees(sub["X"], sub["y"], s0, bpar["params"], bpar["rounds"], nu=bpar["nu"])
    return knots, mk, trees


def score_b(BP: dict, fit, bpar: dict) -> np.ndarray:
    """人気との差 = 予想3 の見込みのロジット − 60 分前の人気からのロジット(どちらも合計 3 にそろえた後)。"""
    knots, mk, trees = fit
    s0 = ym.base_logit(BP, knots, mk)
    s = ym.race_shift(s0 + ym.tree_sum(trees, BP["X"], bpar["nu"]), BP["gid"], BP["totals"])
    return s - s0


def stage1_all(P: dict, BP: dict, E: dict, y_pool: np.ndarray, bpar: dict, comps: tuple[str, ...], base: dict | None = None) -> dict:
    """部品の 1 段目の点(評価の行)。base に既にある部品はそのまま使う。"""
    S = dict(base or {})
    for c in comps:
        t = time.time()
        if c == "mkt":
            S[c] = stage1_scores(lambda m: fit_mkt(P, m, y_pool), lambda f: score_mkt(P, f), P["year"], E["pidx"], E["fold"], FIT_YEARS)
        elif c == "C0":
            S[c] = stage1_scores(lambda m: fit_c(P, m, y_pool, len(C0_COLS)), lambda f: score_c(P, f, len(C0_COLS)),
                                 P["year"], E["pidx"], E["fold"], FIT_YEARS)
        elif c == "C1":
            S[c] = stage1_scores(lambda m: fit_c(P, m, y_pool, len(C0_COLS) + 1), lambda f: score_c(P, f, len(C0_COLS) + 1),
                                 P["year"], E["pidx"], E["fold"], FIT_YEARS)
        elif c == "B":
            S[c] = stage1_scores(lambda m: fit_b(BP, m, bpar), lambda f: score_b(BP, f, bpar), BP["year"], E["bidx"], E["fold"], B_YEARS)
        elif c == "A":
            S[c] = fixed_scores(logit(E["a"]))
        S[c]["sec"] = round(time.time() - t, 1)
    return S


# ---- 2 段目(テスト 4) ------------------------------------------------------------------------------------
def center(v: np.ndarray, g: np.ndarray) -> np.ndarray:
    _, inv = np.unique(g, return_inverse=True)
    return v - (np.bincount(inv, weights=v) / np.bincount(inv))[inv]


def design2(S: dict, parts: tuple, rows: np.ndarray, side: str, Y: str, gid: np.ndarray) -> np.ndarray:
    """2 段目の列 = 市場のロジット + 足す部品(A = 予想2 のロジット − 市場のロジット、B = 人気との差、C = C の点 − レースの中の平均)。
    side = "eval"(塊 Y の行、外の点)/ "train"(2 段目の当てはめの行、内の点)。"""
    def get(c: str) -> np.ndarray:
        return (S[c]["outer"] if side == "eval" else S[c]["inner"][Y])[rows]

    mkt = get("mkt")
    cols = [mkt]
    for p in parts:
        if p == "A":
            cols.append(get("A") - mkt)
        elif p == "B":
            cols.append(get("B"))
        else:
            cols.append(center(get(p), gid[rows]))
    X = np.column_stack(cols)
    if not np.isfinite(X).all():
        raise ValueError(f"2 段目の列に欠けがある({side} {Y} {parts})")
    return X


def fit2(X: np.ndarray, y: np.ndarray):
    """3着内のロジスティック(切片あり、列は当てはめの行で標準化、sklearn の C = 1.0)。"""
    from sklearn.linear_model import LogisticRegression

    mu, sd = X.mean(axis=0), X.std(axis=0)
    sd[sd == 0] = 1.0
    lr = LogisticRegression(C=STAGE2_REG, max_iter=1000)
    lr.fit((X - mu) / sd, y.astype(int))
    return mu, sd, lr


def prob2(fit, X: np.ndarray) -> np.ndarray:
    mu, sd, lr = fit
    return lr.predict_proba((X - mu) / sd)[:, 1]


def choose_best(train_ll: dict) -> str:
    """当てはめの行の「市場 + 1 つ」の対数損失が最小の部品。差 1e-9 未満の同点は A → B → C の順。"""
    best = None
    for p in PARTS:
        if best is None or train_ll[p] < train_ll[best] - TIE:
            best = p
    return best


def select_best(S: dict, E: dict, y: np.ndarray, Y: str) -> tuple[str, dict, dict]:
    """外の塊 Y の「一番良い 1 つ」。見るのは 2 段目の当てはめの行(Y 以外)だけ。→ (部品, 当てはめの行の損失, 当てはめ)。"""
    tr = np.flatnonzero(E["fold"] != Y)
    lls, fits = {}, {}
    for p in PARTS:
        X = design2(S, (PART_COL[p],), tr, "train", Y, E["gid"])
        fits[p] = fit2(X, y[tr])
        lls[p] = float(ym.binary_ll(prob2(fits[p], X), y[tr]).mean())
    return choose_best(lls), lls, fits


def stage2(S: dict, E: dict, y: np.ndarray, models: tuple[str, ...], best: bool) -> dict:
    """外の塊ごとに 2 段目を当てはめ、塊 Y の行の 1 頭ごとの対数損失を並べる。best = True なら「市場 + 一番良い 1 つ」も。"""
    N = len(y)
    ll = {m: np.full(N, np.nan) for m in models}
    out = {"best": {}}
    if best:
        ll["best1"] = np.full(N, np.nan)
    for Y in FOLDS:
        tr, ev = np.flatnonzero(E["fold"] != Y), np.flatnonzero(E["fold"] == Y)
        for m in models:
            f = fit2(design2(S, MODELS[m], tr, "train", Y, E["gid"]), y[tr])
            ll[m][ev] = ym.binary_ll(prob2(f, design2(S, MODELS[m], ev, "eval", Y, E["gid"])), y[ev])
        if best:
            b, _lls, fits = select_best(S, E, y, Y)
            out["best"][Y] = b
            m1 = "M+" + PART_COL[b]
            ll["best1"][ev] = ym.binary_ll(prob2(fits[b], design2(S, MODELS[m1], ev, "eval", Y, E["gid"])), y[ev])
    out["ll"] = ll
    return out


# ---- 区間 -------------------------------------------------------------------------------------------------
class DayCI:
    """開催日ブロックのブートストラップ(nar_market_base.DayBoot と同じ引き方、2,000 回・乱数 0)。値は丸めない。"""

    def __init__(self, race_dates: list[str], gid: np.ndarray):
        import nar_market_base as nmb  # 呼ぶだけ

        self.B = nmb.DayBoot(list(race_dates))
        self.gid, self.R = gid, len(race_dates)

    def ci(self, v: np.ndarray) -> tuple[float, float, float]:
        num = self.B.sums(np.bincount(self.gid, weights=v, minlength=self.R))
        den = self.B.sums(np.bincount(self.gid, minlength=self.R).astype(float))
        b = (self.B.C @ num) / (self.B.C @ den)
        return float(v.mean()), float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5))


class ClusterCI:
    """父の ID を単位に束ねたブートストラップ(同じ回数・乱数 0)。父が分からない馬は 1 頭ずつ別の束。"""

    def __init__(self, cluster: np.ndarray):
        u, self.inv = np.unique(cluster, return_inverse=True)
        rng = np.random.default_rng(SEED)
        draws = rng.integers(0, len(u), size=(N_BOOT, len(u)))
        self.C = np.vstack([np.bincount(row, minlength=len(u)) for row in draws]).astype(float)
        self.K = len(u)

    def ci(self, v: np.ndarray) -> tuple[float, float, float]:
        num = np.bincount(self.inv, weights=v, minlength=self.K)
        den = np.bincount(self.inv, minlength=self.K).astype(float)
        b = (self.C @ num) / (self.C @ den)
        return float(v.mean()), float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5))


def found(ci: tuple[float, float, float]) -> bool:
    """良い側(損失が減る側)で 95% 区間が 0 を含まない。"""
    return ci[2] < 0


def wider(a: tuple, b: tuple) -> tuple:
    return a if (a[2] - a[1]) >= (b[2] - b[1]) else b


# ---- 乱数の結果(設計 1.6) -----------------------------------------------------------------------------------
def top3_of(key: np.ndarray, gid: np.ndarray) -> np.ndarray:
    """レースごとに key の大きい 3 頭 = 1。"""
    order = np.lexsort((-key, gid))
    gs = gid[order]
    first = np.r_[True, gs[1:] != gs[:-1]]
    start = np.maximum.accumulate(np.where(first, np.arange(len(gs)), 0))
    y = np.zeros(len(key))
    y[order[(np.arange(len(gs)) - start) < 3]] = 1.0
    return y


def draw_top3(logit_: np.ndarray, gid: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """1 着から順に、残った馬の強さ exp(logit) に比例して 3 頭を引く(Plackett–Luce = Gumbel の最大の形、market_d.simulate_order と同じ)。"""
    return top3_of(logit_ + rng.gumbel(size=len(logit_)), gid)


def find_delta(base: np.ndarray, gid: np.ndarray, up: np.ndarray, down: np.ndarray, target: float = PLANT_PT) -> float:
    """δ = 上位の群の 3着内の割合が +target・下位の群が −target 動く値(2 群の平均)。乱数 0 の 1 回の引きで決める(共通の乱数で二分)。"""
    g = np.random.default_rng(SEED).gumbel(size=len(base))
    sign = up.astype(float) - down.astype(float)
    y0 = top3_of(base + g, gid)
    u0, d0 = y0[up].mean(), y0[down].mean()

    def move(dl: float) -> float:
        y = top3_of(base + dl * sign + g, gid)
        return ((y[up].mean() - u0) + (d0 - y[down].mean())) / 2

    lo, hi = 0.0, 0.05
    while move(hi) < target and hi < 10:
        hi *= 2
    for _ in range(40):
        mid = (lo + hi) / 2
        if move(mid) < target:
            lo = mid
        else:
            hi = mid
    return hi


def tails(v: np.ndarray, rows: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """rows の中で v の上位・下位 10%(行全体の長さ n の印)。"""
    lo, hi = np.quantile(v[rows], [PLANT_Q, 1 - PLANT_Q])
    up, down = np.zeros(n, bool), np.zeros(n, bool)
    up[rows[v[rows] >= hi]] = True
    down[rows[v[rows] <= lo]] = True
    return up, down


def sim_rng(kind: str, i: int) -> np.random.Generator:
    return np.random.default_rng([SEED, SIM_KINDS[kind], i])


class Sim:
    """counts の見分けられる差。A・B(・C0)の 1 段目の点は本物のまま、市場(と (iii) の C0・C1)は乱数の結果で当てはめ直す。"""

    def __init__(self, P: dict, BP: dict, E: dict, S_real: dict, bpar: dict):
        self.P, self.BP, self.E, self.S, self.bpar = P, BP, E, S_real, bpar
        n = len(P["y"])
        ev = E["pidx"]
        self.base = P["logq"]
        self.day = DayCI(E["race_dates"], E["gid"])
        hv = np.flatnonzero(E["heavy"])
        hv_races = np.unique(E["gid"][hv])
        _, hv_gid = np.unique(E["gid"][hv], return_inverse=True)
        self.hv = hv
        self.day_h = DayCI([E["race_dates"][g] for g in hv_races], hv_gid)
        self.sire_h = ClusterCI(E["sire"][hv])
        c0 = np.full(n, np.nan)
        c0[ev] = center(S_real["C0"]["outer"], E["gid"])
        b = np.full(n, np.nan)
        b[ev] = S_real["B"]["outer"]
        self.plant = {}
        upc, dnc = tails(c0, ev, n)
        upb, dnb = tails(b, ev, n)
        heavy_rows = np.flatnonzero(P["heavy"])
        upw, dnw = tails(P["X"][:, len(C0_COLS)], heavy_rows, n)
        dc = find_delta(self.base, P["gid"], upc, dnc)
        db = find_delta(self.base, P["gid"], upb, dnb)
        dw = find_delta(self.base, P["gid"], upw, dnw)
        self.plant = {"null": np.zeros(n), "i": dc * (upc.astype(float) - dnc),
                      "ii": dc * (upc.astype(float) - dnc) + db * (upb.astype(float) - dnb),
                      "iii": dw * (upw.astype(float) - dnw)}
        self.delta = {"i_C0": dc, "ii_C0": dc, "ii_B": db, "iii_wet": dw}
        self.groups = {"C0_up": int(upc.sum()), "C0_down": int(dnc.sum()), "B_up": int(upb.sum()), "B_down": int(dnb.sum()),
                       "wet_up": int(upw.sum()), "wet_down": int(dnw.sum()), "heavy_pool_rows": int(len(heavy_rows))}

    def one(self, kind: str, i: int) -> dict:
        P, E = self.P, self.E
        y_pool = draw_top3(self.base + self.plant[kind], P["gid"], sim_rng(kind, i))
        comps = ("mkt", "C0", "C1") if kind == "iii" else ("mkt",)
        S = stage1_all(P, self.BP, E, y_pool, self.bpar, comps, base={k: v for k, v in self.S.items() if k not in comps})
        y = y_pool[E["pidx"]]
        if kind == "iii":
            r = stage2(S, E, y, (FULL, FULL_C1), best=False)
            d = (r["ll"][FULL_C1] - r["ll"][FULL])[self.hv]
            cd, cs = self.day_h.ci(d), self.sire_h.ci(d)
            w = wider(cd, cs)
            return {"point": w[0], "lo": w[1], "hi": w[2], "found": found(w), "wider": "day" if w is cd else "sire"}
        if kind == "i":
            r = stage2(S, E, y, ("M", "M+C0"), best=False)
            c = self.day.ci(r["ll"]["M+C0"] - r["ll"]["M"])
            return {"point": c[0], "lo": c[1], "hi": c[2], "found": found(c)}
        r = stage2(S, E, y, (FULL,), best=True)
        c = self.day.ci(r["ll"][FULL] - r["ll"]["best1"])
        return {"point": c[0], "lo": c[1], "hi": c[2], "found": found(c), "best": r["best"]}


def summarize_sims(res: list[dict]) -> dict:
    p = np.array([r["point"] for r in res])
    out = {"n": len(res), "found_rate": round(float(np.mean([r["found"] for r in res])), 4),
           "point_mean": float(p.mean()), "point_sd": float(p.std(ddof=1)) if len(p) > 1 else None,
           "point_q025_q975": [float(np.quantile(p, 0.025)), float(np.quantile(p, 0.975))] if len(p) > 1 else None,
           "ci_width_median": float(np.median([r["hi"] - r["lo"] for r in res]))}
    if "best" in res[0]:
        out["best_counts"] = dict(Counter(f"{Y}:{b}" for r in res for Y, b in r["best"].items()))
    if "wider" in res[0]:
        out["wider_counts"] = dict(Counter(r["wider"] for r in res))
    return out


# ---- 重なり(counts) ----------------------------------------------------------------------------------------
def overlap(S: dict, E: dict) -> dict:
    """市場に対する差(A・B・C0 の 2 段目の列、外の点)の、レースごとの順位相関の中央値と 1 位の一致率。"""
    from scipy.stats import rankdata

    mkt = S["mkt"]["outer"]
    cols = {"A": S["A"]["outer"] - mkt, "B": S["B"]["outer"], "C0": center(S["C0"]["outer"], E["gid"])}
    order = np.argsort(E["gid"], kind="stable")
    bounds = np.r_[0, np.flatnonzero(np.diff(E["gid"][order])) + 1, len(order)]
    out = {}
    for a, b in (("A", "B"), ("A", "C0"), ("B", "C0")):
        rho, top, skipped = [], [], 0
        for s, e in zip(bounds[:-1], bounds[1:]):
            idx = order[s:e]
            x, z = cols[a][idx], cols[b][idx]
            if np.ptp(x) == 0 or np.ptp(z) == 0:
                skipped += 1
                continue
            rho.append(float(np.corrcoef(rankdata(x), rankdata(z))[0, 1]))
            top.append(int(np.argmax(x) == np.argmax(z)))
        out[f"{a}-{b}"] = {"spearman_median": round(float(np.median(rho)), 4), "top1_agree": round(float(np.mean(top)), 4),
                           "races": len(rho), "skipped_constant": skipped}
    out["stop_run"] = all(v["spearman_median"] >= OVERLAP_STOP for k, v in out.items() if k != "stop_run")
    return out


# ---- まとめての読み込み ----------------------------------------------------------------------------------
def load_all(payouts: bool) -> dict:
    t0 = time.time()
    bpar = b_params()
    jv = load_jv(payouts=payouts)
    log(f"keiba_jv.db: レース {len(jv.races)}・出走 {sum(len(v) for v in jv.entries.values())}")
    runs = c_runs(jv)
    c0 = build_c(runs, jv.parents)
    log(f"C0 の列: {len(c0)} 行")
    rides, wet_info = phase44_rides(jv)
    wet_rows = [(r.rid, r.num, r.date, r.hid, r.surface, r.going) for r in runs if r.started and r.hid and r.date >= MKT_FROM]
    wet, ks = build_wet(wet_rows, rides, jv.parents)
    log(f"血統 × 馬場: 乗り {len(rides)}・k {[(y, round(v['k'], 1)) for y, v in ks.items() if y >= '2021']}")
    mraces, mwhy, mdrop = load_market(jv)
    log(f"10 分前のオッズ: {dict(mwhy)}")
    ev_races = [rid for rid, r in jv.races.items() if EVAL[0] <= r["date"] <= EVAL[1]]
    ev_total = {"races": len(ev_races), "horses": sum(1 for rid in ev_races for e in jv.entries.get(rid, {}).values() if e["started"])}
    P = pool_stack(mraces, c0, wet)
    del mraces, c0, runs
    barrs, binfo = load_b()
    BP = b_stack(barrs)
    del barrs
    log(f"B の行: レース {len(BP['rids'])}・馬 {len(BP['y'])}")
    a_map, ainfo = load_a()
    log(f"予想2: レース {ainfo.get('races')}・馬 {ainfo.get('horses')}")
    jv_keys = {(r["date"], r["track"], r["rnum"], n): (rid, e["hid"]) for rid, r in jv.races.items() if EVAL[0] <= r["date"] <= EVAL[1]
               for n, e in jv.entries.get(rid, {}).items()}
    a_join = Counter()
    for k, (_p, a_rid, a_hid) in a_map.items():
        j = jv_keys.get(k)
        a_join["unjoined" if j is None else "joined"] += 1
        if j is not None:
            a_join["rid_differs"] += int(j[0] != a_rid)
            a_join["horse_differs"] += int(str(j[1]) != a_hid)
    E, einfo = assemble(P, BP, a_map, jv.parents)
    drops_r = {**mdrop["races"], **einfo["races_dropped"]}
    drops_h = {**mdrop["horses"], **einfo["horses_dropped"]}
    einfo["period_drops"] = {"keiba_jv_races": ev_total["races"], "keiba_jv_horses_started": ev_total["horses"],
                             "kept_races": len(E["rids"]), "kept_horses": int(len(E["pidx"])),
                             "dropped_races_by_reason": drops_r, "dropped_horses_by_reason": drops_h,
                             "dropped_share_races": round(sum(drops_r.values()) / ev_total["races"], 4),
                             "note": "評価の期間(2022-01-01〜2024-03-29)の keiba_jv.db の中央の平地のうち、評価と 2 段目から落としたレース。"
                                     "初出走で過去走が無い馬は C の列が 0 で、落とす理由にしない。"}
    log(f"評価の行: レース {len(E['rids'])}・馬 {len(E['pidx'])}・落とした {drops_r}")
    return {"P": P, "BP": BP, "E": E, "bpar": bpar, "jv_db": jv.db, "parents": jv.parents, "place_pay": jv.place_pay,
            "info": {"market_why": dict(mwhy), "b": binfo, "a": ainfo, "a_join": dict(a_join),
                     "eval": einfo, "wet": {**wet_info, "k_by_year": ks}, "load_sec": round(time.time() - t0, 1)}}


def input_hashes(D: dict) -> dict:
    P, BP, E = D["P"], D["BP"], D["E"]
    return {"pool_keys": sha_lines(f"{P['rids'][g]}:{n}" for g, n in zip(P["gid"], P["num"])),
            "eval_keys": sha_lines(f"{E['rids'][g]}:{n}" for g, n in zip(E["gid"], E["num"])),
            "b_keys": sha_lines(f"{BP['rids'][g]}:{n}" for g, n in zip(BP["gid"], BP["num"])),
            "c_features": sha_arr(P["X"]), "mkt_logq": sha_arr(P["logq"]), "a_prob": sha_arr(E["a"]), "b_X": sha_arr(BP["X"]),
            "b_logq": sha_arr(BP["logq"]), "y_pool": sha_arr(P["y"]), "y_b": sha_arr(BP["y"])}


def describe(D: dict) -> dict:
    P, BP, E = D["P"], D["BP"], D["E"]
    by = {}
    for Y in FIT_YEARS:
        m = P["year"] == Y
        mb = BP["year"] == Y
        me = E["fold"] == Y
        by[Y] = {"pool_races": int(len(np.unique(P["gid"][m]))), "pool_horses": int(m.sum()),
                 "b_races": int(len(np.unique(BP["gid"][mb]))), "b_horses": int(mb.sum()),
                 "eval_races": int(len(np.unique(E["gid"][me]))), "eval_horses": int(me.sum()),
                 "eval_heavy_races": int(len(np.unique(E["gid"][me & E["heavy"]]))), "eval_heavy_horses": int((me & E["heavy"]).sum())}
    ev_hid = [P["hid"][i] for i in E["pidx"]]
    pp = [D["parents"].get(h) or (None, None) for h in ev_hid]
    pool_pp = [D["parents"].get(h) or (None, None) for h in P["hid"]]
    h = D["info"]["eval"]["horses"]
    return {"by_year": by, "eval_races": len(E["rids"]), "eval_horses": int(len(E["pidx"])),
            "share_all_points": round(h["with_all"] / h["candidates"], 4), "share_a": round(h["with_a"] / h["candidates"], 4),
            "share_b": round(h["with_b"] / h["candidates"], 4),
            "parent_known": {"eval_sire": round(float(np.mean([s is not None for s, _ in pp])), 4),
                             "eval_damsire": round(float(np.mean([d is not None for _, d in pp])), 4),
                             "pool_sire": round(float(np.mean([s is not None for s, _ in pool_pp])), 4),
                             "pool_damsire": round(float(np.mean([d is not None for _, d in pool_pp])), 4)},
            "wet_nonzero_share_heavy_eval": round(float(np.mean(P["X"][E["pidx"][E["heavy"]], len(C0_COLS)] != 0)), 4)}


# ---- counts ---------------------------------------------------------------------------------------------
def cmd_counts(time_only: bool) -> None:
    t0 = time.time()
    D = load_all(payouts=False)
    P, BP, E, bpar = D["P"], D["BP"], D["E"], D["bpar"]
    S = stage1_all(P, BP, E, P["y"], bpar, ("mkt", "A", "B", "C0"))   # 本物の結果で当てはめる(損失は出さない)。C1 は当てはめない
    log(f"1 段目: {[(c, S[c]['fits'], S[c]['sec']) for c in S]}")
    sim = Sim(P, BP, E, S, bpar)
    log(f"δ: {sim.delta}")
    if time_only:
        for kind in ("null", "i", "ii", "iii"):
            t = time.time()
            sim.one(kind, 0)
            log(f"1 回の所要 {kind}: {time.time() - t:.1f} 秒(結果は出さない)")
        log(f"読み込み {D['info']['load_sec']} 秒。書いていない")
        return
    ov = overlap(S, E)
    log(f"重なり: {ov}")
    res: dict = {}
    for kind, n in (("null", N_NULL), ("i", N_PLANT), ("ii", N_PLANT), ("iii", N_PLANT)):
        t = time.time()
        res[kind] = []
        for i in range(n):
            res[kind].append(sim.one(kind, i))
            if (i + 1) % 20 == 0:
                log(f"乱数 {kind} {i + 1}/{n}({time.time() - t:.0f} 秒)")
    summ = {k: summarize_sims(v) for k, v in res.items()}
    gate = summ["iii"]["found_rate"]
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "deps_sha256": deps_sha(), "db": D["jv_db"],
           "periods": {"hist_from": HIST_FROM, "load_hi": LOAD_HI, "eval": list(EVAL), "fit_years": list(FIT_YEARS),
                       "b_years": list(B_YEARS), "folds": list(FOLDS), "t_market": T_MKT, "t_b": T_B},
           "b_params": bpar, "inputs": D["info"], "counts": describe(D), "input_sha256": input_hashes(D),
           "stage1_fits": {c: S[c]["fits"] for c in S}, "overlap": ov,
           "detect": {"delta": sim.delta, "groups": sim.groups, "null_main": summ["null"], "i": summ["i"], "ii": summ["ii"], "iii": summ["iii"]},
           "gate": {"iii_rate": gate, "min": GATE_MIN, "run_c1": bool(gate >= GATE_MIN)},
           "run_allowed": not ov["stop_run"],
           "runtime_sec": round(time.time() - t0, 1),
           "note": "1 段目(市場・B・C0)は本物の結果で当てはめたが、当たり具合(損失)は出していない。C1 は本物の結果で当てはめていない。"
                   "見分けられる差は乱数の結果(10 分前の q から 3 頭を引く)だけで出した。"}
    LOGS.mkdir(parents=True, exist_ok=True)
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
    log(f"counts.json(sha256 {sha_file(COUNTS)[:12]})")


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, tuple):
        return list(o)
    raise TypeError(type(o))


# ---- run(1 回だけ) -----------------------------------------------------------------------------------------
def guard_run() -> dict:
    if OUT.exists():
        raise SystemExit(f"run.json がある({OUT})。run は 1 回だけ")
    if not COUNTS.exists():
        raise SystemExit("counts.json が無い。先に counts")
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *DEPS], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty:
        raise SystemExit(f"コミットしていない変更がある:\n{dirty}")
    counts = json.loads(COUNTS.read_text(encoding="utf-8"))
    if counts["deps_sha256"] != deps_sha():
        raise SystemExit("コードが counts の時と違う(counts を作り直してから)")
    if not counts.get("run_allowed", False):
        raise SystemExit("重なりが 3 組とも 0.9 以上(counts の overlap.stop_run)。run しない")
    if LEDGER_MARK not in (LEDGER.read_text(encoding="utf-8") if LEDGER.exists() else ""):
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」が無い")
    return counts


def c1_section(counts: dict, run_c1) -> dict:
    """入れる・入れないの 2 本。counts の (iii) の割合が 50% 未満なら、run_c1(C1 を本物の結果と合わせる)を呼ばない(設計 1.6 の門)。"""
    rate = (counts.get("gate") or {}).get("iii_rate")
    if rate is None or rate < GATE_MIN:
        pct = "?" if rate is None else f"{rate * 100:.0f}"
        return {"run": False, "iii_rate": rate, "text": f"見つけられる割合が {pct}% で、比べても読めないので走らせなかった"}
    return {"run": True, "iii_rate": rate, **run_c1()}


def compare(day: DayCI, d: np.ndarray, label: str) -> dict:
    p, lo, hi = day.ci(d)
    return {"label": label, "horses": int(len(d)), "diff_per_horse": round(p, 7), "ci95": [round(lo, 7), round(hi, 7)]}


def reading_main(c: dict) -> str:
    p, (lo, hi) = c["diff_per_horse"], c["ci95"]
    if hi < 0:
        return "甲(見込みあり。画面に並べて前向きに記録する設計を相談する)"
    if p < 0:
        return "乙(今回のデータからは差を確認できない。続きは作らない)"
    return "丙(見込みなし)"


def reading_c1(c: dict) -> str:
    """1.7 の文例。甲乙丙と同じ分け方(区間が良い側で 0 を含まない / 点は良い側で区間が 0 を含む / 点が 0 か悪い側)。"""
    p, (_lo, hi) = c["diff_per_horse"], c["ci95"]
    if hi < 0:
        return "入れた版のほうが良い向き(開発期間の読み直し・2 本の中の 1 本)。続けるなら前向きで事前登録した新しい仮説として"
    if p < 0:
        return "今回のデータからは、入れる・入れないの差を確認できない"
    return "入れた版のほうが悪い向き。入れない"


def ranks_in_race(v: np.ndarray, gid: np.ndarray, num: np.ndarray) -> np.ndarray:
    """レースの中の順位(大きい順、同点は馬番の小さい順)。"""
    order = np.lexsort((num, -v, gid))
    gs = gid[order]
    first = np.r_[True, gs[1:] != gs[:-1]]
    start = np.maximum.accumulate(np.where(first, np.arange(len(gs)), 0))
    r = np.empty(len(v), dtype=int)
    r[order] = np.arange(len(gs)) - start + 1
    return r


def zscore_in_race(v: np.ndarray, gid: np.ndarray) -> np.ndarray:
    c = center(v, gid)
    _, inv = np.unique(gid, return_inverse=True)
    sd = np.sqrt(np.bincount(inv, weights=c * c) / np.bincount(inv))[inv]
    return np.where(sd > 0, c / np.where(sd > 0, sd, 1.0), 0.0)


def cell(m: np.ndarray, y: np.ndarray, pm: np.ndarray, place: np.ndarray, win: np.ndarray, odds: np.ndarray) -> dict:
    n = int(m.sum())
    if n == 0:
        return {"horses": 0}
    return {"horses": n, "actual_over_market": round(float(y[m].sum() / pm[m].sum()), 4),
            "place_roi": round(float(place[m].sum() / (100.0 * n)), 4), "win_roi_10min": round(float((odds[m] * win[m]).sum() / n), 4)}


def agree_table(S: dict, E: dict, y: np.ndarray, win: np.ndarray, place: np.ndarray, p_full: np.ndarray) -> dict:
    """3 段目: 各部品(A = 予想2 の確率、B = 人気との差、C0 = C の点)のレースの上位 3 頭を「推す」→ 推す数 0〜3 × 人気の帯の 12 マス。"""
    gid, num = E["gid"], E["num"]
    pm = ym.sigmoid(S["mkt"]["outer"])
    pop = ranks_in_race(E["logq"], gid, num)
    picks = sum((ranks_in_race(v, gid, num) <= 3).astype(int) for v in (S["A"]["outer"], S["B"]["outer"], S["C0"]["outer"]))
    out = {"cells": {}}
    for k in range(4):
        for name, a, b in POP_BANDS:
            out["cells"][f"推す{k}・人気{name}"] = cell((picks == k) & (pop >= a) & (pop <= b), y, pm, place, win, E["odds"])
    simple = sum(zscore_in_race(v, gid) for v in (S["A"]["outer"], S["B"]["outer"], center(S["C0"]["outer"], gid)))
    rs, rf = ranks_in_race(simple, gid, num), ranks_in_race(p_full, gid, num)
    out["simple_index"] = {"1位": cell(rs == 1, y, pm, place, win, E["odds"]), "上位3頭": cell(rs <= 3, y, pm, place, win, E["odds"])}
    out["learned_full"] = {"1位": cell(rf == 1, y, pm, place, win, E["odds"]), "上位3頭": cell(rf <= 3, y, pm, place, win, E["odds"])}
    out["note"] = "回収率は読みに使わない。100% を越えるマスがあっても「12 マスの中の 1 つ」"
    return out


def full_probs(S: dict, E: dict, y: np.ndarray) -> np.ndarray:
    p = np.full(len(y), np.nan)
    for Y in FOLDS:
        tr, ev = np.flatnonzero(E["fold"] != Y), np.flatnonzero(E["fold"] == Y)
        f = fit2(design2(S, MODELS[FULL], tr, "train", Y, E["gid"]), y[tr])
        p[ev] = prob2(f, design2(S, MODELS[FULL], ev, "eval", Y, E["gid"]))
    return p


def cmd_run() -> None:
    t0 = time.time()
    counts = guard_run()
    D = load_all(payouts=True)
    got = input_hashes(D)
    if got != counts["input_sha256"]:
        diff = [k for k in got if got[k] != counts["input_sha256"].get(k)]
        raise SystemExit(f"入力が counts の時と違う: {diff}")
    P, BP, E, bpar = D["P"], D["BP"], D["E"], D["bpar"]
    y, win = P["y"][E["pidx"]], P["win"][E["pidx"]]
    place = np.array([float(D["place_pay"].get(E["rids"][g], {}).get(int(n), 0)) for g, n in zip(E["gid"], E["num"])])
    S = stage1_all(P, BP, E, P["y"], bpar, ("mkt", "A", "B", "C0"))
    day = DayCI(E["race_dates"], E["gid"])
    st = stage2(S, E, y, ("M", "M+A", "M+B", "M+C0", FULL), best=True)
    ll = st["ll"]
    comps = {"M+A_vs_M": compare(day, ll["M+A"] - ll["M"], "市場 + A 対 市場"),
             "M+B_vs_M": compare(day, ll["M+B"] - ll["M"], "市場 + B 対 市場"),
             "M+C0_vs_M": compare(day, ll["M+C0"] - ll["M"], "市場 + C0 対 市場"),
             "main": compare(day, ll[FULL] - ll["best1"], "主 = 市場 + A + B + C0 対 市場 + 一番良い 1 つ")}
    comps["main"]["reading"] = reading_main(comps["main"])
    comps["main"]["best_by_fold"] = st["best"]
    det = counts.get("detect") or {}
    rates = {k: (det.get(k) or {}).get("found_rate") for k in ("i", "ii", "iii")}
    comps["main"]["detect_rates"] = rates
    if rates["ii"] is not None and rates["ii"] < GATE_MIN:
        comps["main"]["note"] = f"(ii) の見つかる割合が {rates['ii'] * 100:.0f}% なので、見込みなしと出ても「無い」とは書かない(設計 1.6)"
    sw = stage2(S, E, win, ("M", "M+A", "M+B", "M+C0", FULL), best=True)
    sub = {k: compare(day, sw["ll"][a] - sw["ll"][b], f"勝ち: {a} 対 {b}")
           for k, a, b in (("M+A_vs_M", "M+A", "M"), ("M+B_vs_M", "M+B", "M"), ("M+C0_vs_M", "M+C0", "M"), ("main", FULL, "best1"))}
    sub["note"] = "副(読みに使わない)。勝ちの 0/1 で同じ 2 段目を当てはめた"

    def run_c1() -> dict:
        S1 = stage1_all(P, BP, E, P["y"], bpar, ("C1",), base=S)
        r = stage2(S1, E, y, (FULL, FULL_C1), best=False)
        d = r["ll"][FULL_C1] - r["ll"][FULL]
        hv = np.flatnonzero(E["heavy"])
        hv_races = np.unique(E["gid"][hv])
        _, hv_gid = np.unique(E["gid"][hv], return_inverse=True)
        out = {}
        for key, rows, dci in (("all", np.arange(len(d)), day),
                               ("heavy", hv, DayCI([E["race_dates"][g] for g in hv_races], hv_gid))):
            cd = dci.ci(d[rows])
            cs = ClusterCI(E["sire"][rows]).ci(d[rows])
            w = wider(cd, cs)
            c = {"horses": int(len(rows)), "diff_per_horse": round(cd[0], 7), "ci95_day": [round(cd[1], 7), round(cd[2], 7)],
                 "ci95_sire": [round(cs[1], 7), round(cs[2], 7)], "ci95": [round(w[1], 7), round(w[2], 7)],
                 "read_with": "day" if w is cd else "sire"}
            c["reading"] = reading_c1(c)
            out[key] = c
        return out

    c1 = c1_section(counts, run_c1)
    by_fold = {Y: {k: round(float((ll[a] - ll[b])[E["fold"] == Y].mean()), 7)
                   for k, a, b in (("M+A", "M+A", "M"), ("M+B", "M+B", "M"), ("M+C0", "M+C0", "M"), ("main", FULL, "best1"))}
               for Y in FOLDS}
    table = agree_table(S, E, y, win, place, full_probs(S, E, y))
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "deps_sha256": deps_sha(),
           "counts_sha256": sha_file(COUNTS), "input_sha256": got, "compare": comps, "by_fold": by_fold, "c1": c1,
           "sub_win": sub, "agree_table": table, "n_looked": "比べ 4 本 + 入れる・入れない 2 本 + 副 4 本 + 12 マス",
           "runtime_sec": round(time.time() - t0, 1)}
    LOGS.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
    log(f"主: {comps['main']['reading']}(run.json sha256 {sha_file(OUT)[:12]})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("counts", "run"))
    ap.add_argument("--time-only", action="store_true", help="counts の 1 回分の所要秒だけ(書かない)")
    a = ap.parse_args()
    if a.cmd == "counts":
        cmd_counts(a.time_only)
    else:
        cmd_run()


if __name__ == "__main__":
    main()
