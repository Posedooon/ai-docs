"""phase231 候補の条件に市場が使っていない情報を足す(3 本: 3勝クラス・未勝利・競馬場。中央 2021〜24、記述、Stage 1、α なし)。
設計 reports/phase231_cond_info_design.md。読み込みは phase230 と同じ(中央 2020〜24、T−10 の単勝、M-a)、評価は 2021〜24。
前走・履歴・前年までの集計に 2020 年を使う。セリは phase214 の部品(JV-Data HS)、調教は h014 の部品(keiba_training.db の坂路)。

  uv run python scripts/phase231_cond_info.py counts   件数だけ(着順・払戻を読まない。何度でも)→ counts.json
  uv run python scripts/phase231_cond_info.py run      1 回だけ(run.json があれば止まる。counts と合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase231_cond_info.py html     run.json から map.html を作り直す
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

import h014_training_explore as h14  # noqa: E402
import phase214_sale_price as s14  # noqa: E402
import phase221_pool_depth as p  # noqa: E402
import phase222_class_split as c2  # noqa: E402
import phase230_market_map as m  # noqa: E402
from keiba_ai import sources  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase231_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
DEPS = ("scripts/phase214_sale_price.py", "scripts/phase221_pool_depth.py", "scripts/phase222_class_split.py",
        "scripts/phase230_market_map.py", "scripts/h014_training_explore.py")
EVAL = ("2021-01-01", "2024-12-31")
EVAL_YEARS = ("2021", "2022", "2023", "2024")
HALVES = (("前半", "2021", "2022"), ("後半", "2023", "2024"))
PREV_MAX_DAYS = 365
SHRINK, MIN_AGG, AGG_PT = 200, 100, 1.0  # 前年までの集計: 縮小の頭数・「少ない」の境・低い/高いの境(pt)
T1_MIN_ROWS = 100  # 坂路の z の三分位(未勝利の行の中)を作る最小の行数
TRACKS_A, TRACKS_B, HOKKAIDO = ("01", "02", "10"), ("05", "06"), ("01", "02")
RULE = {"top3_pt": 2.0, "place_roi": 5.0}  # 候補の目安(基準の群との差)
CLASS_RANK = {"新馬": 0, "未勝利": 0, "1勝": 1, "2勝": 2, "3勝": 3, "OP": 4, "重賞": 4}
POPS = ("1-3", "8+")
QTY = ("top3_pt", "win_roi", "place_roi")

# 情報 X: key → (名前, 群の並び, 基準の群, 着順を読んで作るか)
INFO = {
    "prev_fin": ("前走の着順", ("1-3", "4-9", "10+", "なし"), "4-9", True),
    "prev_days": ("前走からの日数", ("≤28", "29-90", "91+", "なし"), "29-90", False),
    "prev_cls": ("前走のクラス", ("昇級", "同じ", "格下げ", "なし"), "同じ", False),
    "runs_in_cls": ("同じクラスでの出走回数(今回を含む)", ("1", "2-3", "4+"), "2-3", False),
    "sale": ("セリの帯(同じ生年の 5 分位)", ("none", "low", "mid", "high", "foreign"), "none", False),
    "career": ("キャリア(DB の中の出走数、今回を含む)", ("初出走", "2-3", "4-6", "7+"), "2-3", False),
    "trainer_agg": ("調教師の前年までの未勝利での超過", ("少ない", "低い", "中", "高い"), "中", True),
    "sire_agg": ("父 × 芝ダの前年までの超過", ("少ない", "低い", "中", "高い"), "中", True),
    "train_t1": ("坂路の直前週の最速 4F(同じ日の z、未勝利の行の中の三分位)", ("速い", "中", "遅い", "なし"), "中", False),
    "same_track": ("同じ場での過去走", ("なし", "あり 3着内なし", "あり 3着内あり"), "なし", True),
    "post": ("枠", ("1-3", "4-6", "7-8"), "4-6", False),
    "turf_north": ("洋芝(札幌・函館)の経験", ("なし", "あり"), "なし", False),
}
STUDIES = (
    {"key": "3勝クラス", "col": "cls", "in": ("3勝",), "main_pop": "1-3", "infos": ("prev_fin", "prev_days", "prev_cls", "runs_in_cls")},
    {"key": "未勝利", "col": "cls", "in": ("未勝利",), "main_pop": "8+", "infos": ("sale", "career", "trainer_agg", "sire_agg", "train_t1")},
    {"key": "札幌・函館・小倉", "col": "track_code", "in": TRACKS_A, "main_pop": "8+", "infos": ("same_track", "post", "turf_north")},
    {"key": "東京・中山", "col": "track_code", "in": TRACKS_B, "main_pop": "8+", "infos": ("same_track", "post")},
)


# ---- 群の割り当て(テストあり) ------------------------------------------------------------------------

def prev_fin_band(prev: dict | None) -> str:
    if prev is None or prev.get("fin") is None:
        return "なし"
    f = int(prev["fin"])
    return "1-3" if f <= 3 else ("4-9" if f <= 9 else "10+")


def prev_days_band(days: int | None) -> str:
    if days is None:
        return "なし"
    return "≤28" if days <= 28 else ("29-90" if days <= 90 else "91+")


def prev_cls_band(cur_cls: str, prev_cls: str | None) -> str:
    a, b = CLASS_RANK.get(cur_cls), CLASS_RANK.get(prev_cls or "")
    if a is None or b is None:
        return "なし"
    return "昇級" if b < a else ("同じ" if b == a else "格下げ")


def runs_in_cls_band(n: int) -> str:
    return "1" if n <= 1 else ("2-3" if n <= 3 else "4+")


def career_band(n: int) -> str:
    """n = 今回を含む出走数。"""
    return "初出走" if n <= 1 else ("2-3" if n <= 3 else ("4-6" if n <= 6 else "7+"))


def sale_tier(band: str | None) -> str:
    return s14.TIER.get(band or "", "none")


def agg_band(n: int, pt: float | None) -> str:
    if n < MIN_AGG or pt is None:
        return "少ない"
    return "低い" if pt <= -AGG_PT else ("高い" if pt >= AGG_PT else "中")


def t1_band(z: float | None, edges) -> str:
    """edges = 未勝利の行の中の 1/3・2/3 点。境と同じ値は下の帯(速い ≤ 1/3 点 < 中 ≤ 2/3 点 < 遅い)。"""
    if z is None or edges is None:
        return "なし"
    return "速い" if z <= edges[0] else ("中" if z <= edges[1] else "遅い")


def same_track_band(runs: int, top3: int) -> str:
    if runs <= 0:
        return "なし"
    return "あり 3着内あり" if top3 > 0 else "あり 3着内なし"


def post_band(post) -> str | None:
    if post is None:
        return None
    q = int(post)
    return "1-3" if 1 <= q <= 3 else ("4-6" if 4 <= q <= 6 else ("7-8" if 7 <= q <= 8 else None))


def turf_north_band(n: int) -> str:
    return "あり" if n > 0 else "なし"


# ---- 読み込み(読むだけ) ----------------------------------------------------------------------------------

def load_entries() -> dict[tuple[str, int], dict]:
    """(race_id, 馬番) → {hid, post(枠), trainer(コード)}。窓の全部のレース(2020〜24)。"""
    ch = sources.central_db("research", until=p.WINDOW[1])
    conn = p._ro(ch.path)
    q = ("SELECT e.race_id, e.horse_number, e.horse_id, e.post_position, j.trainer_code FROM entries e "
         "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number JOIN races r ON r.race_id = e.race_id "
         "WHERE r.date BETWEEN ? AND ?")
    out = {}
    for rid, num, hid, post, tr in conn.execute(q, p.WINDOW).fetchall():
        if num is None or not hid:
            continue
        out[(rid, int(num))] = {"hid": str(hid), "post": int(post) if post is not None else None, "trainer": (tr or "").strip() or None}
    conn.close()
    return out


def load_horses() -> dict[str, dict]:
    ch = sources.central_db("research", until=p.WINDOW[1])
    conn = p._ro(ch.path)
    out = {str(hid): {"sire": (sire or "").strip() or None, "origin": origin}
           for hid, sire, origin in conn.execute("SELECT horse_id, sire_id, origin FROM horses_jv").fetchall()}
    conn.close()
    return out


def load_sales() -> tuple[dict[str, list], dict, dict]:
    sales, meta = s14.load_hs()
    by: dict[str, list] = defaultdict(list)
    for s in sales:
        by[s.hid].append(s)
    return dict(by), s14.crop_thresholds(sales), meta


def sale_band_of(hid: str | None, date: str, horses: dict, sales_by: dict, th: dict) -> str:
    """セリの帯(none / low / mid / high / foreign)。初出走に限らず、その日より前の最後の取引。"""
    if not hid:
        return "none"
    s = s14.last_sale_before(sales_by.get(hid, []), date)
    return sale_tier(s14.band_of(s, th, horses.get(hid, {}).get("origin")))


# ---- 馬の履歴(今回より前だけ) ----------------------------------------------------------------------------

def build_history(races: list[p.Race], ent: dict, cls: dict) -> dict[str, dict]:
    """馬 → {"dates": [...], "runs": [{date, rid, fin, cls, track}, ...]}(日付順)。取消・除外は入れない。"""
    runs: dict[str, list] = defaultdict(list)
    for r in races:
        for n, x in r.runners.items():
            if x["ab"] in p.NOT_STARTED:
                continue
            e = ent.get((r.rid, n))
            if e is None:
                continue
            fin = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
            runs[e["hid"]].append({"date": r.date, "rid": r.rid, "fin": fin, "cls": cls.get(r.rid, "other"), "track": r.track})
    out = {}
    for hid, lst in runs.items():
        lst.sort(key=lambda h: (h["date"], h["rid"]))
        out[hid] = {"dates": [h["date"] for h in lst], "runs": lst}
    return out


def before(h: dict | None, date: str) -> list[dict]:
    if not h:
        return []
    return h["runs"][:bisect_left(h["dates"], date)]


def horse_info(prior: list[dict], date: str, cur_cls: str, cur_track: str) -> dict:
    """今回より前の出走から作る値。prev は 365 日以内の直前の出走(無ければ None)。"""
    prev = prior[-1] if prior else None
    days = (_date.fromisoformat(date) - _date.fromisoformat(prev["date"])).days if prev else None
    if days is not None and days > PREV_MAX_DAYS:
        prev, days = None, None
    same = [h for h in prior if h["track"] == cur_track]
    return {"prev": prev, "days": days, "prev_cls": prev["cls"] if prev else None,
            "runs_in_cls": 1 + sum(1 for h in prior if h["cls"] == cur_cls), "career": 1 + len(prior),
            "same_runs": len(same), "same_top3": sum(1 for h in same if h["fin"] is not None and h["fin"] <= 3),
            "north": sum(1 for h in prior if h["track"] in HOKKAIDO)}


# ---- 行 ---------------------------------------------------------------------------------------------------

def race_rows(r: p.Race, idx: int, fixed: dict, ax: dict, ent: dict, horses: dict, hist: dict, sales_by: dict, th: dict, train: dict) -> list[dict]:
    mk = p.market_probs(r.t10, fixed)
    rk = p.ranks_of(r.t10)
    cls, D = ax["cls"], _date.fromisoformat(r.date)
    rows = []
    for n, (q, ew, e3) in mk.items():
        x, e = r.runners[n], ent.get((r.rid, n), {})
        hid = e.get("hid")
        f = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        info = horse_info(before(hist.get(hid), r.date), r.date, cls, r.track)
        row = {"date": r.date, "year": r.date[:4], "race": idx, "rid": r.rid, "num": n, "hid": hid, "cls": cls, "track_code": r.track,
               "surface": ax["surf_dist"].split(" ")[0], "pop": rk[n], "popg": p._group(rk[n], p.POP_GROUPS), "odds": r.t10[n], "exp3": e3,
               "top3": f is not None and f <= 3, "win_ret": r.win_pay.get(n, 0) / 100.0, "place_ret": r.place_pay.get(n, 0) / 100.0,
               "trainer": e.get("trainer"), "sire": horses.get(hid, {}).get("sire") if hid else None,
               "prev_fin": prev_fin_band(info["prev"]), "prev_days": prev_days_band(info["days"]), "prev_cls": prev_cls_band(cls, info["prev_cls"]),
               "runs_in_cls": runs_in_cls_band(info["runs_in_cls"]), "career": career_band(info["career"]),
               "same_track": same_track_band(info["same_runs"], info["same_top3"]), "post": post_band(e.get("post")),
               "turf_north": turf_north_band(info["north"]), "trainer_agg": "n/a", "sire_agg": "n/a", "sale": "n/a", "train_t1": "n/a", "t1_z": None}
        if cls == "未勝利":  # セリと調教は未勝利の行にだけ付ける(本 2)
            row["sale"] = sale_band_of(hid, r.date, horses, sales_by, th)
            recs = train.get(hid) if hid else None
            row["t1_z"] = h14.features(recs, D)["T1"] if recs else None  # 群は全行がそろってから三分位で(attach_t1)
        rows.append(row)
    return rows


def yearly_agg(rows: list[dict]) -> tuple[dict, dict]:
    """年ごとの「3着内の実際 − M-a」の合計と頭数。調教師 × 未勝利、父 × 芝ダ(全クラス)。結果を読む(run だけ)。"""
    tr: dict = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    si: dict = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    for x in rows:
        ex3 = float(x["top3"]) - x["exp3"]
        if x["cls"] == "未勝利" and x["trainer"]:
            a = tr[x["trainer"]][x["year"]]
            a[0], a[1] = a[0] + ex3, a[1] + 1
        if x["sire"]:
            a = si[(x["sire"], x["surface"])][x["year"]]
            a[0], a[1] = a[0] + ex3, a[1] + 1
    return tr, si


def agg_value(acc: dict | None, year: str) -> tuple[int, float | None]:
    """year より前の年の合計 / (頭数 + 縮小)(pt)。"""
    if not acc:
        return 0, None
    s = n = 0.0
    for y, (sv, nv) in acc.items():
        if y < year:
            s, n = s + sv, n + nv
    return int(n), (s / (n + SHRINK) * 100.0 if n > 0 else None)


def t1_edges(rows: list[dict]) -> list[float] | None:
    """未勝利の行の坂路の z の 1/3・2/3 点(結果を読まない。counts と run で同じ行から同じ値)。"""
    zs = [x["t1_z"] for x in rows if x["cls"] == "未勝利" and x["t1_z"] is not None]
    return [float(v) for v in np.quantile(np.array(zs, dtype=float), [1 / 3, 2 / 3])] if len(zs) >= T1_MIN_ROWS else None


def attach_t1(rows: list[dict]) -> list[float] | None:
    edges = t1_edges(rows)
    for x in rows:
        if x["cls"] == "未勝利":
            x["train_t1"] = t1_band(x["t1_z"], edges)
    return edges


def attach_agg(rows: list[dict]) -> None:
    tr, si = yearly_agg(rows)
    for x in rows:
        x["trainer_agg"] = agg_band(*agg_value(tr.get(x["trainer"]) if x["trainer"] else None, x["year"]))
        x["sire_agg"] = agg_band(*agg_value(si.get((x["sire"], x["surface"])) if x["sire"] else None, x["year"]))


# ---- 表 ---------------------------------------------------------------------------------------------------

def _excl0(d) -> bool:
    return bool(d) and d.get("ci95") is not None and (d["ci95"][0] > 0 or d["ci95"][1] < 0)


def _same_sign(v: float, halves) -> bool:
    return v != 0 and all(h is not None and h != 0 and (h > 0) == (v > 0) for h in halves)


def screen(cell: dict) -> dict:
    """候補の印: 基準との差が 3着内 ≥ 2pt か 複勝 ≥ 5pt、区間が 0 を含まない、前後半で同じ向き。C の外でも同じなら「全体の情報」。"""
    out = {"candidate": [], "general": []}
    for q in ("top3_pt", "place_roi"):
        d = cell.get("vs_base", {}).get(q)
        if d and abs(d["v"]) >= RULE[q] and _excl0(d) and _same_sign(d["v"], cell["halves"][q]):
            out["candidate"].append(q)
            o = cell.get("out", {}).get(q)
            if o and _excl0(o) and (o["v"] > 0) == (d["v"] > 0):
                out["general"].append(q)
    return out


class Table:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot, self.n = boot, len(rows)
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.race = np.array([r["race"] for r in rows], dtype=np.int64)
        self.col = {k: np.array([r[k] for r in rows], dtype=object) for k in (*INFO, "cls", "track_code", "popg", "year")}
        self.ex3 = np.array([float(r["top3"]) - r["exp3"] for r in rows], dtype=float)
        self.win_ret = np.array([r["win_ret"] for r in rows], dtype=float)
        self.place_ret = np.array([r["place_ret"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)
        self.eval = np.isin(self.col["year"], EVAL_YEARS)
        self.half = {h: np.isin(self.col["year"], [str(y) for y in range(int(lo), int(hi) + 1)]) for h, lo, hi in HALVES}
        self.q = {"top3_pt": self.ex3, "win_roi": self.win_ret, "place_roi": self.place_ret}

    def _pt(self, mask: np.ndarray, v: np.ndarray) -> float | None:
        n = int(mask.sum())
        return None if n == 0 else round(float(v[mask].sum() / n) * 100.0, 4)

    def summary(self, mask: np.ndarray) -> dict:
        n = int(mask.sum())
        if n == 0:
            return {"n": 0, "races": 0}
        out = {"n": n, "races": int(len(set(self.race[mask].tolist())))}
        out.update({k: self.boot.ratio(self.day, mask, v, self.ones, 100.0) for k, v in self.q.items()})
        return out

    def cond_masks(self, st: dict) -> tuple[np.ndarray, np.ndarray]:
        c = self.eval & np.isin(self.col[st["col"]], list(st["in"]))
        return c, self.eval & ~c

    def cell(self, mg: np.ndarray, mb: np.ndarray, og: np.ndarray, ob: np.ndarray, is_base: bool) -> dict:
        cell = self.summary(mg)
        if is_base or cell["n"] == 0 or int(mb.sum()) == 0:
            return cell
        b, d = self.boot, self.day
        cell["vs_base"] = {k: b.diff(d, mg, mb, v, self.ones, 100.0) for k, v in self.q.items()}
        cell["halves"] = {k: [None if (self._pt(mg & self.half[h], v) is None or self._pt(mb & self.half[h], v) is None)
                              else round(self._pt(mg & self.half[h], v) - self._pt(mb & self.half[h], v), 4) for h, _, _ in HALVES]
                          for k, v in self.q.items()}
        cell["out"] = {"n": [int(og.sum()), int(ob.sum())]}
        if int(og.sum()) and int(ob.sum()):
            cell["out"].update({k: b.diff(d, og, ob, v, self.ones, 100.0) for k, v in self.q.items()})
            cell["interaction"] = {k: b.diff2(d, (mg, mb), (og, ob), v, self.ones, 100.0) for k, v in self.q.items()}
        cell["flag"] = screen(cell)
        return cell

    def study(self, st: dict) -> dict:
        c, nc = self.cond_masks(st)
        out = {"key": st["key"], "main_pop": st["main_pop"], "n": int(c.sum()), "races": int(len(set(self.race[c].tolist()))),
               "pop": {pg: self.summary(c & (self.col["popg"] == pg)) for pg in POPS}, "info": {}}
        for key in st["infos"]:
            label, groups, base, _ = INFO[key]
            col = self.col[key]
            out["info"][key] = {"label": label, "base": base, "pop": {}}
            for pg in POPS:
                mp = self.col["popg"] == pg
                mb, ob = c & mp & (col == base), nc & mp & (col == base)
                out["info"][key]["pop"][pg] = {g: self.cell(c & mp & (col == g), mb, nc & mp & (col == g), ob, g == base) for g in groups}
        return out

    def report(self) -> dict:
        studies = [self.study(st) for st in STUDIES]
        cands, n_cells, n_excl0 = [], 0, 0
        for s in studies:
            for key, info in s["info"].items():
                for pg, groups in info["pop"].items():
                    for g, cell in groups.items():
                        if "vs_base" not in cell:
                            continue
                        n_cells += 1
                        n_excl0 += int(any(_excl0(cell["vs_base"][q]) for q in ("top3_pt", "place_roi")))
                        for q in cell["flag"]["candidate"]:
                            cands.append({"study": s["key"], "info": info["label"], "pop": pg, "group": g, "base": info["base"], "qty": q,
                                          "n": cell["n"], "v": cell["vs_base"][q]["v"], "ci95": cell["vs_base"][q]["ci95"], "halves": cell["halves"][q],
                                          "out_v": cell.get("out", {}).get(q, {}).get("v") if cell.get("out", {}).get(q) else None,
                                          "general": q in cell["flag"]["general"], "main": pg == s["main_pop"]})
        cands.sort(key=lambda x: (not x["main"], -abs(x["v"]) / RULE[x["qty"]]))
        return {"eval_rows": int(self.eval.sum()), "studies": studies,
                "candidates": {"list": cands, "n_cells": n_cells, "n_excl0": n_excl0, "rules": RULE}}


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


def build_html(res: dict) -> str:
    rep, e = res["report"], _html.escape
    cand = rep["candidates"]
    o = [f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase231 条件に情報を足す</title><style>{m.CSS}</style></head><body>",
         "<h1 style='font-size:17px'>候補の条件に市場が使っていない情報を足す(中央 2021〜24、記述)</h1>",
         f"<p>発走 10 分前の単勝の市場。値は「3着内の実際 − 市場の見込み M-a」(pt)と確定の払戻の回収率(%)。[ ] は開催日のまとまりの 95% 区間。"
         f"評価の行 {rep.get('eval_rows', 0):,}(読み込み {res.get('rows', 0):,})。作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。</p>",
         f"<p>読み方: 各群の「基準との差」は条件 C の中で基準の群と比べた物。「C の外」は評価の窓から C を除いた物で同じ差を取った物、"
         f"「交互作用」は C の中の差 − C の外の差。候補 = 差が 3着内 {RULE['top3_pt']}pt 以上か複勝 {RULE['place_roi']}pt 以上、区間が 0 を含まない、"
         f"前後半(2021〜22 / 2023〜24)で同じ向き。見た組 {cand['n_cells']}、区間が 0 を外れた組 {cand['n_excl0']}(偶然でも 5% ほど出る)。"
         f"候補は札にも買い方にもしない。</p>", "<h2>候補</h2>"]
    if not cand["list"]:
        o.append("<p>条件を満たす組なし</p>")
    else:
        o.append("<table><tr><th>条件</th><th>情報</th><th>人気帯</th><th>群(基準)</th><th>頭数</th><th>量</th><th>差 [区間]</th><th>前半 / 後半</th><th>C の外</th><th>全体の情報?</th></tr>")
        for c in cand["list"]:
            hv = " / ".join("—" if h is None else f"{h:+.1f}" for h in c["halves"])
            o.append(f"<tr><td>{e(c['study'])}</td><td>{e(c['info'])}</td><td>{e(c['pop'])}</td><td>{e(c['group'])}({e(c['base'])})</td><td>{c['n']:,}</td>"
                     f"<td>{'3着内 pt' if c['qty'] == 'top3_pt' else '複勝 %'}</td>{_td({'v': c['v'], 'ci95': c['ci95']}, rule=RULE[c['qty']])}<td>{hv}</td>"
                     f"<td>{'—' if c['out_v'] is None else f'{c['out_v']:+.1f}'}</td><td>{'はい' if c['general'] else ''}</td></tr>")
        o.append("</table>")
    for s in rep["studies"]:
        o.append(f"<h2>{e(s['key'])}(頭数 {s['n']:,}・レース {s['races']:,}。主に見る人気帯 {e(s['main_pop'])})</h2>")
        o.append("<table><tr><th>人気帯</th><th>頭数</th><th>3着内 pt</th><th>単勝 %</th><th>複勝 %</th></tr>")
        for pg, sm in s["pop"].items():
            o.append(f"<tr><td>{e(pg)}</td><td>{sm['n']:,}</td>{_td(sm.get('top3_pt'))}{_td(sm.get('win_roi'), sign=False)}{_td(sm.get('place_roi'), sign=False)}</tr>")
        o.append("</table>")
        for key, info in s["info"].items():
            o.append(f"<h3>{e(info['label'])}(基準 {e(info['base'])})</h3>")
            for pg in (s["main_pop"], *[q for q in POPS if q != s["main_pop"]]):
                o.append(f"<p><b>{e(pg)} 番人気</b></p><table><tr><th>群</th><th>頭数</th><th>3着内 pt</th><th>複勝 %</th><th>差 3着内 [区間]</th><th>差 複勝 [区間]</th>"
                         "<th>前半 / 後半(3着内)</th><th>C の外 3着内</th><th>C の外 複勝</th><th>交互作用 3着内</th></tr>")
                for g, cell in info["pop"][pg].items():
                    vb, out_, it = cell.get("vs_base", {}), cell.get("out", {}), cell.get("interaction", {})
                    hv = " / ".join("—" if h is None else f"{h:+.1f}" for h in cell.get("halves", {}).get("top3_pt", [None, None]))
                    o.append(f"<tr><td>{e(g)}</td><td>{cell['n']:,}</td>{_td(cell.get('top3_pt'))}{_td(cell.get('place_roi'), sign=False)}"
                             f"{_td(vb.get('top3_pt'), rule=RULE['top3_pt'])}{_td(vb.get('place_roi'), rule=RULE['place_roi'])}<td>{hv}</td>"
                             f"{_td(out_.get('top3_pt'))}{_td(out_.get('place_roi'))}{_td(it.get('top3_pt'))}</tr>")
                o.append("</table>")
    o.append("</body></html>")
    return "\n".join(o)


# ---- counts と run ----------------------------------------------------------------------------------------

def build_all(results: bool) -> tuple[list[dict], dict]:
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    races, meta, _last, ok, why, _borders = p._common(results)
    attrs, cls = m.load_attrs(), c2.load_classes()
    ent, horses = load_entries(), load_horses()
    hist = build_history(races, ent, cls)
    sales_by, th, smeta = load_sales()
    train = h14.load_training(h14.TRAIN_DB, last=EVAL[1])
    rows, no_axes, no_pay, eval_races = [], 0, 0, 0
    for i, r in enumerate(ok):
        ax = m.axis_values(r, attrs, cls)
        if ax is None:
            no_axes += 1
            continue
        if results and not r.has_pay:
            no_pay += 1
            continue
        rows += race_rows(r, i, fixed, ax, ent, horses, hist, sales_by, th, train)
        eval_races += int(EVAL[0] <= r.date <= EVAL[1])
    edges = attach_t1(rows)
    if results:
        attach_agg(rows)
    ev = [x for x in rows if x["year"] in EVAL_YEARS]
    un = [x for x in ev if x["cls"] == "未勝利"]
    info = {**meta, "reasons": dict(why), "target_races": len(ok), "races_without_axes": no_axes, "no_payout_races": no_pay,
            "eval_races": eval_races, "rows": len(rows), "eval_rows": len(ev), "horses_with_history": len(hist),
            "sales": {**smeta, "thresholds_years": len(th), "未勝利_rows_with_sale": sum(1 for x in un if x["sale"] in ("low", "mid", "high"))},
            "training": {"horses": len(train), "t1_tertiles": edges, "未勝利_rows_with_t1": sum(1 for x in un if x["train_t1"] in ("速い", "中", "遅い"))}}
    return rows, info


def counts_body(rows: list[dict]) -> dict:
    """評価の窓の行から、条件ごとの頭数と、着順を読まずに作れる群の頭数。"""
    ev = [x for x in rows if x["year"] in EVAL_YEARS]
    out = {}
    for st in STUDIES:
        sub = [x for x in ev if x[st["col"]] in st["in"]]
        d = {"n": len(sub), "races": len({x["race"] for x in sub}), "pop": {pg: sum(1 for x in sub if x["popg"] == pg) for pg in POPS}, "info": {}}
        for key in st["infos"]:
            if INFO[key][3]:
                continue
            d["info"][key] = {g: sum(1 for x in sub if x[key] == g) for g in INFO[key][1]}
        out[st["key"]] = d
    return out


def run_counts() -> dict:
    rows, info = build_all(results=False)
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "eval": list(EVAL),
            **info, "by_study": counts_body(rows)}


def run_explore() -> dict:
    rows, info = build_all(results=True)
    body = counts_body(rows)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or prev["eval_races"] != info["eval_races"] or prev["by_study"] != body:
        raise SystemExit("counts.json が無いか、評価のレース数・条件ごとの頭数・群の頭数が counts と合わない(先に counts を取り直す)")
    boot = p.Boot2([x["date"] for x in rows])
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "eval": list(EVAL),
            **info, "by_study": body, "report": Table(rows, boot).report()}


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
            raise SystemExit("このスクリプトか依存(phase214・221・222・230・h014)に未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        HTML.write_text(build_html(res), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k not in ("report", "by_study")}, ensure_ascii=False))
        print(json.dumps(res["report"]["candidates"], ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
