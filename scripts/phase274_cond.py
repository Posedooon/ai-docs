"""phase274 v1.2 条件と組み合わせて探す(設計 reports/phase274_cond_design.md)。

1・2 回目と同じ読み込み・同じ組の選び(元の道具を呼ぶ。書き換えない)で、選んだ + の組・− の組の「見る期間」の騎乗を条件のマスに分ける。
  中央: ブロック 1・2(2015〜16・2018〜19 年)で探す → ブロック 3(2023〜24 年)で確かめる
  地方: 2025-03〜10 で探す → 2025-11〜2026-06 で確かめる
マスの値 = 群の 3着内の超過 − 同じマス・同じ人気の帯の全騎乗の平均(pt)。見出し = 全マスの持ち越し(向きの一致と傾き)。

使い方:
  uv run python scripts/phase274_cond.py counts   # 条件の列の欠けとマスごとのレース数(着順・オッズ・払戻を読まない)
  uv run python scripts/phase274_cond.py run      # 1 回だけ(cond_run.json があれば止まる)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date as _date
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase274_trainer_jockey as p  # noqa: E402
import phase274_wide as w  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402
from keiba_ai import sources  # noqa: E402
from phase214_sale_price import JST, _ro  # noqa: E402
from phase222_class_split import COND, GRADED  # noqa: E402
from phase230_market_map import dist_band, head_band, type_label  # noqa: E402

THIS = Path(__file__).resolve()
DEPS = ("scripts/phase274_trainer_jockey.py", "scripts/phase274_wide.py", "scripts/phase214_sale_price.py", "scripts/phase222_class_split.py",
        "scripts/phase230_market_map.py", "scripts/nar_jockey_track.py", "scripts/db_window_nar.py", "scripts/db_window.py")
COUNTS, OUT, TABLES_MD = p.LOGS / "cond_counts.json", p.LOGS / "cond_run.json", p.LOGS / "cond_tables.md"
NAR_CUT = "2025-11-01"
MIN_SEARCH, MIN_BLOCK, MIN_CHECK = 400, 100, 200  # 測れる下限(その群のマスの騎乗数)
MAIN4 = ("05", "06", "08", "09")                   # 東京・中山・京都・阪神
GAP_BANDS = (("28日以内", 0, 28), ("29〜63日", 29, 63), ("64日以上", 64, 10 ** 6))
JOCKEY_TOP, JOCKEY_MIN = 0.20, 100                 # 騎手の格: 選ぶ期間に 100 騎乗以上の騎手の勝率の上位 2 割
CLS5 = {"新馬": "新馬", "未勝利": "未勝利", "1勝": "1勝", "2勝": "2勝", "3勝": "3勝以上", "OP": "3勝以上"}
# 軸: (キー, 名前)。A = 全体の成績で選んだ組を条件で分ける、Z = 0 回目(もう一巡した切り方。新しい候補に数えない)、B = マスの中の成績で選び直す
FAM_A = {"jra": (("cls", "クラス"), ("surf", "芝ダ"), ("dist", "距離帯"), ("venue", "場"), ("type", "種別"), ("heads", "頭数"), ("band", "人気の帯"),
                 ("gap", "間隔"), ("jgrade", "騎手の格"), ("jgrade_share", "騎手の格 × 割合")),
         "nar": (("dist", "距離帯"), ("heads", "頭数"), ("band", "人気の帯"), ("gap", "間隔"), ("jgrade", "騎手の格"),
                 ("jgrade_share", "騎手の格 × 割合"), ("track", "場"))}
FAM_Z = (("switch", "乗り替わり"), ("share", "割合"), ("switch_share", "乗り替わり × 割合"))
FAM_B = {"jra": (("surf", "芝ダ"), ("venue", "場"), ("band2", "人気 2 段")), "nar": (("band2", "人気 2 段"),)}
SIDES = (("plus", "+"), ("minus", "−"))
READ = {"hold": "同じ向きで 0 を外れる", "same": "同じ向きだが 0 を含む", "opposite": "逆向き"}


# ---- 条件の札(レースの条件は着順を読まない列。騎乗の札は選ぶ期間か今回より前の走りだけで決める) ---------------------

def central_race_labels(cond, grade, type_code, track, surface, dist) -> dict:
    t = type_label(type_code)
    return {"cls": "3勝以上" if (grade or "").strip() in GRADED else CLS5.get(COND.get((cond or "").strip())),
            "surf": surface if surface in ("芝", "ダート") else None, "dist": dist_band(dist),
            "venue": "4場" if str(track or "").strip() in MAIN4 else "ローカル",
            "type": None if t is None else t if t in ("2歳", "3歳") else "古馬"}


def attrs_hist(d0: str, d1: str) -> dict[str, dict]:
    conn = _ro(w.HIST_DB)
    rows = conn.execute(f"SELECT r.race_id, r.cond_code, r.grade, r.type_code, r.track_code, r.surface, r.distance FROM races r "
                        f"WHERE r.date BETWEEN ? AND ? AND {w.FLAT}", (d0, d1)).fetchall()
    conn.close()
    return {r[0]: central_race_labels(*r[1:]) for r in rows}


def attrs_jv(d0: str, d1: str) -> dict[str, dict]:
    conn = _ro(sources.central_db("research", until=d1).path)
    rows = conn.execute("SELECT r.race_id, j.cond_code, j.grade_code, j.type_code, r.track_code, r.surface, r.distance_m FROM races r "
                        "JOIN races_jv j ON j.race_id = r.race_id WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')", (d0, d1)).fetchall()
    conn.close()
    return {r[0]: central_race_labels(*r[1:]) for r in rows}


def attrs_nar(d0: str, d1: str) -> dict[str, dict]:
    conn = load_window_nar(d0, d1, tables={"races": "race_id, date, track_code, distance_m"})
    rows = conn.execute("SELECT race_id, track_code, distance_m FROM races").fetchall()
    conn.close()
    out = {}
    for rid, tc, dist in rows:
        b = dist_band(dist)
        out[rid] = {"dist": "中長" if b in ("中", "長") else b, "track": p.TRACK.get(str(tc))}
    return out


def gap_labels(horse, date, race) -> np.ndarray:
    """同じ馬の直前の走り(今回より前)からの日数の帯。前走なし・馬が不明は None。"""
    ords = {d: _date.fromisoformat(d).toordinal() for d in set(date.tolist())}
    order = np.lexsort((np.asarray(race), np.asarray(date)))
    last: dict[str, int] = {}
    out = np.full(len(horse), None, dtype=object)
    for i in order:
        h = horse[i]
        if not h:
            continue
        d = ords[date[i]]
        if h in last:
            gap = d - last[h]
            out[i] = next(name for name, lo, hi in GAP_BANDS if lo <= gap <= hi)
        last[h] = d
    return out


def ride_labels(C: p.Ctx, race_attr: dict, market: str) -> dict[str, np.ndarray]:
    """騎乗ごとの条件の札(軸 → 配列。無い物は None)。騎手の格と割合は選ぶ期間(前半)だけ、間隔と乗り替わりは今回より前の走りだけ。"""
    R = C.R
    lab: dict[str, np.ndarray] = {}
    for k in (("cls", "surf", "dist", "venue", "type") if market == "jra" else ("dist", "track")):
        lab[k] = np.array([race_attr.get(r, {}).get(k) for r in R.race.tolist()], dtype=object)
    _, inv, cnt = np.unique(R.race.astype(str), return_inverse=True, return_counts=True)
    lab["heads"] = np.array([head_band(int(c)) for c in cnt[inv]], dtype=object)
    lab["band"] = np.array(p.BAND_NAMES, dtype=object)[R.band]
    lab["band2"] = np.where(R.band <= 1, "1〜3番人気", "4番人気以下").astype(object)
    lab["gap"] = gap_labels(R.horse, R.date, R.race)
    nj = np.bincount(C.jc[C.first], minlength=C.n_j).astype(float)
    wj = np.bincount(C.jc[C.first], weights=R.win[C.first], minlength=C.n_j)
    ok = nj >= JOCKEY_MIN
    rate = wj / np.maximum(nj, 1.0)
    top = ok & (rate >= np.quantile(rate[ok], 1 - JOCKEY_TOP)) if ok.any() else ok
    jg = np.where(top[C.jc], "上位の騎手", "その他の騎手").astype(object)
    n1 = np.bincount(C.pid[C.first], minlength=C.n_p).astype(float)
    nt1 = np.bincount(C.tc[C.first], minlength=C.n_t).astype(float)
    low = (n1 / np.maximum(nt1[C.pt], 1.0)) < p.SHARE_BORDER
    sh = np.where(low[C.pid], "たまに使う", "よく使う").astype(object)
    st = p.prev_status(R.horse, R.jockey, R.date, R.race)
    sw = np.array([{"switch": "乗り替わり", "same": "継続", "none": "前走なし"}[x] for x in st.tolist()], dtype=object)
    lab.update({"jgrade": jg, "share": sh, "switch": sw,
                "jgrade_share": np.array([f"{a}・{b}" for a, b in zip(jg.tolist(), sh.tolist())], dtype=object),
                "switch_share": np.array([None if a == "前走なし" else f"{a}・{b}" for a, b in zip(sw.tolist(), sh.tolist())], dtype=object)})
    return lab


# ---- 選びとマスの値 ---------------------------------------------------------------------------------------

def select(C: p.Ctx, mask=None) -> tuple[np.ndarray, np.ndarray, int]:
    """1 回目の「組の全体」と同じ選び(選ぶ期間の縮めた超過の上位・下位 10%)。mask を渡せばそのマスの中の成績だけで選ぶ。戻りの 3 つ目は候補の数。"""
    first = C.first if mask is None else C.first & mask
    n1, _, m1, se1 = p.pair_stats(C.pid, C.n_p, first, C.r3, C.var)
    cand = n1 >= p.MIN_RIDES
    sh, _, _ = p.shrink(m1, se1, cand)
    plus, minus = p.pick(sh, cand)
    return plus, minus, int(cand.sum())


@dataclass
class Sample:
    """1 つの「見る期間」(中央はブロックの後半、地方は後半を 2 つに分けた片方)。"""
    name: str
    C: p.Ctx
    lab: dict
    plus: np.ndarray
    minus: np.ndarray
    mask: np.ndarray  # 見る期間の騎乗


def adjust(S: Sample, labels) -> np.ndarray:
    """3着内の超過 − 同じ見る期間・同じマス・同じ人気の帯の全騎乗の平均。マスの無い騎乗・見る期間の外は nan。"""
    C = S.C
    ok = np.array([x is not None for x in labels.tolist()]) & S.mask
    adj = np.full(len(labels), np.nan)
    if not ok.any():
        return adj
    _, code = np.unique(labels[ok].astype(str), return_inverse=True)
    key = code * len(p.BANDS) + C.R.band[ok]
    cnt = np.bincount(key)
    s = np.bincount(key, weights=C.r3[ok])
    adj[ok] = C.r3[ok] - (s / np.maximum(cnt, 1))[key]
    return adj


def cell_value(S: Sample, mask, adj) -> dict:
    C, R, n = S.C, S.C.R, int(mask.sum())
    if n == 0:
        return {"n": 0}
    est = C.boot.ratio(C.day_idx, mask, adj, C.ones, 100.0)
    pc = np.bincount(C.pid[mask])
    pc = np.sort(pc[pc > 0])[::-1]
    pr, wr = np.nan_to_num(R.pret[mask]), np.nan_to_num(R.wret[mask])
    days = len(C.boot.days)
    return {"n": n, "v": est["v"], "ci95": est["ci95"], "pairs": int(len(pc)), "top5": round(float(pc[:5].sum() / n), 3),
            "top3": round(float(R.top3[mask].mean()), 4), "exp3": round(float(R.e3[mask].mean()), 4),
            "place_roi": round(float(pr.mean()) * 100, 1), "place_hits": int((pr > 0).sum()),
            "place_roi_ex_max": round(float((pr.sum() - pr.max()) / n) * 100, 1),
            "win_roi": round(float(wr.mean()) * 100, 1), "win_hits": int((wr > 0).sum()),
            "win_roi_ex_max": round(float((wr.sum() - wr.max()) / n) * 100, 1),
            "_nd": np.bincount(C.day_idx[mask], weights=adj[mask], minlength=days), "_dd": np.bincount(C.day_idx[mask], minlength=days).astype(float)}


def sample_cells(S: Sample, market: str) -> dict[tuple, dict]:
    """(種類, 軸, マス, 側) → マスの値。種類 A・Z は全体の成績で選んだ組、B はマスの中の成績で選び直した組。('A', 'all', 'all', 側) は群の全体。"""
    C, out = S.C, {}
    groups = {"plus": S.mask & C.in_set(S.plus), "minus": S.mask & C.in_set(S.minus)}
    whole = np.full(len(C.R.date), "all", dtype=object)
    adj_all = adjust(S, whole)
    for side, g in groups.items():
        out[("A", "all", "all", side)] = cell_value(S, g, adj_all)
    for kind, fams in (("A", FAM_A[market]), ("Z", FAM_Z)):
        for fam, _ in fams:
            labels = S.lab[fam]
            adj = adjust(S, labels)
            for cell in sorted({x for x in labels.tolist() if x is not None}):
                cm = labels == cell
                for side, g in groups.items():
                    out[(kind, fam, cell, side)] = cell_value(S, g & cm, adj)
    for fam, _ in FAM_B[market]:
        labels = S.lab[fam]
        adj = adjust(S, labels)
        for cell in sorted({x for x in labels.tolist() if x is not None}):
            cm = labels == cell
            plus, minus, n_cand = select(C, cm)
            for side, sel in (("plus", plus), ("minus", minus)):
                v = cell_value(S, S.mask & cm & C.in_set(sel), adj) if n_cand >= p.MIN_CAND else {"n": 0}
                out[("B", fam, cell, side)] = {**v, "candidates": n_cand}
    return out


# ---- 探す側と確かめる側を合わせる ---------------------------------------------------------------------------

def _pub(c: dict | None) -> dict | None:
    return None if c is None else {k: v for k, v in c.items() if not k.startswith("_")}


def _excl0(c: dict) -> bool:
    return c["ci95"][0] > 0 or c["ci95"][1] < 0


def combine(cells: dict[str, dict], search: tuple, check: str) -> list[dict]:
    """行 = (種類, 軸, マス, 側)。探す側のまとめ・候補かどうか・確かめる側の読み。"""
    rows = []
    for key in sorted({k for s in cells.values() for k in s}):
        sv = [cells[s].get(key) or {"n": 0} for s in search]
        cv = cells[check].get(key) or {"n": 0}
        pooled = w.pool_by_rides([c for c in sv if c.get("n")])
        measurable = bool(pooled and pooled["n"] >= MIN_SEARCH and all(c.get("n", 0) >= MIN_BLOCK for c in sv) and cv.get("n", 0) >= MIN_CHECK)
        same_sign = len({np.sign(c["v"]) for c in sv if c.get("n")}) == 1
        cand = bool(measurable and same_sign and _excl0(pooled))
        reading = None
        if measurable:
            if np.sign(cv["v"]) != np.sign(pooled["v"]):
                reading = "opposite"
            else:
                reading = "hold" if _excl0(cv) else "same"
        rows.append({"kind": key[0], "family": key[1], "cell": key[2], "side": key[3], "search": {s: _pub(c) for s, c in zip(search, sv)},
                     "search_pooled": pooled, "check": _pub(cv), "all": w.pool_by_rides([c for c in (*sv, cv) if c.get("n")]),
                     "measurable": measurable, "candidate": cand, "reading": reading})
    return rows


def headline(rows: list[dict], cells: dict[str, dict], check: str, W: np.ndarray, relative: bool = True) -> dict:
    """全マスの持ち越し: 測れた新しいマス(種類 A、群の全体を除く)× 2 つの側の、探す側の値と確かめる側の値の向きの一致と傾き。

    relative=True は、どちらの値からもその群の全体の値を引く(条件ごとの出方の違いが残るか)。重みは確かめる側の騎乗数。区間は確かめる側の開催日のまとまり。
    """
    by = {(r["kind"], r["family"], r["cell"], r["side"]): r for r in rows}
    out = {}
    for name, sides in (("both", ("plus", "minus")), ("plus", ("plus",)), ("minus", ("minus",))):
        x, y, wt, yb = [], [], [], []
        for r in rows:
            if r["kind"] != "A" or r["family"] == "all" or not r["measurable"] or r["side"] not in sides:
                continue
            whole = by[("A", "all", "all", r["side"])]
            cc, ca = cells[check][("A", r["family"], r["cell"], r["side"])], cells[check][("A", "all", "all", r["side"])]
            with np.errstate(divide="ignore", invalid="ignore"):
                b = (W @ cc["_nd"]) / (W @ cc["_dd"]) * 100.0
                ba = (W @ ca["_nd"]) / (W @ ca["_dd"]) * 100.0
            x.append(r["search_pooled"]["v"] - (whole["search_pooled"]["v"] if relative else 0.0))
            y.append(r["check"]["v"] - (whole["check"]["v"] if relative else 0.0))
            yb.append(b - (ba if relative else 0.0))
            wt.append(r["check"]["n"])
        if len(x) < 3:
            out[name] = {"cells": len(x)}
            continue
        x, y, wt, yb = np.array(x), np.array(y), np.array(wt, dtype=float), np.array(yb)
        den = float((wt * x * x).sum())
        slopes = (wt[:, None] * x[:, None] * yb).sum(axis=0) / den
        lo, hi = np.nanpercentile(slopes, [2.5, 97.5])
        out[name] = {"cells": int(len(x)), "agree": int((np.sign(x) == np.sign(y)).sum()),
                     "slope": round(float((wt * x * y).sum() / den), 3), "slope_ci95": [round(float(lo), 3), round(float(hi), 3)],
                     "search_spread_pt": round(float(np.sqrt(np.average(x * x, weights=wt))), 2)}
    return out


def analyze_market(samples: dict[str, Sample], market: str, search: tuple, check: str) -> dict:
    cells = {name: sample_cells(S, market) for name, S in samples.items()}
    rows = combine(cells, search, check)
    W = samples[check].C.boot.W
    return {"rows": rows, "headline": headline(rows, cells, check, W, True), "headline_raw": headline(rows, cells, check, W, False),
            "tested": {k: sum(1 for r in rows if r["kind"] == k and r["family"] != "all" and r["measurable"]) for k in ("A", "Z", "B")},
            "candidates": {k: sum(1 for r in rows if r["kind"] == k and r["family"] != "all" and r["candidate"]) for k in ("A", "Z", "B")}}


# ---- 表 -------------------------------------------------------------------------------------------------

def _f(c: dict | None) -> str:
    if not c or not c.get("n"):
        return "—"
    return f"{c['v']:+.1f} [{c['ci95'][0]:+.1f}, {c['ci95'][1]:+.1f}]({c['n']:,})"


def _fam_name(market: str, fam: str) -> str:
    return "群の全体" if fam == "all" else dict((*FAM_A[market], *FAM_Z, *FAM_B[market])).get(fam, fam)


def tables(res: dict) -> str:
    lines = ["# phase274 v1.2 条件と組み合わせて探す(表)", "",
             "マスの値 = 群(+ か −)のそのマスの騎乗の 3着内の超過 − 同じマス・同じ人気の帯の全騎乗の平均(pt)。[ ] は 95% 区間、( ) は騎乗数。", ""]
    for mk, title, snames in (("jra", "中央(ブロック 1・2 で探す → ブロック 3 = 2023〜24 年で確かめる)", ("b1", "b2")),
                              ("nar", "地方(2025-03〜10 で探す → 2025-11〜2026-06 で確かめる)", ("s",))):
        if mk not in res:
            continue
        r = res[mk]
        lines += [f"## {title}", "", f"測れたマス × 側: A {r['tested']['A']}・B {r['tested']['B']}(0 回目 {r['tested']['Z']})。"
                  f"候補: A {r['candidates']['A']}・B {r['candidates']['B']}(0 回目 {r['candidates']['Z']})。", "", "### 見出し: 全マスの持ち越し", ""]
        for key, label in (("headline", "群の全体を引いた値(条件ごとの出方の違い)"), ("headline_raw", "そのままの値")):
            for side, sn in (("both", "両側"), ("plus", "+ の側"), ("minus", "− の側")):
                h = r[key][side]
                if "slope" in h:
                    lines.append(f"- {label}・{sn}: {h['cells']} マスのうち向きが同じ {h['agree']}、傾き {h['slope']:+.2f} "
                                 f"[{h['slope_ci95'][0]:+.2f}, {h['slope_ci95'][1]:+.2f}](探す側の値のばらつき {h['search_spread_pt']}pt)")
        head = "| 種類 | 軸 | マス | 側 | " + " | ".join(f"探す側 {s}" for s in snames) + (" | 探す側のまとめ" if len(snames) > 1 else "") + " | 確かめる側 | 読み |"
        sep = "|---|---|---|---|" + "---|" * (len(snames) + (1 if len(snames) > 1 else 0)) + "---|---|"

        def line(x: dict) -> str:
            sv = " | ".join(_f(x["search"][s]) for s in snames) + (f" | {_f(x['search_pooled'])}" if len(snames) > 1 else "")
            rd = "測れない" if not x["measurable"] else READ[x["reading"]]
            return (f"| {x['kind']}{'★' if x['candidate'] else ''} | {_fam_name(mk, x['family'])} | {x['cell']} | {dict(SIDES)[x['side']]} | {sv} | "
                    f"{_f(x['check'])} | {rd} |")

        cands = [x for x in r["rows"] if x["candidate"] and x["family"] != "all"]
        lines += ["", "### 候補(探す側で区間が 0 を外れたマス)と確かめ", "", head, sep] + [line(x) for x in cands]
        if not cands:
            lines.append("| (なし) | | | | " + " | " * (len(snames) + (1 if len(snames) > 1 else 0)) + " | |")
        lines += ["", "候補の回収率(確かめる側。( ) は一番大きい 1 本を除いた値と的中の本数):", ""]
        for x in cands:
            c = x["check"]
            if c and c.get("n"):
                lines.append(f"- {_fam_name(mk, x['family'])} {x['cell']} {dict(SIDES)[x['side']]}: 複勝 {c['place_roi']}%({c['place_roi_ex_max']}%・{c['place_hits']} 本)、"
                             f"単勝 {c['win_roi']}%({c['win_roi_ex_max']}%・{c['win_hits']} 本)、組 {c['pairs']}(上位 5 組 {c['top5'] * 100:.0f}%)、"
                             f"複勝率 {c['top3'] * 100:.1f}% / 見込み {c['exp3'] * 100:.1f}%")
        lines += ["", "### 全部のマス", "", head, sep] + [line(x) for x in r["rows"]] + [""]
    return "\n".join(lines) + "\n"


# ---- 実行 -----------------------------------------------------------------------------------------------

def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)).replace("\\", "/"), *DEPS],
                       cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def run_counts() -> dict:
    """条件の列の欠けと、マスごとのレース数(騎乗は読まない)。"""
    out: dict = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head()}
    for name, attrs in (("b1", attrs_hist("2012-01-01", "2016-12-31")), ("b2", attrs_hist("2015-01-01", "2019-12-31")),
                        ("b3", attrs_jv(*p.JRA_WINDOW)), ("nar", attrs_nar(*p.NAR_WINDOW))):
        keys = sorted({k for a in attrs.values() for k in a})
        out[name] = {"races": len(attrs), **{k: dict(sorted(Counter(str(a[k]) for a in attrs.values()).items())) for k in keys}}
    return out


def build_sample(name: str, rides: p.Rides, attrs: dict, market: str, part=None) -> Sample:
    """読み込んだ騎乗から「見る期間」を作る(組の選び・条件の札)。part を渡せば後半のうちその騎乗だけ。"""
    C = p.Ctx(rides)
    plus, minus, _ = select(C)
    return Sample(name, C, ride_labels(C, attrs, market), plus, minus, C.second if part is None else C.second & part(C))


def _sample(name: str, rides: p.Rides, attrs: dict, market: str, expect: tuple[int, int], part=None) -> Sample:
    """build_sample + 守り(選びが保存済みの run と同じか・条件の札の欠け)。"""
    S = build_sample(name, rides, attrs, market, part)
    C = S.C
    got = (int((C.second & C.in_set(S.plus)).sum()), int((C.second & C.in_set(S.minus)).sum()))
    if got != tuple(expect):
        raise SystemExit(f"{name}: 選んだ組の後半の騎乗数 {got} が保存済みの数 {tuple(expect)} と違う(選びが再現できていない)")
    missing = {k: int(sum(1 for x in v[C.second].tolist() if x is None)) for k, v in S.lab.items() if k not in ("gap", "switch_share")}
    if any(v > 0.01 * int(C.second.sum()) for v in missing.values()):
        raise SystemExit(f"{name}: 条件の札の欠けが後半の騎乗の 1% を越えた {missing}")
    return S


def run_explore() -> dict:
    base = json.loads(p.OUT.read_text(encoding="utf-8"))
    wide = json.loads(w.OUT.read_text(encoding="utf-8"))
    exp = {"b1": wide["blocks"]["b1"]["look1"], "b2": wide["blocks"]["b2"]["look1"], "b3": base["jra"]["look1"], "nar": base["nar"]["look1"]}
    exp = {k: (v["plus"]["n"], v["minus"]["n"]) for k, v in exp.items()}
    res: dict = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(),
                 "script_sha256": hashlib.sha256(THIS.read_bytes()).hexdigest(), "expected_group_rides": exp,
                 "params": {"min_search": MIN_SEARCH, "min_block": MIN_BLOCK, "min_check": MIN_CHECK, "nar_cut": NAR_CUT,
                            "jockey_top": JOCKEY_TOP, "gap_bands": [g[0] for g in GAP_BANDS]}}
    jra = {}
    for name, d0, split, d1 in w.BLOCKS:
        rides, _ = w.load_block(w.HIST_DB, d0, split, d1, results=True)
        jra[name] = _sample(name, rides, attrs_hist(d0, d1), "jra", exp[name])
    rides, _ = p.load_jra(results=True)
    jra["b3"] = _sample("b3", rides, attrs_jv(*p.JRA_WINDOW), "jra", exp["b3"])
    res["jra"] = analyze_market(jra, "jra", ("b1", "b2"), "b3")
    del jra
    rides, _ = p.load_nar(results=True)
    attrs = attrs_nar(*p.NAR_WINDOW)
    nar = {"s": _sample("nar", rides, attrs, "nar", exp["nar"], lambda C: C.R.date.astype(str) < NAR_CUT)}
    nar["c"] = Sample("c", nar["s"].C, nar["s"].lab, nar["s"].plus, nar["s"].minus, nar["s"].C.second & (nar["s"].C.R.date.astype(str) >= NAR_CUT))
    res["nar"] = analyze_market(nar, "nar", ("s",), "c")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args(argv)
    if a.mode == "counts":
        res = run_counts()
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ)")
    if dirty():
        raise SystemExit("このスクリプトか依存に未コミットの変更がある。コミットしてから run")
    res = run_explore()
    text = json.dumps(res, ensure_ascii=False, indent=1)
    OUT.write_text(text, encoding="utf-8")
    TABLES_MD.write_text(tables(res), encoding="utf-8")
    print(f"cond_run.json sha256 {hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]} / 表は {TABLES_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
