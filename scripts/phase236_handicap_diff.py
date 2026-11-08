"""phase236 ハンデ戦のハンデ差 × 人気帯(中央 2020〜24、記述、Stage 1、α なし)。
設計 reports/phase236_handicap_diff_design.md。

- 入力は phase230 と同じ(中央 2020-01-01〜2024-12-31、keiba_jv.db、0B41 区分 1 の T−10 の単勝、払戻は確定、M-a)。
  対象は races_jv.weight_code = 1(ハンデ)。斤量は entries.weight_carried(ハンデ戦は減量なしを 11/08 に生の SE で確かめた)。
- 軸: A トップとの差・B レース平均との差・C 前走からの増減(C' 前走もハンデ)・D 0.5kg 刻み・E ハンデの幅。
- 読まない: 2025-01 以降。どの DB にも書かない。ネットワークなし。

  uv run python scripts/phase236_handicap_diff.py counts   件数と群の大きさだけ(着順・払戻を読まない。何度でも)→ counts.json
  uv run python scripts/phase236_handicap_diff.py run      1 回だけ(run.json があれば止まる。counts と合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase236_handicap_diff.py html     run.json から map.html を作り直す(run.json は触らない)
"""

from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import subprocess
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date as _date
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase222_class_split as c2  # noqa: E402
import phase230_market_map as m  # noqa: E402
from keiba_ai import sources  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase236_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
P230_RUN = ROOT / "reports" / "phase230_logs" / "run.json"
DEPS = ("scripts/phase214_sale_price.py", "scripts/phase221_pool_depth.py", "scripts/phase222_class_split.py", "scripts/phase230_market_map.py")

HANDICAP = "ハンデ"
REGIME = "2023-01-01"  # 基礎重量の変更(平均 +1kg)。前走がこの前で今走がこの後の組は「境をまたぐ」
PREV_MAX_DAYS = 365
PREV_FROM = "2021-01-01"  # C・C' の評価の始まり(2020 は前走が DB に無いことが多い)
HALVES = (("前半", "2020", "2022"), ("後半", "2023", "2024"))
HALVES_PREV = (("前半", "2021", "2022"), ("後半", "2023", "2024"))
POPS = ("1-3", "4-7", "8+")
MIN_N = 300
RULE = {"top3_pt": 2.0, "place_roi": 5.0}

AXES = ("A", "B", "C", "Cp", "D", "E")
AXIS_LABEL = {"A": "A トップとの差(kg)", "B": "B レース平均との差(kg)", "C": "C 前走からの増減(kg)", "Cp": "C' 前走もハンデ戦の増減(kg)",
              "D": "D 0.5kg 刻み", "E": "E ハンデの幅(トップ − 最軽量)"}
TOP_BANDS = (("0", 0, 0), ("0.5〜2", 1, 4), ("2.5〜4", 5, 8), ("4.5〜6", 9, 12), ("6.5+", 13, 999))  # 0.5kg 単位の整数で
MEAN_BANDS = ("−3 以下", "−3〜−1", "−1〜+1", "+1〜+3", "+3 以上")
PREV_BANDS = (("−2 以下", -999, -4), ("−1.5〜−0.5", -3, -1), ("0", 0, 0), ("+0.5〜+1.5", 1, 3), ("+2 以上", 4, 999))
PREV_NONE, PREV_CROSS, NA = "前走なし", "境をまたぐ", "n/a"
WIDTH_BANDS = ("狭い", "中", "広い")
ORDER = {"A": tuple(b for b, _, _ in TOP_BANDS), "B": MEAN_BANDS, "C": (*(b for b, _, _ in PREV_BANDS), PREV_NONE, PREV_CROSS),
         "Cp": tuple(b for b, _, _ in PREV_BANDS), "D": ("x.5", "整数"), "E": WIDTH_BANDS}
BASE_OF = {"A": "all", "B": "all", "D": "all", "E": "all", "C": "prev", "Cp": "prevhand"}  # 全体との差の基準(C' は前走もハンデ戦の行の全体)


# ---- 群の割り当て(斤量は 0.5kg 単位の整数 hk で持つ) ------------------------------------------------------

def hk(w) -> int | None:
    return None if w is None else int(round(float(w) * 2))


def _band_hk(v: int, bands) -> str:
    for name, lo, hi in bands:
        if lo <= v <= hi:
            return name
    raise ValueError(v)


def top_band(d_hk: int) -> str:
    return _band_hk(d_hk, TOP_BANDS)


def mean_band(d: float) -> str:
    d = round(d, 6)
    if d <= -3:
        return MEAN_BANDS[0]
    if d <= -1:
        return MEAN_BANDS[1]
    if d < 1:
        return MEAN_BANDS[2]
    if d < 3:
        return MEAN_BANDS[3]
    return MEAN_BANDS[4]


def half_band(w_hk: int) -> str:
    return "x.5" if w_hk % 2 else "整数"


def prev_of(h: dict | None, date: str) -> dict | None:
    """今回の日より前(同じ日は含めない)の直前の出走。365 日を越えれば None。"""
    if not h:
        return None
    i = bisect_left(h["dates"], date)
    if i == 0:
        return None
    prev = h["runs"][i - 1]
    if (_date.fromisoformat(date) - _date.fromisoformat(prev["date"])).days > PREV_MAX_DAYS:
        return None
    return prev


def prev_band(prev: dict | None, date: str, w_hk: int) -> tuple[str, float | None]:
    """(C の群, 増減 kg)。前走なし・境をまたぐは増減 None。"""
    if prev is None or prev.get("hk") is None:
        return PREV_NONE, None
    if prev["date"] < REGIME <= date:
        return PREV_CROSS, None
    d = w_hk - prev["hk"]
    return _band_hk(d, PREV_BANDS), d / 2.0


def width_borders(widths_hk: list[int]) -> list[float]:
    """ハンデの幅(kg)のレース数の三分位の境。"""
    return [float(v) for v in np.quantile(np.array(widths_hk, dtype=float) / 2.0, [1 / 3, 2 / 3])]


def width_band(width_hk: int, borders: list[float]) -> str:
    w = width_hk / 2.0
    return WIDTH_BANDS[0] if w <= borders[0] else (WIDTH_BANDS[1] if w <= borders[1] else WIDTH_BANDS[2])


# ---- 読み込み(読むだけ) ----------------------------------------------------------------------------------

def load_weights() -> dict[tuple[str, int], dict]:
    """(race_id, 馬番) → {hid, hk}。窓の全部の平地のレース。"""
    ch = sources.central_db("research", until=p.WINDOW[1])
    conn = p._ro(ch.path)
    q = ("SELECT e.race_id, e.horse_number, e.horse_id, e.weight_carried FROM entries e JOIN races r ON r.race_id = e.race_id "
         "WHERE r.date BETWEEN ? AND ?")
    out = {}
    for rid, num, hid, w in conn.execute(q, p.WINDOW).fetchall():
        if num is None:
            continue
        out[(rid, int(num))] = {"hid": str(hid) if hid else None, "hk": hk(w)}
    conn.close()
    return out


def build_history(races: list[p.Race], ent: dict, attrs: dict) -> dict[str, dict]:
    """馬 → {"dates": [...], "runs": [{date, rid, hk, handicap}, ...]}(日付順)。取消・除外は入れない。"""
    runs: dict[str, list] = defaultdict(list)
    for r in races:
        hand = (attrs.get(r.rid) or {}).get("weight") == HANDICAP
        for n, x in r.runners.items():
            if x["ab"] in p.NOT_STARTED:
                continue
            e = ent.get((r.rid, n))
            if e is None or not e["hid"]:
                continue
            runs[e["hid"]].append({"date": r.date, "rid": r.rid, "hk": e["hk"], "handicap": hand})
    out = {}
    for hid, lst in runs.items():
        lst.sort(key=lambda h: (h["date"], h["rid"]))
        out[hid] = {"dates": [h["date"] for h in lst], "runs": lst}
    return out


def race_weights(r: p.Race, ent: dict) -> dict[int, int] | None:
    """T−10 で生きている馬の斤量(hk)。1 頭でも無ければ None。"""
    w = {n: (ent.get((r.rid, n)) or {}).get("hk") for n in r.t10}
    return None if any(v is None for v in w.values()) else w


def horse_axes(r: p.Race, w: dict[int, int], ent: dict, hist: dict, borders: list[float]) -> dict[int, dict]:
    """馬番 → 軸の値と数の量(d_top・d_prev)。結果は読まない。"""
    top, low = max(w.values()), min(w.values())
    mean = sum(w.values()) / len(w) / 2.0
    eb = width_band(top - low, borders)
    out = {}
    for n, v in w.items():
        prev = prev_of(hist.get((ent.get((r.rid, n)) or {}).get("hid")), r.date)
        cb, d_prev = prev_band(prev, r.date, v)
        if r.date < PREV_FROM:
            cb, d_prev = NA, None
        cp = cb if (prev is not None and prev["handicap"] and cb not in (PREV_NONE, PREV_CROSS, NA)) else NA
        out[n] = {"A": top_band(top - v), "B": mean_band(v / 2.0 - mean), "C": cb, "Cp": cp, "D": half_band(v), "E": eb,
                  "d_top": (top - v) / 2.0, "d_prev": d_prev, "width": (top - low) / 2.0}
    return out


# ---- 行 ---------------------------------------------------------------------------------------------------

def race_rows(r: p.Race, idx: int, fixed: dict, cls: str, hx: dict[int, dict]) -> list[dict]:
    mk = p.market_probs(r.t10, fixed)
    rk = p.ranks_of(r.t10)
    rows = []
    for n, (q, ew, e3) in mk.items():
        x = r.runners[n]
        f = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        rows.append({"date": r.date, "year": r.date[:4], "race": idx, "cls": cls, "pop": rk[n], "popg": p._group(rk[n], p.POP_GROUPS),
                     "exp3": e3, "top3": f is not None and f <= 3, "win_ret": r.win_pay.get(n, 0) / 100.0,
                     "place_ret": r.place_pay.get(n, 0) / 100.0, **hx[n]})
    return rows


# ---- 集計 ---------------------------------------------------------------------------------------------------

def slope_stats(sums: dict[str, np.ndarray]) -> float | None:
    """sums = {n, sx, sy, sxy, sxx}(数か配列)。最小二乗の傾き。"""
    with np.errstate(divide="ignore", invalid="ignore"):
        den = sums["sxx"] - sums["sx"] ** 2 / sums["n"]
        return (sums["sxy"] - sums["sx"] * sums["sy"] / sums["n"]) / den


def _excl0(ci) -> bool:
    return ci is not None and (ci[0] > 0 or ci[1] < 0)


def _same_sign(v: float, halves) -> bool:
    return v != 0 and all(h is not None and h != 0 and (h > 0) == (v > 0) for h in halves)


def screen(cells: list[dict]) -> dict:
    """候補の目安(設計 1 章): 頭数 ≥ MIN_N、差が 3着内 2pt か複勝 5pt 以上、区間が 0 を含まない、前後半で同じ向き。"""
    out, n_cells, n_excl0 = [], 0, 0
    for c in cells:
        if c["n"] < MIN_N:
            continue
        n_cells += 1
        hit = False
        for q, th in RULE.items():
            d = c.get(q)
            if not d or d.get("v") is None:
                continue
            if _excl0(d["ci95"]):
                n_excl0 += 1
                if abs(d["v"]) >= th and _same_sign(d["v"], d["halves"]):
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
        self.ax = {a: np.array([r[a] for r in rows], dtype=object) for a in AXES}
        self.cls = np.array([r["cls"] for r in rows], dtype=object)
        self.popg = np.array([r["popg"] for r in rows], dtype=object)
        self.pop = np.array([r["pop"] for r in rows], dtype=float)
        self.ex3 = np.array([float(r["top3"]) - r["exp3"] for r in rows], dtype=float)
        self.win_ret = np.array([r["win_ret"] for r in rows], dtype=float)
        self.place_ret = np.array([r["place_ret"] for r in rows], dtype=float)
        self.d_top = np.array([r["d_top"] for r in rows], dtype=float)
        self.d_prev = np.array([np.nan if r["d_prev"] is None else r["d_prev"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)
        year = np.array([r["year"] for r in rows], dtype=object)
        self.half = {name: (year >= lo) & (year <= hi) for name, lo, hi in HALVES}
        self.half_prev = {name: (year >= lo) & (year <= hi) for name, lo, hi in HALVES_PREV}
        self.base = {"all": np.ones(self.n, dtype=bool), "prev": year >= PREV_FROM[:4], "prevhand": self.ax["Cp"] != NA}
        self.pmask = {"all": np.ones(self.n, dtype=bool), "fav": self.pop == 1, **{g: self.popg == g for g in POPS}}

    def _pt(self, mask: np.ndarray, v: np.ndarray) -> float | None:
        k = int(mask.sum())
        return None if k == 0 else round(float(v[mask].sum() / k) * 100.0, 4)

    def summary(self, mask: np.ndarray) -> dict:
        k = int(mask.sum())
        if k == 0:
            return {"n": 0}
        b, d = self.boot, self.day
        return {"n": k, "races": int(len(set(self.race[mask].tolist()))), "top3_pt": b.ratio(d, mask, self.ex3, self.ones, 100.0),
                "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0), "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0)}

    def slope(self, mask: np.ndarray, x: np.ndarray, y: np.ndarray, centered: bool = False) -> dict | None:
        """y の x への傾き(×100、pt/kg)。centered はクラスの中で x と y を中心化(クラスの平均は固定)。"""
        mask = mask & ~np.isnan(x)
        if mask.sum() < 3:
            return None
        if centered:
            x, y = m.class_adjusted(np.nan_to_num(x), self.cls, mask), m.class_adjusted(y, self.cls, mask)
        s = {k: self.boot._sums(self.day, mask, v) for k, v in (("n", self.ones), ("sx", x), ("sy", y), ("sxy", x * y), ("sxx", x * x))}
        v = slope_stats({k: a.sum() for k, a in s.items()})
        if v is None or not np.isfinite(v):
            return None
        bs = slope_stats({k: self.boot.W @ a for k, a in s.items()})
        lo, hi = np.nanpercentile(bs, [2.5, 97.5])
        return {"v": round(float(v) * 100, 4), "ci95": [round(float(lo) * 100, 4), round(float(hi) * 100, 4)], "n": int(mask.sum())}

    def _halves_diff(self, mg: np.ndarray, mb: np.ndarray, v: np.ndarray, halves: dict) -> list:
        out = []
        for h in halves.values():
            x, y = self._pt(mg & h, v), self._pt(mb & h, v)
            out.append(None if x is None or y is None else round(x - y, 4))
        return out

    def axis_report(self, a: str) -> dict:
        base = self.base[BASE_OF[a]]
        halves = self.half if BASE_OF[a] == "all" else self.half_prev
        out, cells = {}, []
        adj = {k: {q: m.class_adjusted(getattr(self, q), self.cls, base & pm) for q in ("ex3", "place_ret")} for k, pm in self.pmask.items()}
        for g in ORDER[a]:
            mg = base & (self.ax[a] == g)
            if not mg.any():
                continue
            row = {}
            for k, pm in self.pmask.items():
                x, y = mg & pm, base & pm
                s = self.summary(x)
                if s["n"]:
                    s["vs_all"] = {"top3_pt": self.boot.diff(self.day, x, y, self.ex3, self.ones, 100.0),
                                   "place_roi": self.boot.diff(self.day, x, y, self.place_ret, self.ones, 100.0)}
                    s["class_adj"] = {"top3_pt": self.boot.ratio(self.day, x, adj[k]["ex3"], self.ones, 100.0),
                                      "place_roi": self.boot.ratio(self.day, x, adj[k]["place_ret"], self.ones, 100.0)}
                row[k] = s
                if k in POPS and s["n"] and a != "D":
                    cells.append({"where": f"{AXIS_LABEL[a]}: {g} × {k} 番人気", "n": s["n"],
                                  **{q: {**s["vs_all"][q], "halves": self._halves_diff(x, y, v, halves)} if s["vs_all"][q] else None
                                     for q, v in (("top3_pt", self.ex3), ("place_roi", self.place_ret))}})
            out[g] = row
        return {"groups": out, "cells": cells}

    def slopes(self) -> dict:
        out = {}
        for name, x, base in (("d_top", self.d_top, self.base["all"]), ("d_prev", self.d_prev, self.base["prev"])):
            out[name] = {k: {"top3_pt": self.slope(base & pm, x, self.ex3), "place_roi": self.slope(base & pm, x, self.place_ret),
                             "top3_pt_class": self.slope(base & pm, x, self.ex3, centered=True),
                             "place_roi_class": self.slope(base & pm, x, self.place_ret, centered=True)} for k, pm in self.pmask.items()}
        return out

    def report(self) -> dict:
        out = {"all": {k: self.summary(pm) for k, pm in self.pmask.items()},
               "all_prev": {k: self.summary(self.base["prev"] & pm) for k, pm in self.pmask.items()},
               "by_class": {c: {k: self.summary((self.cls == c) & pm) for k, pm in self.pmask.items()}
                            for c in c2.CLASSES if (self.cls == c).any()},
               "axis": {}, "slopes": self.slopes()}
        cells = []
        for a in AXES:
            r = self.axis_report(a)
            out["axis"][a] = r["groups"]
            cells += r["cells"]
        out["candidates"] = screen(cells)
        return out


# ---- 1 枚の表(HTML) -------------------------------------------------------------------------------

CSS = m.CSS + ".wrap{overflow-x:auto}"


def _td(d, sign: bool = True, th: float | None = None) -> str:
    if not d or d.get("v") is None:
        return "<td>—</td>"
    v = d["v"]
    f = (lambda x: f"{x:+.1f}") if sign else (lambda x: f"{x:.1f}")
    s, klass = f(v), ""
    if d.get("ci95"):
        lo, hi = d["ci95"]
        s += f"<br><small>[{f(lo)}, {f(hi)}]</small>"
        if th is not None and (lo > 0 or hi < 0) and abs(v) >= th:
            klass = ' class="pos"' if v > 0 else ' class="neg"'
    return f"<td{klass}>{s}</td>"


def build_html(res: dict) -> str:
    rep, e = res["report"], _html.escape
    cand = rep["candidates"]
    o = [f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase236 ハンデ差</title><style>{CSS}</style></head><body>",
         f"<h1 style='font-size:17px'>ハンデ戦のハンデ差 × 人気帯(中央 {e(res['window'][0])}〜{e(res['window'][1])}、記述)</h1>",
         f"<p>発走 10 分前の単勝の市場。値は「3着内の実際 − 市場の見込み」(pt)と確定の払戻の回収率(%)。[ ] は開催日のまとまりの 95% 区間。"
         f"ハンデ戦 {res.get('target_races', 0):,} レース・{res.get('rows', 0):,} 頭。作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。</p>",
         f"<p>「全体との差」はハンデ戦の全体(C は 2021〜24)の同じ人気帯との差。色は差が 3着内 ±{RULE['top3_pt']:.0f}pt・複勝 ±{RULE['place_roi']:.0f}pt 以上で区間が 0 を外れたマス。"
         f"見た組 {cand['n_cells']}(頭数 {MIN_N} 以上)、区間が 0 を外れた量 {cand['n_excl0']}(偶然でも 5% ほど出る)。候補は札にも買い方にもしない。</p>"]
    o.append(f"<h2>候補({len(cand['cells'])})</h2>")
    if not cand["cells"]:
        o.append("<p>条件を満たす組なし</p>")
    else:
        o.append("<div class='wrap'><table><tr><th>組</th><th>頭数</th><th>3着内の差 pt</th><th>前半 / 後半</th><th>複勝の差 pt</th><th>前半 / 後半</th></tr>")
        for c in cand["cells"]:
            hv = lambda d: " / ".join("—" if h is None else f"{h:+.1f}" for h in d["halves"]) if d else "—"  # noqa: E731
            o.append(f"<tr><td>{e(c['where'])}</td><td>{c['n']:,}</td>{_td(c['top3_pt'], th=RULE['top3_pt'])}<td>{hv(c['top3_pt'])}</td>"
                     f"{_td(c['place_roi'], th=RULE['place_roi'])}<td>{hv(c['place_roi'])}</td></tr>")
        o.append("</table></div>")
    o.append("<h2>表 0 ハンデ戦の全体</h2><div class='wrap'><table><tr><th></th><th>頭数</th><th>3着内 pt</th><th>単勝 %</th><th>複勝 %</th></tr>")
    for k, name in (("all", "全部"), ("fav", "1 番人気"), *[(g, f"{g} 番人気") for g in POPS]):
        s = rep["all"][k]
        o.append(f"<tr><td>{e(name)}</td><td>{s.get('n', 0):,}</td>{_td(s.get('top3_pt'))}{_td(s.get('win_roi'), sign=False)}{_td(s.get('place_roi'), sign=False)}</tr>")
    o.append("</table></div>")
    o.append("<h3>クラスごと(1〜3 番人気 / 8 番人気以下)</h3><div class='wrap'><table><tr><th>クラス</th><th>頭数</th><th>1〜3 3着内</th><th>1〜3 複勝</th><th>8+ 3着内</th><th>8+ 複勝</th></tr>")
    for c, x in rep["by_class"].items():
        o.append(f"<tr><td>{e(c)}</td><td>{x['all'].get('n', 0):,}</td>{_td(x['1-3'].get('top3_pt'))}{_td(x['1-3'].get('place_roi'), sign=False)}"
                 f"{_td(x['8+'].get('top3_pt'))}{_td(x['8+'].get('place_roi'), sign=False)}</tr>")
    o.append("</table></div>")
    o.append("<h2>表 1 傾き(1kg あたり、pt)</h2><p>トップとの差は「トップより 1kg 軽いごと」、前走からの増減は「前走より 1kg 重いごと」。クラスの中で中心化した値も添える。</p>")
    o.append("<div class='wrap'><table><tr><th>量 × 人気帯</th><th>頭数</th><th>3着内</th><th>3着内(クラス内)</th><th>複勝</th><th>複勝(クラス内)</th></tr>")
    for name, label in (("d_top", "トップとの差"), ("d_prev", "前走からの増減")):
        for k, pname in (("all", "全部"), ("fav", "1 番人気"), *[(g, f"{g} 番人気") for g in POPS]):
            s = rep["slopes"][name][k]
            n = (s.get("top3_pt") or {}).get("n", 0)
            o.append(f"<tr><td>{e(label)} × {e(pname)}</td><td>{n:,}</td>{_td(s.get('top3_pt'), th=0.0)}{_td(s.get('top3_pt_class'), th=0.0)}"
                     f"{_td(s.get('place_roi'), th=0.0)}{_td(s.get('place_roi_class'), th=0.0)}</tr>")
    o.append("</table></div>")
    o.append("<h2>表 2 軸ごと × 人気帯</h2>")
    for a in AXES:
        o.append(f"<h3>{e(AXIS_LABEL[a])}</h3><div class='wrap'><table><tr><th>群</th><th>人気帯</th><th>頭数</th><th>3着内 pt</th><th>単勝 %</th><th>複勝 %</th>"
                 "<th>全体との差<br>3着内</th><th>全体との差<br>複勝</th><th>クラス内の差<br>3着内</th><th>クラス内の差<br>複勝</th></tr>")
        for g, row in rep["axis"][a].items():
            for k, pname in (("all", "全部"), ("fav", "1 番人気"), *[(x, f"{x} 番人気") for x in POPS]):
                s = row.get(k) or {"n": 0}
                if not s.get("n"):
                    continue
                va, ca = s.get("vs_all", {}), s.get("class_adj", {})
                o.append(f"<tr><td>{e(g)}</td><td>{e(pname)}</td><td>{s['n']:,}</td>{_td(s.get('top3_pt'))}{_td(s.get('win_roi'), sign=False)}"
                         f"{_td(s.get('place_roi'), sign=False)}{_td(va.get('top3_pt'), th=RULE['top3_pt'])}{_td(va.get('place_roi'), th=RULE['place_roi'])}"
                         f"{_td(ca.get('top3_pt'), th=RULE['top3_pt'])}{_td(ca.get('place_roi'), th=RULE['place_roi'])}</tr>")
        o.append("</table></div>")
    o.append("</body></html>")
    return "\n".join(o)


# ---- counts と run ------------------------------------------------------------------------------

def _common(results: bool):
    races, meta, last, ok, why, _ = p._common(results)
    attrs, cls = m.load_attrs(), c2.load_classes()
    ent = load_weights()
    hist = build_history(races, ent, attrs)
    targets, skip = [], Counter()
    for i, r in enumerate(ok):
        ax = m.axis_values(r, attrs, cls)
        if ax is None:
            skip["axis_missing"] += 1
            continue
        if ax["weight"] != HANDICAP:
            continue
        w = race_weights(r, ent)
        if w is None:
            skip["weight_missing"] += 1
            continue
        targets.append((i, r, ax, w))
    borders = width_borders([max(w.values()) - min(w.values()) for _, _, _, w in targets])
    return meta, why, targets, skip, ent, hist, borders


def _counts_body(meta, why, targets, skip, ent, hist, borders) -> dict:
    by_axis = {a: Counter() for a in AXES}
    pop_top, by_year, by_cls, widths = Counter(), Counter(), Counter(), Counter()
    n_rows = 0
    for _, r, ax, w in targets:
        hx = horse_axes(r, w, ent, hist, borders)
        rk = p.ranks_of(r.t10)
        by_year[r.date[:4]] += 1
        by_cls[ax["cls"]] += 1
        widths[(max(w.values()) - min(w.values())) / 2.0] += 1
        for n, x in hx.items():
            n_rows += 1
            for a in AXES:
                by_axis[a][x[a]] += 1
            pop_top[f"{p._group(rk[n], p.POP_GROUPS)} × {x['A']}"] += 1
    return {**meta, "reasons": dict(why), "skip": dict(skip), "target_races": len(targets), "target_rows": n_rows,
            "by_year": dict(sorted(by_year.items())), "by_class": dict(by_cls.most_common()),
            "by_axis": {a: {g: by_axis[a][g] for g in (*ORDER[a], NA) if by_axis[a][g]} for a in AXES},
            "pop_x_top": dict(sorted(pop_top.items())), "width_borders_kg": borders, "width_kg_races": dict(sorted(widths.items()))}


def run_counts() -> dict:
    body = _counts_body(*_common(results=False))
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), **body}


def check_phase230(rep: dict) -> dict:
    """ハンデ戦の全体が phase230 run.json の「斤量: ハンデ」と一致するか(頭数と 1〜3 番人気の 3着内のずれ)。"""
    if not P230_RUN.exists():
        return {"ok": None, "why": "phase230 run.json が無い"}
    g = json.loads(P230_RUN.read_text(encoding="utf-8"))["report"]["axis"]["weight"][HANDICAP]["group"]
    ours = {"n": rep["all"]["all"]["n"], "pop_1-3_top3_pt": rep["all"]["1-3"]["top3_pt"]["v"]}
    theirs = {"n": g["all"]["n"], "pop_1-3_top3_pt": g["pop"]["1-3"]["top3_pt"]["v"]}
    return {"ok": ours == theirs, "ours": ours, "phase230": theirs}


def run_explore() -> dict:
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    meta, why, targets, skip, ent, hist, borders = _common(results=True)
    body = _counts_body(meta, why, targets, skip, ent, hist, borders)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    keys = ("target_races", "target_rows", "by_axis", "width_borders_kg")
    if prev is None or any(prev.get(k) != body[k] for k in keys):
        raise SystemExit("counts.json が無いか、対象のレース数・頭数・群の頭数・幅の境が counts と合わない(先に counts を取り直す)")
    rows, no_pay = [], 0
    for i, r, ax, w in targets:
        if not r.has_pay:
            no_pay += 1
            continue
        rows += race_rows(r, i, fixed, ax["cls"], horse_axes(r, w, ent, hist, borders))
    boot = p.Boot2([x["date"] for x in rows])
    rep = Table(rows, boot).report()
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "market_fixed": fixed,
            **body, "no_payout_races": no_pay, "rows": len(rows), "check_phase230": check_phase230(rep), "report": rep}


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)), *DEPS], cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run", "html"))
    a = ap.parse_args(argv)
    LOGS.mkdir(parents=True, exist_ok=True)
    if a.mode == "counts":
        res = run_counts()
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "pop_x_top"}, ensure_ascii=False))
    elif a.mode == "html":
        res = json.loads(OUT.read_text(encoding="utf-8"))
        HTML.write_text(build_html(res), encoding="utf-8")
        print(f"{HTML} を作り直した")
    else:
        if OUT.exists():
            raise SystemExit(f"{OUT.name} がある(1 回だけ)")
        if dirty():
            raise SystemExit("このスクリプトか phase214・221・222・230 に未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        HTML.write_text(build_html(res), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k not in ("report", "market_fixed", "pop_x_top")}, ensure_ascii=False))
        print(json.dumps(res["report"]["candidates"], ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
