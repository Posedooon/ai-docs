"""phase283 ネットの調査の 3 つ(中央 2021〜24、記述、Stage 1、α なし)。
設計 reports/phase283_web_ideas_design.md。

- A 最後に勝ってからの期間(1勝クラス以上)/ B 2023 年の斤量の引き上げ × 当日の馬体重 / C 前走の人気 × 前走の着順(重賞以外)。
- 入力は phase236 と同じ(keiba_jv.db の 2020-01-01〜2024-12-31、0B41 区分 1 の T−10 の単勝、確定の払戻、M-a)。
  評価の行は 2021〜24。2020 は過去走(A の最後の勝ち・C の前走)としてだけ使う。
- 読まない: 2025-01 以降。どの DB にも書かない。ネットワークなし。
- 守り(パドックの夜の処理と開催日を避ける): 21:30〜07:30・土日・確約の残り 6GB 未満は動かさない。

  uv run python scripts/phase283_web_ideas.py counts   件数・欠け・平均斤量・メモリだけ(着順・払戻を読まない)→ counts.json
  uv run python scripts/phase283_web_ideas.py run      1 回だけ(run.json があれば止まる。counts と合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase283_web_ideas.py html     run.json から map.html を作り直す(run.json は触らない)
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import html as _html
import json
import subprocess
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date as _date
from datetime import datetime, time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase222_class_split as c2  # noqa: E402
import phase230_market_map as m  # noqa: E402
import phase236_handicap_diff as h36  # noqa: E402
from keiba_ai import sources  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase283_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
DEPS = ("scripts/phase214_sale_price.py", "scripts/phase221_pool_depth.py", "scripts/phase222_class_split.py",
        "scripts/phase230_market_map.py", "scripts/phase236_handicap_diff.py")

EVAL_FROM = "2021-01-01"
REGIME = h36.REGIME  # 2023-01-01 基礎重量の変更
HALVES = (("前半", "2021", "2022"), ("後半", "2023", "2024"))
POPS = ("1-3", "4-7", "8+")
MIN_N = 300
RULE = {"top3_pt": 2.0, "place_roi": 5.0}
NA = "n/a"
BIG = 10 ** 6

DAY_BANDS = (("≤90", 0, 90), ("91〜180", 91, 180), ("181〜365", 181, 365), ("366 以上", 366, BIG))
DAY_NOWIN = "366 以上"  # 2020-01 以降に勝ちなしもここ(DB は 2020-01-05 から)
LONG_BANDS = (("366〜730", 366, 730), ("731 以上", 731, BIG))  # 2023〜24 だけ
LONG_FROM = "2023-01-01"
RUN_BANDS = (("1", 1, 1), ("2〜3", 2, 3), ("4〜6", 4, 6), ("7 以上", 7, BIG))
RUN_NOWIN = "勝ちなし(2020 以降)"
BW_BANDS = (("≤439", 1, 439), ("440〜479", 440, 479), ("480〜519", 480, 519), ("520 以上", 520, BIG))
PPOP_BANDS = (("1", 1, 1), ("2〜3", 2, 3), ("4〜6", 4, 6), ("7 以上", 7, BIG))
PFIN_BANDS = (("1着", 1, 1), ("2〜3着", 2, 3), ("4〜5着", 4, 5), ("6着以下", 6, BIG))
PFIN_NONE = "着なし"
WIN_CLASSES = ("1勝", "2勝", "3勝", "OP", "重賞")
LOST = ("4〜5着", "6着以下")
ORDER = {"A_day": tuple(b for b, _, _ in DAY_BANDS), "A_long": tuple(b for b, _, _ in LONG_BANDS),
         "A_run": (*(b for b, _, _ in RUN_BANDS), RUN_NOWIN), "B_bw": tuple(b for b, _, _ in BW_BANDS),
         "C_pop": tuple(b for b, _, _ in PPOP_BANDS), "C_fin": (*(b for b, _, _ in PFIN_BANDS), PFIN_NONE)}
LABEL = {"A_day": "A 最後に勝ってからの日数", "A_long": "A 366 日以上の内訳(2023〜24)", "A_run": "A 今回が勝ってから何走目か",
         "B_bw": "B 当日の馬体重(kg)", "C_pop": "C 前走の人気", "C_fin": "C 前走の着順"}

MIN_COMMIT_GB = 6.0
QUIET_FROM, QUIET_TO = time(7, 30), time(21, 30)


# ---- 群の割り当て ---------------------------------------------------------------------------------------

def band(v: int, bands) -> str:
    for name, lo, hi in bands:
        if lo <= v <= hi:
            return name
    raise ValueError(v)


def last_win(hh: dict | None, date: str) -> tuple[int | None, int | None]:
    """今回の日より前(同じ日は含めない)の最後の 1着 → (日数, 今回が勝ってから何走目か)。勝ちが無ければ (None, None)。"""
    if not hh:
        return None, None
    runs = hh["runs"][:bisect_left(hh["dates"], date)]
    for k in range(len(runs) - 1, -1, -1):
        if runs[k]["fin"] == 1:
            return (_date.fromisoformat(date) - _date.fromisoformat(runs[k]["date"])).days, len(runs) - k
    return None, None


def day_band(days: int | None) -> str:
    return DAY_NOWIN if days is None else band(days, DAY_BANDS)


def long_band(days: int | None, date: str) -> str:
    if date < LONG_FROM:
        return NA
    return LONG_BANDS[-1][0] if days is None else (band(days, LONG_BANDS) if days >= 366 else NA)


def run_band(k: int | None) -> str:
    return RUN_NOWIN if k is None else band(k, RUN_BANDS)


def bw_band(bw) -> str:
    """当日の馬体重の群。無い(None・0 以下)は n/a(除く)。"""
    return NA if bw is None or int(bw) <= 0 else band(int(bw), BW_BANDS)


def pfin_band(fin: int | None) -> str:
    return PFIN_NONE if fin is None else band(fin, PFIN_BANDS)


# ---- 守り(パドックを落とさない) --------------------------------------------------------------------------

class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _ProcMem(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), *[(k, ctypes.c_size_t) for k in (
        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
        "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]]


def commit_free_gb() -> float | None:
    try:
        s = _MemStatus()
        s.dwLength = ctypes.sizeof(_MemStatus)
        return round(s.ullAvailPageFile / 2 ** 30, 1) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else None
    except (AttributeError, OSError):
        return None


def peak_mb() -> dict | None:
    """この処理の最大の作業セットと最大の確約(MB)。"""
    try:
        k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcMem), ctypes.c_ulong]
        c = _ProcMem()
        c.cb = ctypes.sizeof(_ProcMem)
        if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return None
        return {"peak_working_set_mb": round(c.PeakWorkingSetSize / 2 ** 20, 1), "peak_commit_mb": round(c.PeakPagefileUsage / 2 ** 20, 1)}
    except (AttributeError, OSError):
        return None


def guard_resources(now: datetime | None = None) -> dict:
    now = now or datetime.now(p.JST)
    if now.weekday() >= 5:
        raise SystemExit("土日(開催日)は動かさない")
    if not (QUIET_FROM <= now.time() < QUIET_TO):
        raise SystemExit("21:30〜07:30 はパドックの夜の処理の時間なので動かさない")
    free = commit_free_gb()
    if free is not None and free < MIN_COMMIT_GB:
        raise SystemExit(f"確約の残りが {free}GB(< {MIN_COMMIT_GB}GB)。他の重い処理が終わってから")
    return {"checked_at": now.isoformat(timespec="seconds"), "commit_free_gb": free}


# ---- 読み込み(読むだけ) ----------------------------------------------------------------------------------

def load_entries() -> dict[tuple[str, int], dict]:
    """(race_id, 馬番) → {hid, bw, pop, w}。窓の全部の平地のレース。"""
    ch = sources.central_db("research", until=p.WINDOW[1])
    conn = p._ro(ch.path)
    q = ("SELECT e.race_id, e.horse_number, e.horse_id, e.body_weight, e.popularity, e.weight_carried FROM entries e "
         "JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?")
    out = {}
    for rid, num, hid, bw, pop, w in conn.execute(q, p.WINDOW).fetchall():
        if num is not None:
            out[(rid, int(num))] = {"hid": str(hid) if hid else None, "bw": bw, "pop": int(pop) if pop else None, "w": w}
    conn.close()
    return out


def build_history(races: list[p.Race], ent: dict) -> dict[str, dict]:
    """馬 → {"dates", "runs": [{date, rid, fin, pop}]}(日付順、平地の出走だけ。取消・除外は入れない)。
    fin は着順の印が有効な 1 以上の着順だけ(中止・失格は None)。counts では着順を読まないので全部 None。"""
    runs: dict[str, list] = defaultdict(list)
    for r in races:
        for n, x in r.runners.items():
            if x["ab"] in p.NOT_STARTED:
                continue
            e = ent.get((r.rid, n))
            if e is None or not e["hid"]:
                continue
            fin = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
            runs[e["hid"]].append({"date": r.date, "rid": r.rid, "fin": fin, "pop": e["pop"]})
    out = {}
    for hid, lst in runs.items():
        lst.sort(key=lambda z: (z["date"], z["rid"]))
        out[hid] = {"dates": [z["date"] for z in lst], "runs": lst}
    return out


def horse_feats(r: p.Race, ax: dict, ent: dict, hist: dict, results: bool) -> dict[int, dict]:
    """馬番 → 群。A と C の着順を使う群は results のときだけ(counts では n/a)。"""
    out = {}
    for n in r.t10:
        e = ent.get((r.rid, n)) or {}
        hh = hist.get(e.get("hid"))
        a_day = a_long = a_run = NA
        if results and ax["cls"] in WIN_CLASSES:
            days, k = last_win(hh, r.date)
            a_day, a_long, a_run = day_band(days), long_band(days, r.date), run_band(k)
        c_pop = c_fin = NA
        prev = h36.prev_of(hh, r.date) if ax["cls"] != "重賞" else None
        if prev is not None and prev["pop"]:
            c_pop = band(prev["pop"], PPOP_BANDS)
            c_fin = pfin_band(prev["fin"]) if results else NA
        out[n] = {"A_day": a_day, "A_long": a_long, "A_run": a_run, "B_bw": bw_band(e.get("bw")),
                  "era": "後" if r.date >= REGIME else "前", "C_pop": c_pop, "C_fin": c_fin, "prev": prev is not None}
    return out


def race_rows(r: p.Race, idx: int, fixed: dict, cls: str, fx: dict[int, dict]) -> list[dict]:
    mk = p.market_probs(r.t10, fixed)
    rk = p.ranks_of(r.t10)
    rows = []
    for n, (_q, _ew, e3) in mk.items():
        x = r.runners[n]
        f = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        rows.append({"date": r.date, "year": r.date[:4], "race": idx, "cls": cls, "pop": rk[n], "popg": p._group(rk[n], p.POP_GROUPS),
                     "exp3": e3, "top3": f is not None and f <= 3, "win_ret": r.win_pay.get(n, 0) / 100.0,
                     "place_ret": r.place_pay.get(n, 0) / 100.0, **fx[n]})
    return rows


# ---- 集計 ---------------------------------------------------------------------------------------------------

def _excl0(ci) -> bool:
    return ci is not None and (ci[0] > 0 or ci[1] < 0)


def _same_sign(v: float, halves) -> bool:
    return v != 0 and all(x is not None and x != 0 and (x > 0) == (v > 0) for x in halves)


def screen(cells: list[dict]) -> dict:
    """読みの印(設計 1 章): 頭数 ≥ MIN_N、3着内 2pt か複勝 5pt 以上、区間が 0 を含まない、前後半で同じ向き(B は前後を比べるので前後半の条件なし)。"""
    out, n_cells, n_excl0 = [], 0, 0
    for c in cells:
        if c["n"] < MIN_N:
            continue
        n_cells += 1
        hit = False
        for q, th in RULE.items():
            d = c.get(q)
            if not d or d.get("v") is None or not _excl0(d["ci95"]):
                continue
            n_excl0 += 1
            if abs(d["v"]) >= th and (d.get("halves") is None or _same_sign(d["v"], d["halves"])):
                hit = True
        if hit:
            out.append(c)
    out.sort(key=lambda c: -abs((c.get("top3_pt") or {}).get("v") or 0))
    return {"cells": out, "n_cells": n_cells, "n_excl0": n_excl0, "rules": {"min_n": MIN_N, **RULE}}


class Table:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot, self.n = boot, len(rows)
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.race = np.array([r["race"] for r in rows], dtype=np.int64)
        obj = lambda k: np.array([r[k] for r in rows], dtype=object)  # noqa: E731
        self.cls, self.popg, self.year, self.era = obj("cls"), obj("popg"), obj("year"), obj("era")
        self.ax = {k: obj(k) for k in ORDER}
        self.ex3 = np.array([float(r["top3"]) - r["exp3"] for r in rows], dtype=float)
        self.win_ret = np.array([r["win_ret"] for r in rows], dtype=float)
        self.place_ret = np.array([r["place_ret"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)
        self.half = [(self.year >= lo) & (self.year <= hi) for _, lo, hi in HALVES]
        self.pmask = {"all": np.ones(self.n, dtype=bool), **{g: self.popg == g for g in POPS}}

    def _pt(self, mask, v) -> float | None:
        k = int(mask.sum())
        return None if k == 0 else round(float(v[mask].sum() / k) * 100.0, 4)

    def summary(self, mask) -> dict:
        k = int(mask.sum())
        if k == 0:
            return {"n": 0}
        b, d = self.boot, self.day
        return {"n": k, "races": int(len(set(self.race[mask].tolist()))), "top3_pt": b.ratio(d, mask, self.ex3, self.ones, 100.0),
                "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0), "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0)}

    def _adj(self, base) -> dict:
        return {k: {q: m.class_adjusted(getattr(self, q), self.cls, base & pm) for q in ("ex3", "place_ret")} for k, pm in self.pmask.items()}

    def _cell(self, where: str, x, adj: dict) -> dict:
        """クラスの中で中心化した 3着内・複勝(前後半を添える)。"""
        out = {"where": where, "n": int(x.sum())}
        for q, v in (("top3_pt", adj["ex3"]), ("place_roi", adj["place_ret"])):
            r = self.boot.ratio(self.day, x, v, self.ones, 100.0)
            out[q] = None if r is None else {**r, "halves": [self._pt(x & hm, v) for hm in self.half]}
        return out

    def by_groups(self, keys: tuple[str, ...], base) -> tuple[dict, list]:
        """keys の群(1 つか 2 つの組)× 人気帯の表とセル。値は全部の生の量と、クラスの中で中心化した量。"""
        adj, out, cells = self._adj(base), {}, []
        combos = [(g,) for g in ORDER[keys[0]]] if len(keys) == 1 else [(a, b) for a in ORDER[keys[0]] for b in ORDER[keys[1]]]
        for combo in combos:
            mg = base.copy()
            for k, g in zip(keys, combo):
                mg &= self.ax[k] == g
            if not mg.any():
                continue
            name, row = " × ".join(combo), {}
            for k, pm in self.pmask.items():
                x = mg & pm
                s = self.summary(x)
                if s["n"]:
                    c = self._cell(name, x, adj[k])
                    s["class_adj"] = {q: c[q] for q in ("top3_pt", "place_roi")}
                    if k in POPS:
                        cells.append({**c, "where": f"{' × '.join(LABEL.get(z, z) for z in keys)}: {name} × {k} 番人気"})
                row[k] = s
            out[name] = row
        return out, cells

    def part_a(self) -> dict:
        base = self.ax["A_day"] != NA
        res, cells = {}, []
        for key in ("A_day", "A_run"):
            res[key], c = self.by_groups((key,), base)
            cells += c
        res["A_long"], c = self.by_groups(("A_long",), self.ax["A_long"] != NA)
        cells += c
        x = base & self.pmask["1-3"] & (self.ax["A_day"] == DAY_NOWIN)
        res["main"] = self._cell("1〜3 番人気 × 366 日以上(クラスの中)", x, self._adj(base)["1-3"])
        return {"tables": res, "cells": cells, "base_n": int(base.sum())}

    def part_b(self) -> dict:
        base = self.ax["B_bw"] != NA
        after, before = self.era == "後", self.era == "前"
        light, heavy = self.ax["B_bw"] == BW_BANDS[0][0], self.ax["B_bw"] == BW_BANDS[-1][0]
        groups, cells = {}, []
        for g in ORDER["B_bw"]:
            mg = base & (self.ax["B_bw"] == g)
            row = {}
            for k, pm in self.pmask.items():
                a, b = mg & pm & after, mg & pm & before
                ch = {q: self.boot.diff(self.day, a, b, v, self.ones, 100.0) for q, v in (("top3_pt", self.ex3), ("place_roi", self.place_ret))}
                row[k] = {"前": self.summary(b), "後": self.summary(a), "change": ch,
                          "by_year": {y: self._pt(mg & pm & (self.year == y), self.ex3) for y in ("2021", "2022", "2023", "2024")}}
                if k in POPS:
                    cells.append({"where": f"{LABEL['B_bw']}: {g} × {k} 番人気 の 後 − 前", "n": int((a | b).sum()),
                                  **{q: (None if d is None else {**d, "halves": None}) for q, d in ch.items()}})
            groups[g] = row
        def did_of(v):
            return {k: self.boot.diff2(self.day, (base & light & pm & after, base & light & pm & before),
                                       (base & heavy & pm & after, base & heavy & pm & before), v, self.ones, 100.0) for k, pm in self.pmask.items()}
        did, did_place = did_of(self.ex3), did_of(self.place_ret)
        return {"groups": groups, "cells": cells, "main": did["all"], "did_top3": did, "did_place": did_place, "base_n": int(base.sum())}

    def part_c(self) -> dict:
        base = (self.ax["C_pop"] != NA) & (self.ax["C_fin"] != NA)
        tables, cells = self.by_groups(("C_pop", "C_fin"), base)
        only_pop, c1 = self.by_groups(("C_pop",), base)
        lost = np.isin(self.ax["C_fin"], LOST)
        a = base & self.pmask["1-3"] & (self.ax["C_pop"] == "1") & lost
        b = base & self.pmask["1-3"] & (self.ax["C_pop"] == "2〜3") & lost
        adj = self._adj(base)["1-3"]
        main = {"n_a": int(a.sum()), "n_b": int(b.sum())}
        for q, v in (("top3_pt", adj["ex3"]), ("place_roi", adj["place_ret"])):
            d = self.boot.diff(self.day, a, b, v, self.ones, 100.0)
            halves = []
            for hm in self.half:
                x, y = self._pt(a & hm, v), self._pt(b & hm, v)
                halves.append(None if x is None or y is None else round(x - y, 4))
            main[q] = None if d is None else {**d, "halves": halves}
        return {"tables": tables, "by_prev_pop": only_pop, "cells": cells + c1, "main": main, "base_n": int(base.sum())}

    def report(self) -> dict:
        a, b, c = self.part_a(), self.part_b(), self.part_c()
        cand = screen(a["cells"] + b["cells"] + c["cells"])
        for x in (a, b, c):
            x.pop("cells")
        return {"all": {k: self.summary(pm) for k, pm in self.pmask.items()}, "A": a, "B": b, "C": c, "candidates": cand}


# ---- 1 枚の表(HTML) -------------------------------------------------------------------------------

def _hv(d) -> str:
    return "—" if not d or d.get("halves") is None else " / ".join("—" if x is None else f"{x:+.1f}" for x in d["halves"])


def build_html(res: dict) -> str:
    rep, e, td = res["report"], _html.escape, h36._td
    cand = rep["candidates"]
    o = [f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase283 ネットの 3 つ</title><style>{h36.CSS}</style></head><body>",
         f"<h1 style='font-size:17px'>ネットの調査の 3 つ(中央 {EVAL_FROM[:4]}〜2024、記述)</h1>",
         f"<p>発走 10 分前の単勝の市場。値は「3着内の実際 − 市場の見込み」(pt)と確定の払戻の複勝の回収率(%)。[ ] は開催日のまとまりの 95% 区間。"
         f"「クラスの中」はクラスの平均を引いた値。{res.get('rows', 0):,} 頭。作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。"
         f"見た組 {cand['n_cells']}(頭数 {MIN_N} 以上)、区間が 0 を外れた量 {cand['n_excl0']}(偶然でも 5% ほど出る)。札にも買い方にもしない。</p>"]
    a, b, c = rep["A"]["tables"]["main"], rep["B"]["main"], rep["C"]["main"]
    o.append("<h2>主の 3 本</h2><div class='wrap'><table><tr><th>主</th><th>頭数</th><th>3着内 pt</th><th>前半 / 後半</th><th>複勝 pt</th><th>前半 / 後半</th></tr>")
    o.append(f"<tr><td>A 1〜3 番人気で最後の勝ちから 366 日以上(クラスの中)</td><td>{a['n']:,}</td>{td(a.get('top3_pt'), th=RULE['top3_pt'])}"
             f"<td>{_hv(a.get('top3_pt'))}</td>{td(a.get('place_roi'), th=RULE['place_roi'])}<td>{_hv(a.get('place_roi'))}</td></tr>")
    o.append(f"<tr><td>B (≤439kg の後 − 前) − (520kg 以上の後 − 前)、全人気帯</td><td>{rep['B']['base_n']:,}</td>{td(b, th=RULE['top3_pt'])}<td>—</td>"
             f"{td(rep['B']['did_place']['all'], th=RULE['place_roi'])}<td>—</td></tr>")
    o.append(f"<tr><td>C 1〜3 番人気で 前走 1 番人気 × 4着以下 − 前走 2〜3 番人気 × 4着以下(クラスの中)</td><td>{c['n_a']:,} / {c['n_b']:,}</td>"
             f"{td(c.get('top3_pt'), th=RULE['top3_pt'])}<td>{_hv(c.get('top3_pt'))}</td>{td(c.get('place_roi'), th=RULE['place_roi'])}<td>{_hv(c.get('place_roi'))}</td></tr>")
    o.append("</table></div>")
    o.append(f"<h2>読みの印({len(cand['cells'])})</h2>")
    if not cand["cells"]:
        o.append("<p>条件を満たす組なし</p>")
    else:
        o.append("<div class='wrap'><table><tr><th>組</th><th>頭数</th><th>3着内 pt</th><th>前半 / 後半</th><th>複勝 pt</th><th>前半 / 後半</th></tr>")
        for x in cand["cells"]:
            o.append(f"<tr><td>{e(x['where'])}</td><td>{x['n']:,}</td>{td(x.get('top3_pt'), th=RULE['top3_pt'])}<td>{_hv(x.get('top3_pt'))}</td>"
                     f"{td(x.get('place_roi'), th=RULE['place_roi'])}<td>{_hv(x.get('place_roi'))}</td></tr>")
        o.append("</table></div>")

    def group_table(title: str, groups: dict) -> None:
        o.append(f"<h3>{e(title)}</h3><div class='wrap'><table><tr><th>群</th><th>人気帯</th><th>頭数</th><th>3着内 pt</th><th>複勝 %</th>"
                 "<th>クラスの中<br>3着内</th><th>クラスの中<br>複勝</th></tr>")
        for g, row in groups.items():
            for k in ("all", *POPS):
                s = row.get(k) or {"n": 0}
                if s.get("n"):
                    ca = s.get("class_adj", {})
                    o.append(f"<tr><td>{e(g)}</td><td>{e(k)}</td><td>{s['n']:,}</td>{td(s.get('top3_pt'))}{td(s.get('place_roi'), sign=False)}"
                             f"{td(ca.get('top3_pt'), th=RULE['top3_pt'])}{td(ca.get('place_roi'), th=RULE['place_roi'])}</tr>")
        o.append("</table></div>")

    o.append("<h2>A 最後に勝ってからの期間(1勝クラス以上。DB は中央だけ・2020-01 から)</h2>")
    for key in ("A_day", "A_run", "A_long"):
        group_table(LABEL[key], rep["A"]["tables"][key])
    o.append("<h2>B 2023 年の斤量の引き上げ × 当日の馬体重(前 2021〜22 / 後 2023〜24)</h2>")
    o.append("<div class='wrap'><table><tr><th>馬体重</th><th>人気帯</th><th>前 頭数</th><th>前 3着内</th><th>後 頭数</th><th>後 3着内</th><th>後 − 前 3着内</th>"
             "<th>後 − 前 複勝</th><th>年ごと 3着内(21/22/23/24)</th></tr>")
    for g, row in rep["B"]["groups"].items():
        for k in ("all", *POPS):
            s = row[k]
            yrs = " / ".join("—" if v is None else f"{v:+.1f}" for v in s["by_year"].values())
            o.append(f"<tr><td>{e(g)}</td><td>{e(k)}</td><td>{s['前'].get('n', 0):,}</td>{td(s['前'].get('top3_pt'))}<td>{s['後'].get('n', 0):,}</td>"
                     f"{td(s['後'].get('top3_pt'))}{td(s['change']['top3_pt'], th=RULE['top3_pt'])}{td(s['change']['place_roi'], th=RULE['place_roi'])}<td>{yrs}</td></tr>")
    o.append("</table></div><h3>差の差(≤439 − 520 以上)× 人気帯</h3><div class='wrap'><table><tr><th>人気帯</th><th>3着内 pt</th><th>複勝 pt</th></tr>")
    for k in ("all", *POPS):
        o.append(f"<tr><td>{e(k)}</td>{td(rep['B']['did_top3'][k], th=RULE['top3_pt'])}{td(rep['B']['did_place'][k], th=RULE['place_roi'])}</tr>")
    o.append("</table></div>")
    o.append("<h2>C 前走の人気 × 前走の着順(重賞以外・前走は 365 日以内の平地)</h2>")
    group_table("前走の人気だけ", rep["C"]["by_prev_pop"])
    group_table("前走の人気 × 前走の着順", rep["C"]["tables"])
    o.append("</body></html>")
    return "\n".join(o)


# ---- counts と run ------------------------------------------------------------------------------

def _common(results: bool):
    races, meta, _last, ok, why, _ = p._common(results)
    attrs, cls = m.load_attrs(), c2.load_classes()
    ent = load_entries()
    hist = build_history(races, ent)
    targets, skip = [], Counter()
    for i, r in enumerate(ok):
        if r.date < EVAL_FROM:
            continue
        ax = m.axis_values(r, attrs, cls)
        if ax is None:
            skip["axis_missing"] += 1
            continue
        targets.append((i, r, ax))
    return meta, why, targets, skip, ent, hist, attrs


def _counts_body(meta, why, targets, skip, ent, hist, attrs) -> dict:
    """結果を読まない数だけ(run でも同じ物を作り、counts と照らす)。"""
    by_year, by_cls, bw, cpop, wsum = Counter(), Counter(), Counter(), Counter(), defaultdict(lambda: [0.0, 0])
    n_rows = n_bw_na = n_prev = n_prev_pop_na = n_a = n_c = 0
    for _, r, ax in targets:
        fx = horse_feats(r, ax, ent, hist, results=False)
        by_year[r.date[:4]] += 1
        by_cls[ax["cls"]] += 1
        for n, x in fx.items():
            n_rows += 1
            n_bw_na += x["B_bw"] == NA
            bw[f"{x['era']} × {x['B_bw']}"] += 1
            n_a += ax["cls"] in WIN_CLASSES
            if ax["cls"] != "重賞":
                prev = h36.prev_of(hist.get((ent.get((r.rid, n)) or {}).get("hid")), r.date)
                n_prev += prev is not None
                n_prev_pop_na += prev is not None and not prev["pop"]
            if x["C_pop"] != NA:
                n_c += 1
                cpop[x["C_pop"]] += 1
            w = (ent.get((r.rid, n)) or {}).get("w")
            if w:
                cell = wsum[f"{r.date[:4]} × {ax['type']} × {ax['weight']}"]
                cell[0] += float(w)
                cell[1] += 1
    return {**meta, "reasons": dict(why), "skip": dict(skip), "target_races": len(targets), "target_rows": n_rows,
            "by_year": dict(sorted(by_year.items())), "by_class": dict(by_cls.most_common()),
            "B_era_x_bw": dict(sorted(bw.items())), "bw_missing": n_bw_na, "bw_missing_rate": round(n_bw_na / max(n_rows, 1), 5),
            "A_target_rows": n_a, "C_prev_rows": n_prev, "C_prev_pop_missing": n_prev_pop_na, "C_rows_with_prev_pop": n_c,
            "C_prev_pop": {g: cpop[g] for g in ORDER["C_pop"]},
            "mean_weight_kg": {k: {"mean": round(s / c, 3), "n": c} for k, (s, c) in sorted(wsum.items())}}


def run_counts() -> dict:
    guard = guard_resources()
    t0 = datetime.now(p.JST)
    body = _counts_body(*_common(results=False))
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW),
            "eval_from": EVAL_FROM, "guard": guard, **body, "memory": peak_mb(), "elapsed_s": round((datetime.now(p.JST) - t0).total_seconds())}


COUNT_KEYS = ("target_races", "target_rows", "B_era_x_bw", "A_target_rows", "C_rows_with_prev_pop", "C_prev_pop")


def run_explore() -> dict:
    guard = guard_resources()
    t0 = datetime.now(p.JST)
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    meta, why, targets, skip, ent, hist, attrs = _common(results=True)
    body = _counts_body(meta, why, targets, skip, ent, hist, attrs)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or any(prev.get(k) != body[k] for k in COUNT_KEYS):
        raise SystemExit("counts.json が無いか、対象のレース数・頭数・群の頭数が counts と合わない(先に counts を取り直す)")
    rows, no_pay = [], 0
    for i, r, ax in targets:
        if not r.has_pay:
            no_pay += 1
            continue
        rows += race_rows(r, i, fixed, ax["cls"], horse_feats(r, ax, ent, hist, results=True))
    boot = p.Boot2([x["date"] for x in rows])
    rep = Table(rows, boot).report()
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "eval_from": EVAL_FROM,
            "guard": guard, "market_fixed": fixed, **body, "no_payout_races": no_pay, "rows": len(rows), "report": rep, "memory": peak_mb(),
            "elapsed_s": round((datetime.now(p.JST) - t0).total_seconds())}


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)), *DEPS], cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run", "html"))
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # 「≤439」などを cp932 の画面に出すと落ちる(書いた後の print で)
    except (AttributeError, ValueError):
        pass
    LOGS.mkdir(parents=True, exist_ok=True)
    if a.mode == "counts":
        res = run_counts()
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "mean_weight_kg"}, ensure_ascii=False))
    elif a.mode == "html":
        res = json.loads(OUT.read_text(encoding="utf-8"))
        HTML.write_text(build_html(res), encoding="utf-8")
        print(f"{HTML} を作り直した")
    else:
        if OUT.exists():
            raise SystemExit(f"{OUT.name} がある(1 回だけ)")
        if dirty():
            raise SystemExit("このスクリプトか phase214・221・222・230・236 に未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        HTML.write_text(build_html(res), encoding="utf-8")
        rep = res["report"]
        print(json.dumps({"rows": res["rows"], "memory": res["memory"], "A_main": rep["A"]["tables"]["main"], "B_main": rep["B"]["main"],
                          "C_main": rep["C"]["main"], "candidates": len(rep["candidates"]["cells"])}, ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
