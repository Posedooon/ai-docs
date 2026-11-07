"""phase232 未勝利の人気薄: セリ × 坂路 × キャリアの重なり(中央 2021〜24、記述、Stage 1、α なし)。
設計 reports/phase232_unwon_overlap_design.md。行は phase231 の部品(build_all)で作り、未勝利の評価の行(2021〜24)だけを使う。
3 つの情報をそれぞれ 来ない / 中立 / 来る の 3 段にし、「来ない」「来る」の数(表 1・2)、3×3×3 の格子(表 3)、
各情報の「残り」(他の 2 つが中立の中の差・他の 2 つの 9 層をそろえた差。表 4)を見る。

  uv run python scripts/phase232_unwon_overlap.py counts   件数だけ(着順・払戻を読まない。何度でも)→ counts.json
  uv run python scripts/phase232_unwon_overlap.py run      1 回だけ(run.json があれば止まる。counts と合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase232_unwon_overlap.py html     run.json から map.html を作り直す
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
import phase230_market_map as m  # noqa: E402
import phase231_cond_info as q  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase232_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
P231_COUNTS = ROOT / "reports" / "phase231_logs" / "counts.json"
DEPS = ("scripts/phase231_cond_info.py", *q.DEPS)
EVAL_YEARS, HALVES, RULE = q.EVAL_YEARS, q.HALVES, q.RULE
POPS, MAIN_POP = ("8+", "4-7", "1-3"), "8+"
LEVELS = ("来ない", "中立", "来る")
SIDES = ("来ない", "来る")
# 情報: key → (名前, phase231 の列, 来ない側の群, 来る側の群)。他は中立(セリ none・foreign、キャリア 2〜6、坂路 中・記録なし)
INFO = {
    "sale": ("セリ(同じ生年の 5 分位)", "sale", ("low", "mid"), ("high",)),
    "career": ("キャリア(DB の中の出走数)", "career", ("初出走",), ("7+",)),
    "t1": ("坂路の直前週の最速 4F(三分位)", "train_t1", ("遅い",), ("速い",)),
}
COUNT_GROUPS = ("0", "1", "2", "3", "2+")  # 0 が基準
QTY = ("top3_pt", "win_roi", "place_roi")


# ---- 3 段(テストあり) ------------------------------------------------------------------------------------

def level(key: str, value) -> str:
    _, _, bad, good = INFO[key]
    return "来ない" if value in bad else ("来る" if value in good else "中立")


def tri(row: dict) -> dict[str, str]:
    return {k: level(k, row.get(INFO[k][1])) for k in INFO}


def n_side(lv: dict, side: str) -> int:
    return sum(1 for v in lv.values() if v == side)


def grid_key(lv: dict) -> str:
    return "|".join(lv[k] for k in INFO)


def select_rows(rows: list[dict]) -> list[dict]:
    """評価の窓(2021〜24)の未勝利の行に 3 段・数・格子の鍵を付ける。"""
    sel = []
    for x in rows:
        if x["year"] not in EVAL_YEARS or x["cls"] != "未勝利":
            continue
        lv = tri(x)
        sel.append({**x, "lv": lv, "n_bad": n_side(lv, "来ない"), "n_good": n_side(lv, "来る"), "grid": grid_key(lv)})
    return sel


# ---- 表 ---------------------------------------------------------------------------------------------------

class Table:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot, self.n = boot, len(rows)
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.race = np.array([r["race"] for r in rows], dtype=np.int64)
        self.popg = np.array([r["popg"] for r in rows], dtype=object)
        year = np.array([r["year"] for r in rows], dtype=object)
        self.lv = {k: np.array([r["lv"][k] for r in rows], dtype=object) for k in INFO}
        self.n_bad = np.array([r["n_bad"] for r in rows], dtype=np.int64)
        self.n_good = np.array([r["n_good"] for r in rows], dtype=np.int64)
        self.ex3 = np.array([float(r["top3"]) - r["exp3"] for r in rows], dtype=float)
        self.win_ret = np.array([r["win_ret"] for r in rows], dtype=float)
        self.place_ret = np.array([r["place_ret"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)
        self.half = {h: np.isin(year, [str(y) for y in range(int(lo), int(hi) + 1)]) for h, lo, hi in HALVES}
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

    def _halves(self, mg: np.ndarray, mb: np.ndarray) -> dict:
        out = {}
        for k, v in self.q.items():
            hs = []
            for h, _, _ in HALVES:
                a, b = self._pt(mg & self.half[h], v), self._pt(mb & self.half[h], v)
                hs.append(None if a is None or b is None else round(a - b, 4))
            out[k] = hs
        return out

    def cell(self, mg: np.ndarray, mb: np.ndarray, is_base: bool) -> dict:
        """群 mg の値と、基準 mb との差(区間・前後半・候補の印)。"""
        cell = self.summary(mg)
        if is_base or cell["n"] == 0 or int(mb.sum()) == 0:
            return cell
        cell["n_base"] = int(mb.sum())
        cell["vs_base"] = {k: self.boot.diff(self.day, mg, mb, v, self.ones, 100.0) for k, v in self.q.items()}
        cell["halves"] = self._halves(mg, mb)
        cell["flag"] = q.screen(cell)
        return cell

    def count_table(self, arr: np.ndarray, pg: str) -> dict:
        mp = self.popg == pg
        base = mp & (arr == 0)
        out = {}
        for g in COUNT_GROUPS:
            mg = mp & ((arr >= 2) if g == "2+" else (arr == int(g)))
            out[g] = self.cell(mg, base, g == "0")
        return out

    def grid(self, pg: str) -> dict:
        mp = self.popg == pg
        out = {}
        for s in LEVELS:
            for c in LEVELS:
                for t in LEVELS:
                    out[f"{s}|{c}|{t}"] = self.summary(mp & (self.lv["sale"] == s) & (self.lv["career"] == c) & (self.lv["t1"] == t))
        return out

    def mh(self, mask_a: np.ndarray, mask_b: np.ndarray, strata: np.ndarray, v: np.ndarray) -> dict | None:
        """層 s ごとの差 (a_s − b_s) を w_s = na_s·nb_s/(na_s+nb_s) で加重した平均(Mantel-Haenszel の形)。
        区間は開催日のまとまりのブートストラップ(各回で同じ計算)。"""
        D, S = len(self.boot.days), int(strata.max()) + 1 if len(strata) else 0
        if S == 0:
            return None

        def sums(mask, val):
            return np.bincount(strata[mask] * D + self.day[mask], weights=val[mask], minlength=S * D).reshape(S, D)

        na, da, nb, db = sums(mask_a, v), sums(mask_a, self.ones), sums(mask_b, v), sums(mask_b, self.ones)
        used = int(((da.sum(axis=1) > 0) & (db.sum(axis=1) > 0)).sum())
        if used == 0:
            return None

        def est(Wm):
            NA, DA, NB, DB = Wm @ na.T, Wm @ da.T, Wm @ nb.T, Wm @ db.T  # (回, 層)
            ok = (DA > 0) & (DB > 0)
            with np.errstate(divide="ignore", invalid="ignore"):
                d = np.where(ok, NA / DA - NB / DB, 0.0)
                w = np.where(ok, DA * DB / (DA + DB), 0.0)
                return (w * d).sum(axis=1) / w.sum(axis=1)

        v0 = float(est(np.ones((1, D)))[0])
        lo, hi = np.nanpercentile(est(self.boot.W), [2.5, 97.5])
        return {"v": round(v0 * 100.0, 4), "ci95": [round(float(lo) * 100.0, 4), round(float(hi) * 100.0, 4)], "strata": used}

    def residual(self, key: str, side: str, pg: str) -> dict:
        """情報 key の side(来ない / 来る)vs 中立。(a) 他の 2 つが中立の中、(b) 他の 2 つの 9 層をそろえた差。"""
        others = [k for k in INFO if k != key]
        mp = self.popg == pg
        ma, mb = mp & (self.lv[key] == side), mp & (self.lv[key] == "中立")
        neutral = mp & (self.lv[others[0]] == "中立") & (self.lv[others[1]] == "中立")
        out = {"group": self.summary(ma), "neutral_others": self.cell(ma & neutral, mb & neutral, False)}
        idx = {lv: i for i, lv in enumerate(LEVELS)}
        strata = np.array([idx[a] * len(LEVELS) + idx[b] for a, b in zip(self.lv[others[0]], self.lv[others[1]])], dtype=np.int64)
        st = {"n": int(ma.sum()), "n_base": int(mb.sum())}
        if st["n"] and st["n_base"]:
            st["vs_base"] = {k: self.mh(ma, mb, strata, v) for k, v in self.q.items()}
            st["halves"] = {k: [None if (r := self.mh(ma & self.half[h], mb & self.half[h], strata, v)) is None else r["v"] for h, _, _ in HALVES]
                            for k, v in self.q.items()}
            if all(st["vs_base"][k] is not None for k in self.q):
                st["flag"] = q.screen(st)
        out["stratified"] = st
        return out

    def report(self) -> dict:
        out = {"eval_rows": self.n, "pop": {pg: self.summary(self.popg == pg) for pg in POPS},
               "bad": {pg: self.count_table(self.n_bad, pg) for pg in POPS}, "good": {pg: self.count_table(self.n_good, pg) for pg in POPS},
               "grid": self.grid(MAIN_POP),
               "residual": {k: {side: {pg: self.residual(k, side, pg) for pg in POPS} for side in SIDES} for k in INFO}}
        cands, n_cells, n_excl0, n_ref, n_ref_excl0 = [], 0, 0, 0, 0

        def take(cell, table, pg, group, ref):
            nonlocal n_cells, n_excl0, n_ref, n_ref_excl0
            if "vs_base" not in cell or "flag" not in cell:
                return
            ex = int(any(q._excl0(cell["vs_base"][k]) for k in ("top3_pt", "place_roi")))
            if ref:
                n_ref, n_ref_excl0 = n_ref + 1, n_ref_excl0 + ex
            else:
                n_cells, n_excl0 = n_cells + 1, n_excl0 + ex
            for k in cell["flag"]["candidate"]:
                cands.append({"table": table, "pop": pg, "group": group, "qty": k, "n": cell["n"], "n_base": cell["n_base"],
                              "v": cell["vs_base"][k]["v"], "ci95": cell["vs_base"][k]["ci95"], "halves": cell["halves"][k],
                              "place_roi": cell.get("place_roi", {}).get("v") if cell.get("place_roi") else None,
                              "ref": ref, "main": pg == MAIN_POP})

        for tbl, name in (("bad", "表 1 来ないの数"), ("good", "表 2 来るの数")):
            for pg in POPS:
                for g, cell in out[tbl][pg].items():
                    take(cell, name, pg, f"{g}(0)", False)
        for k, (label, *_) in INFO.items():
            for side in SIDES:
                for pg in POPS:
                    r = out["residual"][k][side][pg]
                    take(r["stratified"], f"表 4b {label} 層をそろえた", pg, f"{side}(中立)", False)
                    take(r["neutral_others"], f"表 4a {label} 他の 2 つが中立", pg, f"{side}(中立)", True)
        cands.sort(key=lambda x: (x["ref"], not x["main"], -abs(x["v"]) / RULE[x["qty"]]))
        over = [{"table": "表 1" if t == "bad" else "表 2", "pop": pg, "group": g, "n": c["n"], "place_roi": c["place_roi"]["v"]}
                for t in ("bad", "good") for pg in POPS for g, c in out[t][pg].items() if c.get("place_roi") and c["place_roi"]["v"] >= 80.0]
        out["candidates"] = {"list": cands, "n_cells": n_cells, "n_excl0": n_excl0, "n_ref_cells": n_ref, "n_ref_excl0": n_ref_excl0,
                             "rules": RULE, "place_over_80": over}
        return out


# ---- 1 枚の表(HTML) ----------------------------------------------------------------------------------------

def _hv(cell: dict, k: str) -> str:
    return " / ".join("—" if h is None else f"{h:+.1f}" for h in cell.get("halves", {}).get(k, [None, None]))


def build_html(res: dict) -> str:
    rep, e, td = res["report"], _html.escape, q._td
    cand = rep["candidates"]
    o = [f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase232 未勝利の重なり</title><style>{m.CSS}</style></head><body>",
         "<h1 style='font-size:17px'>未勝利の人気薄: セリ × 坂路 × キャリアの重なり(中央 2021〜24、記述)</h1>",
         f"<p>発走 10 分前の単勝の市場。値は「3着内の実際 − 市場の見込み M-a」(pt)と確定の払戻の回収率(%)。[ ] は開催日のまとまりの 95% 区間。"
         f"評価の行 {rep.get('eval_rows', 0):,}(未勝利 2021〜24)。作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。</p>",
         "<p>3 段: セリ 来ない = 安い(low・mid)/ 中立 = なし / 来る = 高い。キャリア 来ない = 初出走 / 中立 = 2〜6 走目 / 来る = 7 走以上。"
         "坂路 来ない = 遅い(三分位の上)/ 中立 = 中・記録なし / 来る = 速い。</p>",
         f"<p>候補 = 基準との差が 3着内 {RULE['top3_pt']}pt 以上か複勝 {RULE['place_roi']}pt 以上、区間が 0 を含まない、前後半(2021〜22 / 2023〜24)で同じ向き。"
         f"見た組 {cand['n_cells']}(表 1・2・4b)、区間が 0 を外れた組 {cand['n_excl0']}(偶然でも 5% ほど出る)。参考の組(表 4a){cand['n_ref_cells']}、"
         f"うち 0 を外れた {cand['n_ref_excl0']}。候補は札にも買い方にもしない。</p>", "<h2>候補</h2>"]
    if not cand["list"]:
        o.append("<p>条件を満たす組なし</p>")
    else:
        o.append("<table><tr><th>表</th><th>人気帯</th><th>群(基準)</th><th>頭数</th><th>複勝 %</th><th>量</th><th>差 [区間]</th><th>前半 / 後半</th><th>参考</th></tr>")
        for c in cand["list"]:
            hv = " / ".join("—" if h is None else f"{h:+.1f}" for h in c["halves"])
            pr = "—" if c["place_roi"] is None else f"{c['place_roi']:.1f}"
            o.append(f"<tr><td>{e(c['table'])}</td><td>{e(c['pop'])}</td><td>{e(c['group'])}</td><td>{c['n']:,}</td><td>{pr}</td>"
                     f"<td>{'3着内 pt' if c['qty'] == 'top3_pt' else '複勝 %'}</td>{td({'v': c['v'], 'ci95': c['ci95']}, rule=RULE[c['qty']])}<td>{hv}</td>"
                     f"<td>{'参考' if c['ref'] else ''}</td></tr>")
        o.append("</table>")
    if cand.get("place_over_80"):
        o.append("<p>複勝 80% 以上の群(表 1・2): " + "、".join(f"{e(x['table'])} {e(x['pop'])} {e(x['group'])} {x['n']:,} 頭 {x['place_roi']:.1f}%" for x in cand["place_over_80"]) + "</p>")
    o.append("<h2>人気帯ごとの全体</h2><table><tr><th>人気帯</th><th>頭数</th><th>3着内 pt</th><th>単勝 %</th><th>複勝 %</th></tr>")
    for pg, sm in rep["pop"].items():
        o.append(f"<tr><td>{e(pg)}</td><td>{sm['n']:,}</td>{td(sm.get('top3_pt'))}{td(sm.get('win_roi'), sign=False)}{td(sm.get('place_roi'), sign=False)}</tr>")
    o.append("</table>")
    for tbl, title in (("bad", "表 1 「来ない」の数(セリ 安い・初出走・坂路 遅い)"), ("good", "表 2 「来る」の数(セリ 高い・7 走以上・坂路 速い)")):
        o.append(f"<h2>{e(title)}</h2>")
        for pg in POPS:
            o.append(f"<p><b>{e(pg)} 番人気</b></p><table><tr><th>数</th><th>頭数</th><th>3着内 pt</th><th>単勝 %</th><th>複勝 %</th>"
                     "<th>差 3着内 [区間]</th><th>差 複勝 [区間]</th><th>前半 / 後半(3着内)</th><th>前半 / 後半(複勝)</th></tr>")
            for g, c in rep[tbl][pg].items():
                vb = c.get("vs_base", {})
                o.append(f"<tr><td>{e(g)}</td><td>{c['n']:,}</td>{td(c.get('top3_pt'))}{td(c.get('win_roi'), sign=False)}{td(c.get('place_roi'), sign=False)}"
                         f"{td(vb.get('top3_pt'), rule=RULE['top3_pt'])}{td(vb.get('place_roi'), rule=RULE['place_roi'])}<td>{_hv(c, 'top3_pt')}</td><td>{_hv(c, 'place_roi')}</td></tr>")
            o.append("</table>")
    o.append(f"<h2>表 3 3 × 3 × 3 の格子({e(MAIN_POP)} 番人気。頭数 / 3着内 pt / 複勝 %。見るだけ)</h2>")
    o.append("<table><tr><th>セリ・キャリア \\ 坂路</th>" + "".join(f"<th>坂路 {e(t)}</th>" for t in LEVELS) + "</tr>")
    for s in LEVELS:
        for c in LEVELS:
            cells = []
            for t in LEVELS:
                sm = rep["grid"][f"{s}|{c}|{t}"]
                cells.append("<td>0</td>" if sm["n"] == 0 else f"<td>{sm['n']:,} / {sm['top3_pt']['v']:+.1f} / {sm['place_roi']['v']:.1f}</td>")
            o.append(f"<tr><td>セリ {e(s)}・キャリア {e(c)}</td>{''.join(cells)}</tr>")
    o.append("</table>")
    for k, (label, *_) in INFO.items():
        o.append(f"<h2>表 4 {e(label)} の残り(来ない / 来る vs 中立)</h2>")
        for pg in POPS:
            o.append(f"<p><b>{e(pg)} 番人気</b></p><table><tr><th>段</th><th>頭数</th><th>3着内 pt</th><th>複勝 %</th>"
                     "<th>(a) 他の 2 つが中立: 頭数(群 / 中立)</th><th>(a) 差 3着内 [区間]</th><th>(a) 差 複勝 [区間]</th>"
                     "<th>(b) 層をそろえた: 層</th><th>(b) 差 3着内 [区間]</th><th>(b) 差 複勝 [区間]</th><th>(b) 前半 / 後半(3着内)</th><th>(b) 前半 / 後半(複勝)</th></tr>")
            for side in SIDES:
                r = rep["residual"][k][side][pg]
                g, a, b = r["group"], r["neutral_others"], r["stratified"]
                va, vb = a.get("vs_base", {}), b.get("vs_base", {})
                an = f"{a['n']:,} / {a.get('n_base', 0):,}" if a["n"] else "0"
                layers = vb.get("top3_pt", {}).get("strata", "—") if vb.get("top3_pt") else "—"
                o.append(f"<tr><td>{e(side)}</td><td>{g['n']:,}</td>{td(g.get('top3_pt'))}{td(g.get('place_roi'), sign=False)}"
                         f"<td>{an}</td>{td(va.get('top3_pt'), rule=RULE['top3_pt'])}{td(va.get('place_roi'), rule=RULE['place_roi'])}"
                         f"<td>{layers}</td>{td(vb.get('top3_pt'), rule=RULE['top3_pt'])}{td(vb.get('place_roi'), rule=RULE['place_roi'])}"
                         f"<td>{_hv(b, 'top3_pt')}</td><td>{_hv(b, 'place_roi')}</td></tr>")
            o.append("</table>")
    o.append("</body></html>")
    return "\n".join(o)


# ---- counts と run ----------------------------------------------------------------------------------------

def counts_body(sel: list[dict]) -> dict:
    """未勝利の評価の行から、着順を読まずに作れる数(人気帯・元の群・3 段・数の分布・格子)。"""
    main = [x for x in sel if x["popg"] == MAIN_POP]
    return {"n": len(sel), "races": len({x["race"] for x in sel}), "pop": {pg: sum(1 for x in sel if x["popg"] == pg) for pg in POPS},
            "raw": {k: dict(Counter(x[INFO[k][1]] for x in sel)) for k in INFO},
            "levels": {k: {lv: sum(1 for x in sel if x["lv"][k] == lv) for lv in LEVELS} for k in INFO},
            "n_bad": {str(i): sum(1 for x in sel if x["n_bad"] == i) for i in range(4)},
            "n_good": {str(i): sum(1 for x in sel if x["n_good"] == i) for i in range(4)},
            "grid_main": dict(Counter(x["grid"] for x in main))}


def check_phase231(body: dict) -> dict:
    """未勝利の行が phase231 の counts(頭数・レース数・セリ・キャリア・坂路の群)と一致するか。"""
    if not P231_COUNTS.exists():
        return {"checked": False}
    u = json.loads(P231_COUNTS.read_text(encoding="utf-8"))["by_study"]["未勝利"]
    same = u["n"] == body["n"] and u["races"] == body["races"] and all(u["info"][INFO[k][1]] == body["raw"][k] for k in INFO)
    return {"checked": True, "match": bool(same), "phase231_n": u["n"], "phase231_races": u["races"]}


def _norm(d: dict) -> dict:
    return json.loads(json.dumps(d, ensure_ascii=False))


def run_counts() -> dict:
    rows, info = q.build_all(results=False)
    sel = select_rows(rows)
    body = counts_body(sel)
    chk = check_phase231(body)
    if chk.get("checked") and not chk["match"]:
        raise SystemExit(f"未勝利の行が phase231 の counts と合わない: {chk} / {body['n']} 頭・{body['races']}R")
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "eval": list(q.EVAL),
            **info, "phase231": chk, "body": body}


def run_explore() -> dict:
    rows, info = q.build_all(results=True)
    sel = select_rows(rows)
    body = counts_body(sel)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or prev["body"] != _norm(body):
        raise SystemExit("counts.json が無いか、行数・人気帯・3 段・数の分布・格子の頭数が counts と合わない(先に counts を取り直す)")
    boot = p.Boot2([x["date"] for x in sel])
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "eval": list(q.EVAL),
            **info, "phase231": check_phase231(body), "body": body, "boot_days": len(boot.days), "report": Table(sel, boot).report()}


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
            raise SystemExit("このスクリプトか依存(phase231 とその依存)に未コミットの変更がある。コミットしてから run")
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
