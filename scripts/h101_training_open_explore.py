"""phase138(H101、Stage 1 探索): OP 以上の出走馬の調教時計の区分ごとの超過3着内。

設計: reports/phase138_training_open_explore_design.md

    python scripts/h101_training_open_explore.py --counts          # 区分の起点と頭数(成績を見ない)
    python scripts/h101_training_open_explore.py --stage-a         # 2021〜2023 の区分ごとの量
    python scripts/h101_training_open_explore.py --stage-b [--add KEY ...]   # 選んだ区分 × 層 1 つ(記述)
    python scripts/h101_training_open_explore.py --stage-c         # c_conditions.json の条件で 2024 を 1 回

2025 以降は読まない(問い合わせの上限 2024-12-31)。段 A・B は 2023-12-31 まで。
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date as _date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import h009_escape_pressure as hp  # noqa: E402
import h011_class_change as h11  # noqa: E402
import h014_training_explore as he  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase138_logs"
GRADED_DB = ROOT / "keiba_graded.db"
LAST = "2024-12-31"
AB_END = "2023-12-31"
AB_YEARS = ("2021", "2022", "2023")
C_YEAR = "2024"
TRAIN_FROM = "2020-11-01"      # 2021-01 のレースの D−90(馬のトレセン)まで
N_BOOT = 2_000
SEC_STEP = {"f4": 2.0, "lap1": 0.5}
Z_EDGES = (-2.0, -1.0, 0.0, 1.0)
B_MIN_N, B_MIN_EX = 150, 0.03
B_AUTO, B_USER, C_MAX = 3, 2, 5
CENTER_NAME = {0: "美浦", 1: "栗東"}


# ---- 調教 ---------------------------------------------------------------------------
def load_training(db: Path = he.TRAIN_DB, last: str = LAST) -> tuple[dict, dict]:
    """馬ごとの [(日付, 時刻, 種類, トレセン, コース, f4, lap1, lap2_1, z_f4)](日付・時刻の順)と、トレセンごとのウッドの主のコース。

    z_f4 は日・トレセン(ウッドはコース・周りも)の中の中央値と MAD(phase49 と同じ)。主のコースは 2021〜2023 の行数で決める(成績を見ない)。"""
    if last > LAST:
        raise RuntimeError("2024-12-31 より後は読まない")
    c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    groups = defaultdict(list)
    for d, ce, t, h, f4, l1, l21 in c.execute(
            "SELECT date, center, time, horse_id, f4, lap1, lap2_1 FROM training_slope WHERE date BETWEEN ? AND ?", (TRAIN_FROM, last)):
        groups[("S", d, ce, None)].append((t, h, f4, l1, l21))
    course_n = Counter()
    for d, ce, co, di, t, h, f4, l1, l21 in c.execute(
            "SELECT date, center, course, direction, time, horse_id, f4, lap1, lap2_1 FROM training_wood WHERE date BETWEEN ? AND ?",
            (TRAIN_FROM, last)):
        groups[("W", d, ce, f"{co}-{di}")].append((t, h, f4, l1, l21))
        if "2021-01-01" <= d <= AB_END and f4 is not None:
            course_n[(ce, f"{co}-{di}")] += 1
    c.close()
    by_horse: dict = defaultdict(list)
    for (kind, d, ce, co), rows in groups.items():
        z = he.robust_z([r[2] for r in rows])
        for (t, h, f4, l1, l21), zz in zip(rows, z):
            by_horse[h].append((d, t, kind, ce, co, f4, l1, l21, zz))
    for h in by_horse:
        by_horse[h].sort(key=lambda r: (r[0], r[1]))
    main_course = {}
    for ce in (0, 1):
        cand = [(n, co) for (c2, co), n in course_n.items() if c2 == ce]
        if cand:
            main_course[ce] = max(cand)[1]
    return dict(by_horse), main_course


def window(recs: list, d0: _date, d1: _date) -> list:
    return [r for r in recs if he.iso(d0) <= r[0] <= he.iso(d1)]


def horse_center(recs: list, D: _date) -> int | None:
    w = window(recs, D - timedelta(days=90), D - timedelta(days=1))
    if not w:
        return None
    cnt = Counter(r[3] for r in w)
    return sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def fastest(recs: list) -> tuple | None:
    s = [r for r in recs if r[5] is not None]
    return min(s, key=lambda r: (r[5], r[0], r[1])) if s else None


def features(recs: list, D: _date, main_course: dict) -> dict:
    """1 頭・1 レースの特徴(設計 2 章)。D は含めない。"""
    ce = horse_center(recs, D)
    d1, d7, d8, d14 = (D - timedelta(days=k) for k in (1, 7, 8, 14))
    wk1, wk2 = window(recs, d7, d1), window(recs, d14, d8)
    f: dict = {"center": ce}
    s_ok, w_ok = he.slope_ok(ce, d14, d1), he.wood_ok(ce, d14)
    s1 = [r for r in wk1 if r[2] == "S"]
    w1 = [r for r in wk1 if r[2] == "W"]
    if s_ok:
        b = fastest(s1)
        f.update(S_f4=b and b[5], S_lap1=b and b[6], S_acc=None if b is None or b[6] is None or b[7] is None else int(b[6] < b[7]),
                 S_z=b and b[8])
    if w_ok and ce is not None and ce in main_course:
        main = [r for r in w1 if r[3] == ce and r[4] == main_course[ce]]
        f["W_other_only"] = int(bool(w1) and not main)
        b = fastest(main)
        f.update(W_f4=b and b[5], W_lap1=b and b[6], W_acc=None if b is None or b[6] is None or b[7] is None else int(b[6] < b[7]),
                 W_z=b and b[8])
    if s_ok and w_ok:
        timed = [r for r in wk1 if r[5] is not None]
        f["n_wk1"] = min(len(timed), 3)
        f["wk2"] = int(any(r[5] is not None for r in wk2))
        hs, hw = any(r[2] == "S" and r[5] is not None for r in wk1), any(r[2] == "W" and r[5] is not None for r in wk1)
        f["kind"] = "両方" if hs and hw else "坂路だけ" if hs else "ウッドだけ" if hw else "記録なし"
    return f


# ---- 行 -----------------------------------------------------------------------------
def fingerprint(db: Path = he.TRAIN_DB) -> dict:
    """調教の入力の指紋(レビュー 2): 2020-11〜2024 の年 × トレセン × 種類の行数と、行の sha256。段 A・C の前に counts と照合する。"""
    c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    out, h = {}, hashlib.sha256()
    for kind, sql in (("S", "SELECT date, center, time, horse_id, f4, lap1, lap2_1 FROM training_slope"),
                      ("W", "SELECT date, center, course, direction, time, horse_id, f4, lap1, lap2_1 FROM training_wood")):
        cnt = Counter()
        for r in c.execute(sql + " WHERE date BETWEEN ? AND ? ORDER BY date, center, time, horse_id", (TRAIN_FROM, LAST)):
            cnt[f"{kind}_{r[0][:4]}_{r[1]}"] += 1
            h.update(repr(r).encode())
        out.update(cnt)
    c.close()
    return {"rows": dict(sorted(out.items())), "sha256": h.hexdigest()}


def check_fingerprint() -> None:
    saved = _read("counts.json")["fingerprint"]
    now = fingerprint()
    if now != saved:
        raise RuntimeError("調教の入力が counts の時点と違います(行数かハッシュ)")


def rows_of(end: str, main_course: dict | None = None) -> list[dict]:
    """main_course を渡すと、主のコースを作り直さずにその値を使う(段 C は counts の値。レビュー 3)。"""
    import h010_jockey_condition as hj
    from fade_check import materialize
    if end > LAST:
        raise RuntimeError("2024-12-31 より後は読まない")
    races, _k, _r = hj.build(end)
    races = [r for r in races if "2021-01-01" <= r.date <= end]
    conn = materialize(end=end)
    meta = {rid: (c, n) for rid, c, n in conn.execute("SELECT race_id, conditions, race_name FROM races")}
    grades = load_grades()
    ent = {(rid, h): (o, sa) for rid, h, o, sa in conn.execute("SELECT race_id, horse_id, win_odds, sex_age FROM entries")}
    prev: dict = defaultdict(list)
    for rid, h, d in conn.execute("SELECT e.race_id, e.horse_id, r.date FROM entries e JOIN races r USING(race_id)"):
        prev[h].append(d)
    for h in prev:
        prev[h].sort()
    tr, mc = load_training(last=end)
    main_course = mc if main_course is None else main_course
    rows = []
    for r in races:
        cond, name = meta.get(r.race_id, (None, None))
        if h11.class_rank(cond, name) != h11.OPEN:
            continue
        D = he.day(r.date)
        pop = np.argsort(np.argsort([-q for q in r.qwin])) + 1
        for i, hid in enumerate(r.keys):
            odds, sa = ent.get((r.race_id, hid), (None, None))
            before = [d for d in prev.get(hid, []) if d < r.date]
            gap = (D - he.day(before[-1])).days if before else None
            rows.append({"race_id": r.race_id, "date": r.date, "year": r.date[:4], "horse_id": hid,
                         "exp3": float(r.exp3[i]), "top3": float(r.top3[i]), "win": float(r.finish[i] == 1),
                         "odds": None if odds is None else float(odds), "surface": r.surface, "distance": r.distance,
                         "grade": grades.get(r.race_id, "OP・L"), "age": age_of(sa), "gap": gap, "pop": int(pop[i]),
                         **features(tr.get(hid, []), D, main_course)})
    return rows, main_course


def load_grades(db: Path = GRADED_DB) -> dict:
    """重賞 DB の race_id → 格(G1・G2・G3)。レースの DB の grade の列は空なので、ここに無いオープンは「OP・L」とする。"""
    c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    out = {rid: h11.norm(g).replace("III", "3").replace("II", "2").replace("I", "1")
           for rid, g in c.execute("SELECT race_id, grade FROM graded_races WHERE date <= ?", (LAST,))}
    c.close()
    return out


def age_of(sa: str | None) -> str:
    digits = "".join(ch for ch in (sa or "") if ch.isdigit())
    if not digits:
        return "不明"
    return "2・3歳" if int(digits) <= 3 else "4歳以上"


# ---- 区分 ---------------------------------------------------------------------------
METRICS = (("S", "f4"), ("S", "lap1"), ("W", "f4"), ("W", "lap1"))


def edges_from(rows: list[dict]) -> dict:
    """トレセン × 種類 × 量の起点と境目(5 パーセンタイルの切り捨てから刻み、95 パーセンタイルを含む区分まで)。成績を使わない。"""
    out = {}
    for kind, m in METRICS:
        step = SEC_STEP[m]
        for ce in (0, 1):
            v = np.array([rw[f"{kind}_{m}"] for rw in rows if rw["year"] in AB_YEARS and rw["center"] == ce
                          and rw.get(f"{kind}_{m}") is not None], dtype=float)
            if len(v) < 50:
                continue
            p5, p95 = np.quantile(v, 0.05), np.quantile(v, 0.95)
            start = math.floor(p5 / step) * step
            e = [start]
            while e[-1] <= p95:
                e.append(round(e[-1] + step, 1))
            out[f"{kind}_{m}_{ce}"] = e
    return out


def bin_label(x: float, e: list[float]) -> str:
    if x < e[0]:
        return f"<{e[0]:g}"
    for a, b in zip(e, e[1:]):
        if a <= x < b:
            return f"{a:g}-{b:g}"
    return f">={e[-1]:g}" if x >= e[-1] else f"{e[-2]:g}-{e[-1]:g}"


def z_label(z: float) -> str:
    if z < Z_EDGES[0]:
        return f"<{Z_EDGES[0]:g}"
    for a, b in zip(Z_EDGES, Z_EDGES[1:]):
        if a <= z < b:
            return f"{a:g}~{b:g}"
    return f">={Z_EDGES[-1]:g}"


def cells(rw: dict, edges: dict) -> list[str]:
    """1 頭が入る区分の鍵の一覧(段 A の表の行)。"""
    out = []
    ce = rw["center"]
    cn = CENTER_NAME.get(ce)
    for kind, m in METRICS:
        x = rw.get(f"{kind}_{m}")
        key = f"{kind}_{m}_{ce}"
        if x is not None and key in edges:
            out.append(f"{'坂路' if kind == 'S' else 'ウッド'}{'4F' if m == 'f4' else '1F'}|{cn}|{bin_label(x, edges[key])}")
    for kind in ("S", "W"):
        if rw.get(f"{kind}_acc") is not None:
            out.append(f"{'坂路' if kind == 'S' else 'ウッド'}加速|{cn}|{'あり' if rw[f'{kind}_acc'] else 'なし'}")
        if rw.get(f"{kind}_z") is not None:
            out.append(f"参考z_{'坂路' if kind == 'S' else 'ウッド'}4F|{cn}|{z_label(rw[f'{kind}_z'])}")
    if rw.get("n_wk1") is not None:
        out.append(f"直前週の本数|全|{rw['n_wk1']}{'以上' if rw['n_wk1'] == 3 else ''}")
        out.append(f"1週前の時計|全|{'あり' if rw['wk2'] else 'なし'}")
        out.append(f"種類|全|{rw['kind']}")
    return out


# ---- 量 -----------------------------------------------------------------------------
def measure(rows: list[dict], years: tuple[str, ...], seed: int = 0, n_boot: int = N_BOOT) -> dict:
    n = len(rows)
    if n == 0:
        return {"n": 0}
    ex = np.array([rw["top3"] - rw["exp3"] for rw in rows])
    out = {"n": n, "races": len({rw["race_id"] for rw in rows}), "top3": float(np.mean([rw["top3"] for rw in rows])),
           "exp3": float(np.mean([rw["exp3"] for rw in rows])), "excess_pt": float(ex.mean() * 100),
           "win": float(np.mean([rw["win"] for rw in rows]))}
    bets = [rw for rw in rows if rw["odds"] is not None]
    out["tansho_roi_ref"] = float(sum(rw["odds"] for rw in bets if rw["win"]) / len(bets)) if bets else None
    if n_boot and n >= 20:
        bk, nb = hp.day_blocks([rw["date"] for rw in rows])
        ci = hp.ratio_ci(ex, np.ones(n), bk, nb, seed=seed, n_boot=n_boot)
        out["excess_ci95_pt"] = [ci["ci95"][0] * 100, ci["ci95"][1] * 100]
    out["by_year_pt"] = {y: (float(np.mean([rw["top3"] - rw["exp3"] for rw in rows if rw["year"] == y]) * 100),
                             sum(1 for rw in rows if rw["year"] == y)) for y in years if any(rw["year"] == y for rw in rows)}
    return out


LAYERS = {
    "芝ダ": lambda rw: rw["surface"],
    "距離": lambda rw: "〜1400" if rw["distance"] <= 1400 else "1401〜1800" if rw["distance"] <= 1800 else "1801〜",
    "トレセン": lambda rw: CENTER_NAME.get(rw["center"], "不明"),
    "年齢": lambda rw: rw["age"],
    "格": lambda rw: "重賞" if rw["grade"] in ("G1", "G2", "G3") else "OP・L",
    "加速": lambda rw: "あり" if (rw.get("S_acc") or rw.get("W_acc")) else "なし",
    "間隔": lambda rw: "不明" if rw["gap"] is None else "〜5週" if rw["gap"] <= 35 else "6〜9週" if rw["gap"] <= 63 else "10週〜",
    "人気": lambda rw: "1〜3" if rw["pop"] <= 3 else "4〜6" if rw["pop"] <= 6 else "7〜",
}


def select_b(a: dict, add: list[str]) -> list[dict]:
    """段 B の区分(設計 4 章)。規則で最大 3 つ + ユーザーが見て足した最大 2 つ。"""
    cand = []
    for key, m in a["cells"].items():
        if key.startswith("参考z") or m.get("n", 0) < B_MIN_N or m["excess_pt"] < B_MIN_EX * 100 or "excess_ci95_pt" not in m:
            continue
        ys = list(m["by_year_pt"].values())
        if sum(1 for v, _n in ys if v > 0) * 2 <= len(ys):
            continue
        cand.append((m["excess_ci95_pt"][0], key))
    auto = [{"key": k, "how": "規則"} for _l, k in sorted(cand, reverse=True)[:B_AUTO]]
    user = [{"key": k, "how": "結果を見てから選んだ(ユーザー)"} for k in add if k not in {x["key"] for x in auto}]
    if len(user) > B_USER:
        raise RuntimeError(f"ユーザーが足せるのは {B_USER} つまで")
    missing = [x["key"] for x in user if x["key"] not in a["cells"]]
    if missing:
        raise RuntimeError(f"段 A に無い区分: {missing}")
    return auto + user


def match(rw: dict, cond: dict, edges: dict) -> bool:
    if cond["key"] not in cells(rw, edges):
        return False
    return cond.get("layer") is None or LAYERS[cond["layer"]](rw) == cond["value"]


# ---- 実行 ---------------------------------------------------------------------------
def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def _read(name: str) -> dict:
    return json.loads((OUT_DIR / name).read_text(encoding="utf-8"))


def _guard_new(name: str) -> None:
    if (OUT_DIR / name).exists():
        raise RuntimeError(f"{name} が既にあります(1 回だけ)")


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def committed_clean(p: Path) -> bool:
    rel = p.relative_to(ROOT).as_posix()
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT, capture_output=True).returncode == 0
    dirty = subprocess.run(["git", "status", "--porcelain", "--", rel], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return tracked and not dirty


def keys_sha(rows: list[dict]) -> str:
    """2021〜2023 の対象の (race_id, horse_id) の並びの sha256(段 C で同じ行の作りかを照合)。"""
    keys = sorted((rw["race_id"], rw["horse_id"]) for rw in rows if rw["year"] in AB_YEARS)
    return hashlib.sha256(repr(keys).encode()).hexdigest()


def power_note(rows: list[dict], per: Counter) -> dict:
    """Forward の半年あたりの件数と、割り引いた効果 1.5pt を両側 5% で 50% の検出力で見つけるのに要る頭数(レビュー 5)。成績を使わない。"""
    ab = [rw for rw in rows if rw["year"] in AB_YEARS]
    sd = math.sqrt(float(np.mean([rw["exp3"] * (1 - rw["exp3"]) for rw in ab])))
    need = (1.96 * sd / 0.015) ** 2
    half = len(ab) / (2 * len(AB_YEARS))
    biggest = max((n for k, n in per.items() if not k.startswith("参考z")), default=0) / (2 * len(AB_YEARS))
    return {"rows_per_half_year": half, "sd_binomial": sd, "n_needed_for_50pct_at_1.5pt": need,
            "largest_cell_per_half_year": biggest, "reachable": biggest >= need}


def run_counts() -> dict:
    _guard_new("counts.json")
    rows, main_course = rows_of(AB_END)
    edges = edges_from(rows)
    per = Counter(k for rw in rows if rw["year"] in AB_YEARS for k in cells(rw, edges))
    out = {"commit": git_head(), "fingerprint": fingerprint(), "rows": len(rows), "races": len({rw["race_id"] for rw in rows}),
           "by_year": dict(Counter(rw["year"] for rw in rows)), "grade": dict(Counter(rw["grade"] for rw in rows)),
           "main_course": {str(k): v for k, v in main_course.items()}, "edges": edges,
           "ab_keys_sha256": keys_sha(rows), "power": power_note(rows, per),
           "center": dict(Counter(CENTER_NAME.get(rw["center"], "不明") for rw in rows)),
           "W_other_only": sum(1 for rw in rows if rw.get("W_other_only")),
           "cells_n": dict(sorted(per.items())), "n_cells": len(per)}
    _write("counts.json", out)
    return out


def run_a() -> dict:
    _guard_new("a.json")
    check_fingerprint()
    edges = _read("counts.json")["edges"]
    rows, _mc = rows_of(AB_END)
    rows = [rw for rw in rows if rw["year"] in AB_YEARS]
    by = defaultdict(list)
    for rw in rows:
        for k in cells(rw, edges):
            by[k].append(rw)
    out = {"commit": git_head(), "years": list(AB_YEARS), "all": measure(rows, AB_YEARS),
           "cells": {k: measure(v, AB_YEARS) for k, v in sorted(by.items())}}
    out["n_cells"] = len(out["cells"])
    _write("a.json", out)
    return out


def run_b(add: list[str]) -> dict:
    _guard_new("b.json")
    a, edges = _read("a.json"), _read("counts.json")["edges"]
    chosen = select_b(a, add)
    rows, _mc = rows_of(AB_END)
    rows = [rw for rw in rows if rw["year"] in AB_YEARS]
    out = {"commit": git_head(), "a_sha256": sha256(OUT_DIR / "a.json"), "chosen": chosen, "layers": {}}
    for ch in chosen:
        sel = [rw for rw in rows if ch["key"] in cells(rw, edges)]
        lay = {}
        for name, fn in LAYERS.items():
            g = defaultdict(list)
            for rw in sel:
                g[fn(rw)].append(rw)
            lay[name] = {v: measure(rs, AB_YEARS) for v, rs in sorted(g.items())}
        out["layers"][ch["key"]] = {"all": measure(sel, AB_YEARS), **lay}
    _write("b.json", out)
    return out


def run_c() -> dict:
    _guard_new("c.json")
    cp = OUT_DIR / "c_conditions.json"
    if not cp.exists() or not committed_clean(cp):
        raise RuntimeError("c_conditions.json がコミットされていない、または変更があります")
    spec = json.loads(cp.read_text(encoding="utf-8"))
    conds = spec["conditions"]
    if not 1 <= len(conds) <= C_MAX:
        raise RuntimeError(f"条件は 1〜{C_MAX} つ")
    counts = _read("counts.json")
    edges, mc = counts["edges"], {int(k): v for k, v in counts["main_course"].items()}
    if spec.get("edges") != edges or spec.get("main_course") != counts["main_course"]:
        raise RuntimeError("c_conditions.json の境目・主のコースが counts と違います(作り直さない。レビュー 3)")
    check_fingerprint()
    rows, _mc = rows_of(LAST, main_course=mc)
    if keys_sha(rows) != counts["ab_keys_sha256"]:
        raise RuntimeError("2021〜2023 の対象の行が counts の時点と違います")
    rows = [rw for rw in rows if rw["year"] == C_YEAR]
    out = {"commit": git_head(), "conditions_sha256": sha256(cp), "all": measure(rows, (C_YEAR,)),
           "results": [{**c, **measure([rw for rw in rows if match(rw, c, edges)], (C_YEAR,))} for c in conds]}
    _write("c.json", out)
    return out


def main(argv: list[str]) -> int:
    if "--counts" in argv:
        out = run_counts()
    elif "--stage-a" in argv:
        out = run_a()
    elif "--stage-b" in argv:
        add = argv[argv.index("--add") + 1:] if "--add" in argv else []
        out = run_b(add)
    elif "--stage-c" in argv:
        out = run_c()
    else:
        print(__doc__)
        return 2
    print(json.dumps({k: v for k, v in out.items() if k not in ("cells", "layers", "cells_n")}, ensure_ascii=False, indent=1, default=float))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
