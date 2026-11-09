"""phase253 前走の相手のその後(レースのレベル)は人気に入りきっているか(中央 2021〜24、記述、Stage 1、α なし)。
設計 reports/phase253_race_level_design.md。読み込みは phase231 と同じ(中央 2020〜24、T−10 の単勝、M-a)、評価は 2021〜24。
レースのレベル s = 前走の相手(自分以外)の、前走の翌日〜今回の前日の次の 1〜3 走の
(3着内の数 − 頭数で決まる偶然の分) ÷ (走の数 + 10)。日数の層の中の三分位で 弱い / 中 / 強い。

  uv run python scripts/phase253_race_level.py counts   件数だけ(着順・払戻・走破タイムを読まない。何度でも)→ counts.json
  uv run python scripts/phase253_race_level.py run      1 回だけ(run.json があれば止まる。counts と合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase253_race_level.py html     run.json から map.html を作り直す
"""

from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import subprocess
import sys
from bisect import bisect_left, bisect_right
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase222_class_split as c2  # noqa: E402
import phase230_market_map as m  # noqa: E402
import phase231_cond_info as ci  # noqa: E402
from keiba_ai import sources  # noqa: E402
from phase214_sale_price import odds_band  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase253_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
DEPS = ("scripts/phase214_sale_price.py", "scripts/phase221_pool_depth.py", "scripts/phase222_class_split.py",
        "scripts/phase230_market_map.py", "scripts/phase231_cond_info.py", "scripts/h014_training_explore.py")
EVAL, EVAL_YEARS, HALVES = ci.EVAL, ci.EVAL_YEARS, ci.HALVES
NEXT_RUNS, K0, MIN_K = 3, 10, 5  # 相手ごとの次の走の数・0 へ寄せる強さ(走の数)・「測れない」の境(走の合計)
MIN_K_AHEAD = 2  # 本 2 の副「前にいた相手だけ」の境(相手が 1〜4 頭なので。run の前に決めた)
MIN_TERCILE = 30  # 三分位を作る最小の行数
GAP_STRATA = (("<35", 0, 34), ("35-84", 35, 84), ("85+", 85, 10 ** 6))
K_BANDS = (("0-4", 0, 4), ("5-9", 5, 9), ("10+", 10, 10 ** 9))
LEVELS, NA = ("弱い", "中", "強い"), "測れない"
POPS = ("1-3", "4-7", "8+")
OBANDS = ("<5", "5-9.9", "10-29.9", "30+")
RULE = dict(ci.RULE)  # 候補の目安: 3着内 2pt・複勝 5pt
QTY = ("top3_pt", "win_roi", "place_roi")
WIN_M = ("0.0-0.1", "0.2-0.4", "0.5+", "なし")
LOSE_M = ("≤0.2", "0.3-0.5")
CLS_G = ("1勝", "2勝", "3勝", "OP・重賞")
PFIN = ("1", "2-5", "6+")


# ---- 群の割り当て(テストあり) ------------------------------------------------------------------------

def _band(v: int, bands) -> str:
    for name, lo, hi in bands:
        if lo <= v <= hi:
            return name
    raise ValueError(v)


def gap_stratum(days: int) -> str:
    return _band(days, GAP_STRATA)


def k_band(k: int) -> str:
    return _band(k, K_BANDS)


def win_margin_band(tenths: int | None) -> str:
    """本 1: 2 着との差(0.1 秒の数)。"""
    if tenths is None:
        return "なし"
    return "0.0-0.1" if tenths <= 1 else ("0.2-0.4" if tenths <= 4 else "0.5+")


def lose_margin_band(tenths: int | None) -> str | None:
    """本 2: 勝ち馬との差。0.5 秒を超える・時計が無いときは None(本 2 の外)。"""
    if tenths is None or tenths > 5:
        return None
    return "≤0.2" if tenths <= 2 else "0.3-0.5"


def prev_fin_band(fin: int | None) -> str | None:
    if fin is None:
        return None
    return "1" if fin == 1 else ("2-5" if fin <= 5 else "6+")


def cls_group(c: str) -> str:
    return "OP・重賞" if c in ("OP", "重賞") else c


def level_score(t: float, e: float, k: int) -> float:
    return (t - e) / (k + K0)


def tercile_edges(vals: list[float]) -> list[float] | None:
    return [float(v) for v in np.quantile(np.array(vals, dtype=float), [1 / 3, 2 / 3])] if len(vals) >= MIN_TERCILE else None


def level_of(s: float, edges: list[float] | None) -> str:
    if edges is None:
        return NA
    return "弱い" if s <= edges[0] else ("中" if s <= edges[1] else "強い")


# ---- 前走の相手のその後(今回の前日まで) -----------------------------------------------------------------------

def build_field(races: list[p.Race], ent: dict) -> tuple[dict, dict]:
    """レース → [(馬, 馬番, 着順)](出走した馬。取消・除外を除く)と、レース → 頭数。"""
    field, heads = {}, {}
    for r in races:
        lst = []
        for n, x in r.runners.items():
            if x["ab"] in p.NOT_STARTED:
                continue
            e = ent.get((r.rid, n))
            fin = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
            lst.append((e["hid"] if e else None, n, fin))
        field[r.rid], heads[r.rid] = lst, len(lst)
    return field, heads


def opponent_sums(prev: dict, me: str, date: str, field: dict, heads: dict, hist: dict,
                  ahead_of: int | None = None) -> tuple[int, int, int, float, float]:
    """前走 P(prev = {rid, date})の相手(自分以外)の、P の翌日〜今回の前日の次の 1〜3 走の
    (走の数 K, 3着内 T, 勝ち W, 3着内の偶然の分 E3, 勝ちの偶然の分 E1)。ahead_of を渡すと P で前にいた相手(着順 < ahead_of)だけ。"""
    K = T = W = 0
    E3 = E1 = 0.0
    for hid, _num, fin in field.get(prev["rid"], ()):
        if hid is None or hid == me:
            continue
        if ahead_of is not None and (fin is None or fin >= ahead_of):
            continue
        h = hist.get(hid)
        if not h:
            continue
        i0, i1 = bisect_right(h["dates"], prev["date"]), bisect_left(h["dates"], date)
        for run in h["runs"][i0:i1][:NEXT_RUNS]:
            n = heads.get(run["rid"]) or 1
            K += 1
            E3 += min(3, n) / n
            E1 += 1.0 / n
            if run["fin"] is not None:
                T += int(run["fin"] <= 3)
                W += int(run["fin"] == 1)
    return K, T, W, E3, E1


def margins(prev_rid: str, me: str, field: dict, times: dict) -> tuple[int | None, int | None]:
    """前走の (2 着との差, 勝ち馬との差) を 0.1 秒の数で。自分か相手の時計が無ければ None。"""
    mine, others = None, []
    for hid, num, fin in field.get(prev_rid, ()):
        t = times.get((prev_rid, num))
        if t is None or fin is None:
            continue
        if hid == me:
            mine = t
        else:
            others.append(t)
    if mine is None or not others:
        return None, None
    best = min(others)
    return int(round((best - mine) * 10)), int(round((mine - min(best, mine)) * 10))


def load_times() -> dict[tuple[str, int], float]:
    """(race_id, 馬番) → 走破タイム(秒)。run だけで読む。"""
    ch = sources.central_db("research", until=p.WINDOW[1])
    conn = p._ro(ch.path)
    q = ("SELECT e.race_id, e.horse_number, e.time FROM entries e JOIN races r ON r.race_id = e.race_id "
         "WHERE r.date BETWEEN ? AND ? AND e.time IS NOT NULL")
    out = {(rid, int(num)): float(t) for rid, num, t in conn.execute(q, p.WINDOW).fetchall() if num is not None}
    conn.close()
    return out


# ---- 行 ---------------------------------------------------------------------------------------------------

def race_rows(r: p.Race, idx: int, fixed: dict, cls: str, ent: dict, hist: dict, field: dict, heads: dict) -> list[dict]:
    mk, rk = p.market_probs(r.t10, fixed), p.ranks_of(r.t10)
    rows = []
    for n, (_q, _ew, e3) in mk.items():
        x, e = r.runners[n], ent.get((r.rid, n), {})
        hid = e.get("hid")
        f = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        info = ci.horse_info(ci.before(hist.get(hid), r.date), r.date, cls, r.track) if hid else {"prev": None, "days": None}
        prev = info["prev"]
        row = {"date": r.date, "year": r.date[:4], "race": idx, "rid": r.rid, "num": n, "hid": hid, "cls": cls, "cls_g": cls_group(cls),
               "pop": rk[n], "popg": p._group(rk[n], p.POP_GROUPS), "odds": r.t10[n], "oband": odds_band(r.t10[n]), "exp3": e3,
               "top3": f is not None and f <= 3, "win_ret": r.win_pay.get(n, 0) / 100.0, "place_ret": r.place_pay.get(n, 0) / 100.0,
               "prev": prev is not None, "prev_rid": prev["rid"] if prev else None, "prev_date": prev["date"] if prev else None,
               "prev_fin": prev["fin"] if prev else None, "gap": gap_stratum(info["days"]) if prev else None,
               "K": 0, "T": 0, "W": 0, "E3": 0.0, "E1": 0.0}
        if prev:
            row["K"], row["T"], row["W"], row["E3"], row["E1"] = opponent_sums(prev, hid, r.date, field, heads, hist)
        rows.append(row)
    return rows


def attach_levels(rows: list[dict], s_key: str, ok_key: str, out_key: str) -> dict:
    """日数の層の中の三分位で 弱い / 中 / 強い。ok_key が偽の行は「測れない」。戻りは層 → 境。"""
    edges = {g: tercile_edges([x[s_key] for x in rows if x[ok_key] and x["gap"] == g]) for g, _, _ in GAP_STRATA}
    for x in rows:
        x[out_key] = level_of(x[s_key], edges[x["gap"]]) if x[ok_key] else NA
    return {g: (None if e is None else [round(v, 6) for v in e]) for g, e in edges.items()}


def attach_run(rows: list[dict], ctx: dict, times: dict) -> dict:
    """着順・走破タイムを読んで作る値(run だけ)。戻りは三分位の境。"""
    field, heads, hist = ctx["field"], ctx["heads"], ctx["hist"]
    for x in rows:
        x["ok"] = bool(x["prev"] and x["K"] >= MIN_K)
        x["s"] = level_score(x["T"], x["E3"], x["K"]) if x["ok"] else None
        x["s_w"] = level_score(x["W"], x["E1"], x["K"]) if x["ok"] else None
        x["pfin"] = prev_fin_band(x["prev_fin"])
        win_t = lose_t = None
        if x["prev"] and x["prev_fin"] is not None:
            win_t, lose_t = margins(x["prev_rid"], x["hid"], field, times)
        x["b1"] = bool(x["prev"] and x["popg"] == "1-3" and x["prev_fin"] == 1)
        x["wm"] = win_margin_band(win_t) if x["b1"] else None
        x["b2"] = bool(x["prev"] and x["prev_fin"] is not None and 2 <= x["prev_fin"] <= 5 and lose_margin_band(lose_t) is not None)
        x["lm"] = lose_margin_band(lose_t) if x["b2"] else None
        x["ok_a"], x["s_a"], x["lvl_a"] = False, None, NA
        if x["b2"]:
            K, T, _W, E3, _E1 = opponent_sums({"rid": x["prev_rid"], "date": x["prev_date"]}, x["hid"], x["date"], field, heads, hist,
                                              ahead_of=x["prev_fin"])
            x["ok_a"], x["s_a"] = K >= MIN_K_AHEAD, (level_score(T, E3, K) if K >= MIN_K_AHEAD else None)
    edges = {"s": attach_levels(rows, "s", "ok", "lvl"), "s_w": attach_levels(rows, "s_w", "ok", "lvl_w")}
    edges["s_a(本2)"] = attach_levels([x for x in rows if x["b2"]], "s_a", "ok_a", "lvl_a")
    return edges


# ---- 表 ---------------------------------------------------------------------------------------------------

def _excl0(d) -> bool:
    return bool(d) and d.get("ci95") is not None and (d["ci95"][0] > 0 or d["ci95"][1] < 0)


def _same_sign(v: float, halves) -> bool:
    return v != 0 and all(h is not None and h != 0 and (h > 0) == (v > 0) for h in halves)


def screen(cmp: dict) -> list[str]:
    """候補の印: 差が 3着内 ≥ 2pt か 複勝 ≥ 5pt、区間が 0 を含まない、前後半で同じ向き。"""
    out = []
    for q in ("top3_pt", "place_roi"):
        d = cmp.get("diff", {}).get(q)
        if d and abs(d["v"]) >= RULE[q] and _excl0(d) and _same_sign(d["v"], cmp["halves"][q]):
            out.append(q)
    return out


class Report:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot = boot
        self.day = np.array([boot.pos[x["date"]] for x in rows], dtype=np.int64)
        self.race = np.array([x["race"] for x in rows], dtype=np.int64)
        self.c = {k: np.array([x[k] for x in rows], dtype=object) for k in ("popg", "year", "lvl", "lvl_w", "lvl_a", "wm", "lm", "cls_g", "pfin", "oband")}
        self.b = {k: np.array([bool(x[k]) for x in rows], dtype=bool) for k in ("prev", "ok", "b1", "b2")}
        self.q = {"top3_pt": np.array([float(x["top3"]) - x["exp3"] for x in rows], dtype=float),
                  "win_roi": np.array([x["win_ret"] for x in rows], dtype=float),
                  "place_roi": np.array([x["place_ret"] for x in rows], dtype=float)}
        self.ones = np.ones(len(rows))
        self.half = {h: np.isin(self.c["year"], [str(y) for y in range(int(lo), int(hi) + 1)]) for h, lo, hi in HALVES}
        self.n_cells, self.n_excl0, self.cands = 0, 0, []

    def eq(self, key: str, val) -> np.ndarray:
        return self.c[key] == val

    def _pt(self, mask: np.ndarray, v: np.ndarray) -> float | None:
        n = int(mask.sum())
        return None if n == 0 else float(v[mask].sum() / n) * 100.0

    def summary(self, mask: np.ndarray) -> dict:
        n = int(mask.sum())
        if n == 0:
            return {"n": 0, "races": 0}
        out = {"n": n, "races": int(len(set(self.race[mask].tolist())))}
        out.update({k: self.boot.ratio(self.day, mask, v, self.ones, 100.0) for k, v in self.q.items()})
        return out

    def levels(self, base: np.ndarray, key: str = "lvl") -> dict:
        return {g: self.summary(base & self.eq(key, g)) for g in (*LEVELS, NA)}

    def banded(self, ma: np.ndarray, mb: np.ndarray, v: np.ndarray) -> dict | None:
        """T−10 のオッズの帯ごとの差を、帯の頭数(両群の合計)で重み付けた差。"""
        b, d, parts = self.boot, self.day, []
        for k in OBANDS:
            a_, b_ = ma & self.eq("oband", k), mb & self.eq("oband", k)
            if a_.sum() and b_.sum():
                parts.append((a_, b_, float(a_.sum() + b_.sum())))
        if not parts:
            return None
        wsum, est, bs = sum(w for _, _, w in parts), 0.0, 0.0
        for a_, b_, w in parts:
            na, da = b._sums(d, a_, v), b._sums(d, a_, self.ones)
            nb, db = b._sums(d, b_, v), b._sums(d, b_, self.ones)
            with np.errstate(divide="ignore", invalid="ignore"):
                bs = bs + (w / wsum) * ((b.W @ na) / (b.W @ da) - (b.W @ nb) / (b.W @ db))
            est += (w / wsum) * (na.sum() / da.sum() - nb.sum() / db.sum())
        lo, hi = np.nanpercentile(bs, [2.5, 97.5])
        return {"v": round(est * 100.0, 4), "ci95": [round(float(lo) * 100.0, 4), round(float(hi) * 100.0, 4)]}

    def compare(self, ma: np.ndarray, mb: np.ndarray, label: dict) -> dict:
        out = {"n": [int(ma.sum()), int(mb.sum())]}
        if not out["n"][0] or not out["n"][1]:
            return out
        b, d = self.boot, self.day
        out["diff"] = {k: b.diff(d, ma, mb, v, self.ones, 100.0) for k, v in self.q.items()}
        out["halves"] = {}
        for k, v in self.q.items():
            hv = []
            for h, _, _ in HALVES:
                pa, pb = self._pt(ma & self.half[h], v), self._pt(mb & self.half[h], v)
                hv.append(None if pa is None or pb is None else round(pa - pb, 4))
            out["halves"][k] = hv
        out["banded"] = {k: self.banded(ma, mb, self.q[k]) for k in ("top3_pt", "place_roi")}
        out["flag"] = screen(out)
        self.n_cells += 1
        self.n_excl0 += int(any(_excl0(out["diff"][q]) for q in ("top3_pt", "place_roi")))
        for q in out["flag"]:
            dv = out["diff"][q]["v"]
            self.cands.append({**label, "qty": q, "n": out["n"], "v": dv, "ci95": out["diff"][q]["ci95"], "halves": out["halves"][q],
                               "banded": (out["banded"].get(q) or {}).get("v"), "as_expected": (dv > 0) == (label["expect"] > 0)})
        return out

    def report(self) -> dict:
        L, b0, b1, b2 = self.eq, self.b["prev"], self.b["b1"], self.b["b2"]

        def cmp(base, key, a, z, study, cut, group, expect):
            return self.compare(base & L(key, a), base & L(key, z), {"study": study, "cut": cut, "group": group, "expect": expect})

        s1 = {"label": "1〜3 番人気で前走 1 着(差 = 弱い − 強い)", "n": int(b1.sum()), "levels": self.levels(b1),
              "main": cmp(b1, "lvl", "弱い", "強い", "本1", "主", "全体", -1),
              "main_wins": cmp(b1, "lvl_w", "弱い", "強い", "本1", "副: 勝ちで作った s", "全体", -1),
              "by_margin": {g: cmp(b1 & L("wm", g), "lvl", "弱い", "強い", "本1", "2 着との差", g, -1) for g in WIN_M},
              "margin_levels": {g: self.levels(b1 & L("wm", g)) for g in WIN_M},
              "by_class": {g: cmp(b1 & L("cls_g", g), "lvl", "弱い", "強い", "本1", "今回のクラス", g, -1) for g in CLS_G}}
        s2 = {"label": "前走 2〜5 着で勝ち馬から 0.5 秒以内(差 = 強い − 弱い)", "n": int(b2.sum()), "levels": self.levels(b2),
              "main": cmp(b2, "lvl", "強い", "弱い", "本2", "主", "全体", 1),
              "main_wins": cmp(b2, "lvl_w", "強い", "弱い", "本2", "副: 勝ちで作った s", "全体", 1),
              "by_margin": {g: cmp(b2 & L("lm", g), "lvl", "強い", "弱い", "本2", "勝ち馬との差", g, 1) for g in LOSE_M},
              "by_pop": {g: cmp(b2 & L("popg", g), "lvl", "強い", "弱い", "本2", "人気帯", g, 1) for g in POPS},
              "ahead_levels": self.levels(b2, "lvl_a"),
              "ahead": cmp(b2, "lvl_a", "強い", "弱い", "本2", "副: 前にいた相手だけ", "全体", 1)}
        s0 = {"label": "前走のある全馬(差 = 強い − 弱い)", "n": int(b0.sum()),
              "levels": {g: self.levels(b0 & L("popg", g)) for g in POPS},
              "main": {g: cmp(b0 & L("popg", g), "lvl", "強い", "弱い", "本0", "主(人気帯)", g, 1) for g in POPS},
              "main_wins": {g: cmp(b0 & L("popg", g), "lvl_w", "強い", "弱い", "本0", "副: 勝ちで作った s", g, 1) for g in POPS},
              "by_pfin": {g: cmp(b0 & L("pfin", g), "lvl", "強い", "弱い", "本0", "前走の着順", g, 1) for g in PFIN}}
        cands = sorted(self.cands, key=lambda c: (c["cut"] != "主" and not c["cut"].startswith("主"), -abs(c["v"]) / RULE[c["qty"]]))
        return {"eval_rows": len(self.ones), "本1": s1, "本2": s2, "本0": s0,
                "candidates": {"list": cands, "n_cells": self.n_cells, "n_excl0": self.n_excl0, "rules": RULE}}


# ---- 1 枚の表(HTML) ----------------------------------------------------------------------------------------

def _td(d, sign: bool = True, rule: float | None = None) -> str:
    if not d or d.get("v") is None:
        return "<td>—</td>"
    f = (lambda x: f"{x:+.1f}") if sign else (lambda x: f"{x:.1f}")
    s, cls = f(d["v"]), ""
    if d.get("ci95"):
        s += f"<br><small>[{f(d['ci95'][0])}, {f(d['ci95'][1])}]</small>"
        if rule is not None and _excl0(d) and abs(d["v"]) >= rule:
            cls = ' class="pos"' if d["v"] > 0 else ' class="neg"'
    return f"<td{cls}>{s}</td>"


def _halves(hv) -> str:
    return " / ".join("—" if h is None else f"{h:+.1f}" for h in (hv or [None, None]))


CMP_HEAD = ("<tr><th>群</th><th>頭数(A / B)</th><th>3着内の差 pt</th><th>複勝の差 %</th><th>単勝の差 %</th>"
            "<th>前半 / 後半(3着内)</th><th>オッズの帯をそろえた差(3着内)</th></tr>")


def _cmp_row(name: str, c: dict) -> str:
    if "diff" not in c:
        return f"<tr><td>{_html.escape(name)}</td><td>{c['n'][0]:,} / {c['n'][1]:,}</td><td colspan='5'>—</td></tr>"
    d = c["diff"]
    return (f"<tr><td>{_html.escape(name)}</td><td>{c['n'][0]:,} / {c['n'][1]:,}</td>{_td(d['top3_pt'], rule=RULE['top3_pt'])}"
            f"{_td(d['place_roi'], rule=RULE['place_roi'])}{_td(d['win_roi'])}<td>{_halves(c['halves']['top3_pt'])}</td>"
            f"{_td(c['banded'].get('top3_pt'))}</tr>")


def _levels_table(levels: dict) -> str:
    o = ["<table><tr><th>レベル</th><th>頭数</th><th>3着内 pt</th><th>単勝 %</th><th>複勝 %</th></tr>"]
    for g, sm in levels.items():
        o.append(f"<tr><td>{_html.escape(g)}</td><td>{sm['n']:,}</td>{_td(sm.get('top3_pt'))}{_td(sm.get('win_roi'), sign=False)}"
                 f"{_td(sm.get('place_roi'), sign=False)}</tr>")
    o.append("</table>")
    return "".join(o)


def build_html(res: dict) -> str:
    rep, e = res["report"], _html.escape
    cand, s1, s2, s0 = rep["candidates"], rep["本1"], rep["本2"], rep["本0"]
    o = ["<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase253 前走の相手のその後</title><style>{m.CSS}</style></head><body>",
         "<h1 style='font-size:17px'>前走の相手のその後(レースのレベル)は人気に入りきっているか(中央 2021〜24、記述)</h1>",
         "<p>値は「3着内の実際 − 発走 10 分前の単勝の人気から見た見込み」(pt)と確定の払戻の回収率(%)。[ ] は開催日のまとまりの 95% 区間。"
         "レースのレベル = 前走の相手が、前走の翌日〜今回の前日に走った次の 1〜3 走で 3 着に入った回数から、頭数で決まる偶然の分を引いた物"
         "(前走からの日数の層の中の三分位で 弱い・中・強い。相手の走が 5 未満は「測れない」)。"
         f"評価の行 {rep.get('eval_rows', 0):,}。作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。</p>",
         f"<p>目安: 差が 3着内 {RULE['top3_pt']}pt 以上か複勝 {RULE['place_roi']}pt 以上、区間が 0 を含まない、前後半(2021〜22 / 2023〜24)で同じ向き。"
         f"見た組 {cand['n_cells']}、区間が 0 を外れた組 {cand['n_excl0']}(偶然でも 5% ほど出る)。札にも買い方にもしない。</p>",
         "<h2>主に見る差(run の前に決めた物)</h2><table>" + CMP_HEAD]
    o.append(_cmp_row("本1 1〜3 番人気・前走 1 着: 弱い − 強い", s1["main"]))
    o.append(_cmp_row("本2 前走 2〜5 着・0.5 秒以内: 強い − 弱い", s2["main"]))
    for g in POPS:
        o.append(_cmp_row(f"本0 {g} 番人気: 強い − 弱い", s0["main"][g]))
    o.append("</table><h2>目安を満たした組</h2>")
    if not cand["list"]:
        o.append("<p>なし</p>")
    else:
        o.append("<table><tr><th>本</th><th>切り方</th><th>群</th><th>頭数</th><th>量</th><th>差 [区間]</th><th>前半 / 後半</th><th>帯をそろえた差</th><th>向き</th></tr>")
        for c in cand["list"]:
            o.append(f"<tr><td>{e(c['study'])}</td><td>{e(c['cut'])}</td><td>{e(c['group'])}</td><td>{c['n'][0]:,} / {c['n'][1]:,}</td>"
                     f"<td>{'3着内 pt' if c['qty'] == 'top3_pt' else '複勝 %'}</td>{_td({'v': c['v'], 'ci95': c['ci95']}, rule=RULE[c['qty']])}"
                     f"<td>{_halves(c['halves'])}</td><td>{'—' if c['banded'] is None else f'{c['banded']:+.1f}'}</td>"
                     f"<td>{'予想どおり' if c['as_expected'] else '逆'}</td></tr>")
        o.append("</table>")
    o.append(f"<h2>本1 {e(s1['label'])}(頭数 {s1['n']:,})</h2>" + _levels_table(s1["levels"]))
    o.append("<table>" + CMP_HEAD + _cmp_row("主", s1["main"]) + _cmp_row("副: 勝ちで作った s", s1["main_wins"]))
    o += [_cmp_row(f"2 着との差 {g} 秒", s1["by_margin"][g]) for g in WIN_M]
    o += [_cmp_row(f"今回 {g}", s1["by_class"][g]) for g in CLS_G]
    o.append("</table>")
    for g in WIN_M:
        o.append(f"<p><b>2 着との差 {e(g)} 秒</b></p>" + _levels_table(s1["margin_levels"][g]))
    o.append(f"<h2>本2 {e(s2['label'])}(頭数 {s2['n']:,})</h2>" + _levels_table(s2["levels"]))
    o.append("<table>" + CMP_HEAD + _cmp_row("主", s2["main"]) + _cmp_row("副: 勝ちで作った s", s2["main_wins"]) + _cmp_row("副: 前にいた相手だけ", s2["ahead"]))
    o += [_cmp_row(f"勝ち馬との差 {g} 秒", s2["by_margin"][g]) for g in LOSE_M]
    o += [_cmp_row(f"{g} 番人気", s2["by_pop"][g]) for g in POPS]
    o.append("</table><p><b>前にいた相手だけのレベル</b></p>" + _levels_table(s2["ahead_levels"]))
    o.append(f"<h2>本0 {e(s0['label'])}(頭数 {s0['n']:,})</h2>")
    for g in POPS:
        o.append(f"<p><b>{e(g)} 番人気</b></p>" + _levels_table(s0["levels"][g]))
    o.append("<table>" + CMP_HEAD)
    o += [_cmp_row(f"{g} 番人気(主)", s0["main"][g]) for g in POPS]
    o += [_cmp_row(f"{g} 番人気(副: 勝ちで作った s)", s0["main_wins"][g]) for g in POPS]
    o += [_cmp_row(f"前走 {g} 着(人気帯は全部)", s0["by_pfin"][g]) for g in PFIN]
    o.append("</table></body></html>")
    return "\n".join(o)


# ---- counts と run ----------------------------------------------------------------------------------------

def build_all(results: bool) -> tuple[list[dict], dict, dict]:
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    races, meta, _last, ok, why, _borders = p._common(results)
    attrs, cls = m.load_attrs(), c2.load_classes()
    ent = ci.load_entries()
    hist = ci.build_history(races, ent, cls)
    field, heads = build_field(races, ent)
    rows, no_axes, no_pay = [], 0, 0
    for i, r in enumerate(ok):
        if not (EVAL[0] <= r.date <= EVAL[1]):
            continue
        ax = m.axis_values(r, attrs, cls)
        if ax is None:
            no_axes += 1
            continue
        if results and not r.has_pay:
            no_pay += 1
            continue
        rows += race_rows(r, i, fixed, ax["cls"], ent, hist, field, heads)
    info = {**meta, "reasons": dict(why), "target_races": len(ok), "eval_races_without_axes": no_axes, "no_payout_races": no_pay,
            "horses_with_history": len(hist)}
    return rows, info, {"field": field, "heads": heads, "hist": hist}


def counts_body(rows: list[dict]) -> dict:
    """着順を読まずに作れる数(評価の行・人気帯・前走の有無・日数の層・相手の走の数の帯)。"""
    wp = [x for x in rows if x["prev"]]
    return {"eval_rows": len(rows), "eval_races": len({x["race"] for x in rows}),
            "pop": {g: sum(1 for x in rows if x["popg"] == g) for g in POPS}, "with_prev": len(wp),
            "gap": {g: sum(1 for x in wp if x["gap"] == g) for g, _, _ in GAP_STRATA},
            "k_band": {g: {b: sum(1 for x in wp if x["gap"] == g and k_band(x["K"]) == b) for b, _, _ in K_BANDS} for g, _, _ in GAP_STRATA},
            "measurable": sum(1 for x in wp if x["K"] >= MIN_K),
            "measurable_by_pop": {g: sum(1 for x in wp if x["K"] >= MIN_K and x["popg"] == g) for g in POPS}}


def run_counts() -> dict:
    rows, info, _ctx = build_all(results=False)
    body = counts_body(rows)
    share = body["measurable"] / body["with_prev"] if body["with_prev"] else None
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "eval": list(EVAL),
            **info, "body": body, "measurable_share": None if share is None else round(share, 4)}


def run_explore() -> dict:
    rows, info, ctx = build_all(results=True)
    body = counts_body(rows)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or prev["body"] != body:
        raise SystemExit("counts.json が無いか、評価の行・人気帯・前走・日数の層・相手の走の数が counts と合わない(先に counts を取り直す)")
    edges = attach_run(rows, ctx, load_times())
    boot = p.Boot2([x["date"] for x in rows])
    rep = Report(rows, boot).report()
    groups = {"本1": int(sum(x["b1"] for x in rows)), "本2": int(sum(x["b2"] for x in rows)), "measurable": int(sum(x["ok"] for x in rows))}
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "eval": list(EVAL),
            **info, "body": body, "edges": edges, "groups": groups,
            "params": {"next_runs": NEXT_RUNS, "k0": K0, "min_k": MIN_K, "min_k_ahead": MIN_K_AHEAD, "gap_strata": GAP_STRATA},
            "report": rep}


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
            raise SystemExit("このスクリプトか依存(phase214・221・222・230・231・h014)に未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        HTML.write_text(build_html(res), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k not in ("report", "body")}, ensure_ascii=False))
        print(json.dumps(res["report"]["candidates"], ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
