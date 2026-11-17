"""phase306 地方の天候・馬場は予想に効くか(設計 reports/phase306_nar_going_check_design.md v1.2)。測るだけで、予想・画面・記録は変えない。

  uv run python scripts/phase306_nar_going.py estimate              所要の見込み(引き直し 1 回を測る。何も書かない)
  uv run python scripts/phase306_nar_going.py counts [--workers 4]  件数・幅の見込み・見つかる割合(結果と合わせない。1 回だけ)
  uv run python scripts/phase306_nar_going.py set-lines L Ls        ユーザーと決めた線(pt)を書く(1 回だけ)
  uv run python scripts/phase306_nar_going.py run                   主 1・主 2・副(1 回だけ。台帳 6 章の開始の行が要る)

- 読むのは keiba_nar.db の 2023-10-01〜2026-06-30 の写しだけ(db_window_nar.load_window_nar。取り置きと 10 月からの窓は開かない)。
- 当てはめは本番と同じ関数(着ごとの重み 1・0.5・0.25 の条件付きロジット、L2 は config/nar_model.json の値、温度なし)。
  3着内への直し(Harville の λ2・λ3 + ロジスティックの a・b)は、本番と同じ式・同じ探し方をレースをまとめて計算する速い版で、
  腕ごと・塊ごとに学びの側で当て直す。速い版は本番の関数と数字が合うことを counts と run の始めに確かめる。
- G(今日の馬場の群に依る 5 列)は nar_model の履歴を変えず、同じ「日付が変わるときに前日までで更新」の順で別に積む。
  全体(群なし)の枠・脚質の値が本番の 32 個の列(waku_bias・style_fit)と合うことで、積む順が同じことを確かめる。
- 土日・21:30〜07:30 は動かさない(--off-hours はユーザーの指示のときだけ。夜はパドックの夜の処理の STOP を求める)。
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import math
import pickle
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date as _date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import NAR_LIMIT, WindowError, load_window_nar  # noqa: E402
from keiba_ai import nar_display, nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import DNF_POSITION, ConditionalLogit, fit_conditional_logit  # noqa: E402

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase306_logs"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_CH6 = "## 6. 表示が登録"
LEDGER_MARK = "phase306 run の開始の行"
PADDOCK_STOP = ROOT / "data" / "paddock" / "STOP"
TOP3_DISPLAY = ROOT / "config" / "nar_top3_display.json"
CODE_FILES = (THIS, ROOT / "scripts" / "db_window_nar.py", ROOT / "scripts" / "db_window.py", ROOT / "scripts" / "hist_recheck.py",
              ROOT / "src" / "keiba_ai" / "nar_model.py", ROOT / "src" / "keiba_ai" / "nar_display.py",
              ROOT / "src" / "keiba_ai" / "model_v2.py", ROOT / "src" / "keiba_ai" / "probabilities.py",
              nm.MODEL_PATH, TOP3_DISPLAY)

HIST_FROM = "2023-10-01"
LEARN = ("2024-01-01", "2024-09-30")  # 学びだけの行
EVAL = ("2024-10-01", "2026-06-30")  # 評価の行(G の 365 日の履歴がそろう所から)
BLOCKS = (("2024-10-01", "2025-03-31"), ("2025-04-01", "2025-09-30"), ("2025-10-01", "2026-03-31"), ("2026-04-01", "2026-06-30"))
MIN_RUNNERS = 5
DIRT, PLACE = "ダート", "複勝"
GOOD = "良"
GROUPS = ("良", "稍重", "重不良")
RAIN, DRY = ("雨", "小雨"), ("晴", "曇")  # 雪・小雪はどちらにも入れない
TRACKS = {"30": "門別", "35": "盛岡", "36": "水沢", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
          "47": "笠松", "48": "名古屋", "50": "園田", "51": "姫路", "54": "高知", "55": "佐賀"}
SLOW_WHEN_WET = ("43", "45", "47", "50")  # 時計のかかる側が稍重以上の場(船橋・川崎・笠松・園田、phase299)。ほかの 10 場は良
G_NAMES = ("g_own", "g_own_n", "g_waku", "g_style", "g_weight")
OWN_K = 3.0  # その馬の群の成績を全体へ寄せる強さ
STAGE_WEIGHTS = (1.0, 0.5, 0.25)  # scripts/train_nar.py の STAGE_WEIGHTS と同じ
FRONT, WAKU, STYLE = (nm.FEATURES.index(n) for n in ("front", "waku_bias", "style_fit"))
N_BOOT, SEED = 2000, 0
WIDTH_SEEDS = (0, 1, 2)
SIM_N = 30
PLANT_PT = 0.01  # 植える大きさ(対象の馬の 3着内率 ±1pt)
PLANTS = (("g_own", -1.0), ("g_waku", 1.0))  # (列, 良い向き)。良い側の 1/5 に +c、悪い側の 1/5 に −c
LINE_STOP, LINE_WEAK = 0.20, 0.50
R2_DROP = 0.9
MIN_COMMIT_GB = 6.0
QUIET_FROM, QUIET_TO = dtime(7, 30), dtime(21, 30)
JST = timezone(timedelta(hours=9))
EPS = 1e-12  # probabilities._EPS と同じ
CAP = 0.999  # nar_model._CAP と同じ
PAIRS = {"2a": ("2a_base", "2a_full"), "2b": ("2b_base", "2b_full")}


# ---- 群・塊 ------------------------------------------------------------------------------------
def group_of(going: str | None) -> str | None:
    """馬場 → 群(良・稍重・重不良)。未発表・想定外は None(群から外し、全体には入れる)。"""
    if going in ("良", "稍重"):
        return going
    return "重不良" if going in ("重", "不良") else None


def is_wet(grp: str | None) -> bool:
    return grp in ("稍重", "重不良")


def venue_side(track: str) -> str:
    """場の 2 群: 時計のかかる側が「稍重以上」の場か「良」の場か。"""
    return "稍重以上" if track in SLOW_WHEN_WET else "良"


def block_of(d: str) -> int:
    """日付 → 外の塊の番号(0〜3)。学びだけの行は −1。範囲の外は止める。"""
    if LEARN[0] <= d <= LEARN[1]:
        return -1
    for i, (s, e) in enumerate(BLOCKS):
        if s <= d <= e:
            return i
    raise WindowError(f"行の日付が学び・評価の範囲の外: {d}")


# ---- G(今日の馬場の群に依る列)の積み上げ ----------------------------------------------------------
def heavy_flags(weights: list) -> list[bool]:
    """レースの中で馬体重が重い 1/3(自分より重い馬が 頭数/3 未満)。馬体重の無い馬は False。"""
    ws = [w for w in weights if w]
    return [bool(w) and sum(1 for x in ws if x > w) < len(ws) / 3 for w in weights]


def weight_z(weights: list) -> list[float]:
    ws = np.array([w for w in weights if w], dtype=float)
    sd = float(ws.std()) if len(ws) > 1 else 0.0
    return [float((w - ws.mean()) / sd) if w and sd > 0 else 0.0 for w in weights]


class GoingHistory:
    """馬場の群ごとの積み上げ。更新の順と 365 日の切り方は nar_model.NarHistory.update_day と同じ(群 "ALL" は本番の値と一致する)。"""

    def __init__(self):
        self.all, self.waku, self.front, self.heavy = nm._Dated(), nm._Dated(), nm._Dated(), nm._Dated()
        self.own: dict[str, list] = defaultdict(list)  # 馬 → [(日付の序数, 群, 正規化着順)]
        self._memo: dict = {}  # その日の間は積み上げが変わらないので、(入れ物, 鍵) ごとの (3着内, 件数) を 1 回だけ数える

    def _stats(self, store, key) -> tuple[int, int]:
        k = (id(store), key)
        v = self._memo.get(k)
        if v is None:
            v = self._memo[k] = store.stats(key)
        return v

    def update_day(self, day: list) -> None:
        if not day:
            return
        self._memo.clear()
        today = day[0][0]["date"]
        o = _date.fromisoformat(today).toordinal()
        for race, runners, grp in day:
            tc, head = race["track_code"], len(runners)
            for e, hv in zip(runners, heavy_flags([e.get("body_weight") for e in runners])):
                fin = e.get("finish_position")
                top3 = int(bool(fin) and fin <= 3)
                c4 = nm.last_corner_ratio(e.get("passing_order"), head)
                for g in (("ALL", grp) if grp else ("ALL",)):
                    self.all.add((tc, g), today, top3)
                    if e.get("post_position"):
                        self.waku.add((tc, g, e["post_position"]), today, top3)
                    if c4 is not None and c4 <= 0.33:
                        self.front.add((tc, g), today, top3)
                    if hv:
                        self.heavy.add((tc, g), today, top3)
                self.own[e["horse_id"]].append((o, grp, nm._finish_norm(fin, head)[0]))
        for store in (self.all, self.waku, self.front, self.heavy):
            store.prune(today)
        cut = o - nm.WINDOW_DAYS - 1
        for runs in self.own.values():
            while runs and runs[0][0] < cut:
                runs.pop(0)

    def _base(self, tc: str, g: str) -> float:
        s, n = self._stats(self.all, (tc, g))
        return (s + 0.3 * 50) / (n + 50)

    def log_all(self, store, key, tc: str) -> float:
        """本番の _track_rate と同じ: log(縮小した率 ÷ 場の全馬の率)。"""
        s, n = self._stats(store, key)
        base = self._base(tc, "ALL")
        return math.log(((s + nm.TRACK_SHRINK_K * base) / (n + nm.TRACK_SHRINK_K)) / base)

    def log_grp(self, store, key, tc: str, g: str, la: float) -> float:
        """群の中の率の比。少ないセルは全体の比 la に寄る(差は 0 に近づく)。"""
        s, n = self._stats(store, key)
        base = self._base(tc, g)
        return math.log(((s + nm.TRACK_SHRINK_K * base * math.exp(la)) / (n + nm.TRACK_SHRINK_K)) / base)

    def features(self, race: dict, runners: list[dict], grp: str | None, fronts: list[float]) -> tuple[np.ndarray, np.ndarray, float]:
        """(G[頭数, 5], 全体の枠の値[頭数], 全体の前の値)。grp が None なら G は 0。"""
        tc = race["track_code"]
        cut = _date.fromisoformat(race["date"]).toordinal() - nm.WINDOW_DAYS
        G, waku_all = np.zeros((len(runners), len(G_NAMES))), np.zeros(len(runners))
        front_all = self.log_all(self.front, (tc, "ALL"), tc)
        d_front = d_heavy = 0.0
        if grp:
            heavy_all = self.log_all(self.heavy, (tc, "ALL"), tc)
            d_front = self.log_grp(self.front, (tc, grp), tc, grp, front_all) - front_all
            d_heavy = self.log_grp(self.heavy, (tc, grp), tc, grp, heavy_all) - heavy_all
        z = weight_z([e.get("body_weight") for e in runners])
        for i, e in enumerate(runners):
            post = e.get("post_position")
            if post:
                waku_all[i] = self.log_all(self.waku, (tc, "ALL", post), tc)
            if not grp:
                continue
            runs = [(g, fn) for oo, g, fn in self.own.get(e["horse_id"], ()) if oo >= cut]
            if runs:
                m_all = sum(fn for _, fn in runs) / len(runs)
                ing = [fn for g, fn in runs if g == grp]
                G[i, 0] = (sum(ing) + OWN_K * m_all) / (len(ing) + OWN_K) - m_all
                G[i, 1] = math.log1p(len(ing))
            if post:
                G[i, 2] = self.log_grp(self.waku, (tc, grp, post), tc, grp, waku_all[i]) - waku_all[i]
            G[i, 3] = (fronts[i] - 0.5) * d_front
            G[i, 4] = z[i] * d_heavy
        return G, waku_all, front_all


def going_table(db: Path, front_of: dict[str, dict[str, float]]) -> dict[str, dict]:
    """写しの DB を nar_model と同じ読み方で日付の順に読み、front_of にあるレースの G を返す。
    G = そのレースの馬場の群で作った値、G_first = その日・その場の最初のダートのレースの馬場の群で作った値(朝の版)。"""
    conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    try:
        races = nm._races_until(conn, NAR_LIMIT)
        surf = dict(conn.execute("SELECT race_id, surface FROM races"))
        bw = {(rid, hid): w for rid, hid, w in conn.execute("SELECT race_id, horse_id, body_weight FROM entries WHERE horse_id IS NOT NULL")}
        first: dict[tuple, str | None] = {}
        for rid, d, tc, _dist, cond, _c, _n in races:
            if surf.get(rid) == DIRT:
                first.setdefault((d, tc or rid[4:6]), group_of(cond))
        hist, out, day, cur = GoingHistory(), {}, [], None
        for race, runners in nm._iter_races(conn, races):
            rid, d = race["race_id"], race["date"]
            if d != cur:
                hist.update_day(day)
                day, cur = [], d
            for e in runners:
                e["body_weight"] = bw.get((rid, e["horse_id"]))
            grp = group_of(race["track_condition"])
            day.append((race, runners, grp))
            if rid in front_of:
                fr = [front_of[rid].get(e["horse_id"], 0.5) for e in runners]
                gf = first.get((d, race["track_code"]))
                G, waku_all, front_all = hist.features(race, runners, grp, fr)
                out[rid] = {"keys": [e["horse_id"] for e in runners], "G": G, "G_first": hist.features(race, runners, gf, fr)[0],
                            "waku_all": waku_all, "front_all": front_all, "grp": grp, "grp_first": gf}
        return out
    finally:
        conn.close()


# ---- 読み込み ----------------------------------------------------------------------------------
@dataclass
class Data:
    rows: list  # レースごとの SimpleNamespace(race_id, date, keys, finish, horse_numbers)。日付・race_id の順
    n: np.ndarray  # [R] 頭数
    mask: np.ndarray  # [R, N] 馬のいる枠
    X: np.ndarray  # [R, N, 32] nar_v1 の 32 個
    logq: np.ndarray  # [R, N] 確定単勝の市場の log q
    G: np.ndarray  # [R, N, 5]
    G_first: np.ndarray  # [R, N, 5] 朝の版
    num: np.ndarray  # [R, N] 馬番
    odds: np.ndarray  # [R, N] 確定単勝(枠の外は inf)
    fin: np.ndarray  # [R, N] 着順(中止・枠の外は 99)
    place: np.ndarray  # [R, N] 複勝の払戻(円。無ければ 0。run のときだけ読む)
    track: np.ndarray  # [R]
    month: np.ndarray  # [R]
    grp: np.ndarray  # [R] 群(無ければ "")
    grp_first: np.ndarray  # [R]
    weather: np.ndarray  # [R]
    block: np.ndarray  # [R] 外の塊(学びだけは −1)
    date_id: np.ndarray  # [R] 評価の行の開催日の番号(学びだけは −1)
    n_dates: int
    info: dict = field(default_factory=dict)


@dataclass
class Outcome:
    top: np.ndarray  # [R, 3] 1〜3 着の馬の列の番号(無ければ −1)
    act2: np.ndarray  # [R, N] 2着内
    act3: np.ndarray  # [R, N] 3着内


def window_copy(dst: Path, nar_db: Path, start: str = HIST_FROM, end: str = EVAL[1]) -> dict:
    """load_window_nar の写しをファイルに置く(build_dataset は DB のパスを取るため。phase191 と同じ形)。"""
    if end > NAR_LIMIT:
        raise WindowError(f"地方は {NAR_LIMIT} より後を読まない: end = {end}")
    conn = load_window_nar(start, end, nar_db=nar_db)
    try:
        mx, n = conn.execute("SELECT max(date), count(*) FROM races").fetchone()
        out = sqlite3.connect(dst)
        conn.backup(out)
        out.close()
    finally:
        conn.close()
    if mx and mx > NAR_LIMIT:
        raise WindowError("写しに 2026-06-30 より後の行がある")
    return {"start": start, "end": end, "max_date": mx, "races": int(n)}


def load(nar_db: Path = nm.NAR_DB, jra_dbs=nm.JRA_DBS, with_payouts: bool = False) -> Data:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        db = Path(td) / "nar_window.db"
        winfo = window_copy(db, nar_db)
        rows = nm.build_dataset(end=EVAL[1], nar_db=db, jra_dbs=jra_dbs, rows_from=LEARN[0])
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            meta = {rid: (tc or rid[4:6], s, c, w) for rid, tc, s, c, w in
                    conn.execute("SELECT race_id, track_code, surface, track_condition, weather FROM races")}
            pay: dict[str, dict[int, int]] = defaultdict(dict)
            if with_payouts:
                for rid, comb, yen in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type = ?", (PLACE,)):
                    if str(comb).isdigit():
                        pay[rid][int(comb)] = int(yen or 0)
        finally:
            conn.close()
        keep = sorted((r for r in rows if meta[r.race_id][1] == DIRT and len(r.keys) >= MIN_RUNNERS), key=lambda r: (r.date, r.race_id))
        gt = going_table(db, {r.race_id: dict(zip(r.keys, r.X[:, FRONT].tolist())) for r in keep})
    return assemble(keep, meta, gt, pay, {"window_copy": winfo, "feature_rows": len(rows)})


def assemble(rows: list, meta: dict, gt: dict, pay: dict, info: dict) -> Data:
    R, N = len(rows), max(len(r.keys) for r in rows)
    F = len(nm.FEATURES)
    mask = np.zeros((R, N), dtype=bool)
    X, logq = np.zeros((R, N, F)), np.zeros((R, N))
    G, G1 = np.zeros((R, N, len(G_NAMES))), np.zeros((R, N, len(G_NAMES)))
    num, odds = np.zeros((R, N), dtype=int), np.full((R, N), np.inf)
    fin, place = np.full((R, N), DNF_POSITION, dtype=int), np.zeros((R, N))
    block = np.array([block_of(r.date) for r in rows])
    d_waku = d_style = 0.0
    for i, r in enumerate(rows):
        n, g = len(r.keys), gt[r.race_id]
        if g["keys"] != r.keys:
            raise RuntimeError(f"G の馬の並びが 32 個の行と違う: {r.race_id}")
        mask[i, :n] = True
        X[i, :n] = r.X
        o = np.array([r.win_odds[k] for k in r.keys], dtype=float)
        odds[i, :n] = o
        logq[i, :n] = np.log((1.0 / o) / (1.0 / o).sum())
        G[i, :n], G1[i, :n] = g["G"], g["G_first"]
        num[i, :n] = [r.horse_numbers[k] for k in r.keys]
        fin[i, :n] = [r.finish[k] for k in r.keys]
        place[i, :n] = [pay.get(r.race_id, {}).get(int(x), 0) for x in num[i, :n]]
        d_waku = max(d_waku, float(np.abs(g["waku_all"] - r.X[:, WAKU]).max()))
        d_style = max(d_style, float(np.abs((r.X[:, FRONT] - 0.5) * g["front_all"] - r.X[:, STYLE]).max()))
    if max(d_waku, d_style) > 1e-9:
        raise RuntimeError(f"G の積む順が本番の履歴と合わない(枠 {d_waku:.2e}・脚質 {d_style:.2e})")
    dates = sorted({r.date for r, b in zip(rows, block) if b >= 0})
    did = {d: j for j, d in enumerate(dates)}
    light = [SimpleNamespace(race_id=r.race_id, date=r.date, keys=list(r.keys), finish=dict(r.finish),
                             horse_numbers=dict(r.horse_numbers)) for r in rows]
    return Data(rows=light, n=mask.sum(1), mask=mask, X=X, logq=logq, G=G, G_first=G1, num=num, odds=odds, fin=fin, place=place,
                track=np.array([meta[r.race_id][0] for r in rows]), month=np.array([int(r.date[5:7]) for r in rows]),
                grp=np.array([gt[r.race_id]["grp"] or "" for r in rows]),
                grp_first=np.array([gt[r.race_id]["grp_first"] or "" for r in rows]),
                weather=np.array([meta[r.race_id][3] or "" for r in rows]), block=block,
                date_id=np.array([did.get(r.date, -1) for r in rows]), n_dates=len(dates),
                info={**info, "align_max_diff": {"waku": d_waku, "style": d_style}, "races": R, "max_runners": N})


def real_outcome(data: Data) -> Outcome:
    """実際の 1〜3 着(本番の当てはめと同じ並べ方: 着順 → 馬番。中止は入れない)。"""
    top = np.full((len(data.rows), 3), -1, dtype=int)
    for i, r in enumerate(data.rows):
        order = sorted((j for j, k in enumerate(r.keys) if r.finish[k] < DNF_POSITION),
                       key=lambda j: (r.finish[r.keys[j]], r.horse_numbers.get(r.keys[j], 0)))[:3]
        top[i, :len(order)] = order
    return Outcome(top=top, act2=data.mask & (data.fin <= 2), act3=data.mask & (data.fin <= 3))


# ---- 着順の見込み(本番と同じ式を、レースをまとめて) ----------------------------------------------------
def _pw(p: np.ndarray, mask: np.ndarray, lam: float) -> np.ndarray:
    x = np.where(mask, np.power(np.clip(p, EPS, None), lam), 0.0)
    return x / x.sum(1, keepdims=True)


def _top2_parts(p: np.ndarray, mask: np.ndarray, lam2: float):
    q = _pw(p, mask, lam2)
    u = p / np.clip(1.0 - q, EPS, None)
    return q, u, p + q * (u.sum(1, keepdims=True) - u)


def _top3_from_parts(p, mask, q, u, top2, lam3: float, num: np.ndarray | None = None) -> np.ndarray:
    if num is None:
        num = u[:, :, None] * q[:, None, :]
        i = np.arange(p.shape[1])
        num[:, i, i] = 0.0
    r = _pw(p, mask, lam3)
    W = num / np.clip(1.0 - r[:, :, None] - r[:, None, :], EPS, None)
    return top2 + r * (W.sum((1, 2))[:, None] - W.sum(2) - W.sum(1))


def harville_top23(p: np.ndarray, mask: np.ndarray, lam2: float, lam3: float) -> tuple[np.ndarray, np.ndarray]:
    """連対率・3着内率(probabilities.compute_finish_probabilities と同じ式。p[R, N] は枠の外が 0)。"""
    q, u, top2 = _top2_parts(p, mask, lam2)
    return top2, _top3_from_parts(p, mask, q, u, top2, lam3)


def sum_to(p: np.ndarray, mask: np.ndarray, total: float = 3.0, cap: float = CAP) -> np.ndarray:
    """nar_model._sum_to をレースをまとめて: 合計を total に。上限で止めた馬を除いて残りに配り直す。"""
    p = np.where(mask, p, 0.0)
    fixed = np.zeros_like(mask)
    done = np.zeros(len(p), dtype=bool)
    for _ in range(p.shape[1] + 1):
        free = mask & ~fixed
        s = (p * free).sum(1)
        act = ~done & (s > 0)
        if not act.any():
            break
        rest = total - (p * fixed).sum(1)
        scale = np.where(act, rest / np.where(s > 0, s, 1.0), 1.0)
        p = np.where(free & act[:, None], p * scale[:, None], p)
        over = free & act[:, None] & (p > cap)
        p[over] = cap
        fixed |= over
        done |= ~over.any(1)
    return p


def top3_logistic(top2: np.ndarray, top3: np.ndarray, mask: np.ndarray, a: float, b: float) -> np.ndarray:
    """nar_model.top3_from_win の方法2(ロジスティックの補正 → 合計 3 → 連対率を下回らない)。"""
    t = np.clip(top3, 1e-6, 1 - 1e-6)
    p = 1.0 / (1.0 + np.exp(-(a + b * np.log(t / (1 - t)))))
    return np.maximum(sum_to(p, mask), np.minimum(top2, CAP))


def fit_calibration(p: np.ndarray, mask: np.ndarray, act2: np.ndarray, act3: np.ndarray) -> dict:
    """nar_model.fit_top3_calibration の方法2 と同じ順・同じ損失・同じ探し方(λ2 → λ3 → a・b)。"""
    from scipy.optimize import minimize, minimize_scalar

    a2, a3 = act2[mask].astype(float), act3[mask].astype(float)
    lam2 = float(minimize_scalar(lambda x: nm._binary_ll(_top2_parts(p, mask, x)[2][mask], a2), bounds=nm._LAM_BOUNDS, method="bounded").x)
    q, u, top2 = _top2_parts(p, mask, lam2)
    num = u[:, :, None] * q[:, None, :]
    i = np.arange(p.shape[1])
    num[:, i, i] = 0.0
    lam3 = float(minimize_scalar(lambda x: nm._binary_ll(_top3_from_parts(p, mask, q, u, top2, x, num)[mask], a3),
                                 bounds=nm._LAM_BOUNDS, method="bounded").x)
    top3 = _top3_from_parts(p, mask, q, u, top2, lam3, num)
    res = minimize(lambda ab: nm._binary_ll(top3_logistic(top2, top3, mask, ab[0], ab[1])[mask], a3), x0=np.array([0.0, 1.0]),
                   method="Nelder-Mead", options={"xatol": 1e-4, "fatol": 1e-7})
    return {"lam2": lam2, "lam3": lam3, "a": float(res.x[0]), "b": float(res.x[1])}


def draw_outcome(p: np.ndarray, mask: np.ndarray, lam2: float, lam3: float, rng) -> Outcome:
    """引き直し: 1 着は勝率、2・3 着は λ2・λ3 を入れた Harville で順に引く。"""
    R, N = p.shape
    ar = np.arange(R)

    def pick(w):
        c = np.cumsum(w, axis=1)
        return np.minimum((c <= (rng.random(R) * c[:, -1])[:, None]).sum(1), N - 1)

    pc = np.clip(p, EPS, None)
    first = pick(np.where(mask, p, 0.0))
    q = np.where(mask, pc ** lam2, 0.0)
    q[ar, first] = 0.0
    second = pick(q)
    r = np.where(mask, pc ** lam3, 0.0)
    r[ar, first] = 0.0
    r[ar, second] = 0.0
    third = pick(r)
    act2, act3 = np.zeros((R, N), dtype=bool), np.zeros((R, N), dtype=bool)
    act2[ar, first] = act2[ar, second] = True
    act3[ar, first] = act3[ar, second] = act3[ar, third] = True
    return Outcome(top=np.stack([first, second, third], axis=1), act2=act2, act3=act3)


# ---- 当てはめ(腕 × 塊) ------------------------------------------------------------------------
def arm_matrix(data: Data, arm: str, g_cols: list[int]) -> tuple[np.ndarray, list[str]]:
    """腕の列。2a = 市場 + 32 個、2b = 32 個。_full は G、_first は朝の版の G、_c<j> は G の 1 列だけ。"""
    kind, tail = arm.split("_", 1)
    parts, names = [], []
    if kind == "2a":
        parts.append(data.logq[:, :, None])
        names.append("log_q")
    parts.append(data.X)
    names += list(nm.FEATURES)
    if tail != "base":
        src = data.G_first if tail == "first" else data.G
        cols = [int(tail[1:])] if tail.startswith("c") else list(g_cols)
        parts.append(src[:, :, cols])
        names += [G_NAMES[j] + ("_first" if tail == "first" else "") for j in cols]
    return np.concatenate(parts, axis=2), names


def fit_win(data: Data, sel: np.ndarray, X: np.ndarray, names: list[str], l2: float, out: Outcome | None) -> ConditionalLogit:
    """本番と同じ当てはめ。out が None なら実際の着順、あれば引き直した着順(1〜3 着だけを使う)。"""
    races = []
    for i in sel:
        r = data.rows[i]
        fin = r.finish
        if out is not None:
            fin = dict.fromkeys(r.keys, 9)
            for pos, j in enumerate(out.top[i]):
                fin[r.keys[j]] = pos + 1
        races.append(SimpleNamespace(X=X[i, :data.n[i]], keys=r.keys, finish=fin, horse_numbers=r.horse_numbers))
    return fit_conditional_logit(races, l2, feature_names=names, stage_weights=STAGE_WEIGHTS)


def win_probs(model: ConditionalLogit, X: np.ndarray, mask: np.ndarray) -> np.ndarray:
    w = np.array(model.coef) / np.array(model.std)
    s = X @ w - float(np.array(model.mean) @ w)
    s = np.where(mask, s, -np.inf)
    e = np.exp(s - s.max(1, keepdims=True))
    return e / e.sum(1, keepdims=True)


def fit_arm(data: Data, X: np.ndarray, names: list[str], l2: float, out: Outcome, real: bool) -> dict:
    """塊ごとに、その塊を外した行(学びだけの行を含む)で当てはめ、その塊の行に勝率と 3着内率を付ける。"""
    p_all, p3_all, cals = np.full(data.mask.shape, np.nan), np.full(data.mask.shape, np.nan), []
    for b in range(len(BLOCKS)):
        test = data.block == b
        train = ~test
        model = fit_win(data, np.flatnonzero(train), X, names, l2, None if real else out)
        p = win_probs(model, X, data.mask)
        cal = fit_calibration(p[train], data.mask[train], out.act2[train], out.act3[train])
        t2, t3 = harville_top23(p[test], data.mask[test], cal["lam2"], cal["lam3"])
        p_all[test], p3_all[test] = p[test], top3_logistic(t2, t3, data.mask[test], cal["a"], cal["b"])
        cals.append(cal)
    return {"p": p_all, "p3": p3_all, "cal": cals}


def _hll(p3: np.ndarray, act: np.ndarray) -> np.ndarray:
    p = np.clip(p3, 1e-9, 1 - 1e-9)
    return -(act * np.log(p) + (1 - act) * np.log(1 - p))


def boot_ratio(num: np.ndarray, den: np.ndarray, date_id: np.ndarray, n_dates: int, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """Σnum ÷ Σden × 1000 と、開催日で振った 95% 区間。"""
    nd = np.bincount(date_id, weights=num, minlength=n_dates)
    dd = np.bincount(date_id, weights=den, minlength=n_dates)
    M = np.random.default_rng(seed).multinomial(n_dates, np.full(n_dates, 1.0 / n_dates), size=n_boot)
    lo, hi = np.percentile((M @ nd) / (M @ dd) * 1000, [2.5, 97.5])
    return {"x1000": float(nd.sum() / dd.sum() * 1000), "ci95": [float(lo), float(hi)]}


def compare(data: Data, base: dict, full: dict, out: Outcome, n_boot: int = N_BOOT) -> dict:
    """Δ3(3着内の対数損失の差 ×1000/頭、正 = 足した側が良い)・塊ごと・Δw(勝ちの尤度の差 ×1000/レース)。"""
    ev = data.block >= 0
    m = data.mask & ev[:, None]
    diff = np.where(m, _hll(np.where(m, base["p3"], 0.5), out.act3) - _hll(np.where(m, full["p3"], 0.5), out.act3), 0.0)
    num, den = diff.sum(1), m.sum(1).astype(float)
    res = boot_ratio(num[ev], den[ev], data.date_id[ev], data.n_dates, n_boot)
    res["blocks_x1000"] = [float(num[data.block == b].sum() / den[data.block == b].sum() * 1000) for b in range(len(BLOCKS))]
    idx = np.flatnonzero(ev)
    w = out.top[idx, 0]
    res["dw_x1000"] = float((np.log(full["p"][idx, w]) - np.log(base["p"][idx, w])).mean() * 1000)
    res["blocks_pos"] = int(sum(x > 0 for x in res["blocks_x1000"]))
    res["promising"] = bool(res["ci95"][0] > 0 and res["blocks_pos"] >= len(BLOCKS) - 1 and res["dw_x1000"] > 0)
    return res


def read_main2(res: dict, detect_low: float | None) -> str:
    """設計 4 章の読み。"""
    if res["promising"]:
        return "P-有望"
    if res["ci95"][0] > 0:
        return "判定できない"
    if detect_low is not None and detect_low < LINE_WEAK:
        return "判定できない"
    return "見込みなし" if res["x1000"] <= 0 else "差を確認できない"


# ---- 主 1: 層の中の差 ---------------------------------------------------------------------------
def strat_diff(val: np.ndarray, strata: np.ndarray, side: np.ndarray, date_id: np.ndarray, n_dates: int,
               n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """層の中の(side = 1 の平均 − side = 0 の平均)を、層の side = 1 の件数で重み付けした平均(pt)。
    side < 0 の行と、どちらかの側が無い層は外す。区間は開催日で振った 95%。"""
    keep = side >= 0
    ids, inv = np.unique(strata[keep], return_inverse=True)
    S = len(ids)
    cell = inv * 2 + side[keep]
    sums, cnts = np.zeros((n_dates, S * 2)), np.zeros((n_dates, S * 2))
    np.add.at(sums, (date_id[keep], cell), val[keep])
    np.add.at(cnts, (date_id[keep], cell), 1.0)

    def stat(su, cn):
        su, cn = su.reshape(su.shape[:-1] + (S, 2)), cn.reshape(cn.shape[:-1] + (S, 2))
        ok = (cn[..., 0] > 0) & (cn[..., 1] > 0)
        diff = su[..., 1] / np.where(ok, cn[..., 1], 1.0) - su[..., 0] / np.where(ok, cn[..., 0], 1.0)
        w = np.where(ok, cn[..., 1], 0.0)
        tot = w.sum(-1)
        return np.where(tot > 0, (np.where(ok, diff, 0.0) * w).sum(-1) / np.where(tot > 0, tot, 1.0), np.nan) * 100, ok.sum(-1)

    point, used = stat(sums.sum(0), cnts.sum(0))
    M = np.random.default_rng(seed).multinomial(n_dates, np.full(n_dates, 1.0 / n_dates), size=n_boot)
    boots = stat(M @ sums, M @ cnts)[0]
    lo, hi = (np.nanpercentile(boots, [2.5, 97.5]) if S and np.isfinite(boots).any() else (np.nan, np.nan))
    tot = cnts.sum(0).reshape(S, 2)
    return {"pt": float(point), "ci95": [float(lo), float(hi)], "strata_used": int(used), "strata": S,
            "n_side1": int(tot[:, 1].sum()) if S else 0, "n_side0": int(tot[:, 0].sum()) if S else 0}


def latest_iso(path: Path = TOP3_DISPLAY) -> dict | None:
    """今の画面の 3着内率の表示の補正(一番新しい版)。過去のレースにも今の版を当てる。"""
    vers = json.loads(path.read_text(encoding="utf-8")).get("versions", [])
    return max(vers, key=lambda v: v["from"])["iso"] if vers else None


def production(data: Data, art, iso: dict | None) -> dict:
    """今の予想を評価の行に当てる(本番の関数)。◎ = 画面と同じ(補正の後の 3着内率が最大。同じなら勝率・馬番の小さい方)。"""
    model = ConditionalLogit(**art.model)
    tau = art.calibration.get("tau", 1.0)
    R, N = data.mask.shape
    win, hon, fav, p3h = np.zeros((R, N)), np.full(R, -1), np.full(R, -1), np.full(R, np.nan)
    for i in np.flatnonzero(data.block >= 0):
        n = data.n[i]
        x = data.X[i, :n]
        w = nm.apply_tau(model.win_probabilities(x), tau)
        t2, t3 = nm.finish_probs(w, art.calibration, x)
        if iso is not None:
            t2, t3 = nar_display.apply_top3_display(w, t2, t3, iso)
        t3 = np.asarray(t3, dtype=float)
        win[i, :n] = w
        hon[i] = max(range(n), key=lambda j: (t3[j], w[j], -data.num[i, j]))
        fav[i] = min(range(n), key=lambda j: (data.odds[i, j], data.num[i, j]))
        p3h[i] = t3[hon[i]]
    return {"win": win, "hon": hon, "fav": fav, "p3h": p3h}


def main1_values(data: Data, prod: dict, act3: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """d = [◎ が 3着内] − [1 番人気が 3着内]、e = [◎ が 3着内] − ◎ の 3着内率(評価の行。ほかは nan)。"""
    idx = np.flatnonzero(data.block >= 0)
    d, e = np.full(len(data.rows), np.nan), np.full(len(data.rows), np.nan)
    h = act3[idx, prod["hon"][idx]].astype(float)
    d[idx] = h - act3[idx, prod["fav"][idx]].astype(float)
    e[idx] = h - prod["p3h"][idx]
    return d, e


def main1_stats(data: Data, d: np.ndarray, e: np.ndarray, n_boot: int = N_BOOT) -> dict:
    """崩れ D・鋭さ S(場 × 暦の月の層、道悪 − 良)と、場の 2 群ごと・雨の差。"""
    ev = data.block >= 0
    side = np.where(np.isin(data.grp, ("稍重", "重不良")), 1, np.where(data.grp == GOOD, 0, -1))
    strata = np.array([f"{t}|{m}" for t, m in zip(data.track, data.month)])
    vside = np.array([venue_side(t) for t in data.track])
    out = {}
    for name, val in (("D", d), ("S", e)):
        out[name] = strat_diff(val[ev], strata[ev], side[ev], data.date_id[ev], data.n_dates, n_boot)
        for v in ("良", "稍重以上"):
            sel = ev & (vside == v)
            out[f"{name}_場の時計のかかる側が{v}"] = strat_diff(val[sel], strata[sel], side[sel], data.date_id[sel], data.n_dates, n_boot)
    rain = np.where(np.isin(data.weather, RAIN), 1, np.where(np.isin(data.weather, DRY), 0, -1))
    sel = ev & (data.grp != "")
    st3 = np.array([f"{s}|{g}" for s, g in zip(strata, data.grp)])
    out["rain_e"] = strat_diff(e[sel], st3[sel], rain[sel], data.date_id[sel], data.n_dates, n_boot)
    return out


def read_break(st: dict, groups: list[dict], L: float) -> str:
    lo, hi = st["ci95"]
    r = "崩れは無い" if lo > -L else ("崩れ" if hi < 0 and st["pt"] <= -L else "判定できない")
    if r == "崩れは無い" and not all(math.isfinite(g["pt"]) and g["pt"] > -L for g in groups):
        return "判定できない"
    return r


def read_sharp(st: dict, groups: list[dict], Ls: float) -> str:
    lo, hi = st["ci95"]
    if abs(st["pt"]) >= Ls and (lo > 0 or hi < 0):
        return "ずれ"
    if lo > -Ls and hi < Ls:
        return "ずれは小さい" if all(math.isfinite(g["pt"]) and abs(g["pt"]) < Ls for g in groups) else "判定できない"
    return "判定できない"


def next_step(r_break: str, r_sharp: str, r2a: str, r2b: str) -> str:
    """設計 7 章(run の前に固定)。画面の数字は市場を読まないので、画面の根拠は 2b。"""
    bad = r_break == "崩れ" or r_sharp == "ずれ"
    if r2b == "P-有望":
        return ("発走前の画面の数字の足し引き(順位)の設計を相談(" + ("市場にも無い分" if r2a == "P-有望" else "市場には入っている")
                + ")" + ("。鋭さの直しも同じ設計で" if bad else ""))
    if r2a == "P-有望":
        return "画面は替えずに相談(市場にだけ効く分は画面の数字の根拠にならない)"
    if "判定できない" in (r2a, r2b) or "回さない" in (r2a, r2b):
        return "前向きの記録(発走前の馬場)で数える設計を相談"
    if bad:
        return "鋭さの直しだけ(phase297 の形)を相談"
    if r_break == "崩れは無い" and r_sharp == "ずれは小さい":
        return "閉じる(画面の天候・馬場の行と記録は残す)"
    return "相談(主 1 が判定できない)"


# ---- counts の部品 ------------------------------------------------------------------------------
def wilson_low(k: int, n: int, z: float = 1.959964) -> float:
    ph = k / n
    return (ph + z * z / (2 * n) - z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def r2_on_32(data: Data) -> dict:
    """G の各列を 32 個で説明できる割合(評価の行)。"""
    m = data.mask & (data.block >= 0)[:, None]
    A = np.hstack([data.X[m], np.ones((int(m.sum()), 1))])
    out = {}
    for j, name in enumerate(G_NAMES):
        y = data.G[m][:, j]
        res = y - A @ np.linalg.lstsq(A, y, rcond=None)[0]
        out[name] = float(1 - res.var() / y.var()) if y.var() > 0 else None
    return out


def table_counts(data: Data) -> dict:
    out: dict = {"blocks": {}, "weather_by_group": defaultdict(lambda: defaultdict(int)), "first_differs": {}, "g_by_block": {}}
    for b in range(-1, len(BLOCKS)):
        sel = data.block == b
        name = "学びだけ" if b < 0 else f"塊{b + 1}"
        out["blocks"][name] = {"races": int(sel.sum()), "horses": int(data.n[sel].sum()),
                               "by_group": {g or "欠け": int((data.grp[sel] == g).sum()) for g in GROUPS + ("",)},
                               "by_track": {TRACKS.get(t, t): {g or "欠け": int(((data.track == t) & sel & (data.grp == g)).sum())
                                                               for g in GROUPS + ("",)} for t in sorted(set(data.track[sel]))}}
        known = sel & (data.grp != "")
        out["first_differs"][name] = float((data.grp[known] != data.grp_first[known]).mean()) if known.any() else None
        m = data.mask[sel]
        gg = data.G[sel][m]
        out["g_by_block"][name] = {"no_run_in_group_share": float((gg[:, 1] == 0).mean()),
                                   **{n: {"nonzero_share": float((gg[:, j] != 0).mean()),
                                          "q05_50_95": [float(x) for x in np.percentile(gg[:, j], [5, 50, 95])]} for j, n in enumerate(G_NAMES)}}
    for w, g in zip(data.weather, data.grp):
        out["weather_by_group"][w or "欠け"][g or "欠け"] += 1
    out["weather_by_group"] = {k: dict(v) for k, v in out["weather_by_group"].items()}
    return out


def sim_width(data: Data, prod: dict, lam2: float, lam3: float, n_boot: int = N_BOOT) -> dict:
    """D・S の区間の幅の見込み(今の予想の見込みで着順を引き直す。実際の着順は使わない)。"""
    out = {"D": [], "S": []}
    learn = (data.block < 0)[:, None] & data.mask  # 学びだけの行は今の予想を付けていないので、等しい勝率で埋める(D・S には入らない)
    p = np.where(learn, 1.0 / np.maximum(data.n, 1)[:, None], np.where(data.mask, prod["win"], 0.0))
    for seed in WIDTH_SEEDS:
        sim = draw_outcome(p, data.mask, lam2, lam3, np.random.default_rng([306, 1, seed]))
        st = main1_stats(data, *main1_values(data, prod, sim.act3), n_boot)
        for k in out:
            out[k].append(round(st[k]["ci95"][1] - st[k]["ci95"][0], 3))
    return out


def plant_delta(data: Data, col: str, good: float) -> np.ndarray:
    """植える対象: 列の良い側の 1/5 に +1、悪い側の 1/5 に −1(0 の馬は対象にしない)。"""
    g = data.G[:, :, G_NAMES.index(col)] * good
    lo, hi = np.percentile(g[data.mask], [20, 80])
    return np.where(data.mask & (g >= hi) & (g > 0), 1.0, 0.0) - np.where(data.mask & (g <= lo) & (g < 0), 1.0, 0.0)


def planted_probs(s: np.ndarray, delta: np.ndarray, c: float, mask: np.ndarray) -> np.ndarray:
    x = np.where(mask, s + c * delta, -np.inf)
    e = np.exp(x - x.max(1, keepdims=True))
    return e / e.sum(1, keepdims=True)


def solve_c(s: np.ndarray, delta: np.ndarray, mask: np.ndarray, lam2: float, lam3: float, pt: float = PLANT_PT) -> float:
    """対象の馬の 3着内率が平均で pt 動く c(二分法)。"""
    base = harville_top23(planted_probs(s, delta, 0.0, mask), mask, lam2, lam3)[1]
    tgt = delta != 0
    lo, hi = 0.0, 1.0
    for _ in range(30):
        c = (lo + hi) / 2
        shift = np.abs(harville_top23(planted_probs(s, delta, c, mask), mask, lam2, lam3)[1] - base)[tgt].mean()
        lo, hi = (c, hi) if shift < pt else (lo, c)
    return (lo + hi) / 2


_W: dict = {}


def _worker_init(path: str) -> None:
    with open(path, "rb") as f:
        _W.update(pickle.load(f))


def sim_one(task: tuple[int, int]) -> dict:
    """引き直し 1 回: 植えた世界で着順を引き、2a・2b の手順をそのまま当てて P-有望 になったか。"""
    k, seed = task
    data, pl = _W["data"], _W["plants"][k]
    out = draw_outcome(planted_probs(_W["s_world"], pl["delta"], pl["c"], data.mask), data.mask, _W["lam2"], _W["lam3"],
                       np.random.default_rng([306, 2, k, seed]))
    res = {}
    for name, (b, f) in PAIRS.items():
        fb = fit_arm(data, *arm_matrix(data, b, _W["g_cols"]), _W["l2"], out, real=False)  # 腕の行列は使うたびに作る(メモリを抑える)
        ff = fit_arm(data, *arm_matrix(data, f, _W["g_cols"]), _W["l2"], out, real=False)
        res[name] = compare(data, fb, ff, out, _W["n_boot"])["promising"]
    return {"plant": k, "seed": seed, **res}


def world(data: Data, l2: float, g_cols: list[int]) -> np.ndarray:
    """引き直しの世界の強さ(「市場 + 32 個」を学びと評価の行の全部で当てた点)。"""
    X, names = arm_matrix(data, "2a_base", g_cols)
    model = fit_win(data, np.arange(len(data.rows)), X, names, l2, None)
    w = np.array(model.coef) / np.array(model.std)
    return X @ w - float(np.array(model.mean) @ w)


def detection(data: Data, l2: float, g_cols: list[int], lam2: float, lam3: float, workers: int, sim_n: int = SIM_N,
              n_boot: int = N_BOOT, log=print) -> dict:
    s = world(data, l2, g_cols)
    plants = []
    for col, good in PLANTS:
        delta = plant_delta(data, col, good)
        plants.append({"col": col, "delta": delta, "c": solve_c(s, delta, data.mask, lam2, lam3),
                       "target_share": float((delta != 0)[data.mask].mean())})
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        path = str(Path(td) / "sim.pkl")
        with open(path, "wb") as f:
            pickle.dump({"data": data, "s_world": s, "plants": plants, "l2": l2, "g_cols": g_cols, "lam2": lam2, "lam3": lam3,
                         "n_boot": n_boot}, f, protocol=pickle.HIGHEST_PROTOCOL)
        tasks = [(k, seed) for k in range(len(plants)) for seed in range(sim_n)]
        if workers <= 1:
            _worker_init(path)
            results = [sim_one(t) for t in tasks]
        else:
            with ProcessPoolExecutor(max_workers=workers, initializer=_worker_init, initargs=(path,)) as ex:
                results = []
                for r in ex.map(sim_one, tasks):
                    results.append(r)
                    if len(results) % 10 == 0:
                        log(f"  引き直し {len(results)}/{len(tasks)}")
    out = {"plants": [{"col": p["col"], "c": p["c"], "target_share": p["target_share"]} for p in plants], "sim_n": sim_n, "by": {}}
    for name in PAIRS:
        rows = []
        for k, p in enumerate(plants):
            hit = sum(r[name] for r in results if r["plant"] == k)
            rows.append({"col": p["col"], "hit": int(hit), "share": hit / sim_n, "wilson_low": wilson_low(hit, sim_n)})
        out["by"][name] = {"plants": rows, "detect_low": min(r["wilson_low"] for r in rows)}
    return out


def self_check(data: Data, art) -> dict:
    """速い版(レースをまとめた計算)が本番の関数と合うか。学びだけの行の先頭 300 レースで、今の予想の勝率を使う。"""
    model = ConditionalLogit(**art.model)
    idx = np.flatnonzero(data.block < 0)[:300]
    p = np.zeros((len(idx), data.mask.shape[1]))
    wins, rows = [], []
    for a, i in enumerate(idx):
        n = data.n[i]
        w = nm.apply_tau(model.win_probabilities(data.X[i, :n]), art.calibration.get("tau", 1.0))
        p[a, :n] = w
        wins.append(w)
        rows.append(data.rows[i])
    m, out = data.mask[idx], real_outcome(data)
    cal = art.calibration
    t2, t3 = harville_top23(p, m, cal["lam2"], cal["lam3"])
    fast = top3_logistic(t2, t3, m, cal["a"], cal["b"])
    d_top3 = max(float(np.abs(fast[a, :len(w)] - nm.top3_from_win(w, cal)).max()) for a, w in enumerate(wins))
    mine = fit_calibration(p, m, out.act2[idx], out.act3[idx])
    ref = nm.fit_top3_calibration(wins, rows, method=nm.METHOD_LOGISTIC)
    d_fit = max(abs(mine[k] - ref[k]) for k in ("lam2", "lam3", "a", "b"))
    res = {"races": int(len(idx)), "top3_max_diff": d_top3, "calibration_max_diff": d_fit}
    if d_top3 > 1e-9 or d_fit > 1e-3:  # 式が同じなら 3着内率は丸めの差だけ。λ・a・b は探し方の打ち切り(1e-4)の幅まで
        raise RuntimeError(f"速い版が本番の関数と合わない: {res}")
    return res


# ---- 守り --------------------------------------------------------------------------------------
class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def commit_free_gb() -> float | None:
    try:
        s = _MemStatus()
        s.dwLength = ctypes.sizeof(_MemStatus)
        return round(s.ullAvailPageFile / 2 ** 30, 1) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else None
    except (AttributeError, OSError):
        return None


def resource_guard(off_hours: bool, now: datetime | None = None) -> dict:
    now = now or datetime.now(JST)
    night = not (QUIET_FROM <= now.time() < QUIET_TO)
    if not off_hours and now.weekday() >= 5:
        raise SystemExit("土日(開催日)は動かさない")
    if not off_hours and night:
        raise SystemExit("21:30〜07:30 はパドックの夜の処理の時間なので動かさない")
    if off_hours and night and not PADDOCK_STOP.exists():
        raise SystemExit("夜に動かすときは、先にパドックの夜の処理を data/paddock/STOP で止める")
    free = commit_free_gb()
    if free is not None and free < MIN_COMMIT_GB:
        raise SystemExit(f"確約の残りが {free}GB(< {MIN_COMMIT_GB}GB)。他の重い処理が終わってから")
    return {"checked_at": now.isoformat(timespec="seconds"), "commit_free_gb": free, "off_hours": off_hours}


def _sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def code_hashes() -> dict:
    return {str(p.relative_to(ROOT)).replace("\\", "/"): _sha(p) for p in CODE_FILES}


def git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def git_dirty() -> bool:
    try:
        paths = [str(p.relative_to(ROOT)).replace("\\", "/") for p in CODE_FILES]
        return bool(subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True,
                                   check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def data_hashes(data: Data, prod: dict | None = None) -> dict:
    """入力の指紋: レースと塊の割り当て・塊ごとの件数・G の値・(あれば)◎ と 1 番人気と見込み。"""
    h = hashlib.sha256("\n".join(f"{r.race_id}:{b}" for r, b in zip(data.rows, data.block)).encode()).hexdigest()
    g = hashlib.sha256(np.round(data.G, 10).tobytes() + np.round(data.G_first, 10).tobytes()).hexdigest()
    out = {"race_id_sha256": h, "g_sha256": g,
           "block_counts": {str(b): [int((data.block == b).sum()), int(data.n[data.block == b].sum())] for b in range(-1, len(BLOCKS))}}
    if prod is not None:
        idx = np.flatnonzero(data.block >= 0)
        out["main1_sha256"] = hashlib.sha256(json.dumps([[data.rows[i].race_id, int(data.num[i, prod["hon"][i]]),
                                                          int(data.num[i, prod["fav"][i]]), round(float(prod["p3h"][i]), 10)]
                                                         for i in idx]).encode()).hexdigest()
    return out


def ledger_guard(text: str) -> None:
    at6 = text.find(LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK), (text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0)
    if n_all != 1 or n6 != 1:
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")


def run_ready(out_dir: Path, ledger_text: str, counts: dict, now: dict) -> None:
    """run の前の守り: 開始の行がちょうど 1 つ・出力がまだ無い・counts の時点と件数・入力・コードが同じ。"""
    if (out_dir / "run_started.json").exists() or (out_dir / "run.json").exists():
        raise SystemExit("run_started.json か run.json が既にある(run は 1 回だけ)")
    ledger_guard(ledger_text)
    for key in ("race_id_sha256", "g_sha256", "block_counts", "main1_sha256", "code_sha256"):
        if counts.get(key) != now.get(key):
            raise SystemExit(f"counts の時点と違う: {key}")


def _write(out_dir: Path, name: str, obj) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


# ---- 入口 --------------------------------------------------------------------------------------
def _prepare(with_payouts: bool, nar_db: Path, jra_dbs, log=print):
    t0 = time.monotonic()
    art = nm.load_artifact()
    if art is None:
        raise RuntimeError("config/nar_model.json が読めない")
    data = load(nar_db, jra_dbs, with_payouts)
    log(f"読み込み {time.monotonic() - t0:.0f} 秒(レース {len(data.rows)}・最大 {data.mask.shape[1]} 頭)")
    prod = production(data, art, latest_iso())
    return art, data, prod


def run_estimate(nar_db: Path = nm.NAR_DB, jra_dbs=nm.JRA_DBS, workers: int = 4) -> dict:
    """所要の見込み: 読み込みと、引き直し 1 回(数えには使わない乱数)の秒数。成績は出さない・何も書かない。"""
    guard = resource_guard(False)
    t0 = time.monotonic()
    art, data, _prod = _prepare(False, nar_db, jra_dbs)
    t_load = time.monotonic() - t0
    l2, cal = float(art.model["l2"]), art.calibration
    g_cols = list(range(len(G_NAMES)))
    t1 = time.monotonic()
    s = world(data, l2, g_cols)
    delta = plant_delta(data, *PLANTS[0])
    c = solve_c(s, delta, data.mask, cal["lam2"], cal["lam3"])
    t_world = time.monotonic() - t1
    _W.update({"data": data, "s_world": s, "plants": [{"delta": delta, "c": c}], "l2": l2, "g_cols": g_cols, "lam2": cal["lam2"],
               "lam3": cal["lam3"], "n_boot": N_BOOT})
    t2 = time.monotonic()
    sim_one((0, 10_000))
    t_sim = time.monotonic() - t2
    n_sim = SIM_N * len(PLANTS)
    return {"guard": guard, "races": len(data.rows), "max_runners": int(data.mask.shape[1]), "load_sec": round(t_load),
            "world_sec": round(t_world), "one_replicate_sec": round(t_sim),
            "counts_estimate_min": round((t_load + t_world + n_sim * t_sim / max(workers, 1) * 1.3) / 60),
            "run_estimate_min": round((t_load + t_sim / 4 * 11) / 60), "workers": workers, "commit_free_gb_after": commit_free_gb()}


def run_counts(out_dir: Path = OUT_DIR, nar_db: Path = nm.NAR_DB, jra_dbs=nm.JRA_DBS, workers: int = 4, off_hours: bool = False,
               sim_n: int = SIM_N, n_boot: int = N_BOOT, check: bool = True, log=print) -> dict:
    if (out_dir / "counts.json").exists():
        raise SystemExit("counts.json が既にある(線と見つかる割合を変えないため 1 回だけ)")
    guard = None
    if check:
        if git_dirty():
            raise SystemExit("使うコード・config に未コミットの変更がある")
        guard = resource_guard(off_hours)
    t0 = time.monotonic()
    art, data, prod = _prepare(False, nar_db, jra_dbs, log)
    l2, cal = float(art.model["l2"]), art.calibration
    r2 = r2_on_32(data)
    g_cols = [j for j, n in enumerate(G_NAMES) if r2[n] is None or r2[n] < R2_DROP]
    out = {"started_at": now_iso(), "commit": git_head(), "guard": guard, "code_sha256": code_hashes(), **data_hashes(data, prod),
           "load": data.info, "self_check": self_check(data, art), "l2": l2, "tables": table_counts(data), "r2_on_32": r2,
           "g_cols": [G_NAMES[j] for j in g_cols], "tests_count": 4 + 2 + len(g_cols) + 1 + 4,
           "honmei_is_favorite_share": float((prod["hon"] == prod["fav"])[data.block >= 0].mean()),
           "width_sim_pt": sim_width(data, prod, cal["lam2"], cal["lam3"], n_boot)}
    log(f"件数・幅の見込みまで {time.monotonic() - t0:.0f} 秒。見つかる割合の引き直しを始める")
    out["detection"] = detection(data, l2, g_cols, cal["lam2"], cal["lam3"], workers, sim_n, n_boot, log)
    out["elapsed_sec"] = round(time.monotonic() - t0, 1)
    out["finished_at"] = now_iso()
    _write(out_dir, "counts.json", out)
    return out


def run_set_lines(L: float, Ls: float, run_anyway: list[str], out_dir: Path = OUT_DIR) -> dict:
    cpath, lpath = out_dir / "counts.json", out_dir / "lines.json"
    if not cpath.exists():
        raise SystemExit("counts.json が無い(先に counts)")
    if lpath.exists() or (out_dir / "run_started.json").exists():
        raise SystemExit("lines.json か run_started.json が既にある(線は 1 回だけ・run の前に)")
    if not (0 < L < 100 and 0 < Ls < 100):
        raise SystemExit("線は 0 より大きく 100 より小さい pt で")
    out = {"L_pt": L, "Ls_pt": Ls, "run_anyway": run_anyway, "fixed_at": now_iso(), "commit": git_head(), "counts_sha256": _sha(cpath)}
    _write(out_dir, "lines.json", out)
    return out


def _honmei(p3: np.ndarray, p: np.ndarray, num: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """腕の ◎(3着内率が最大。同じなら勝率・馬番の小さい方)。評価の行だけ意味を持つ。"""
    out = np.full(len(p3), -1)
    for i in range(len(p3)):
        if np.isfinite(p3[i, 0]):
            out[i] = max(np.flatnonzero(mask[i]), key=lambda j: (p3[i, j], p[i, j], -num[i, j]))
    return out


def _roi(data: Data, sel: np.ndarray, pick: np.ndarray) -> dict:
    idx = np.flatnonzero(sel)
    pay = data.place[idx, pick[idx]]
    return {"races": int(len(idx)), "roi": float(pay.sum() / (100.0 * len(idx))) if len(idx) else None,
            "hit": float((pay > 0).mean()) if len(idx) else None}


def run_run(out_dir: Path = OUT_DIR, nar_db: Path = nm.NAR_DB, jra_dbs=nm.JRA_DBS, off_hours: bool = False, n_boot: int = N_BOOT,
            ledger: Path = LEDGER, check: bool = True, log=print) -> dict:
    cpath, lpath = out_dir / "counts.json", out_dir / "lines.json"
    if not cpath.exists() or not lpath.exists():
        raise SystemExit("counts.json と lines.json が要る(counts → set-lines の後)")
    if (out_dir / "run_started.json").exists() or (out_dir / "run.json").exists():
        raise SystemExit("run_started.json か run.json が既にある(run は 1 回だけ)")  # 読み込みの前にも止める
    ledger_guard(ledger.read_text(encoding="utf-8"))
    counts, lines = json.loads(cpath.read_text(encoding="utf-8")), json.loads(lpath.read_text(encoding="utf-8"))
    if lines.get("counts_sha256") != _sha(cpath):
        raise SystemExit("lines.json が今の counts.json と結びついていない")
    guard = None
    if check:
        if git_dirty():
            raise SystemExit("使うコード・config に未コミットの変更がある")
        guard = resource_guard(off_hours)
    t0 = time.monotonic()
    art, data, prod = _prepare(True, nar_db, jra_dbs, log)
    run_ready(out_dir, ledger.read_text(encoding="utf-8"), counts, {"code_sha256": code_hashes(), **data_hashes(data, prod)})
    check_res = self_check(data, art)
    _write(out_dir, "run_started.json", {"started_at": now_iso(), "commit": git_head(), "guard": guard, "lines": lines})  # 結果の前
    L, Ls = float(lines["L_pt"]), float(lines["Ls_pt"])
    real = real_outcome(data)
    ev = data.block >= 0

    # 主 1・副 d・e・f・g
    d, e = main1_values(data, prod, real.act3)
    st = main1_stats(data, d, e, n_boot)
    gD = [st[f"D_場の時計のかかる側が{v}"] for v in ("良", "稍重以上")]
    gS = [st[f"S_場の時計のかかる側が{v}"] for v in ("良", "稍重以上")]
    main1 = {"stats": st, "L_pt": L, "Ls_pt": Ls, "break": read_break(st["D"], gD, L), "sharp": read_sharp(st["S"], gS, Ls)}
    table, roi = {}, {}
    hon3 = real.act3[np.arange(len(ev)), np.maximum(prod["hon"], 0)]
    fav3 = real.act3[np.arange(len(ev)), np.maximum(prod["fav"], 0)]
    for g in GROUPS + ("",):
        selg = ev & (data.grp == g)
        roi[g or "欠け"] = _roi(data, selg, prod["hon"])
        for t in sorted(set(data.track)) + ["全場"]:
            sel = selg & ((data.track == t) if t != "全場" else True)
            if sel.any():
                table.setdefault(TRACKS.get(t, t), {})[g or "欠け"] = {
                    "races": int(sel.sum()), "honmei_top3": float(hon3[sel].mean()), "favorite_top3": float(fav3[sel].mean()),
                    "d_pt": float(np.nanmean(d[sel]) * 100), "e_pt": float(np.nanmean(e[sel]) * 100)}
    roi["全体"] = _roi(data, ev, prod["hon"])

    # 主 2・副 a・c
    l2 = float(art.model["l2"])
    g_cols = [G_NAMES.index(n) for n in counts["g_cols"]]
    detect = {k: counts["detection"]["by"][k]["detect_low"] for k in PAIRS}
    skip = [k for k in PAIRS if detect[k] < LINE_STOP and k not in lines.get("run_anyway", [])]
    fits: dict = {}

    def arm(name: str) -> dict:
        if name not in fits:
            t1 = time.monotonic()
            fits[name] = fit_arm(data, *arm_matrix(data, name, g_cols), l2, real, real=True)
            log(f"  腕 {name} {time.monotonic() - t1:.0f} 秒")
        return fits[name]

    main2, sub_a, sub_c, switch = {}, {}, {}, None
    for k, (b, f) in PAIRS.items():
        if k in skip:
            main2[k] = {"reading": "回さない", "detect_low": detect[k]}
            continue
        res = compare(data, arm(b), arm(f), real, n_boot)
        main2[k] = {**res, "detect_low": detect[k], "reading": read_main2(res, detect[k]),
                    "calibration": {"base": arm(b)["cal"], "full": arm(f)["cal"]}}
        sub_a[k] = compare(data, arm(b), arm(f"{k}_first"), real, n_boot)
    if "2a" not in skip:
        for j in g_cols:
            sub_c[G_NAMES[j]] = compare(data, arm("2a_base"), arm(f"2a_c{j}"), real, n_boot)
    if "2b" not in skip:
        hb = _honmei(arm("2b_base")["p3"], arm("2b_base")["p"], data.num, data.mask)
        hf = _honmei(arm("2b_full")["p3"], arm("2b_full")["p"], data.num, data.mask)
        ch = ev & (hb != hf)
        switch = {"share": float(ch[ev].mean()), "before": _roi(data, ch, hb), "after": _roi(data, ch, hf),
                  "all_before": _roi(data, ev, hb), "all_after": _roi(data, ev, hf)}
    reading = {"break": main1["break"], "sharp": main1["sharp"], **{k: main2[k]["reading"] for k in PAIRS}}
    reading["next"] = next_step(reading["break"], reading["sharp"], reading["2a"], reading["2b"])
    out = {"started_at": json.loads((out_dir / "run_started.json").read_text(encoding="utf-8"))["started_at"], "commit": git_head(),
           "self_check": check_res, "main1": main1, "rain_e": st["rain_e"], "table_group_track": table, "honmei_place_roi": roi,
           "main2": main2, "sub_a_first_going": sub_a, "sub_c_one_column": sub_c, "honmei_switch_2b": switch, "reading": reading,
           "elapsed_sec": round(time.monotonic() - t0, 1), "finished_at": now_iso()}
    _write(out_dir, "run.json", out)
    return out


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    for name in ("estimate", "counts", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--off-hours", action="store_true")
        sp.add_argument("--workers", type=int, default=4)
    sp = sub.add_parser("set-lines")
    sp.add_argument("L", type=float)
    sp.add_argument("Ls", type=float)
    sp.add_argument("--run-anyway", default="")
    a = ap.parse_args(argv)
    log = lambda s: print(s, flush=True)  # noqa: E731
    if a.mode == "estimate":
        print(json.dumps(run_estimate(workers=min(a.workers, 4)), ensure_ascii=False, indent=1))
    elif a.mode == "counts":
        out = run_counts(workers=min(a.workers, 4), off_hours=a.off_hours, log=log)
        keys = ("load", "self_check", "r2_on_32", "g_cols", "tests_count", "honmei_is_favorite_share", "width_sim_pt", "detection", "elapsed_sec")
        print(json.dumps({k: out[k] for k in keys}, ensure_ascii=False, indent=1, default=float))
    elif a.mode == "set-lines":
        print(json.dumps(run_set_lines(a.L, a.Ls, [x for x in a.run_anyway.split(",") if x]), ensure_ascii=False))
    else:
        out = run_run(off_hours=a.off_hours, log=log)
        print(json.dumps({"reading": out["reading"], "D": out["main1"]["stats"]["D"], "S": out["main1"]["stats"]["S"],
                          "main2": {k: {x: v.get(x) for x in ("x1000", "ci95", "blocks_pos", "dw_x1000", "reading")}
                                    for k, v in out["main2"].items()}}, ensure_ascii=False, indent=1, default=float))
    return 0


if __name__ == "__main__":
    sys.exit(main())
