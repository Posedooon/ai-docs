"""phase237 ハンデ戦の前走からの斤量の増減 × 前走の着順(中央 2021〜24、記述、Stage 1、α なし)。
設計 reports/phase237_handicap_prev_finish_design.md。

- 対象は phase236 の C の数の群の行(ハンデ戦、前走が 365 日以内、基礎重量の境をまたがない)。読み込みは phase236 と同じ。
- 主の量: 前走からの増減 1kg あたりの 3着内のずれ・複勝の回収率の傾きを、前走の着順(・前走の種類・クラスの変化・今回のクラス)の群の中で中心化して比べる。
- 読まない: 2025-01 以降。どの DB にも書かない。ネットワークなし。

  uv run python scripts/phase237_handicap_prev_finish.py counts   件数だけ(着順・払戻を読まない。前走の着順の群は数えない)→ counts.json
  uv run python scripts/phase237_handicap_prev_finish.py run      1 回だけ(run.json があれば止まる。counts と合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase237_handicap_prev_finish.py html     run.json から map.html を作り直す
"""

from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase222_class_split as c2  # noqa: E402
import phase230_market_map as m  # noqa: E402
import phase236_handicap_diff as h  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase237_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
P236_RUN = ROOT / "reports" / "phase236_logs" / "run.json"
P236_COUNTS = ROOT / "reports" / "phase236_logs" / "counts.json"
DEPS = (*h.DEPS, "scripts/phase236_handicap_diff.py")

CLASS_RANK = {"新馬": 0, "未勝利": 0, "1勝": 1, "2勝": 2, "3勝": 3, "OP": 4, "重賞": 4}  # phase231 と同じ
PFIN = ("1着", "2〜3着", "4〜9着", "10着以下", "着なし")
WB = ("減", "同じ", "増")
PTYPE = ("ハンデ", "ハンデ以外")
CCHG = ("昇級", "同じ", "降級", "不明")
POPS = ("1-3", "4-7", "8+")
PMASK_LABEL = {"all": "全部", "fav": "1 番人気", "1-3": "1〜3 番人気", "4-7": "4〜7 番人気", "8+": "8 番人気以下"}
SPECS = (("a", "そのまま(phase236)", ()), ("b", "前走の着順をそろえる", ("pfin",)), ("c", "着順 × 前走の種類", ("pfin", "ptype")),
         ("d", "着順 × クラスの変化", ("pfin", "cchg")), ("e", "着順 × 種類 × クラスの変化 × 今回のクラス", ("pfin", "ptype", "cchg", "cls")))
HALVES = h.HALVES_PREV
SMALL_N = 100


# ---- 群の割り当て ---------------------------------------------------------------------------------------------

def pfin_band(fin) -> str:
    if fin is None:
        return "着なし"
    return "1着" if fin == 1 else ("2〜3着" if fin <= 3 else ("4〜9着" if fin <= 9 else "10着以下"))


def w_band(d_kg: float) -> str:
    return "減" if d_kg < 0 else ("同じ" if d_kg == 0 else "増")


def cchg_band(cur: str, prev: str | None) -> str:
    a, b = CLASS_RANK.get(cur), CLASS_RANK.get(prev) if prev else None
    if a is None or b is None:
        return "不明"
    return "昇級" if a > b else ("同じ" if a == b else "降級")


# ---- 読み込み(読むだけ) ----------------------------------------------------------------------------------

def build_history(races: list[p.Race], ent: dict, attrs: dict, cls: dict) -> dict[str, dict]:
    """phase236 の履歴に着順(中止・失格は None)とクラスを足した物。並びと前走の選び方は phase236 と同じ。"""
    runs: dict[str, list] = defaultdict(list)
    for r in races:
        hand = (attrs.get(r.rid) or {}).get("weight") == h.HANDICAP
        for n, x in r.runners.items():
            if x["ab"] in p.NOT_STARTED:
                continue
            e = ent.get((r.rid, n))
            if e is None or not e["hid"]:
                continue
            fin = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
            runs[e["hid"]].append({"date": r.date, "rid": r.rid, "hk": e["hk"], "handicap": hand, "fin": fin, "cls": cls.get(r.rid)})
    out = {}
    for hid, lst in runs.items():
        lst.sort(key=lambda z: (z["date"], z["rid"]))
        out[hid] = {"dates": [z["date"] for z in lst], "runs": lst}
    return out


def _common(results: bool):
    races, meta, last, ok, why, _ = p._common(results)
    attrs, cls = m.load_attrs(), c2.load_classes()
    ent = h.load_weights()
    hist = build_history(races, ent, attrs, cls)
    targets, skip = [], Counter()
    for i, r in enumerate(ok):
        ax = m.axis_values(r, attrs, cls)
        if ax is None:
            skip["axis_missing"] += 1
            continue
        if ax["weight"] != h.HANDICAP:
            continue
        w = h.race_weights(r, ent)
        if w is None:
            skip["weight_missing"] += 1
            continue
        targets.append((i, r, ax, w))
    borders = h.width_borders([max(w.values()) - min(w.values()) for _, _, _, w in targets])
    return meta, why, targets, skip, ent, hist, borders


def horse_rows(r: p.Race, idx: int, ax: dict, w: dict, ent: dict, hist: dict, borders, fixed: dict | None) -> list[dict]:
    """前走からの増減が数で出る馬だけ。fixed が None なら結果を読まない(counts)。"""
    hx = h.horse_axes(r, w, ent, hist, borders)
    rk = p.ranks_of(r.t10)
    mk = p.market_probs(r.t10, fixed) if fixed is not None else None
    rows = []
    for n, x in hx.items():
        if x["d_prev"] is None:
            continue
        prev = h.prev_of(hist.get((ent.get((r.rid, n)) or {}).get("hid")), r.date)
        row = {"date": r.date, "year": r.date[:4], "race": idx, "cls": ax["cls"], "pop": rk[n], "popg": p._group(rk[n], p.POP_GROUPS),
               "d_prev": x["d_prev"], "wb": w_band(x["d_prev"]), "ptype": "ハンデ" if prev["handicap"] else "ハンデ以外",
               "cchg": cchg_band(ax["cls"], prev["cls"]), "pfin": pfin_band(prev["fin"]) if fixed is not None else None}
        if mk is not None:
            f = r.runners[n]["fin"] if (r.runners[n]["ab"] in p.VALID_FINISH and r.runners[n]["fin"] and r.runners[n]["fin"] > 0) else None
            row.update({"exp3": mk[n][2], "top3": f is not None and f <= 3, "win_ret": r.win_pay.get(n, 0) / 100.0,
                        "place_ret": r.place_pay.get(n, 0) / 100.0})
        rows.append(row)
    return rows


# ---- 集計 ---------------------------------------------------------------------------------------------------

def centered(v: np.ndarray, grp: np.ndarray | None, mask: np.ndarray) -> np.ndarray:
    return v if grp is None else m.class_adjusted(v, grp, mask)


class Table:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot, self.n = boot, len(rows)
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.race = np.array([r["race"] for r in rows], dtype=np.int64)
        for k in ("pfin", "wb", "ptype", "cchg", "cls", "popg", "year"):
            setattr(self, k, np.array([r[k] for r in rows], dtype=object))
        self.pop = np.array([r["pop"] for r in rows], dtype=float)
        self.d = np.array([r["d_prev"] for r in rows], dtype=float)
        self.ex3 = np.array([float(r["top3"]) - r["exp3"] for r in rows], dtype=float)
        self.win_ret = np.array([r["win_ret"] for r in rows], dtype=float)
        self.place_ret = np.array([r["place_ret"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)
        self.half = {name: (self.year >= lo) & (self.year <= hi) for name, lo, hi in HALVES}
        self.pmask = {"all": np.ones(self.n, dtype=bool), "fav": self.pop == 1, **{g: self.popg == g for g in POPS}}

    def group_of(self, keys: tuple[str, ...]) -> np.ndarray | None:
        if not keys:
            return None
        return np.array(["|".join(str(getattr(self, k)[i]) for k in keys) for i in range(self.n)], dtype=object)

    def summary(self, mask: np.ndarray, base: np.ndarray | None = None) -> dict:
        k = int(mask.sum())
        if k == 0:
            return {"n": 0}
        b, d = self.boot, self.day
        out = {"n": k, "races": int(len(set(self.race[mask].tolist()))), "top3_pt": b.ratio(d, mask, self.ex3, self.ones, 100.0),
               "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0), "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0)}
        if base is not None:
            out["vs_all"] = {"top3_pt": b.diff(d, mask, base, self.ex3, self.ones, 100.0),
                             "place_roi": b.diff(d, mask, base, self.place_ret, self.ones, 100.0)}
        return out

    def _point_slope(self, mask: np.ndarray, y: np.ndarray, grp: np.ndarray | None) -> float | None:
        if mask.sum() < 3:
            return None
        x, yy = centered(self.d, grp, mask), centered(y, grp, mask)
        v = h.slope_stats({"n": float(mask.sum()), "sx": x[mask].sum(), "sy": yy[mask].sum(), "sxy": (x * yy)[mask].sum(), "sxx": (x * x)[mask].sum()})
        return None if v is None or not np.isfinite(v) else round(float(v) * 100, 4)

    def slope(self, mask: np.ndarray, y: np.ndarray, grp: np.ndarray | None = None) -> dict | None:
        """y の前走からの増減(kg)への傾き(×100、pt/kg)。grp の群の中で x と y を中心化(群の平均は固定)。"""
        if mask.sum() < 3:
            return None
        x, yy = centered(self.d, grp, mask), centered(y, grp, mask)
        s = {k: self.boot._sums(self.day, mask, v) for k, v in (("n", self.ones), ("sx", x), ("sy", yy), ("sxy", x * yy), ("sxx", x * x))}
        v = h.slope_stats({k: a.sum() for k, a in s.items()})
        if v is None or not np.isfinite(v):
            return None
        bs = h.slope_stats({k: self.boot.W @ a for k, a in s.items()})
        lo, hi = np.nanpercentile(bs, [2.5, 97.5])
        return {"v": round(float(v) * 100, 4), "ci95": [round(float(lo) * 100, 4), round(float(hi) * 100, 4)], "n": int(mask.sum()),
                "halves": [self._point_slope(mask & hm, y, grp) for hm in self.half.values()]}

    def report(self) -> dict:
        out: dict = {"all": {k: self.summary(pm) for k, pm in self.pmask.items()}, "slopes": {}, "slope_by_pfin": {}, "cross": {},
                     "by_pfin": {}, "by_ptype_wb": {}, "by_cchg_wb": {}}
        for key, _, keys in SPECS:
            grp = self.group_of(keys)
            out["slopes"][key] = {k: {"top3_pt": self.slope(pm, self.ex3, grp), "place_roi": self.slope(pm, self.place_ret, grp)}
                                  for k, pm in self.pmask.items()}
        for b in PFIN:
            mb = self.pfin == b
            out["slope_by_pfin"][b] = {k: {"top3_pt": self.slope(mb & pm, self.ex3), "place_roi": self.slope(mb & pm, self.place_ret)}
                                       for k, pm in self.pmask.items()}
            out["by_pfin"][b] = {k: self.summary(mb & pm, pm) for k, pm in self.pmask.items()}
            out["cross"][b] = {wb: {k: self.summary(mb & (self.wb == wb) & pm, pm) for k, pm in self.pmask.items()} for wb in WB}
        for t in PTYPE:
            out["by_ptype_wb"][t] = {wb: {k: self.summary((self.ptype == t) & (self.wb == wb) & pm, pm) for k, pm in self.pmask.items()} for wb in WB}
        for c in CCHG:
            out["by_cchg_wb"][c] = {wb: {k: self.summary((self.cchg == c) & (self.wb == wb) & pm, pm) for k, pm in self.pmask.items()} for wb in WB}
        return out


def check_phase236(rep: dict) -> dict:
    """(a) そのままの傾き(3着内)が phase236 run.json の値と一致するか(全部の人気帯)。"""
    if not P236_RUN.exists():
        return {"ok": None, "why": "phase236 run.json が無い"}
    s = json.loads(P236_RUN.read_text(encoding="utf-8"))["report"]["slopes"]["d_prev"]
    ours = {k: (rep["slopes"]["a"][k]["top3_pt"] or {}).get("v") for k in rep["slopes"]["a"]}
    theirs = {k: (s[k]["top3_pt"] or {}).get("v") for k in ours}
    n_ours = {k: (rep["slopes"]["a"][k]["top3_pt"] or {}).get("n") for k in ours}
    n_theirs = {k: (s[k]["top3_pt"] or {}).get("n") for k in ours}
    return {"ok": ours == theirs and n_ours == n_theirs, "ours": ours, "phase236": theirs, "n_ours": n_ours, "n_phase236": n_theirs}


# ---- 1 枚の表(HTML) -------------------------------------------------------------------------------

def _td(d, sign: bool = True, th: float | None = None, small: bool = False) -> str:
    cell = h._td(d, sign=sign, th=None if small else th)
    return cell.replace("<td", "<td style='color:#999'", 1) if small and d and d.get("v") is not None else cell


def _halves(d) -> str:
    return "—" if not d else " / ".join("—" if v is None else f"{v:+.1f}" for v in d.get("halves", []))


def build_html(res: dict) -> str:
    rep, e = res["report"], _html.escape
    o = [f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase237 斤量の増減と前走</title><style>{h.CSS}</style></head><body>",
         "<h1 style='font-size:17px'>ハンデ戦の前走からの斤量の増減 × 前走の着順(中央 2021〜24、記述)</h1>",
         f"<p>phase236 の続き(同じ窓の中の分解で、確かめではない)。値は「3着内の実際 − 市場の見込み」(pt)と確定の払戻の回収率(%)。[ ] は開催日のまとまりの 95% 区間。"
         f"{res.get('rows', 0):,} 頭。作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。頭数 {SMALL_N} 未満は灰色(参考)。</p>",
         "<h2>表 1 前走からの増減 1kg あたりの傾き(pt/kg)</h2><p>「そろえる」は、その群の中で斤量の増減と結果を中心化した傾き(群の違いを外した、群の中の傾き)。前半 2021〜22 / 後半 2023〜24 は値だけ。</p>",
         "<div class='wrap'><table><tr><th>そろえる物</th><th>人気帯</th><th>頭数</th><th>3着内</th><th>前半 / 後半</th><th>複勝</th><th>前半 / 後半</th></tr>"]
    for key, label, _ in SPECS:
        for k in ("1-3", "fav", "4-7", "8+", "all"):
            s = rep["slopes"][key][k]
            t, pl = s.get("top3_pt"), s.get("place_roi")
            o.append(f"<tr><td>{e(label)}</td><td>{e(PMASK_LABEL[k])}</td><td>{(t or {}).get('n', 0):,}</td>{h._td(t, th=0.0)}<td>{_halves(t)}</td>"
                     f"{h._td(pl, th=0.0)}<td>{_halves(pl)}</td></tr>")
    o.append("</table></div>")
    o.append("<h2>表 2 前走の着順ごとの傾き(pt/kg)</h2><div class='wrap'><table><tr><th>前走</th><th>人気帯</th><th>頭数</th><th>3着内</th><th>複勝</th></tr>")
    for b in PFIN:
        for k in ("1-3", "4-7", "8+"):
            s = rep["slope_by_pfin"][b][k]
            n = (s.get("top3_pt") or {}).get("n", 0)
            o.append(f"<tr><td>{e(b)}</td><td>{e(PMASK_LABEL[k])}</td><td>{n:,}</td>{_td(s.get('top3_pt'), th=0.0, small=n < SMALL_N)}"
                     f"{_td(s.get('place_roi'), th=0.0, small=n < SMALL_N)}</tr>")
    o.append("</table></div>")

    def block(title: str, groups: dict, first: str):
        o.append(f"<h2>{e(title)}</h2><p>「全体との差」は 2021〜24 のハンデ戦(前走の増減が数で出る馬)の同じ人気帯との差。</p>"
                 f"<div class='wrap'><table><tr><th>{e(first)}</th><th>増減</th><th>人気帯</th><th>頭数</th><th>3着内 pt</th><th>単勝 %</th><th>複勝 %</th>"
                 "<th>全体との差<br>3着内</th><th>全体との差<br>複勝</th></tr>")
        for g, by in groups.items():
            for wb, row in by.items():
                for k in ("1-3", "4-7", "8+"):
                    s = row.get(k) or {"n": 0}
                    if not s.get("n"):
                        continue
                    sm, va = s["n"] < SMALL_N, s.get("vs_all", {})
                    o.append(f"<tr><td>{e(g)}</td><td>{e(wb)}</td><td>{e(PMASK_LABEL[k])}</td><td>{s['n']:,}</td>{_td(s.get('top3_pt'), small=sm)}"
                             f"{_td(s.get('win_roi'), sign=False, small=sm)}{_td(s.get('place_roi'), sign=False, small=sm)}"
                             f"{_td(va.get('top3_pt'), th=h.RULE['top3_pt'], small=sm)}{_td(va.get('place_roi'), th=h.RULE['place_roi'], small=sm)}</tr>")
        o.append("</table></div>")

    o.append("<h2>表 3 前走の着順だけ × 人気帯</h2><div class='wrap'><table><tr><th>前走</th><th>人気帯</th><th>頭数</th><th>3着内 pt</th><th>複勝 %</th>"
             "<th>全体との差<br>3着内</th><th>全体との差<br>複勝</th></tr>")
    for b in PFIN:
        for k in ("1-3", "4-7", "8+"):
            s = rep["by_pfin"][b][k]
            if not s.get("n"):
                continue
            sm, va = s["n"] < SMALL_N, s.get("vs_all", {})
            o.append(f"<tr><td>{e(b)}</td><td>{e(PMASK_LABEL[k])}</td><td>{s['n']:,}</td>{_td(s.get('top3_pt'), small=sm)}{_td(s.get('place_roi'), sign=False, small=sm)}"
                     f"{_td(va.get('top3_pt'), th=h.RULE['top3_pt'], small=sm)}{_td(va.get('place_roi'), th=h.RULE['place_roi'], small=sm)}</tr>")
    o.append("</table></div>")
    block("表 4 前走の着順 × 増減", rep["cross"], "前走")
    block("表 5 前走の種類 × 増減", rep["by_ptype_wb"], "前走の種類")
    block("表 6 クラスの変化 × 増減", rep["by_cchg_wb"], "クラス")
    o.append("</body></html>")
    return "\n".join(o)


# ---- counts と run ------------------------------------------------------------------------------

def _counts_body(meta, why, targets, skip, ent, hist, borders) -> dict:
    n, by_year, pop_wb, ptype_wb, cchg_wb = 0, Counter(), Counter(), Counter(), Counter()
    for i, r, ax, w in targets:
        for x in horse_rows(r, i, ax, w, ent, hist, borders, None):
            n += 1
            by_year[x["year"]] += 1
            pop_wb[f"{x['popg']} × {x['wb']}"] += 1
            ptype_wb[f"{x['ptype']} × {x['wb']}"] += 1
            cchg_wb[f"{x['cchg']} × {x['wb']}"] += 1
    return {**meta, "reasons": dict(why), "skip": dict(skip), "target_races": len(targets), "rows": n, "by_year": dict(sorted(by_year.items())),
            "pop_x_wb": dict(sorted(pop_wb.items())), "ptype_x_wb": dict(sorted(ptype_wb.items())), "cchg_x_wb": dict(sorted(cchg_wb.items()))}


def phase236_numeric_rows() -> int | None:
    if not P236_COUNTS.exists():
        return None
    c = json.loads(P236_COUNTS.read_text(encoding="utf-8"))["by_axis"]["C"]
    return sum(v for k, v in c.items() if k in {b for b, _, _ in h.PREV_BANDS})


def run_counts() -> dict:
    body = _counts_body(*_common(results=False))
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW),
            "phase236_numeric_rows": phase236_numeric_rows(), **body}


def run_explore() -> dict:
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    meta, why, targets, skip, ent, hist, borders = _common(results=True)
    body = _counts_body(meta, why, targets, skip, ent, hist, borders)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    keys = ("target_races", "rows", "pop_x_wb", "ptype_x_wb", "cchg_x_wb")
    if prev is None or any(prev.get(k) != body[k] for k in keys):
        raise SystemExit("counts.json が無いか、対象のレース数・頭数・群の頭数が counts と合わない(先に counts を取り直す)")
    rows, no_pay = [], 0
    for i, r, ax, w in targets:
        if not r.has_pay:
            no_pay += 1
            continue
        rows += horse_rows(r, i, ax, w, ent, hist, borders, fixed)
    boot = p.Boot2([x["date"] for x in rows])
    rep = Table(rows, boot).report()
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), **body,
            "no_payout_races": no_pay, "rows_used": len(rows), "check_phase236": check_phase236(rep), "report": rep}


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
            raise SystemExit("このスクリプトか phase214・221・222・230・236 に未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        HTML.write_text(build_html(res), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "report"}, ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
