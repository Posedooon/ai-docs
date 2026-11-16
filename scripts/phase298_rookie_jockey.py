"""phase298 若手騎手の時期ごとの表と直近の勢い(中央 2020〜24、記述、Stage 1、α なし)。
設計 reports/phase298_rookie_jockey_design.md。

- 評価の行は phase283・285 と同じ読み込み(keiba_jv.db、平地の芝・ダート、0B41 区分 1 の T−10 の単勝、確定の払戻、M-a)。
  窓は 2020-01-05(DB の最初の日)〜2024-12-31。**2025 年以降の日付を読んだら止まる**。
- 若手 = 免許の日が 3 月 1 日(2016〜2024 年)で、そのとき 23 歳未満か、2020 年以降の免許の騎手。年目は 3/1 に替わる。
- ずれ = (3着内 − M-a の見込み)− 同じ「暦の年 × クラス 5 × T−10 の単勝の帯 6」の全騎手の平均。200 行未満のますは
  同じ年 × クラスの隣の帯とまとめる(counts で決めて counts.json に固定し、run はそれを読む)。
- 区間は騎手を単位にしたブートストラップ(2,000 回・seed 0、ますの平均は固定)。
- 減量の印は keiba_hist.db(〜2023-09-30)・keiba.db(2023-10-01〜)の騎手名の先頭。race_id と馬番で結ぶ。
- どの DB にも書かない。ネットワークなし。守り(土日・21:30〜07:30・確約の残り 6GB 未満・JV-Link の lock)は phase283・221 のまま。

  uv run python scripts/phase298_rookie_jockey.py counts   件数・ますの大きさ・幅の見込み(着順・払戻を読まない)→ counts.json
  uv run python scripts/phase298_rookie_jockey.py run      1 回だけ(run.json があれば止まる。counts と合わなければ止まる)→ run.json・map.html
  uv run python scripts/phase298_rookie_jockey.py html     run.json から map.html を作り直す(run.json は触らない)
"""

from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import math
import subprocess
import sys
from bisect import bisect_left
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
LOGS = ROOT / "reports" / "phase298_logs"
COUNTS, OUT, HTML = LOGS / "counts.json", LOGS / "run.json", LOGS / "map.html"
DEPS = (*w.DEPS, "scripts/phase283_web_ideas.py")
HIST_DB, NK_DB = ROOT / "keiba_hist.db", ROOT / "keiba.db"

WINDOW = ("2020-01-01", "2024-12-31")  # DB の最初の日は 2020-01-05
HIST_TO, NK_FROM = "2023-09-30", "2023-10-01"  # 減量の印の出どころの切り替え
HALVES = (("前半", "2020", "2022"), ("後半", "2023", "2024"))
LIC_FROM, LIC_TO = "2016-03-01", "2024-03-01"
AGE_MAX = 23           # 免許の日の年齢がこれ未満
NEW_FROM = "2020-03-01"  # この日以降の免許は年齢を問わない
MAIN_STAGES, REF_STAGES = (1, 2, 3, 4, 5), (6, 7)
STAGES = (*MAIN_STAGES, *REF_STAGES)
MAIN_TH = 1.0          # 主の読みの大きさ(札の下限、phase276)
D_TH = 0.5             # 主 A の (d): 1 人を除いても残る大きさ
B_BORDER = 3.0         # 主 B の群の境(pt)
PRIOR_N, PRIOR_ALT = 100, (50, 200)
MOM_BASE = 300         # 勢いの版: 直近 100 の前の通算の下限
MIN_CELL = 200         # ますの下限(行)
MIN_PAIR = 100         # 主 C・同じ騎手の比べ: 両方の時期の評価の行の下限
MIN_JK_CELL = 100      # 騎手ごとの表の下限
MIN_SPREAD = 300       # 散らばりの騎手の下限
LINK_MIN = 0.99        # 印の結びの率の下限
C_PAIR = (1, 3)
SUB_PAIRS = ((1, 2), (2, 3), (3, 5))
B_SHARE = 0.2          # counts の幅の見込みで B の両端の群に置く割合
Z95 = 1.96
NA = "n/a"
POPS = ("1-3", "4-7", "8+")
CLS5 = {"新馬": "新馬", "未勝利": "未勝利", "1勝": "1勝", "2勝": "2勝", "3勝": "3勝以上", "OP": "3勝以上", "重賞": "3勝以上"}
CLASSES5 = ("新馬", "未勝利", "1勝", "2勝", "3勝以上")
OBANDS = (("<5", 5.0), ("5-9.9", 10.0), ("10-19.9", 20.0), ("20-49.9", 50.0), ("50-99.9", 100.0), ("100+", math.inf))
OBAND_NAMES = tuple(b for b, _ in OBANDS)
MARKS = "▲△☆★◇"
FIRST_MARKS = ("▲", "★")
ORIGIN = "田口貫太"  # 発端の騎手(主 A の (d))
MERGE_RULE = ("同じ年 × クラスの中で、単勝の帯を安い方から順に足していき、200 行以上になったら 1 つのますとして閉じる。"
              "最後に 200 行に届かずに残った帯は、直前に閉じたますに足す(どれも閉じなければ全部で 1 つ)。")

# 別の会話が 11/16 に数えた物(合わなければ止まる)
EXPECT_ROOKIES = 57
EXPECT_NEW_BY_YEAR = {"2020": 4, "2021": 8, "2022": 10, "2023": 6, "2024": 8}
EXPECT_STAGE = {1: (13628, 41), 2: (15490, 36), 3: (12416, 33), 4: (11257, 32), 5: (10919, 24), 6: (7857, 21), 7: (5287, 12)}

LABELS_A = {"pos": "人気以上に来る時期", "neg": "人気ほど来ない時期", "none": "差を確認できない"}
LABELS_B = {"pos": "続く向き", "neg": "逆の向き", "wide": "この材料では判定できない", "none": "差を確認できない"}
LABELS_C = {"pos": "伸びに人気が追いついていない向き", "neg": "逆の向き", "wide": "この数では判定できない", "none": "差を確認できない"}


# ---- 純粋な関数(テストあり) -------------------------------------------------------------------------

def check_window(dates) -> None:
    """読んだ日付が窓(2020-01-01〜2024-12-31)の外なら止まる。2025 年以降は 1 行も読まない(研究方針)。"""
    ds = [str(d) for d in dates if d]
    if ds and (min(ds) < WINDOW[0] or max(ds) > WINDOW[1]):
        raise SystemExit(f"窓の外の日付を読んだ({min(ds)}〜{max(ds)})。2025 年以降は読まない")


def career_year(date: str, lic: str) -> int:
    """免許の日から数えた年目(3/1 に替わる)。(日付の年 − 免許の年) + (1 if (月, 日) >= (3, 1) else 0)。"""
    y, mo, d = int(date[:4]), int(date[5:7]), int(date[8:10])
    return (y - int(lic[:4])) + (1 if (mo, d) >= (3, 1) else 0)


def prior_means(dates: list[str], vals: list[float], k: int) -> list[float | None]:
    """日付順の 1 人の騎乗について、各行の「その日より前」の直近 k 行の平均。同じ日の前のレース・後の日は入れない。
    前の行が k に足りなければ None。dates は昇順。"""
    cs = np.concatenate([[0.0], np.cumsum(np.asarray(vals, dtype=float))])
    out: list[float | None] = []
    for d in dates:
        j = bisect_left(dates, d)
        out.append(None if j < k else float((cs[j] - cs[j - k]) / k))
    return out


def prior_momentum(dates: list[str], vals: list[float], k: int, base: int) -> list[float | None]:
    """勢いの版: その日より前の直近 k 行の平均 − その前の通算の平均(通算が base 行以上のときだけ)。"""
    cs = np.concatenate([[0.0], np.cumsum(np.asarray(vals, dtype=float))])
    out: list[float | None] = []
    for d in dates:
        j = bisect_left(dates, d)
        b = j - k
        out.append(None if b < base else float((cs[j] - cs[b]) / k - cs[b] / b))
    return out


def read_main(d: dict | None, labels: dict, need_halves: bool = True) -> str:
    """主 B・C の読み(設計 1 章、run の前に固定)。向きの規則が先、次に区間の半分の幅が 1.0pt を超える(>)と「判定できない」、
    それ以外は「差を確認できない」。"""
    if not d or d.get("v") is None:
        return NA
    v, (lo, hi) = d["v"], d["ci95"]
    hv = d.get("halves") or []
    pos_h = not need_halves or (bool(hv) and all(x is not None and x > 0 for x in hv))
    neg_h = not need_halves or (bool(hv) and all(x is not None and x < 0 for x in hv))
    if v >= MAIN_TH and lo > 0 and pos_h:
        return labels["pos"]
    if v <= -MAIN_TH and hi < 0 and neg_h:
        return labels["neg"]
    if (hi - lo) / 2 > MAIN_TH:
        return labels["wide"]
    return labels["none"]


def read_a(d: dict | None, ex_top: float | None, ex_origin: float | None) -> str:
    """主 A の 1 行の読み: (a) |ずれ| ≥ 1.0 (b) 区間が 0 を含まない (c) 前後半が同じ向き
    (d) 騎乗のいちばん多い騎手を除いても・発端の騎手を除いても同じ向きで |ずれ| ≥ 0.5。"""
    if not d or d.get("v") is None:
        return NA
    v, (lo, hi) = d["v"], d["ci95"]
    a = abs(v) >= MAIN_TH
    b = lo > 0 or hi < 0
    c = w._same_sign(v, d.get("halves") or [None])
    dd = all(x is not None and abs(x) >= D_TH and (x > 0) == (v > 0) for x in (ex_top, ex_origin))
    if a and b and c and dd:
        return LABELS_A["pos"] if v > 0 else LABELS_A["neg"]
    return LABELS_A["none"]


def merge_bands(sizes: list[int], min_n: int = MIN_CELL) -> list[list[int]]:
    """MERGE_RULE。sizes は単勝の帯の順の行数。戻りは帯の番号のまとまり。"""
    groups, cur, acc = [], [], 0
    for i, s in enumerate(sizes):
        cur.append(i)
        acc += s
        if acc >= min_n:
            groups.append(cur)
            cur, acc = [], 0
    if cur:
        if groups:
            groups[-1] += cur
        else:
            groups.append(cur)
    return groups


def half_width(e: np.ndarray) -> float | None:
    """3着内の見込み e だけから作る区間の半分の幅(pt)。1.96 × sqrt(Σ e(1−e)) / n × 100。"""
    n = len(e)
    return None if n == 0 else round(float(Z95 * math.sqrt(float((e * (1 - e)).sum())) / n * 100.0), 3)


def oband(odds: float) -> str:
    for name, hi in OBANDS:
        if odds < hi:
            return name
    return OBANDS[-1][0]


def pair_debut_ok(lic: str, a: int, b: int) -> bool:
    """同じ騎手の a 年目 → b 年目を比べてよい免許の年: a 年目が窓の中で始まり(2020-03-01 以降)、b 年目が窓の中で始まる。"""
    ly = int(lic[:4])
    return ly + a - 1 >= 2020 and ly + b - 1 <= 2024


# ---- 読み込み(読むだけ) ----------------------------------------------------------------------------------

def load_rookies() -> tuple[dict, dict]:
    """jockey_code → {name, lic, birth, age, debut}。jockeys_now からは免許の日だけを使う。"""
    ch = sources.central_db("research", until=WINDOW[1])
    conn = p._ro(ch.path)
    q = ("SELECT n.jockey_code, n.licensed_on_now, j.birth_date, j.name FROM jockeys_now n "
         "LEFT JOIN jockeys_jv j ON j.jockey_code = n.jockey_code "
         "WHERE n.licensed_on_now BETWEEN ? AND ? AND substr(n.licensed_on_now, 6) = '03-01'")
    rows = conn.execute(q, (LIC_FROM, LIC_TO)).fetchall()
    conn.close()
    out, excluded = {}, []
    for code, lic, birth, name in rows:
        nm = (name or "").replace(" ", "").replace("　", "")
        if not birth:
            if lic < NEW_FROM:
                raise SystemExit(f"生年が無い騎手がいる({code} {nm} {lic})。年齢で選べない")
            age = None
        else:
            by, bm, bd = int(birth[:4]), int(birth[5:7]), int(birth[8:10])
            ly, lm, ld = int(lic[:4]), int(lic[5:7]), int(lic[8:10])
            age = ly - by - (1 if (lm, ld) < (bm, bd) else 0)
        if lic >= NEW_FROM or (age is not None and age < AGE_MAX):
            out[str(code)] = {"name": nm, "lic": lic, "birth": birth, "age": age, "debut": lic[:4]}
        else:
            excluded.append({"code": str(code), "name": nm, "lic": lic, "age": age})
    return out, {"db": ch.record(), "excluded": excluded}


def load_jockey_map() -> dict[tuple[str, int], str]:
    """(race_id, 馬番) → 騎手の番号(keiba_jv.db、窓の中の全部のレース)。"""
    ch = sources.central_db("research", until=WINDOW[1])
    conn = p._ro(ch.path)
    q = ("SELECT r.date, e.race_id, e.horse_number, e.jockey_id FROM entries e JOIN races r ON r.race_id = e.race_id "
         "WHERE r.date BETWEEN ? AND ?")
    out, dates = {}, set()
    for d, rid, num, jk in conn.execute(q, WINDOW).fetchall():
        dates.add(d)
        if num is not None and jk:
            out[(str(rid), int(num))] = str(jk)
    conn.close()
    check_window(dates)
    return out


def load_marks() -> tuple[dict, dict]:
    """(race_id, 馬番) → (騎手の番号, 印)。印は騎手名の先頭の ▲△☆★◇(無ければ "")。初騎乗は騎手 → (日付, race_id, 印)。"""
    marks, first, dates, n_db = {}, {}, set(), {}
    q = ("SELECT r.date, e.race_id, e.horse_number, e.jockey_id, e.jockey_name FROM entries e JOIN races r ON r.race_id = e.race_id "
         "WHERE r.date BETWEEN ? AND ?")
    for path, lo, hi in ((HIST_DB, WINDOW[0], HIST_TO), (NK_DB, NK_FROM, WINDOW[1])):
        conn = p._ro(path)
        rows = conn.execute(q, (lo, hi)).fetchall()
        conn.close()
        n_db[path.name] = len(rows)
        for d, rid, num, jk, name in rows:
            dates.add(d)
            if num is None or not jk:
                continue
            nm = (name or "").strip()
            mk = nm[:1] if nm[:1] in MARKS else ""
            marks[(str(rid), int(num))] = (str(jk), mk)
            key = (d, str(rid))
            if str(jk) not in first or key < first[str(jk)][:2]:
                first[str(jk)] = (d, str(rid), mk)
    check_window(dates)
    return marks, {"rows": n_db, "first": first}


# ---- 行 ---------------------------------------------------------------------------------------------

def _common(results: bool):
    races, meta, _last, ok, why, _ = p._common(results)
    check_window([r.date for r in races])
    attrs, cls = m.load_attrs(), c2.load_classes()
    rookies, rk_meta = load_rookies()
    jmap = load_jockey_map()
    marks, mk_meta = load_marks()
    targets, skip = [], Counter()
    for i, r in enumerate(ok):
        ax = m.axis_values(r, attrs, cls)
        if ax is None:
            skip["cls_other" if cls.get(r.rid, "other") == "other" else "axis_missing"] += 1
            continue
        targets.append((i, r, CLS5[ax["cls"]]))
    return {"races": races, "meta": meta, "why": why, "targets": targets, "skip": skip, "rookies": rookies,
            "rk_meta": rk_meta, "jmap": jmap, "marks": marks, "mk_meta": mk_meta}


def build_rows(ctx: dict, fixed: dict, results: bool) -> tuple[list[dict], int]:
    """評価の行(T−10 の単勝がある馬)。results=False は着順・払戻を入れない。"""
    rows, miss = [], 0
    rookies, jmap, marks = ctx["rookies"], ctx["jmap"], ctx["marks"]
    for i, r, cl in ctx["targets"]:
        mk = p.market_probs(r.t10, fixed)
        rk = p.ranks_of(r.t10)
        for n, (_q, _ew, e3) in mk.items():
            jk = jmap.get((r.rid, n))
            if jk is None:
                miss += 1
                continue
            info = rookies.get(jk)
            mrk = marks.get((r.rid, n))
            row = {"date": r.date, "year": r.date[:4], "race": i, "rid": r.rid, "num": n, "cls": cl, "ob": oband(r.t10[n]),
                   "pop": rk[n], "popg": p._group(rk[n], p.POP_GROUPS), "jk": jk, "rookie": info is not None,
                   "stage": career_year(r.date, info["lic"]) if info else None, "exp3": e3,
                   "mark": None if mrk is None or mrk[0] != jk else mrk[1]}
            if results:
                x = r.runners[n]
                f = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
                row["top3"] = f is not None and f <= 3
                row["place_ret"] = r.place_pay.get(n, 0) / 100.0 if r.has_pay else None
            rows.append(row)
    return rows, miss


def cell_sizes(rows: list[dict]) -> dict[str, list[int]]:
    """"年|クラス" → 単勝の帯ごとの行数(全騎手)。"""
    c = Counter((r["year"], r["cls"], r["ob"]) for r in rows)
    return {f"{y}|{cl}": [c[(y, cl, b)] for b in OBAND_NAMES]
            for y in sorted({r["year"] for r in rows}) for cl in CLASSES5}


def cell_groups(sizes: dict[str, list[int]]) -> dict[str, list[list[str]]]:
    return {k: [[OBAND_NAMES[i] for i in g] for g in merge_bands(v)] for k, v in sizes.items()}


def cell_key_fn(groups: dict[str, list[list[str]]]):
    look = {(k, b): f"{k}|{'+'.join(g)}" for k, gs in groups.items() for g in gs for b in g}
    return lambda r: look[(f"{r['year']}|{r['cls']}", r["ob"])]


def jockey_order(rows: list[dict]) -> dict[str, list[int]]:
    """騎手 → 行の番号(日付順。同じ日の中の順は prior_means で使わない)。"""
    by = defaultdict(list)
    for i, r in enumerate(rows):
        by[r["jk"]].append(i)
    for lst in by.values():
        lst.sort(key=lambda i: (rows[i]["date"], rows[i]["rid"]))
    return by


def prior_ok_rows(rows: list[dict], order: dict) -> np.ndarray:
    """前の評価の行(その日より前)が PRIOR_N 以上ある行。counts と run で同じ物を使う。"""
    ok = np.zeros(len(rows), dtype=bool)
    for lst in order.values():
        ds = [rows[i]["date"] for i in lst]
        for i, v in zip(lst, prior_means(ds, [0.0] * len(ds), PRIOR_N)):
            ok[i] = v is not None
    return ok


def stage_rides(ctx: dict) -> tuple[dict, dict]:
    """時期ごとの騎乗(平地の芝・ダート、取消・除外を除く、T−10 の単勝の有無は問わない)と騎手の数。"""
    rides, jks = Counter(), defaultdict(set)
    rookies, jmap = ctx["rookies"], ctx["jmap"]
    for r in ctx["races"]:
        for n, x in r.runners.items():
            if x["ab"] in p.NOT_STARTED:
                continue
            jk = jmap.get((r.rid, n))
            if jk in rookies:
                s = career_year(r.date, rookies[jk]["lic"])
                rides[s] += 1
                jks[s].add(jk)
    return ({s: rides[s] for s in sorted(rides)}, {s: len(jks[s]) for s in sorted(jks)})


def c_jockeys(rows: list[dict], rookies: dict, a: int, b: int, debut_rule: bool = True) -> list[str]:
    """a 年目と b 年目の両方に評価の行が MIN_PAIR 以上ある若手(debut_rule なら窓の中で両方の時期が始まる免許の年だけ)。"""
    c = Counter((r["jk"], r["stage"]) for r in rows if r["rookie"])
    return sorted(j for j, info in rookies.items()
                  if c[(j, a)] >= MIN_PAIR and c[(j, b)] >= MIN_PAIR and (not debut_rule or pair_debut_ok(info["lic"], a, b)))


def find_origin(rookies: dict) -> str:
    hit = [j for j, x in rookies.items() if x["name"] == ORIGIN]
    if len(hit) != 1:
        raise SystemExit(f"発端の騎手({ORIGIN})が若手の中に 1 人で見つからない({hit})")
    return hit[0]


# ---- counts(着順・払戻を読まない) ------------------------------------------------------------------

def _counts_body(ctx: dict, rows: list[dict], miss: int) -> dict:
    """結果を読まない数だけ(run でも同じ物を作り、counts と照らす)。合わない所があれば止まる。"""
    rookies, mk_meta = ctx["rookies"], ctx["mk_meta"]
    # 若手の人数と印の 36 人
    new = {j for j, x in rookies.items() if x["lic"] >= NEW_FROM}
    new_by_year = dict(sorted(Counter(rookies[j]["debut"] for j in new).items()))
    first = mk_meta["first"]
    marked_first = {j for j, (d, _rid, mk) in first.items() if d >= NEW_FROM and mk in FIRST_MARKS}
    names = lambda js: sorted(f"{j} {rookies.get(j, {}).get('name', '?')}" for j in js)  # noqa: E731
    stop = []
    if len(rookies) != EXPECT_ROOKIES:
        stop.append(f"若手の人数 {len(rookies)}(見込み {EXPECT_ROOKIES})")
    if new_by_year != EXPECT_NEW_BY_YEAR:
        stop.append(f"2020〜24 年デビューの年ごと {new_by_year}(見込み {EXPECT_NEW_BY_YEAR})")
    if marked_first != new:
        stop.append(f"初騎乗の印(▲・★)と免許の日の顔ぶれが違う: 印だけ {names(marked_first - new)} / 免許だけ {names(new - marked_first)}")
    sr, sj = stage_rides(ctx)
    obs = {s: (sr.get(s, 0), sj.get(s, 0)) for s in STAGES}
    if obs != EXPECT_STAGE:
        stop.append(f"時期ごとの騎乗と騎手の数 {obs}(見込み {EXPECT_STAGE})")
    if stop:
        raise SystemExit("counts が見込みと合わない(止まる): " + " | ".join(stop))
    # 評価の行
    by_year_races = Counter(r.date[:4] for _, r, _ in ctx["targets"])
    by_year_rows = Counter(r["year"] for r in rows)
    rk_rows = [r for r in rows if r["rookie"]]
    ev = Counter(r["stage"] for r in rk_rows)
    ev_jk = defaultdict(set)
    for r in rk_rows:
        ev_jk[r["stage"]].add(r["jk"])
    sizes = cell_sizes(rows)
    groups = cell_groups(sizes)
    n_small = sum(1 for v in sizes.values() for x in v if x < MIN_CELL)
    n_cells = sum(len(g) for g in groups.values())
    merged = {k: g for k, g in groups.items() if any(len(x) > 1 for x in g)}
    # 印の結び
    main_rk = [r for r in rk_rows if r["stage"] in MAIN_STAGES]
    linked = sum(1 for r in main_rk if r["mark"] is not None)
    link_all = sum(1 for r in rows if r["mark"] is not None)
    link_rate = round(linked / max(len(main_rk), 1), 5)
    mark_dist = {s: dict(Counter(r["mark"] if r["mark"] is not None else "結べない" for r in rk_rows if r["stage"] == s)
                         .most_common()) for s in MAIN_STAGES}
    # 主 B の対象の行
    order = jockey_order(rows)
    pok = prior_ok_rows(rows, order)
    b_idx = [i for i, r in enumerate(rows) if r["rookie"] and r["stage"] in MAIN_STAGES and pok[i]]
    b_by_stage = dict(sorted(Counter(rows[i]["stage"] for i in b_idx).items()))
    # 主 C の対象の騎手
    cj = c_jockeys(rows, rookies, *C_PAIR)
    cj_any = c_jockeys(rows, rookies, *C_PAIR, debut_rule=False)
    sub_pairs = {f"{a}->{b}": len(c_jockeys(rows, rookies, a, b)) for a, b in SUB_PAIRS}
    # 幅の見込み(下限、pt)
    e = np.array([r["exp3"] for r in rows], dtype=float)
    stage = np.array([r["stage"] if r["rookie"] else 0 for r in rows], dtype=np.int64)
    jk = np.array([r["jk"] for r in rows], dtype=object)
    hw = {f"A{s}": half_width(e[stage == s]) for s in STAGES}
    in_c = np.isin(jk, cj)
    a1, a3 = half_width(e[(stage == C_PAIR[0]) & in_c]), half_width(e[(stage == C_PAIR[1]) & in_c])
    hw["C"] = None if a1 is None or a3 is None else round(math.sqrt(a1 ** 2 + a3 ** 2), 3)
    eb = e[b_idx]
    mb = B_SHARE * len(eb)
    hw["B"] = None if mb == 0 else round(float(math.sqrt(2) * Z95 * math.sqrt(float((eb * (1 - eb)).mean()) / mb) * 100.0), 3)
    origin = find_origin(rookies)
    return {**ctx["meta"], "reasons": dict(ctx["why"]), "skip": dict(ctx["skip"]), "rows_without_jockey": miss,
            "rookies": {"n": len(rookies), "new_2020_24": len(new), "new_by_year": new_by_year,
                        "list": [{"code": j, **x} for j, x in sorted(rookies.items(), key=lambda kv: (kv[1]["lic"], kv[0]))],
                        "excluded": ctx["rk_meta"]["excluded"], "origin_code": origin},
            "first_mark_match": {"marked_first": len(marked_first), "same_as_license": True},
            "mark_db_rows": mk_meta["rows"],
            "stage_rides": {str(s): sr.get(s, 0) for s in STAGES}, "stage_jockeys": {str(s): sj.get(s, 0) for s in STAGES},
            "target_races": len(ctx["targets"]), "by_year_races": dict(sorted(by_year_races.items())),
            "eval_rows": len(rows), "by_year_rows": dict(sorted(by_year_rows.items())),
            "eval_rows_by_stage": {str(s): ev.get(s, 0) for s in STAGES},
            "eval_jockeys_by_stage": {str(s): len(ev_jk.get(s, ())) for s in STAGES},
            "rides_not_in_eval_by_stage": {str(s): sr.get(s, 0) - ev.get(s, 0) for s in STAGES},
            "cell_sizes": sizes, "cell_groups": groups, "merge_rule": MERGE_RULE, "min_cell": MIN_CELL,
            "n_cells": n_cells, "n_small_bands": n_small, "merged": merged,
            "mark_link": {"rookie_rows_1_5": len(main_rk), "linked": linked, "rate": link_rate, "ok": link_rate >= LINK_MIN,
                          "all_rows_rate": round(link_all / max(len(rows), 1), 5)},
            "mark_by_stage": {str(s): v for s, v in mark_dist.items()},
            "B_rows": len(b_idx), "B_rows_by_stage": {str(s): v for s, v in b_by_stage.items()},
            "C_jockeys": len(cj), "C_jockeys_list": [f"{j} {rookies[j]['name']}" for j in cj],
            "C_jockeys_without_debut_rule": len(cj_any), "sub_pair_jockeys": sub_pairs,
            "half_width_lower_pt": hw}


COUNT_KEYS = ("target_races", "eval_rows", "rows_without_jockey", "stage_rides", "eval_rows_by_stage", "cell_sizes", "cell_groups",
              "mark_link", "B_rows", "C_jockeys", "C_jockeys_list")


def run_counts() -> dict:
    guard = w.guard_resources()
    t0 = datetime.now(p.JST)
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    ctx = _common(results=False)
    rows, miss = build_rows(ctx, fixed, results=False)
    body = _counts_body(ctx, rows, miss)
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(WINDOW),
            "guard": guard, **body, "memory": w.peak_mb(), "elapsed_s": round((datetime.now(p.JST) - t0).total_seconds())}


# ---- 集計(run) -------------------------------------------------------------------------------------

class Table:
    """評価の行の全部(全騎手)から、ずれ・複勝の差を作る。区間は騎手を単位にしたブートストラップ。"""

    def __init__(self, rows: list[dict], groups: dict, rookies: dict, origin: str):
        self.n, self.rookies, self.origin = len(rows), rookies, origin
        obj = lambda k: np.array([r[k] for r in rows], dtype=object)  # noqa: E731
        self.jk, self.year, self.popg, self.date = obj("jk"), obj("year"), obj("popg"), obj("date")
        self.jnames, self.jcode = np.unique(self.jk.astype(str), return_inverse=True)
        self.rookie = np.array([r["rookie"] for r in rows], dtype=bool)
        self.stage = np.array([r["stage"] if r["rookie"] else 0 for r in rows], dtype=np.int64)
        self.pop = np.array([r["pop"] for r in rows], dtype=float)
        self.top3 = np.array([float(r["top3"]) for r in rows], dtype=float)
        self.pay = np.array([r["place_ret"] is not None for r in rows], dtype=bool)
        self.place = np.array([r["place_ret"] or 0.0 for r in rows], dtype=float)
        self.mark = obj("mark")
        self.month = np.array([int(r["date"][5:7]) for r in rows], dtype=np.int64)
        self.odd_day = np.array([int(r["date"][8:10]) % 2 == 1 for r in rows], dtype=bool)
        self.new = np.array([r["rookie"] and rookies[r["jk"]]["lic"] >= NEW_FROM for r in rows], dtype=bool)
        key = cell_key_fn(groups)
        cell = np.array([key(r) for r in rows], dtype=object)
        dev = self.top3 - np.array([r["exp3"] for r in rows], dtype=float)
        self.adj, self.adjp, self.adj_nr, self.adjp_nr = (np.zeros(self.n) for _ in range(4))
        for c in set(cell.tolist()):
            mc = cell == c
            mp = mc & self.pay
            self.adj[mc] = dev[mc] - dev[mc].mean()
            if mp.any():
                self.adjp[mp] = self.place[mp] - self.place[mp].mean()
            mn, mnp = mc & ~self.rookie, mc & ~self.rookie & self.pay
            if mn.any():
                self.adj_nr[mc] = dev[mc] - dev[mn].mean()
            if mnp.any():
                self.adjp_nr[mp] = self.place[mp] - self.place[mnp].mean()
        self.ones = np.ones(self.n)
        self.half = [(self.year >= lo) & (self.year <= hi) for _, lo, hi in HALVES]
        self.main = self.rookie & np.isin(self.stage, MAIN_STAGES)
        # 主 B の材料(その日より前の直近 k 行のずれの平均、pt)
        order = jockey_order(rows)
        self.prior = {k: np.full(self.n, np.nan) for k in (PRIOR_N, *PRIOR_ALT)}
        self.mom = np.full(self.n, np.nan)
        for lst in order.values():
            ds, vs = [rows[i]["date"] for i in lst], self.adj[lst].tolist()
            for k, arr in self.prior.items():
                for i, v in zip(lst, prior_means(ds, vs, k)):
                    if v is not None:
                        arr[i] = v * 100.0
            for i, v in zip(lst, prior_momentum(ds, vs, PRIOR_N, MOM_BASE)):
                if v is not None:
                    self.mom[i] = v * 100.0

    # -- 部品
    def _boot(self, mask: np.ndarray) -> tuple[p.Boot2, np.ndarray]:
        """mask の行にいる騎手だけを単位にする(2,000 回・seed 0)。"""
        present = np.unique(self.jcode[mask])
        b = p.Boot2([int(x) for x in present])
        lut = np.zeros(len(self.jnames), dtype=np.int64)
        lut[present] = np.arange(len(present))
        return b, lut[self.jcode]

    def _pt(self, mask, v) -> float | None:
        k = int(mask.sum())
        return None if k == 0 else round(float(v[mask].sum() / k) * 100.0, 4)

    def _ratio(self, mask, v) -> dict | None:
        if not mask.any():
            return None
        b, idx = self._boot(mask)
        r = b.ratio(idx, mask, v, self.ones, 100.0)
        return None if r is None else {**r, "halves": [self._pt(mask & hm, v) for hm in self.half]}

    def _diff(self, ma, mb, v) -> dict | None:
        if not ma.any() or not mb.any():
            return None
        b, idx = self._boot(ma | mb)
        r = b.diff(idx, ma, mb, v, self.ones, 100.0)
        if r is None:
            return None
        hv = []
        for hm in self.half:
            x, y = self._pt(ma & hm, v), self._pt(mb & hm, v)
            hv.append(None if x is None or y is None else round(x - y, 4))
        return {**r, "halves": hv}

    def summary(self, mask, nr: bool = False, ci: bool = True) -> dict:
        k = int(mask.sum())
        if k == 0:
            return {"n": 0}
        adj, adjp = (self.adj_nr, self.adjp_nr) if nr else (self.adj, self.adjp)
        mp = mask & self.pay
        cnt = Counter(self.jk[mask].tolist())
        top3_share = sum(c for _, c in cnt.most_common(3)) / k
        pl = self.place[mp]
        out = {"n": k, "n_jk": len(cnt), "mean_pop": round(float(self.pop[mask].mean()), 2),
               "top3_rate": round(float(self.top3[mask].mean()) * 100.0, 2), "top3_jk_share": round(top3_share * 100.0, 1),
               "n_pay": int(mp.sum()), "place_roi": None if not mp.any() else round(float(pl.mean()) * 100.0, 2),
               "place_hits": int((pl > 0).sum())}
        if ci:
            out["zure"], out["place_diff"] = self._ratio(mask, adj), self._ratio(mp, adjp)
        else:
            out["zure"] = {"v": self._pt(mask, adj)}
            out["place_diff"] = {"v": self._pt(mp, adjp) if mp.any() else None}
        return out

    # -- 主
    def main_a(self) -> dict:
        out = {}
        for s in STAGES:
            ms = self.rookie & (self.stage == s)
            row = self.summary(ms)
            if row["n"]:
                top = Counter(self.jk[ms].tolist()).most_common(1)[0][0]
                ex_top, ex_or = self._pt(ms & (self.jk != top), self.adj), self._pt(ms & (self.jk != self.origin), self.adj)
                row.update({"top_jockey": f"{top} {self.rookies[top]['name']}", "ex_top": ex_top, "ex_origin": ex_or,
                            "read": read_a(row["zure"], ex_top, ex_or) if s in MAIN_STAGES else "参考(読まない)"})
            out[str(s)] = row
        return out

    def _b_masks(self, arr: np.ndarray, base: np.ndarray):
        ok = base & ~np.isnan(arr)
        return ok, ok & (arr >= B_BORDER), ok & (arr <= -B_BORDER)

    def main_b(self) -> dict:
        ok, hot, cold = self._b_masks(self.prior[PRIOR_N], self.main)
        d = self._diff(hot, cold, self.adj)
        return {"n": int(ok.sum()), "n_hot": int(hot.sum()), "n_cold": int(cold.sum()), "diff": d,
                "read": read_main(d, LABELS_B), "groups": self._b_groups(ok, hot, cold)}

    def _b_groups(self, ok, hot, cold) -> dict:
        return {"来ている": self.summary(hot), "ふつう": self.summary(ok & ~hot & ~cold), "来ていない": self.summary(cold)}

    def main_c(self, cj: list[str]) -> dict:
        in_c = np.isin(self.jk, cj)
        m1, m3 = self.rookie & in_c & (self.stage == C_PAIR[0]), self.rookie & in_c & (self.stage == C_PAIR[1])
        d = self._diff(m3, m1, self.adj)
        return {"jockeys": len(cj), "n1": int(m1.sum()), "n3": int(m3.sum()), "diff": d, "read": read_main(d, LABELS_C, need_halves=False),
                "stage1": self.summary(m1), "stage3": self.summary(m3)}

    # -- 副
    def sub(self, rows_jk: dict) -> dict:
        out = {}
        out["half_year"] = {f"{s} 年目 {h}": self.summary(self.rookie & (self.stage == s) & (np.isin(self.month, (3, 4, 5, 6, 7, 8)) == (h == "前")))
                            for s in MAIN_STAGES for h in ("前", "後")}
        pairs = {}
        for a, b in SUB_PAIRS:
            js = c_jockeys(rows_jk["rows"], self.rookies, a, b)
            in_j = np.isin(self.jk, js)
            ma, mb = self.rookie & in_j & (self.stage == a), self.rookie & in_j & (self.stage == b)
            pairs[f"{a}->{b}"] = {"jockeys": len(js), "diff": self._diff(mb, ma, self.adj)}
        out["pairs"] = pairs
        out["pop"] = {f"{s} 年目 × {g}": self.summary(self.rookie & (self.stage == s) & (self.popg == g)) for s in MAIN_STAGES for g in POPS}
        if rows_jk["mark_ok"]:
            out["mark"] = {f"{s} 年目 × {'印あり' if k else '印なし'}": self.summary(
                self.rookie & (self.stage == s) & np.array([(x not in (None, "")) == k if x is not None else False for x in self.mark]))
                for s in MAIN_STAGES for k in (True, False)}
        else:
            out["mark"] = None
        out["new36"] = {f"{s} 年目": self.summary(self.new & (self.stage == s)) for s in MAIN_STAGES}
        out["vs_non_rookie"] = {f"{s} 年目": self.summary(self.rookie & (self.stage == s), nr=True) for s in MAIN_STAGES}
        jt = []
        for j in sorted(set(self.jk[self.rookie].tolist())):
            for s in STAGES:
                mm = self.rookie & (self.jk == j) & (self.stage == s)
                if int(mm.sum()) >= MIN_JK_CELL:
                    sm = self.summary(mm, ci=False)
                    jt.append({"jockey": f"{j} {self.rookies[j]['name']}", "stage": s, "n": sm["n"], "zure": sm["zure"]["v"],
                               "place_diff": sm["place_diff"]["v"], "top3_rate": sm["top3_rate"], "mean_pop": sm["mean_pop"]})
        out["by_jockey"] = jt
        out["B"] = self.sub_b()
        return out

    def sub_b(self) -> dict:
        out = {}
        for k in PRIOR_ALT:
            ok, hot, cold = self._b_masks(self.prior[k], self.main)
            out[f"直近 {k}"] = {"n": int(ok.sum()), "diff": self._diff(hot, cold, self.adj), "groups": self._b_groups(ok, hot, cold)}
        ok, hot, cold = self._b_masks(self.mom, self.main)
        out["勢い(直近 100 − その前の通算)"] = {"n": int(ok.sum()), "diff": self._diff(hot, cold, self.adj), "groups": self._b_groups(ok, hot, cold)}
        ok, hot, cold = self._b_masks(self.prior[PRIOR_N], ~self.rookie)
        out["若手以外"] = {"n": int(ok.sum()), "diff": self._diff(hot, cold, self.adj), "groups": self._b_groups(ok, hot, cold)}
        ok, hot, cold = self._b_masks(self.prior[PRIOR_N], self.main)
        out["人気帯"] = {g: self._diff(hot & (self.popg == g), cold & (self.popg == g), self.adj) for g in POPS}
        out["place_diff"] = {"来ている − 来ていない": self._diff(hot & self.pay, cold & self.pay, self.adjp)}
        out["spread"] = self.spread()
        return out

    def spread(self) -> dict:
        """若手の騎手ごとのずれの散らばり(1〜5 年目、MIN_SPREAD 行以上): 騎手の平均の分散 − 誤差の分散。奇数日・偶数日の相関。"""
        means, errs, odd, even = [], [], [], []
        for j in sorted(set(self.jk[self.main].tolist())):
            mm = self.main & (self.jk == j)
            k = int(mm.sum())
            if k < MIN_SPREAD:
                continue
            v = self.adj[mm]
            means.append(float(v.mean()))
            errs.append(float(v.var(ddof=1)) / k)
            o, e = self.adj[mm & self.odd_day], self.adj[mm & ~self.odd_day]
            if len(o) and len(e):
                odd.append(float(o.mean()))
                even.append(float(e.mean()))
        if len(means) < 3:
            return {"jockeys": len(means)}
        var_b = float(np.var(means, ddof=1)) - float(np.mean(errs))
        corr = float(np.corrcoef(odd, even)[0, 1]) if len(odd) >= 3 else None
        return {"jockeys": len(means), "var_between_pt2": round(var_b * 1e4, 3),
                "sd_between_pt": None if var_b <= 0 else round(math.sqrt(var_b) * 100.0, 3),
                "odd_even_corr": None if corr is None else round(corr, 3)}

    def report(self, cj: list[str], rows_jk: dict) -> dict:
        return {"A": self.main_a(), "B": self.main_b(), "C": self.main_c(cj), "sub": self.sub(rows_jk)}


def run_explore() -> dict:
    guard = w.guard_resources()
    t0 = datetime.now(p.JST)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None:
        raise SystemExit("counts.json が無い(先に counts)")
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    ctx = _common(results=True)
    rows, miss = build_rows(ctx, fixed, results=True)
    body = _counts_body(ctx, rows, miss)
    bad = [k for k in COUNT_KEYS if prev.get(k) != json.loads(json.dumps(body[k], ensure_ascii=False))]
    if bad:
        raise SystemExit(f"counts と合わない({bad})。先に counts を取り直す")
    rookies = ctx["rookies"]
    cj = c_jockeys(rows, rookies, *C_PAIR)
    tb = Table(rows, prev["cell_groups"], rookies, prev["rookies"]["origin_code"])
    rep = tb.report(cj, {"rows": rows, "mark_ok": prev["mark_link"]["ok"]})
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(WINDOW),
            "guard": guard, "market_fixed": fixed, **body, "no_payout_rows": int((~tb.pay).sum()), "report": rep,
            "memory": w.peak_mb(), "elapsed_s": round((datetime.now(p.JST) - t0).total_seconds())}


# ---- 1 枚の表(HTML、スマホの幅) -------------------------------------------------------------------

def _hv(d) -> str:
    return "—" if not d or d.get("halves") is None else " / ".join("—" if x is None else f"{x:+.1f}" for x in d["halves"])


def _num(x, fmt="{:+.1f}") -> str:
    return "—" if x is None else fmt.format(x)


def _row_cells(s: dict, td) -> str:
    if not s or not s.get("n"):
        return "<td>0</td><td>—</td><td>—</td><td>—</td><td>—</td><td>—</td>"
    return (f"<td>{s['n']:,}<br><small>{s['n_jk']} 人</small></td>{td(s.get('zure'), th=MAIN_TH)}<td>{_hv(s.get('zure'))}</td>"
            f"{td(s.get('place_diff'))}<td>{_num(s.get('place_roi'), '{:.1f}')}<br><small>的中 {s.get('place_hits', 0):,}</small></td>"
            f"<td>{s['mean_pop']:.1f} / {s['top3_rate']:.1f}%</td>")


HEAD = ("<tr><th>行</th><th>騎乗</th><th>ずれ pt</th><th>前半 / 後半</th><th>複勝の差 pt</th><th>複勝 %</th>"
        "<th>平均人気 / 3着内率</th></tr>")


def build_html(res: dict) -> str:
    rep, e, td = res["report"], _html.escape, h36._td
    A, B, C, S = rep["A"], rep["B"], rep["C"], rep["sub"]
    o = [f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>phase298 若手騎手の時期ごとの表</title><style>{h36.CSS}</style></head><body>",
         "<h1 style='font-size:17px'>若手騎手の時期ごとの表と直近の勢い(中央 2020〜24、記述)</h1>",
         f"<p>ずれ = 3着内 − 発走 10 分前の市場の見込み − 同じ年 × クラス × 単勝の帯の全騎手の平均(pt)。[ ] は騎手を単位にした 95% 区間。"
         f"評価の行 {res.get('eval_rows', 0):,}。作成 {e(str(res.get('made_at', '')))}(commit {e(str(res.get('head', '')))})。"
         "札にも買い方にもしない。</p>",
         "<h2>主 A: 年目ごとの表(1〜5 年目、6・7 年目は参考)</h2><div class='wrap'><table>"
         + HEAD.replace("</tr>", "<th>上位 3 人</th><th>1 人を除く<br>多い / 発端</th><th>読み</th></tr>")]
    for s, row in A.items():
        if not row.get("n"):
            continue
        o.append(f"<tr><td>{s} 年目</td>{_row_cells(row, td)}<td>{row['top3_jk_share']:.0f}%</td>"
                 f"<td>{_num(row.get('ex_top'))} / {_num(row.get('ex_origin'))}</td><td>{e(row.get('read', ''))}</td></tr>")
    o.append("</table></div>")
    o.append("<h2>主 B: 直近 100 騎乗で人気以上に来ている若手は続くか(1〜5 年目)</h2>"
             f"<p>来ている − 来ていない: {_num((B.get('diff') or {}).get('v'))} pt "
             f"[{', '.join(_num(x) for x in ((B.get('diff') or {}).get('ci95') or [None, None]))}]、前半 / 後半 {_hv(B.get('diff'))}。"
             f"読み: <b>{e(B['read'])}</b></p><div class='wrap'><table>{HEAD}")
    for g, s in B["groups"].items():
        o.append(f"<tr><td>{e(g)}</td>{_row_cells(s, td)}</tr>")
    o.append("</table></div>")
    cd = C.get("diff") or {}
    o.append(f"<h2>主 C: 同じ騎手の 1 年目 → 3 年目({C['jockeys']} 人)</h2>"
             f"<p>3 年目 − 1 年目: {_num(cd.get('v'))} pt [{', '.join(_num(x) for x in (cd.get('ci95') or [None, None]))}]。"
             f"読み: <b>{e(C['read'])}</b></p><div class='wrap'><table>{HEAD}"
             f"<tr><td>1 年目</td>{_row_cells(C['stage1'], td)}</tr><tr><td>3 年目</td>{_row_cells(C['stage3'], td)}</tr></table></div>")
    o.append("<h2>副(読みの規則なし)</h2>")
    for key, title in (("half_year", "半年ごと(前 = 3〜8 月、後 = 9〜2 月)"), ("pop", "人気帯"), ("mark", "減量の印"),
                       ("new36", "2020〜24 年デビューの 36 人だけ"), ("vs_non_rookie", "若手を抜いた相手との差")):
        tbl = S.get(key)
        o.append(f"<h3>{e(title)}</h3>")
        if not tbl:
            o.append("<p>出さない(結びの率が 99% 未満)。</p>")
            continue
        o.append(f"<div class='wrap'><table>{HEAD}")
        for k, s in tbl.items():
            o.append(f"<tr><td>{e(k)}</td>{_row_cells(s, td)}</tr>")
        o.append("</table></div>")
    o.append("<h3>同じ騎手で比べた年目</h3><div class='wrap'><table><tr><th>年目</th><th>騎手</th><th>差 pt</th><th>前半 / 後半</th></tr>")
    for k, x in S["pairs"].items():
        o.append(f"<tr><td>{e(k)}</td><td>{x['jockeys']}</td>{td(x.get('diff'))}<td>{_hv(x.get('diff'))}</td></tr>")
    o.append("</table></div><h3>主 B の周り</h3><div class='wrap'><table><tr><th>版</th><th>行</th><th>来ている − 来ていない pt</th>"
             "<th>前半 / 後半</th></tr>")
    for k, x in S["B"].items():
        if isinstance(x, dict) and "diff" in x:
            o.append(f"<tr><td>{e(k)}</td><td>{x['n']:,}</td>{td(x.get('diff'))}<td>{_hv(x.get('diff'))}</td></tr>")
    for g, d in S["B"]["人気帯"].items():
        o.append(f"<tr><td>人気帯 {e(g)}</td><td>—</td>{td(d)}<td>{_hv(d)}</td></tr>")
    pdf = S["B"]["place_diff"]["来ている − 来ていない"]
    o.append(f"<tr><td>複勝の差</td><td>—</td>{td(pdf)}<td>{_hv(pdf)}</td></tr></table></div>")
    sp = S["B"]["spread"]
    o.append(f"<p>若手の騎手ごとの散らばり({sp.get('jockeys')} 人、{MIN_SPREAD} 騎乗以上): 標準偏差 {_num(sp.get('sd_between_pt'), '{:.2f}')} pt、"
             f"奇数日と偶数日の相関 {_num(sp.get('odd_even_corr'), '{:.2f}')}。</p>")
    o.append(f"<h3>騎手ごと({MIN_JK_CELL} 騎乗以上の年目、区間なし)</h3><div class='wrap'><table><tr><th>騎手</th><th>年目</th><th>騎乗</th>"
             "<th>ずれ pt</th><th>複勝の差 pt</th><th>平均人気 / 3着内率</th></tr>")
    for x in S["by_jockey"]:
        o.append(f"<tr><td>{e(x['jockey'])}</td><td>{x['stage']}</td><td>{x['n']:,}</td><td>{_num(x['zure'])}</td>"
                 f"<td>{_num(x['place_diff'])}</td><td>{x['mean_pop']:.1f} / {x['top3_rate']:.1f}%</td></tr>")
    o.append("</table></div></body></html>")
    return "\n".join(o)


# ---- git と入口 ------------------------------------------------------------------------------------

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
        print(json.dumps({k: res[k] for k in ("eval_rows", "eval_rows_by_stage", "stage_rides", "mark_link", "B_rows", "C_jockeys",
                                              "half_width_lower_pt", "memory", "elapsed_s")}, ensure_ascii=False))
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
        rep = res["report"]
        print(json.dumps({"A": {s: (x.get("zure") or {}).get("v") for s, x in rep["A"].items()}, "A_read": {s: x.get("read") for s, x in rep["A"].items()},
                          "B": rep["B"]["read"], "C": rep["C"]["read"], "memory": res["memory"]}, ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
