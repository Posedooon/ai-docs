"""phase230 条件別の市場の甘さの地図(中央 2020〜24、記述、Stage 1、α なし)。
設計 reports/phase230_market_map_design.md。

- 入力は phase221 と同じ(中央 2020-01-01〜2024-12-31、keiba_jv.db、0B41 区分 1 の T−10 の単勝、払戻は確定、M-a)。クラスは phase222。
- 軸: クラス・競走種別・芝ダ × 距離帯・競馬場・馬場・頭数(T−10 で生きている頭数)・斤量。人気帯は T−10 の単勝の順。
- 読まない: 2025-01 以降。どの DB にも書かない。ネットワークなし。

  uv run python scripts/phase230_market_map.py counts   件数と群の大きさだけ(着順・払戻を読まない。何度でも)→ counts.json
  uv run python scripts/phase230_market_map.py run      1 回だけ(run.json があれば止まる。counts と件数が合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase230_market_map.py html     run.json から map.html を作り直す(run.json は触らない)
"""

from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase222_class_split as c2  # noqa: E402
from keiba_ai import sources  # noqa: E402
from keiba_ai.jvdata import RACE_TYPE, WEIGHT_TYPE  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase230_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
DEPS = ("scripts/phase214_sale_price.py", "scripts/phase221_pool_depth.py", "scripts/phase222_class_split.py")

AXES = ("cls", "type", "surf_dist", "track", "going", "heads", "weight")
AXIS_LABEL = {"cls": "クラス", "type": "競走種別", "surf_dist": "芝ダ×距離帯", "track": "競馬場", "going": "馬場", "heads": "頭数", "weight": "斤量"}
DIST_BANDS = (("短", 0, 1300), ("マイル", 1400, 1600), ("中", 1700, 2000), ("長", 2100, 99999))
HEAD_BANDS = (("≤10", 1, 10), ("11-14", 11, 14), ("15-18", 15, 99))
GOING = {"良": "良", "稍重": "稍重", "重": "重不良", "不良": "重不良"}
ORDER = {"cls": tuple(c2.CLASSES), "type": ("2歳", "3歳", "3歳以上", "4歳以上"),
         "surf_dist": tuple(f"{s} {b}" for s in ("芝", "ダート") for b, _, _ in DIST_BANDS),
         "going": ("良", "稍重", "重不良"), "heads": tuple(b for b, _, _ in HEAD_BANDS), "weight": ("ハンデ", "別定", "馬齢", "定量")}
HALVES = (("前半", "2020", "2022"), ("後半", "2023", "2024"))
MIN_N_CI = 1000  # 表 3 で区間を付ける最小の頭数
RULE_A = {"pop": "1-3", "min_n": 1000, "pt": 2.0}  # 1〜3 番人気の 3着内(M-a 比、pt)
RULE_B = {"pop": "8+", "min_n": 2000, "roi_hi": 80.0, "roi_lo": 60.0}  # 8 番人気以下の複勝の回収率(%)
TOP_K = 5


# ---- 群の割り当て ---------------------------------------------------------------------------------

def _band(v: int, bands) -> str | None:
    for name, lo, hi in bands:
        if lo <= v <= hi:
            return name
    return None


def dist_band(distance_m) -> str | None:
    return None if distance_m is None else _band(int(distance_m), DIST_BANDS)


def surf_dist_band(surface, distance_m) -> str | None:
    b = dist_band(distance_m)
    return f"{surface} {b}" if surface in ("芝", "ダート") and b else None


def head_band(n: int) -> str | None:
    return _band(int(n), HEAD_BANDS)


def going_band(cond) -> str | None:
    return GOING.get((cond or "").strip())


def type_label(code) -> str | None:
    t = RACE_TYPE.get((code or "").strip())
    return None if t is None or t[1] else t[0]  # 障害は無し(平地だけ読むので出ない)


def weight_label(code) -> str | None:
    return WEIGHT_TYPE.get((code or "").strip())


def groups_of(axis: str, present) -> list[str]:
    """present は群 → 件数か群の集合。決めた順(ORDER)があればその順、無ければ名前順。無い群は省く。"""
    keys = set(present)
    return [g for g in ORDER[axis] if g in keys] if axis in ORDER else sorted(keys)


def load_attrs() -> dict[str, dict]:
    """レース → 軸の値(クラス・頭数以外)。読むだけ。"""
    ch = sources.central_db("research", until=p.WINDOW[1])
    conn = p._ro(ch.path)
    q = ("SELECT r.race_id, j.type_code, r.surface, r.distance_m, r.track_name, r.track_condition, j.weight_code "
         "FROM races r JOIN races_jv j ON j.race_id = r.race_id WHERE r.date BETWEEN ? AND ?")
    out = {}
    for rid, tc, surf, dist, tname, cond, wc in conn.execute(q, p.WINDOW).fetchall():
        out[rid] = {"type": type_label(tc), "surf_dist": surf_dist_band(surf, dist), "track_name": tname or "",
                    "going": going_band(cond), "weight": weight_label(wc)}
    conn.close()
    return out


def axis_values(r: p.Race, attrs: dict, cls: dict) -> dict[str, str] | None:
    """レースの 7 軸の値。どれかが無ければ None(counts で数える)。"""
    a, c = attrs.get(r.rid), cls.get(r.rid, "other")
    if a is None or c == "other" or not r.t10:
        return None
    v = {"cls": c, "type": a["type"], "surf_dist": a["surf_dist"], "track": f"{r.track} {a['track_name']}".strip(),
         "going": a["going"], "heads": head_band(len(r.t10)), "weight": a["weight"]}
    return None if any(x is None for x in v.values()) else v


def missing_axes(r: p.Race, attrs: dict, cls: dict) -> list[str]:
    a = attrs.get(r.rid)
    if a is None:
        return ["attrs"]
    out = [k for k in ("type", "surf_dist", "going", "weight") if a[k] is None]
    if cls.get(r.rid, "other") == "other":
        out.append("cls")
    return out or ["none"]


# ---- 行 ---------------------------------------------------------------------------------------------

def race_rows(r: p.Race, idx: int, fixed: dict, ax: dict) -> list[dict]:
    mk = p.market_probs(r.t10, fixed)
    rk = p.ranks_of(r.t10)
    rows = []
    for n, (q, ew, e3) in mk.items():
        x = r.runners[n]
        f = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        rows.append({"date": r.date, "year": r.date[:4], "race": idx, **ax, "pop": rk[n], "popg": p._group(rk[n], p.POP_GROUPS),
                     "oband": p.odds_band(r.t10[n]), "odds": r.t10[n], "expw": ew, "exp3": e3, "win": f == 1,
                     "top3": f is not None and f <= 3, "win_ret": r.win_pay.get(n, 0) / 100.0, "place_ret": r.place_pay.get(n, 0) / 100.0})
    return rows


def class_adjusted(v: np.ndarray, cls: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """mask の行について、v からそのクラスの平均(mask の中)を引く。mask の外は 0。
    群の中でこれを平均すると「各クラスの中の差を頭数で重み付けした平均」(クラスの偏りを外した差)になる。"""
    out = np.zeros(len(v), dtype=float)
    for c in set(cls[mask].tolist()):
        m = mask & (cls == c)
        out[m] = v[m] - v[m].mean()
    return out


def _excl0(ci) -> bool:
    return ci is not None and (ci[0] > 0 or ci[1] < 0)


def _same_sign(v: float, halves) -> bool:
    return v != 0 and all(h is not None and h != 0 and (h > 0) == (v > 0) for h in halves)


def screen_candidates(cells: list[dict]) -> dict:
    """候補の選別(設計 1 章)。a: 1〜3 番人気の 3着内 pt、b: 8 番人気以下の複勝の回収率。前後半で同じ向き・区間が 0 を含まない。"""
    danger, come, hole_come, hole_not = [], [], [], []
    for c in cells:
        a = c.get("a")
        if a and abs(a["v"]) >= RULE_A["pt"] and _excl0(a["ci95"]) and _same_sign(a["v"], a["halves"]):
            (come if a["v"] > 0 else danger).append({"where": c["where"], "n": c["n_1-3"], **a})
        b = c.get("b")
        if b and _excl0(b["ci95"]) and _same_sign(b["d"], b["halves"]):
            if b["roi"] >= RULE_B["roi_hi"] and b["d"] > 0:
                hole_come.append({"where": c["where"], "n": c["n_8+"], **b})
            elif b["roi"] <= RULE_B["roi_lo"] and b["d"] < 0:
                hole_not.append({"where": c["where"], "n": c["n_8+"], **b})
    danger.sort(key=lambda x: x["v"])
    come.sort(key=lambda x: -x["v"])
    hole_come.sort(key=lambda x: -x["roi"])
    hole_not.sort(key=lambda x: x["roi"])
    return {"a_danger": danger[:TOP_K], "a_come": come[:TOP_K], "b_hole_come": hole_come[:TOP_K], "b_hole_not": hole_not[:TOP_K],
            "n_cells": len(cells), "n_cells_a": sum(1 for c in cells if "a" in c), "n_cells_b": sum(1 for c in cells if "b" in c),
            "n_excl0_a": sum(1 for c in cells if "a" in c and _excl0(c["a"]["ci95"])),
            "n_excl0_b": sum(1 for c in cells if "b" in c and _excl0(c["b"]["ci95"])),
            "n_pass_a": len(danger) + len(come), "n_pass_b": len(hole_come) + len(hole_not),
            "rules": {"a": RULE_A, "b": RULE_B, "top_k": TOP_K, "halves": [list(h) for h in HALVES]}}


class Table:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot, self.n = boot, len(rows)
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.race = np.array([r["race"] for r in rows], dtype=np.int64)
        self.ax = {a: np.array([r[a] for r in rows], dtype=object) for a in AXES}
        self.popg, self.oband = (np.array([r[k] for r in rows], dtype=object) for k in ("popg", "oband"))
        self.pop = np.array([r["pop"] for r in rows], dtype=float)
        self.ex3 = np.array([float(r["top3"]) - r["exp3"] for r in rows], dtype=float)
        self.win_ret = np.array([r["win_ret"] for r in rows], dtype=float)
        self.place_ret = np.array([r["place_ret"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)
        self.half = {name: np.array([lo <= r["year"] <= hi for r in rows], dtype=bool) for name, lo, hi in HALVES}
        self.allm = np.ones(self.n, dtype=bool)

    def groups(self, axis: str) -> list[str]:
        return groups_of(axis, set(self.ax[axis].tolist()))

    def _pt(self, mask: np.ndarray, v: np.ndarray) -> float | None:
        n = int(mask.sum())
        return None if n == 0 else round(float(v[mask].sum() / n) * 100.0, 4)

    def summary(self, mask: np.ndarray, ci: bool = True) -> dict:
        n = int(mask.sum())
        if n == 0:
            return {"n": 0}
        out = {"n": n, "races": int(len(set(self.race[mask].tolist())))}
        if ci:
            b, d = self.boot, self.day
            out.update({"top3_pt": b.ratio(d, mask, self.ex3, self.ones, 100.0), "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0),
                        "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0)})
        else:
            out.update({"top3_pt": {"v": self._pt(mask, self.ex3)}, "win_roi": {"v": self._pt(mask, self.win_ret)},
                        "place_roi": {"v": self._pt(mask, self.place_ret)}})
        return out

    def bias(self, mask: np.ndarray, ci: bool = True) -> dict | None:
        """穴バイアス = 複勝の回収率(1〜3 番人気)− 複勝の回収率(8 番人気以下)、pt。"""
        a, b = mask & (self.popg == "1-3"), mask & (self.popg == "8+")
        if ci:
            return self.boot.diff(self.day, a, b, self.place_ret, self.ones, 100.0)
        x, y = self._pt(a, self.place_ret), self._pt(b, self.place_ret)
        return None if x is None or y is None else {"v": round(x - y, 4)}

    def group(self, mask: np.ndarray) -> dict:
        return {"all": self.summary(mask), "fav": self.summary(mask & (self.pop == 1)),
                "pop": {g: self.summary(mask & (self.popg == g)) for g, _, _ in p.POP_GROUPS},
                "oband": {o: self.summary(mask & (self.oband == o), ci=False) for o in p.ODDS_BANDS}, "bias_pt": self.bias(mask)}

    def contrast(self, ma: np.ndarray, mb: np.ndarray) -> dict:
        b, d = self.boot, self.day
        parts = {"fav": (ma & (self.pop == 1), mb & (self.pop == 1))}
        parts.update({f"pop_{g}": (ma & (self.popg == g), mb & (self.popg == g)) for g, _, _ in p.POP_GROUPS})
        out = {k: {"n": [int(x.sum()), int(y.sum())], "top3_pt": b.diff(d, x, y, self.ex3, self.ones, 100.0),
                   "win_roi": b.diff(d, x, y, self.win_ret, self.ones, 100.0), "place_roi": b.diff(d, x, y, self.place_ret, self.ones, 100.0)}
               for k, (x, y) in parts.items()}
        out["bias_pt"] = b.diff2(d, (ma & (self.popg == "1-3"), ma & (self.popg == "8+")),
                                 (mb & (self.popg == "1-3"), mb & (self.popg == "8+")), self.place_ret, self.ones, 100.0)
        return out

    def adjusted(self) -> dict:
        """表 2: クラスをそろえた差(各クラスの中の差を頭数で重み付けした平均)。クラスの平均は固定して区間を付ける。"""
        out: dict = {}
        pops = {"fav": self.pop == 1, **{g: self.popg == g for g, _, _ in p.POP_GROUPS}}
        for k, mk in pops.items():
            adj = {q: class_adjusted(getattr(self, q), self.ax["cls"], mk) for q in ("ex3", "win_ret", "place_ret")}
            for a in AXES:
                if a == "cls":
                    continue
                for g in self.groups(a):
                    m = mk & (self.ax[a] == g)
                    n = int(m.sum())
                    if n == 0:
                        continue
                    out.setdefault(a, {}).setdefault(g, {})[k] = {
                        "n": n, "top3_pt": self.boot.ratio(self.day, m, adj["ex3"], self.ones, 100.0),
                        "win_roi": self.boot.ratio(self.day, m, adj["win_ret"], self.ones, 100.0),
                        "place_roi": self.boot.ratio(self.day, m, adj["place_ret"], self.ones, 100.0)}
        return out

    def cross(self) -> dict:
        """表 3: クラス × 他の軸 × 人気帯。頭数 MIN_N_CI 未満のマスは区間なし(参考)。"""
        out: dict = {}
        for c in self.groups("cls"):
            mc = self.ax["cls"] == c
            for a in AXES:
                if a == "cls":
                    continue
                for g in self.groups(a):
                    m = mc & (self.ax[a] == g)
                    n = int(m.sum())
                    if n == 0:
                        continue
                    cell = {"races": int(len(set(self.race[m].tolist()))), "n": n, "bias_pt": self.bias(m, ci=n >= MIN_N_CI)}
                    mf = m & (self.pop == 1)
                    cell["fav"] = self.summary(mf, ci=int(mf.sum()) >= MIN_N_CI)
                    for k, _, _ in p.POP_GROUPS:
                        mk = m & (self.popg == k)
                        cell[f"pop_{k}"] = self.summary(mk, ci=int(mk.sum()) >= MIN_N_CI)
                    out.setdefault(c, {}).setdefault(a, {})[g] = cell
        return out

    def _cell_masks(self):
        for a in AXES:
            for g in self.groups(a):
                yield f"{AXIS_LABEL[a]}: {g}", self.ax[a] == g
        for c in self.groups("cls"):
            mc = self.ax["cls"] == c
            for a in AXES:
                if a == "cls":
                    continue
                for g in self.groups(a):
                    m = mc & (self.ax[a] == g)
                    if m.any():
                        yield f"クラス {c} × {AXIS_LABEL[a]}: {g}", m

    def _cell(self, where: str, m: np.ndarray) -> dict:
        """候補の選別に使う 1 マス。a は 1〜3 番人気の 3着内 pt(M-a 比)、b は 8 番人気以下の複勝の回収率(窓の全体の 8 番人気以下との差)。"""
        m13, m8, a8 = m & (self.popg == "1-3"), m & (self.popg == "8+"), self.popg == "8+"
        c = {"where": where, "n_1-3": int(m13.sum()), "n_8+": int(m8.sum())}
        if c["n_1-3"] >= RULE_A["min_n"]:
            r = self.boot.ratio(self.day, m13, self.ex3, self.ones, 100.0)
            c["a"] = {"v": r["v"], "ci95": r["ci95"], "halves": [self._pt(m13 & self.half[h], self.ex3) for h, _, _ in HALVES]}
        if c["n_8+"] >= RULE_B["min_n"]:
            d = self.boot.diff(self.day, m8, a8, self.place_ret, self.ones, 100.0)
            halves = []
            for h, _, _ in HALVES:
                x, y = self._pt(m8 & self.half[h], self.place_ret), self._pt(a8 & self.half[h], self.place_ret)
                halves.append(None if x is None or y is None else round(x - y, 4))
            c["b"] = {"roi": self._pt(m8, self.place_ret), "d": d["v"], "ci95": d["ci95"], "halves": halves}
        return c

    def report(self) -> dict:
        out = {"all": self.group(self.allm), "axis": {}, "axis_class_adjusted": self.adjusted(), "cross": self.cross()}
        for a in AXES:
            out["axis"][a] = {}
            for g in self.groups(a):
                m = self.ax[a] == g
                out["axis"][a][g] = {"group": self.group(m), "vs_all": self.contrast(m, self.allm)}
        cells = [self._cell(w, m) for w, m in self._cell_masks()]
        out["cells"] = cells
        out["candidates"] = screen_candidates(cells)
        out["halves_all"] = {h: {"pop_1-3_top3_pt": self._pt(self.half[h] & (self.popg == "1-3"), self.ex3),
                                 "pop_8+_place_roi": self._pt(self.half[h] & (self.popg == "8+"), self.place_ret)} for h, _, _ in HALVES}
        return out


# ---- 1 枚の表(HTML) -------------------------------------------------------------------------------

CSS = ("body{font:13px/1.4 sans-serif;margin:8px;color:#222}table{border-collapse:collapse;margin:6px 0 14px}"
       "td,th{border:1px solid #bbb;padding:2px 5px;text-align:right;white-space:nowrap;vertical-align:top}th{background:#f3f3f3}"
       "td:first-child,th:first-child{text-align:left}td.pos{background:#dbeafe}td.neg{background:#fee2e2}small{color:#666}"
       "h2{margin:18px 0 4px;font-size:15px}h3{margin:12px 0 2px;font-size:13px}p{margin:4px 0}details{margin:4px 0}summary{cursor:pointer}")


def _td(d, sign: bool = True, mark: bool = True) -> str:
    if not d or d.get("v") is None:
        return "<td>—</td>"
    v = d["v"]
    f = (lambda x: f"{x:+.1f}") if sign else (lambda x: f"{x:.1f}")
    s, cls = f(v), ""
    if d.get("ci95"):
        lo, hi = d["ci95"]
        s += f"<br><small>[{f(lo)}, {f(hi)}]</small>"
        if mark and sign and (lo > 0 or hi < 0) and abs(v) >= RULE_A["pt"]:  # 色は差(pt)だけ。回収率(sign=False)は 0 と比べない
            cls = ' class="pos"' if v > 0 else ' class="neg"'
    return f"<td{cls}>{s}</td>"


def _n(d) -> str:
    return f"<td>{d.get('n', 0):,}</td>" if d else "<td>0</td>"


def build_html(res: dict) -> str:
    rep, e = res["report"], _html.escape
    cand = rep["candidates"]
    o = [f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase230 市場の甘さの地図</title><style>{CSS}</style></head><body>",
         f"<h1 style='font-size:17px'>条件別の市場の甘さの地図(中央 {e(res['window'][0])}〜{e(res['window'][1])}、記述)</h1>",
         f"<p>発走 10 分前の単勝の市場。値は「3着内の実際 − 市場の見込み M-a」(pt)と、確定の払戻の回収率(%)。[ ] は開催日のまとまりの 95% 区間。"
         f"行 {res.get('rows', 0):,} 頭・レース {res.get('races_with_axes', 0):,}。作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。</p>",
         f"<p>読み方: マスは {cand['n_cells']}(1〜3 番人気で頭数 {RULE_A['min_n']:,} 以上 {cand['n_cells_a']}、8 番人気以下で {RULE_B['min_n']:,} 以上 {cand['n_cells_b']})。"
         f"区間が 0 を外れたのは a {cand['n_excl0_a']}・b {cand['n_excl0_b']}(偶然でも 5% ほど出る)。"
         f"候補は |値| ≥ {RULE_A['pt']}pt(a)/ 回収率 ≥ {RULE_B['roi_hi']:.0f}% か ≤ {RULE_B['roi_lo']:.0f}%(b)、前半 2020〜22 と後半 2023〜24 で同じ向き、の各上位 {TOP_K}。"
         f"候補は札にも買い方にもせず、次の段(条件に市場が使っていない情報を足す)の入口。</p>"]
    o.append("<h2>候補</h2>")
    for key, title, kind in (("a_danger", "危ない人気馬: 1〜3 番人気の 3着内 ≤ −2pt", "a"), ("a_come", "来る人気馬: 1〜3 番人気の 3着内 ≥ +2pt", "a"),
                             ("b_hole_come", "穴が来る: 8 番人気以下の複勝 ≥ 80%", "b"), ("b_hole_not", "穴が来ない: 8 番人気以下の複勝 ≤ 60%", "b")):
        rows = cand.get(key, [])
        o.append(f"<h3>{e(title)}({len(rows)})</h3>")
        if not rows:
            o.append("<p>条件を満たすマスなし</p>")
            continue
        hdr = "<th>値 pt [区間]</th>" if kind == "a" else "<th>複勝 %</th><th>全体との差 pt [区間]</th>"
        o.append(f"<table><tr><th>場所</th><th>頭数</th>{hdr}<th>前半 / 後半</th></tr>")
        for c in rows:
            hv = " / ".join("—" if h is None else f"{h:+.1f}" for h in c["halves"])
            if kind == "a":
                o.append(f"<tr><td>{e(c['where'])}</td><td>{c['n']:,}</td>{_td({'v': c['v'], 'ci95': c['ci95']})}<td>{hv}</td></tr>")
            else:
                o.append(f"<tr><td>{e(c['where'])}</td><td>{c['n']:,}</td><td>{c['roi']:.1f}</td>{_td({'v': c['d'], 'ci95': c['ci95']})}<td>{hv}</td></tr>")
        o.append("</table>")
    g = rep["all"]
    o.append("<h2>表 0 窓の全体</h2><table><tr><th></th><th>頭数</th><th>3着内 pt</th><th>単勝 %</th><th>複勝 %</th></tr>")
    for name, s in (("全部", g["all"]), ("1 番人気", g["fav"]), *[(f"{k} 番人気", g["pop"][k]) for k, _, _ in p.POP_GROUPS]):
        o.append(f"<tr><td>{e(name)}</td>{_n(s)}{_td(s.get('top3_pt'), mark=False)}{_td(s.get('win_roi'), sign=False)}{_td(s.get('place_roi'), sign=False)}</tr>")
    o.append(f"<tr><td>穴バイアス(複勝 1〜3 − 8 以下)</td><td></td>{_td(g['bias_pt'], mark=False)}<td></td><td></td></tr></table>")
    o.append("<h2>表 1 単独の軸 × 人気帯</h2><p>3着内は pt、複勝は %。色は 1〜3 番人気の 3着内が ±2pt 以上で区間が 0 を外れたマス(青 = 来る、赤 = 危ない)。「全体との差」は 1〜3 番人気の 3着内 pt の、窓の全体との差。</p>")
    for a in AXES:
        o.append(f"<h3>{e(AXIS_LABEL[a])}</h3><table><tr><th>群</th><th>レース</th><th>1番人気<br>3着内</th><th>1〜3<br>3着内</th><th>1〜3<br>複勝</th>"
                 "<th>1〜3<br>全体との差</th><th>4〜7<br>3着内</th><th>8+<br>3着内</th><th>8+<br>複勝</th><th>穴バイアス</th></tr>")
        for grp, x in rep["axis"][a].items():
            gg, vs = x["group"], x["vs_all"]
            o.append(f"<tr><td>{e(grp)}</td><td>{gg['all'].get('races', 0):,}</td>{_td(gg['fav'].get('top3_pt'), mark=False)}"
                     f"{_td(gg['pop']['1-3'].get('top3_pt'))}{_td(gg['pop']['1-3'].get('place_roi'), sign=False)}{_td(vs['pop_1-3']['top3_pt'], mark=False)}"
                     f"{_td(gg['pop']['4-7'].get('top3_pt'), mark=False)}{_td(gg['pop']['8+'].get('top3_pt'), mark=False)}"
                     f"{_td(gg['pop']['8+'].get('place_roi'), sign=False)}{_td(gg['bias_pt'], mark=False)}</tr>")
        o.append("</table>")
    o.append("<h2>表 2 クラスをそろえた差</h2><p>各クラスの中で群と全体の差を取り、頭数で重み付けした平均。競馬場・距離帯・頭数・斤量の差がクラスの代理かを見る(クラスの平均は固定して区間を付けた)。</p>")
    for a, groups in rep["axis_class_adjusted"].items():
        o.append(f"<h3>{e(AXIS_LABEL[a])}</h3><table><tr><th>群</th><th>1番人気<br>3着内</th><th>1〜3<br>3着内</th><th>1〜3<br>複勝</th><th>8+<br>3着内</th><th>8+<br>複勝</th></tr>")
        for grp, x in groups.items():
            o.append(f"<tr><td>{e(grp)}</td>{_td(x.get('fav', {}).get('top3_pt'), mark=False)}{_td(x.get('1-3', {}).get('top3_pt'))}"
                     f"{_td(x.get('1-3', {}).get('place_roi'), mark=False)}{_td(x.get('8+', {}).get('top3_pt'), mark=False)}{_td(x.get('8+', {}).get('place_roi'), mark=False)}</tr>")
        o.append("</table>")
    o.append(f"<h2>表 3 クラス × 他の軸 × 人気帯</h2><p>頭数 {MIN_N_CI:,} 未満のマスは区間なし(参考)。</p>")
    for c, axes in rep["cross"].items():
        o.append(f"<details open><summary>クラス {e(c)}</summary><table><tr><th>軸: 群</th><th>レース</th><th>1〜3<br>頭数</th><th>1〜3<br>3着内</th><th>1〜3<br>複勝</th>"
                 "<th>8+<br>頭数</th><th>8+<br>3着内</th><th>8+<br>複勝</th><th>穴バイアス</th></tr>")
        for a, groups in axes.items():
            for grp, x in groups.items():
                p13, p8 = x["pop_1-3"], x["pop_8+"]
                o.append(f"<tr><td>{e(AXIS_LABEL[a])}: {e(grp)}</td><td>{x['races']:,}</td>{_n(p13)}{_td(p13.get('top3_pt'))}{_td(p13.get('place_roi'), sign=False)}"
                         f"{_n(p8)}{_td(p8.get('top3_pt'), mark=False)}{_td(p8.get('place_roi'), sign=False)}{_td(x['bias_pt'], mark=False)}</tr>")
        o.append("</table></details>")
    o.append("</body></html>")
    return "\n".join(o)


# ---- counts と run ------------------------------------------------------------------------------

def _common(results: bool):
    races, meta, last, ok, why, borders = p._common(results)
    return meta, ok, why, load_attrs(), c2.load_classes()


def _counts_body(meta, ok, why, attrs, cls) -> dict:
    by_axis, missing, n_ok = {a: Counter() for a in AXES}, Counter(), 0
    cells13, cells8 = Counter(), Counter()
    for r in ok:
        ax = axis_values(r, attrs, cls)
        if ax is None:
            missing[",".join(missing_axes(r, attrs, cls))] += 1
            continue
        n_ok += 1
        for a in AXES:
            by_axis[a][ax[a]] += 1
        rk = p.ranks_of(r.t10)  # 表 3 のマスの頭数(T−10 の順位から。結果は読まない)
        n13, n8 = sum(1 for v in rk.values() if v <= 3), sum(1 for v in rk.values() if v >= 8)
        for a in AXES:
            if a != "cls":
                cells13[f"{ax['cls']} × {a}: {ax[a]}"] += n13
                cells8[f"{ax['cls']} × {a}: {ax[a]}"] += n8
    return {**meta, "reasons": dict(why), "target_races": len(ok), "races_with_axes": n_ok, "axis_missing": dict(missing),
            "by_axis": {a: {g: by_axis[a][g] for g in groups_of(a, by_axis[a])} for a in AXES},
            "cross_cells": len(cells13),
            "cross_cells_under_min": {"1-3": sum(1 for v in cells13.values() if v < RULE_A["min_n"]),
                                      "8+": sum(1 for v in cells8.values() if v < RULE_B["min_n"])}}


def run_counts() -> dict:
    meta, ok, why, attrs, cls = _common(results=False)
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW),
            **_counts_body(meta, ok, why, attrs, cls)}


def run_explore() -> dict:
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    meta, ok, why, attrs, cls = _common(results=True)
    body = _counts_body(meta, ok, why, attrs, cls)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or prev["target_races"] != body["target_races"] or prev["by_axis"] != body["by_axis"]:
        raise SystemExit("counts.json が無いか、対象のレース数・軸ごとの群の数が counts と合わない(先に counts を取り直す)")
    rows, no_pay = [], 0
    for i, r in enumerate(ok):
        ax = axis_values(r, attrs, cls)
        if ax is None:
            continue
        if not r.has_pay:
            no_pay += 1
            continue
        rows += race_rows(r, i, fixed, ax)
    boot = p.Boot2([x["date"] for x in rows])
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "market_fixed": fixed,
            **body, "no_payout_rows": no_pay, "rows": len(rows), "report": Table(rows, boot).report()}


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
        print(json.dumps(res, ensure_ascii=False))
    elif a.mode == "html":
        res = json.loads(OUT.read_text(encoding="utf-8"))
        HTML.write_text(build_html(res), encoding="utf-8")
        print(f"{HTML} を作り直した")
    else:
        if OUT.exists():
            raise SystemExit(f"{OUT.name} がある(1 回だけ)")
        if dirty():
            raise SystemExit("このスクリプトか phase214・221・222 に未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        HTML.write_text(build_html(res), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k not in ("report", "market_fixed")}, ensure_ascii=False))
        print(json.dumps({k: v for k, v in res["report"]["candidates"].items() if k != "rules"}, ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
