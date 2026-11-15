"""phase285 勝った騎手の同じ日の後の騎乗(中央 2021〜24、記述、Stage 1、α なし)。
設計 reports/phase285_jockey_same_day_design.md。

- 評価の行は phase283 と同じ読み込み(keiba_jv.db、平地の芝・ダート、0B41 区分 1 の T−10 の単勝、確定の払戻、M-a)。2021〜24。
- その日の騎乗の並びは障害も含めた全部のレース(取消・除外は入れない)。前の騎乗は発走予定の 20 分前かそれより前に発走した物だけ。
- 中心化は 2 段: クラス × 人気帯の中 → 騎手の中(その騎手のその日以外の行の平均。その日以外が 100 行未満なら中心化の集計から外す)。
- 読まない: 2025-01 以降。どの DB にも書かない。ネットワークなし。
- 守り(パドックの夜の処理と開催日を避ける): phase283 と同じ(21:30〜07:30・土日・確約の残り 6GB 未満は動かさない)。

  uv run python scripts/phase285_jockey_same_day.py counts   件数・並び・間隔・メモリだけ(着順・払戻を読まない)→ counts.json
  uv run python scripts/phase285_jockey_same_day.py run      1 回だけ(run.json があれば止まる。counts と合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase285_jockey_same_day.py html     run.json から map.html を作り直す(run.json は触らない)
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
import phase236_handicap_diff as h36  # noqa: E402
import phase283_web_ideas as w  # noqa: E402
from keiba_ai import sources  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase285_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
DEPS = (*w.DEPS, "scripts/phase283_web_ideas.py")

EVAL_FROM, EVAL_TO = "2021-01-01", "2024-12-31"
HALVES, POPS, RULE, MIN_N = w.HALVES, w.POPS, w.RULE, w.MIN_N
GAP_MIN = 20       # 前の騎乗は今回の発走予定のこの分数前かそれより前に発走した物だけ(T−10 で着順が出ている)
MIN_OTHER = 100    # 騎手の中の中心化に使う「その日以外の行」の下限
MAIN_TH = 1.0      # 主の読み方の大きさ(札の下限、phase276)
NA = "n/a"
STATES = ("最初の騎乗", "勝ちなし", "1 勝", "2 勝以上")
WON = ("1 勝", "2 勝以上")
PREV = ("直前 1着", "直前 1着でない")
SINCE = ("1", "2", "3 以上")
ORDER = {"state": STATES, "prev": PREV, "since": SINCE}
LABEL = {"state": "その日の状態", "prev": "直前の騎乗", "since": "最後の勝ちから何騎乗目"}
ADJ_KEY = {"top3_pt": "ex3", "win_pt": "exw", "place_roi": "place_ret"}


# ---- その日の並び(テストあり) --------------------------------------------------------------------------

def mins(hhmm: str) -> int:
    h, mm = str(hhmm).split(":")
    return int(h) * 60 + int(mm)


def is_win(x: dict) -> bool:
    """着順の印が有効な 1着(同着を含む)。中止・失格は勝ちにしない。"""
    return x.get("fin") == 1 and x.get("ab") in p.VALID_FINISH


def day_states(rides: list[dict]) -> dict:
    """1 人の騎手の 1 日の騎乗 [{key, post "HH:MM", ab, fin}] → key → {n_before, wins_before, prev_won, since_win}。
    取消・除外は並びに入れず、状態も返さない。前の騎乗は今回の発走予定の GAP_MIN 分前かそれより前に発走した物だけ。
    since_win は最後の勝ちから何騎乗目か(直前が勝ちなら 1)。"""
    started = sorted((r for r in rides if r["ab"] not in p.NOT_STARTED), key=lambda r: (mins(r["post"]), str(r["key"])))
    out = {}
    for r in started:
        t = mins(r["post"])
        before = [x for x in started if mins(x["post"]) <= t - GAP_MIN]
        wins_idx = [i for i, x in enumerate(before) if is_win(x)]
        out[r["key"]] = {"n_before": len(before), "wins_before": len(wins_idx),
                         "prev_won": None if not before else is_win(before[-1]),
                         "since_win": None if not wins_idx else len(before) - wins_idx[-1]}
    return out


def state_band(s: dict) -> str:
    if s["n_before"] == 0:
        return STATES[0]
    if s["wins_before"] == 0:
        return STATES[1]
    return STATES[2] if s["wins_before"] == 1 else STATES[3]


def prev_band(s: dict) -> str:
    return NA if s["prev_won"] is None else (PREV[0] if s["prev_won"] else PREV[1])


def since_band(s: dict) -> str:
    k = s["since_win"]
    return NA if k is None else (SINCE[0] if k == 1 else SINCE[1] if k == 2 else SINCE[2])


# ---- 中心化(テストあり) ------------------------------------------------------------------------------

def center_groups(v: np.ndarray, keys: list[np.ndarray], mask: np.ndarray) -> np.ndarray:
    """mask の行について、keys の組(クラス × 人気帯)の平均(mask の中)を引く。mask の外は 0。"""
    out = np.zeros(len(v), dtype=float)
    combo = np.array(["|".join(map(str, t)) for t in zip(*keys)], dtype=object)
    for c in set(combo[mask].tolist()):
        mm = mask & (combo == c)
        out[mm] = v[mm] - v[mm].mean()
    return out


def center_jockey_other_days(v: np.ndarray, jk: np.ndarray, day: np.ndarray, mask: np.ndarray,
                             min_other: int = MIN_OTHER) -> tuple[np.ndarray, np.ndarray]:
    """mask の行について、その騎手の「その日以外の mask の行」の平均を引く。その日の行(同じ日の前の勝ちを含む)を
    引く側に入れると、勢いが無くても「勝った後」の行がマイナスに寄るため。その日以外が min_other 行未満なら ok=False(0 のまま)。"""
    out, ok = np.zeros(len(v), dtype=float), np.zeros(len(v), dtype=bool)
    idx = np.flatnonzero(mask)
    tot_s, tot_n, day_s, day_n = defaultdict(float), Counter(), defaultdict(float), Counter()
    for i in idx:
        j, d, x = jk[i], day[i], float(v[i])
        tot_s[j] += x
        tot_n[j] += 1
        day_s[(j, d)] += x
        day_n[(j, d)] += 1
    for i in idx:
        j, d = jk[i], day[i]
        n_o = tot_n[j] - day_n[(j, d)]
        if n_o >= min_other:
            out[i] = float(v[i]) - (tot_s[j] - day_s[(j, d)]) / n_o
            ok[i] = True
    return out, ok


def won_main(v: np.ndarray, jk: np.ndarray, day: np.ndarray, won: np.ndarray, base: np.ndarray,
             min_other: int = MIN_OTHER) -> float | None:
    """その日すでに勝っている騎乗(won)の、騎手の中(その日以外)で中心化した v の平均(生の比、pt にしない)。"""
    c, ok = center_jockey_other_days(v, jk, day, base, min_other)
    x = won & ok & base
    return None if not x.any() else float(c[x].mean())


def read_main(d: dict | None) -> str:
    """主の読み方(設計 1 章、run の前に決めた物)。"""
    if not d or d.get("v") is None:
        return NA
    v, (lo, hi), hv = d["v"], d["ci95"], d.get("halves") or []
    same = bool(hv) and all(x is not None and x != 0 and (x > 0) == (v > 0) for x in hv)
    if v >= MAIN_TH and lo > 0 and same:
        return "前向きの数えを別の設計で相談"
    if v <= -MAIN_TH and hi < 0 and same:
        return "勝った騎手の後の騎乗は買われすぎと記述(買い方には使わない)"
    return "差を確認できない"


# ---- 読み込み(読むだけ) ----------------------------------------------------------------------------------

def load_rides(results: bool) -> tuple[dict, Counter, dict]:
    """(日, 騎手) → [{key (race_id, 馬番), post, ab, fin, track, jump}](障害を含む全部のレース、評価の窓の中)。
    results=False は着順を読まない(fin は None)。"""
    ch = sources.central_db("research", until=EVAL_TO)
    conn = p._ro(ch.path)
    fin = "e.finish_position" if results else "NULL"
    q = (f"SELECT r.date, r.track_code, r.surface, j.post_time, e.race_id, e.horse_number, e.jockey_id, ej.abnormal, {fin} "
         "FROM entries e JOIN races r ON r.race_id = e.race_id JOIN races_jv j ON j.race_id = r.race_id "
         "JOIN entries_jv ej ON ej.race_id = e.race_id AND ej.horse_number = e.horse_number WHERE r.date BETWEEN ? AND ?")
    out, bad, dates = defaultdict(list), Counter(), set()
    for d, tc, surf, post, rid, num, jk, ab, f in conn.execute(q, (EVAL_FROM, EVAL_TO)).fetchall():
        dates.add(d)
        if num is None:
            bad["no_number"] += 1
        elif not post or len(str(post)) != 5:
            bad["no_post"] += 1
        elif not jk:
            bad["no_jockey"] += 1
        else:
            out[(d, str(jk))].append({"key": (rid, int(num)), "post": str(post), "ab": ab, "fin": f, "track": str(tc),
                                      "jump": surf not in ("芝", "ダート")})
    conn.close()
    if dates and (min(dates) < EVAL_FROM or max(dates) > EVAL_TO):
        raise SystemExit(f"窓の外の日付を読んだ({min(dates)}〜{max(dates)})")
    return dict(out), bad, ch.record()


def build_states(rides_by: dict) -> tuple[dict, dict]:
    """(race_id, 馬番) → {jk, date, n_before, wins_before, prev_won, since_win} と、並びの数え(着順を使わない分)。"""
    states, gap_min, short, multi, same, jump, rides = {}, None, 0, 0, 0, 0, 0
    for (d, jk), lst in rides_by.items():
        started = [r for r in lst if r["ab"] not in p.NOT_STARTED]
        rides += len(started)
        jump += sum(1 for r in started if r["jump"])
        multi += len({r["track"] for r in started}) > 1
        posts = sorted(mins(r["post"]) for r in started)
        for a, b in zip(posts, posts[1:]):
            g = b - a
            same += g == 0
            short += g < GAP_MIN
            gap_min = g if gap_min is None else min(gap_min, g)
        for key, s in day_states(lst).items():
            states[key] = {"jk": jk, "date": d, **s}
    return states, {"rides": rides, "jockey_days": len(rides_by), "jump_rides": jump, "multi_track_days": multi,
                    "same_time_pairs": same, "min_gap_min": gap_min, "short_gap_pairs": short}


def _common(results: bool):
    races, meta, _last, ok, why, _ = p._common(results)
    attrs, cls = m.load_attrs(), c2.load_classes()
    rides_by, bad, rec = load_rides(results)
    states, seq = build_states(rides_by)
    targets, skip = [], Counter()
    for i, r in enumerate(ok):
        if r.date < EVAL_FROM:
            continue
        ax = m.axis_values(r, attrs, cls)
        if ax is None:
            skip["axis_missing"] += 1
            continue
        targets.append((i, r, ax))
    return {**meta, "rides_db": rec}, why, targets, skip, states, seq, bad


def race_rows(r: p.Race, idx: int, fixed: dict, cls: str, states: dict) -> tuple[list[dict], int]:
    mk = p.market_probs(r.t10, fixed)
    rk = p.ranks_of(r.t10)
    rows, miss = [], 0
    for n, (_q, ew, e3) in mk.items():
        s = states.get((r.rid, n))
        if s is None:
            miss += 1
            continue
        x = r.runners[n]
        f = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        rows.append({"date": r.date, "year": r.date[:4], "race": idx, "cls": cls, "popg": p._group(rk[n], p.POP_GROUPS),
                     "jk": s["jk"], "expw": ew, "exp3": e3, "win": f == 1, "top3": f is not None and f <= 3,
                     "win_ret": r.win_pay.get(n, 0) / 100.0, "place_ret": r.place_pay.get(n, 0) / 100.0,
                     "state": state_band(s), "prev": prev_band(s), "since": since_band(s)})
    return rows, miss


# ---- 集計 ---------------------------------------------------------------------------------------------------

class Table:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot, self.n = boot, len(rows)
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.race = np.array([r["race"] for r in rows], dtype=np.int64)
        obj = lambda k: np.array([r[k] for r in rows], dtype=object)  # noqa: E731
        self.date, self.cls, self.popg, self.year, self.jk = obj("date"), obj("cls"), obj("popg"), obj("year"), obj("jk")
        self.ax = {k: obj(k) for k in ORDER}
        self.ex3 = np.array([float(r["top3"]) - r["exp3"] for r in rows], dtype=float)
        self.exw = np.array([float(r["win"]) - r["expw"] for r in rows], dtype=float)
        self.win_ret = np.array([r["win_ret"] for r in rows], dtype=float)
        self.place_ret = np.array([r["place_ret"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)
        self.half = [(self.year >= lo) & (self.year <= hi) for _, lo, hi in HALVES]
        self.pmask = {"all": np.ones(self.n, dtype=bool), **{g: self.popg == g for g in POPS}}
        base = np.ones(self.n, dtype=bool)
        self.adj, self.ok = {}, base
        for key in ("ex3", "exw", "place_ret"):
            cp = center_groups(getattr(self, key), [self.cls, self.popg], base)
            self.adj[key], self.ok = center_jockey_other_days(cp, self.jk, self.date, base)

    def _pt(self, mask, v) -> float | None:
        k = int(mask.sum())
        return None if k == 0 else round(float(v[mask].sum() / k) * 100.0, 4)

    def _adj_cell(self, x, q: str) -> dict | None:
        v = self.adj[ADJ_KEY[q]]
        r = self.boot.ratio(self.day, x, v, self.ones, 100.0)
        return None if r is None else {**r, "halves": [self._pt(x & hm, v) for hm in self.half]}

    def summary(self, mask) -> dict:
        k = int(mask.sum())
        if k == 0:
            return {"n": 0}
        b, d, wr = self.boot, self.day, self.win_ret[mask]
        hits = int((wr > 0).sum())
        okm = mask & self.ok
        return {"n": k, "races": int(len(set(self.race[mask].tolist()))),
                "top3_pt": b.ratio(d, mask, self.ex3, self.ones, 100.0), "win_pt": b.ratio(d, mask, self.exw, self.ones, 100.0),
                "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0), "win_hits": hits,
                "win_roi_ex_max": None if hits == 0 else round(float((wr.sum() - wr.max()) / k) * 100.0, 2),
                "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0),
                "adj": {"n": int(okm.sum()), **{q: self._adj_cell(okm, q) for q in ADJ_KEY}}}

    def by_group(self, key: str) -> tuple[dict, list]:
        out, cells = {}, []
        for g in ORDER[key]:
            mg = self.ax[key] == g
            row = {}
            for k, pm in self.pmask.items():
                s = self.summary(mg & pm)
                row[k] = s
                if s["n"]:
                    a = s["adj"]
                    cells.append({"where": f"{LABEL[key]}: {g} × {'全' if k == 'all' else k} 番人気", "n": a["n"],
                                  "top3_pt": a["top3_pt"], "place_roi": a["place_roi"]})
            out[g] = row
        return out, cells

    def main(self) -> dict:
        won = np.isin(self.ax["state"], WON)
        x = won & self.ok
        out = {"n": int(won.sum()), "n_adj": int(x.sum()), **{q: self._adj_cell(x, q) for q in ADJ_KEY}, "raw": self.summary(won)}
        out["read"] = read_main(out["top3_pt"])
        return out

    def report(self) -> dict:
        tables, cells = {}, []
        for key in ORDER:
            tables[key], c = self.by_group(key)
            cells += c
        return {"all": {k: self.summary(pm) for k, pm in self.pmask.items()}, "main": self.main(), "tables": tables,
                "candidates": w.screen(cells), "adj_excluded_rows": int((~self.ok).sum())}


# ---- 1 枚の表(HTML) -------------------------------------------------------------------------------

def _hv(d) -> str:
    return "—" if not d or d.get("halves") is None else " / ".join("—" if x is None else f"{x:+.1f}" for x in d["halves"])


def build_html(res: dict) -> str:
    rep, e, td = res["report"], _html.escape, h36._td
    mn, cand = rep["main"], rep["candidates"]
    o = [f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase285 勝った騎手の後の騎乗</title><style>{h36.CSS}</style></head><body>",
         f"<h1 style='font-size:17px'>勝った騎手の同じ日の後の騎乗(中央 {EVAL_FROM[:4]}〜{EVAL_TO[:4]}、記述)</h1>",
         f"<p>発走 10 分前の単勝の市場。値は「実際 − 市場の見込み」(pt)と確定の払戻の回収率(%)。[ ] は開催日のまとまりの 95% 区間。"
         f"「中心化」はクラス × 人気帯の平均と、その騎手のその日以外の平均を引いた値。{res.get('rows', 0):,} 頭。"
         f"作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。札にも買い方にもしない。</p>",
         "<h2>主: その日すでに勝っている騎手の騎乗(中心化、全人気帯)</h2><div class='wrap'><table>"
         "<tr><th>頭数</th><th>3着内 pt</th><th>前半 / 後半</th><th>複勝 pt</th><th>勝ち pt</th><th>読み</th></tr>",
         f"<tr><td>{mn['n_adj']:,}</td>{td(mn.get('top3_pt'), th=MAIN_TH)}<td>{_hv(mn.get('top3_pt'))}</td>"
         f"{td(mn.get('place_roi'), th=RULE['place_roi'])}{td(mn.get('win_pt'))}<td>{e(mn['read'])}</td></tr></table></div>",
         f"<h2>読みの印({len(cand['cells'])})</h2><p>見た組 {cand['n_cells']}(頭数 {MIN_N} 以上)、区間が 0 を外れた量 {cand['n_excl0']}"
         "(偶然でも 5% ほど出る)。</p>"]
    if cand["cells"]:
        o.append("<div class='wrap'><table><tr><th>組</th><th>頭数</th><th>3着内 pt</th><th>前半 / 後半</th><th>複勝 pt</th><th>前半 / 後半</th></tr>")
        for x in cand["cells"]:
            o.append(f"<tr><td>{e(x['where'])}</td><td>{x['n']:,}</td>{td(x.get('top3_pt'), th=RULE['top3_pt'])}<td>{_hv(x.get('top3_pt'))}</td>"
                     f"{td(x.get('place_roi'), th=RULE['place_roi'])}<td>{_hv(x.get('place_roi'))}</td></tr>")
        o.append("</table></div>")
    for key in ORDER:
        o.append(f"<h2>{e(LABEL[key])}</h2><div class='wrap'><table><tr><th>群</th><th>人気帯</th><th>頭数</th><th>3着内 pt</th>"
                 "<th>勝ち pt</th><th>単勝 %</th><th>単勝 %<br>最大 1 本を除く</th><th>的中</th><th>複勝 %</th>"
                 "<th>中心化<br>3着内</th><th>中心化<br>複勝</th></tr>")
        for g, row in rep["tables"][key].items():
            for k in ("all", *POPS):
                s = row.get(k) or {"n": 0}
                if not s.get("n"):
                    continue
                a, ex = s.get("adj", {}), s.get("win_roi_ex_max")
                o.append(f"<tr><td>{e(g)}</td><td>{e(k)}</td><td>{s['n']:,}</td>{td(s.get('top3_pt'))}{td(s.get('win_pt'))}"
                         f"{td(s.get('win_roi'), sign=False)}<td>{'—' if ex is None else f'{ex:.1f}'}</td><td>{s.get('win_hits', 0):,}</td>"
                         f"{td(s.get('place_roi'), sign=False)}{td(a.get('top3_pt'), th=RULE['top3_pt'])}{td(a.get('place_roi'), th=RULE['place_roi'])}</tr>")
        o.append("</table></div>")
    o.append("</body></html>")
    return "\n".join(o)


# ---- counts と run ------------------------------------------------------------------------------

def _counts_body(meta, why, targets, skip, states, seq, bad) -> dict:
    """結果を読まない数だけ(run でも同じ物を作り、counts と照らす)。"""
    by_year, order, jk_rows, jk_day_rows = Counter(), Counter(), Counter(), Counter()
    n_rows = miss = 0
    names = ("1", "2", "3", "4 以上")
    for _, r, _ax in targets:
        by_year[r.date[:4]] += 1
        for n in r.t10:
            s = states.get((r.rid, n))
            if s is None:
                miss += 1
                continue
            n_rows += 1
            order[names[min(s["n_before"], 3)]] += 1
            jk_rows[s["jk"]] += 1
            jk_day_rows[(s["jk"], s["date"])] += 1
    excl = sum(c for (j, _d), c in jk_day_rows.items() if jk_rows[j] - c < MIN_OTHER)
    return {**meta, "reasons": dict(why), "skip": dict(skip), "bad_rides": dict(bad), **seq, "target_races": len(targets),
            "target_rows": n_rows, "rows_without_state": miss, "by_year": dict(sorted(by_year.items())), "n_jockeys": len(jk_rows),
            "ride_order": {k: order[k] for k in names}, "adj_excluded_rows": excl}


COUNT_KEYS = ("target_races", "target_rows", "rows_without_state", "ride_order", "n_jockeys", "adj_excluded_rows", "rides", "jockey_days")


def run_counts() -> dict:
    guard = w.guard_resources()
    t0 = datetime.now(p.JST)
    body = _counts_body(*_common(results=False))
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": [EVAL_FROM, EVAL_TO],
            "gap_min": GAP_MIN, "min_other": MIN_OTHER, "guard": guard, **body, "memory": w.peak_mb(),
            "elapsed_s": round((datetime.now(p.JST) - t0).total_seconds())}


def run_explore() -> dict:
    guard = w.guard_resources()
    t0 = datetime.now(p.JST)
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    meta, why, targets, skip, states, seq, bad = _common(results=True)
    body = _counts_body(meta, why, targets, skip, states, seq, bad)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or any(prev.get(k) != body[k] for k in COUNT_KEYS):
        raise SystemExit("counts.json が無いか、対象のレース数・頭数・並びの数が counts と合わない(先に counts を取り直す)")
    rows, no_pay, miss = [], 0, 0
    for i, r, ax in targets:
        if not r.has_pay:
            no_pay += 1
            continue
        rr, mi = race_rows(r, i, fixed, ax["cls"], states)
        rows += rr
        miss += mi
    boot = p.Boot2([x["date"] for x in rows])
    rep = Table(rows, boot).report()
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": [EVAL_FROM, EVAL_TO],
            "gap_min": GAP_MIN, "min_other": MIN_OTHER, "main_th": MAIN_TH, "guard": guard, "market_fixed": fixed, **body,
            "no_payout_races": no_pay, "rows_missing_state": miss, "rows": len(rows), "report": rep, "memory": w.peak_mb(),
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
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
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
            raise SystemExit("このスクリプトか phase214・221・222・230・236・283 に未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        HTML.write_text(build_html(res), encoding="utf-8")
        mn = res["report"]["main"]
        print(json.dumps({"rows": res["rows"], "memory": res["memory"], "main": {k: mn.get(k) for k in ("n", "n_adj", "top3_pt", "place_roi", "win_pt", "read")},
                          "candidates": len(res["report"]["candidates"]["cells"])}, ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
