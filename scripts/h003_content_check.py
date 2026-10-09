"""前走逃げ勝ち(H003)の過大評価を、前走の中身で説明できるか(reports/phase41_h003_prev_content_design.md v2、6章を優先)。
読み取りのみ・ネットワークなし。GitHub issue: Posedooon/ai-docs #3。

- 主の比較: 前走1着の馬だけ(前走逃げ勝ち = flag 1、前走で逃げずに1着 = 0)。結果 e = 実際の3着内 − 市場の期待。
- モデル A: e ~ flag + 調整、モデル B: A + 前走の中身(F1 着差・F2 上がり・F3 走破時計の偏差・F4' 本人を除いた前残り・F6 相手の強さ、区切りのダミー)。
- 主指標 Δβ = β_A − β_B(開催日ブロック 10,000 回、同じ再標本で A・B を当て直す)。

使い方:
  python scripts/h003_content_check.py --counts   欠けの件数・β_A(全部そろう行と全行)・帰無のデータでの見分けられる最小の差(Δβ の本物は見ない)
  python scripts/h003_content_check.py --dev      開発期間 2021〜2024(1回だけ)
"""
from __future__ import annotations

import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
import track_bias_check as tb  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

DEV = ml.DEV
OUT_DIR = ROOT / "reports" / "phase41_logs"
P37 = ROOT / "reports" / "phase37_logs" / "dev.json"
N_BOOT = 10_000
N_NULL = 300
MDE_LIMIT = 0.02
MIN_BASE_N = 30
FEATS = ("F1", "F2", "F3", "F4", "F6")
F1_BINS = (0.25, 1.0, 2.5)
CLASSES = ("新馬", "未勝利", "1勝", "2勝", "3勝", "オープン")


# ---- 部品(テストあり) -------------------------------------------------------------
def margin_lengths(s: str | None) -> float | None:
    """着差の文字列 → 馬身。"""
    if s is None:
        return None
    s = str(s).strip()
    table = {"ハナ": 0.05, "アタマ": 0.1, "クビ": 0.2, "同着": 0.0, "大": 10.0, "大差": 10.0}
    if s in table:
        return table[s]
    m = re.fullmatch(r"(\d+)?\.?(\d)/(\d)", s)
    if m:
        whole = int(m.group(1)) if m.group(1) else 0
        return whole + int(m.group(2)) / int(m.group(3))
    try:
        return float(s)
    except ValueError:
        return None


def class_of_fixed(conditions: str | None, name: str | None = None) -> str:
    """phase46 のレビューで見つかった誤りの修正版(2026-10-09): NFKC で正規化してから判定し、古い呼び名にも対応する。ラベルは同じ6つ。"""
    import unicodedata
    t = unicodedata.normalize("NFKC", f"{conditions or '} {name or '}")
    for c, keys in (("新馬", ("新馬",)), ("未勝利", ("未勝利",)), ("1勝", ("1勝", "500万")), ("2勝", ("2勝", "1000万")),
                    ("3勝", ("3勝", "1600万"))):
        if any(k in t for k in keys):
            return c
    return "オープン"


def class_of(conditions: str | None, name: str | None = None) -> str:
    """phase41 の元の判定(全角の「２勝クラス」などを読めず、特別戦の多くをオープンにする誤りがある。記録として残す)。
    CLASS_FIXED = True のときは修正版を使う(--dev-classfix)。"""
    if CLASS_FIXED:
        return class_of_fixed(conditions, name)
    return _class_of_original(conditions, name)


CLASS_FIXED = False


def _class_of_original(conditions: str | None, name: str | None = None) -> str:
    t = f"{conditions or ''} {name or ''}"
    for c in ("新馬", "未勝利", "1勝", "2勝", "3勝"):
        if c in t:
            return c
    return "オープン"


def last_corner_ratio(passing: str | None, n: int) -> float | None:
    if not passing:
        return None
    parts = [p for p in str(passing).replace(" ", "").split("-") if p.isdigit()]
    return int(parts[-1]) / n if parts and n else None


def race_facts(race: dict, ents: list[dict], base: dict) -> dict:
    """1レースの各馬の前走の中身(このレースが「前走」になったときに使う値)。base = 走破時計の基準(このレースの日より前だけ)。"""
    runners = [e for e in ents if e["win_odds"]]
    n = len(runners)
    out = {}
    if n < 2:
        return out
    second = [e for e in runners if e["finish"] == 2]
    m2 = margin_lengths(second[0]["margin"]) if second else None
    winners = [e for e in runners if e["finish"] == 1]
    corners = {e["horse_id"]: last_corner_ratio(e["passing"], n) for e in runners}
    f3s = sorted(e["f3"] for e in runners if e["f3"] is not None)
    inv = {e["horse_id"]: 1.0 / e["win_odds"] for e in runners}
    key4 = (race["track"], race["surface"], race["distance"], race["condition"])
    key3 = (race["track"], race["surface"], race["distance"])
    st = base.get(key4) if base.get(key4, (0,))[0] >= MIN_BASE_N else base.get(key3)
    for e in runners:
        hid = e["horse_id"]
        f = {}
        if e["finish"] == 1:
            f["F1"] = 0.0 if len(winners) > 1 else m2
        else:
            f["F1"] = None
        f["F2"] = (1 + sum(1 for v in f3s if v < e["f3"])) / n if e["f3"] is not None else None
        if race["surface"] in ("芝", "ダート") and e["time"] is not None and st and st[0] >= MIN_BASE_N and st[2] > 0:
            f["F3"] = (st[1] - e["time"]) / st[2]
        else:
            f["F3"] = None
        others = [x for x in runners if x["horse_id"] != hid]
        top = [x for x in others if x["finish"] is not None and x["finish"] <= 3]
        cs_top = [corners[x["horse_id"]] for x in top]
        cs_all = [corners[x["horse_id"]] for x in others if corners[x["horse_id"]] is not None]
        f["F4"] = (float(np.mean(cs_top)) - float(np.mean(cs_all))) if top and all(c is not None for c in cs_top) and cs_all else None
        so = sum(inv[x["horse_id"]] for x in others)
        f["F6"] = sum(sorted((inv[x["horse_id"]] / so for x in others), reverse=True)[:3]) if so > 0 else None
        f["F5"] = sum(1 for x in others if (ml.first_pos(x["passing"]) or (99, 0))[0] == 1)
        rank = 1 + sum(1 for x in runners if x["win_odds"] < e["win_odds"])
        f.update({"pop": rank, "head": n, "class": class_of(race["conditions"], race["name"])})
        out[hid] = f
    return out


class TimeBase:
    """走破時計の基準(条件ごとの平均・標準偏差)を、日付が変わるときにだけ足していく(前の日までのデータだけ)。"""

    def __init__(self):
        self.acc = defaultdict(lambda: [0, 0.0, 0.0])

    def snapshot(self) -> dict:
        out = {}
        for k, (n, s, ss) in self.acc.items():
            if n >= 2:
                mu = s / n
                out[k] = (n, mu, math.sqrt(max(ss / n - mu * mu, 0.0)))
        return out

    def add(self, race: dict, ents: list[dict]) -> None:
        if race["surface"] not in ("芝", "ダート"):
            return
        for e in ents:
            if e["win_odds"] and e["time"] is not None and e["finish"] is not None:
                for k in ((race["track"], race["surface"], race["distance"], race["condition"]),
                          (race["track"], race["surface"], race["distance"])):
                    a = self.acc[k]
                    a[0] += 1
                    a[1] += e["time"]
                    a[2] += e["time"] ** 2


def all_facts(conn, end: str) -> dict:
    """(race_id, horse_id) → 前走の中身。全レース(新馬・障害を含む)から。走破時計の基準はそのレースの日より前だけ。"""
    races = {}
    for rid, d, tc, surf, dist, cond, conds, name in conn.execute(
            "SELECT race_id, date, track_code, surface, distance_m, track_condition, conditions, race_name FROM races "
            "WHERE date IS NOT NULL AND date <= ? ORDER BY date, race_id", (end,)):
        races[rid] = {"race_id": rid, "date": d, "track": tc or rid[4:6], "surface": surf, "distance": dist, "condition": cond,
                      "conditions": conds, "name": name, "ents": []}
    for rid, hid, fin, t, f3, po, odds, mg in conn.execute(
            "SELECT race_id, horse_id, finish_position, time, final_3f, passing_order, win_odds, margin FROM entries"):
        if rid in races and hid:
            races[rid]["ents"].append({"horse_id": hid, "finish": fin, "time": t, "f3": f3, "passing": po, "win_odds": odds, "margin": mg})
    tbase = TimeBase()
    out, cur, snap, day = {}, None, {}, []
    for rid in sorted(races, key=lambda r: (races[r]["date"], r)):
        r = races[rid]
        if r["date"] != cur:
            for rr in day:
                tbase.add(rr, rr["ents"])
            day, cur, snap = [], r["date"], tbase.snapshot()
        for hid, f in race_facts(r, r["ents"], snap).items():
            out[(rid, hid)] = f
        day.append(r)
    return out


# ---- 行列と回帰 ---------------------------------------------------------------------
def bins(v: float | None, edges) -> int | None:
    return None if v is None else int(np.searchsorted(np.asarray(edges), v, side="right"))


def design(rows: list[dict], edges: dict, deciles, with_feats: bool, missing_as_dummy: bool = False, drop: str | None = None,
           linear: bool = False) -> np.ndarray:
    cols = []
    for rw in rows:
        x = [1.0, float(rw["flag"])]
        x += [1.0 if rw["pop_band"] == b else 0.0 for b in (1, 2)]
        d = int(np.searchsorted(deciles, rw["exp3"]))
        x += [1.0 if d == k else 0.0 for k in range(1, 10)]
        x += [1.0 if rw["prev_class"] == c else 0.0 for c in CLASSES[1:]]
        x += [1.0 if rw["cur_class"] == c else 0.0 for c in CLASSES[1:]]
        x += [1.0 if rw["head_band"] == b else 0.0 for b in (1, 2)]
        if with_feats:
            for fn in FEATS:
                if fn == drop:
                    continue
                v = rw[fn]
                if linear:
                    x += [0.0 if v is None else float(v)] + ([1.0 if v is None else 0.0] if missing_as_dummy else [])
                    continue
                e = F1_BINS if fn == "F1" else edges[fn]
                b = bins(v, e)
                k = len(e)
                x += [1.0 if b == j else 0.0 for j in range(1, k + 1)]
                if missing_as_dummy:
                    x.append(1.0 if v is None else 0.0)
        cols.append(x)
    return np.array(cols)


def block_sums(X: np.ndarray, y: np.ndarray, blocks: np.ndarray, nb: int) -> np.ndarray:
    p = X.shape[1]
    out = np.zeros((nb, p * p + p))
    xx = np.einsum("ij,ik->ijk", X, X).reshape(len(X), -1)
    np.add.at(out[:, :p * p], blocks, xx)
    np.add.at(out[:, p * p:], blocks, X * y[:, None])
    return out


def solve_flag(sums: np.ndarray, p: int) -> np.ndarray:
    """sums: (k, p*p+p) → 各行の flag の係数(列 1)。"""
    sums = np.atleast_2d(sums)
    A = sums[:, :p * p].reshape(-1, p, p) + np.eye(p) * 1e-8
    b = sums[:, p * p:]
    return np.linalg.solve(A, b[..., None])[:, 1, 0]


def delta_beta(rows, y, edges, deciles, rng, n_boot, cluster="date", missing_as_dummy=False, drop=None, linear=False) -> dict:
    XA = design(rows, edges, deciles, False)
    XB = design(rows, edges, deciles, True, missing_as_dummy, drop, linear)
    keys = sorted({rw["date"] if cluster == "date" else rw["horse_id"] for rw in rows})
    pos = {k: i for i, k in enumerate(keys)}
    blk = np.array([pos[rw["date"] if cluster == "date" else rw["horse_id"]] for rw in rows])
    sA, sB = block_sums(XA, y, blk, len(keys)), block_sums(XB, y, blk, len(keys))
    pA, pB = XA.shape[1], XB.shape[1]
    bA, bB = solve_flag(sA.sum(0), pA)[0], solve_flag(sB.sum(0), pB)[0]
    if n_boot == 0:
        return {"beta_A": float(bA), "beta_B": float(bB), "delta": float(bA - bB)}
    both = np.hstack([sA, sB])
    bs = bootstrap(both, rng, n_boot)
    ba, bb = solve_flag(bs[:, :sA.shape[1]], pA), solve_flag(bs[:, sA.shape[1]:], pB)
    d = ba - bb
    ratio = d / np.where(np.abs(ba) > 1e-12, ba, np.nan)
    q = lambda v, a, b: [float(np.nanquantile(v, a)), float(np.nanquantile(v, b))]  # noqa: E731
    return {"n": len(rows), "n_flag": int(sum(rw["flag"] for rw in rows)), "beta_A": float(bA), "beta_A_ci95": q(ba, 0.025, 0.975),
            "beta_B": float(bB), "beta_B_ci95": q(bb, 0.025, 0.975), "delta": float(bA - bB), "delta_ci95": q(d, 0.025, 0.975),
            "delta_p_two_sided": float(min(1.0, 2 * min((d <= 0).mean(), (d >= 0).mean()))),
            "explained_share": float((bA - bB) / bA) if abs(bA) > 1e-12 else None, "explained_share_ci95": q(ratio, 0.025, 0.975)}


# ---- 行を作る ---------------------------------------------------------------------
def build_rows(races, period, runs, nar, dirs, facts, winners_only=True) -> list[dict]:
    rows = []
    for r in races:
        if not (period[0] <= r.date <= period[1]) or (dirs.get(r.race_id) == "直") or (r.track == "04" and r.surface == "芝" and r.distance == 1000):
            continue
        for x in r.runners:
            if ml.nar_before(nar, x.horse_id, r.date):
                continue
            prev = ml.prev_run(runs.get(x.horse_id, []), r.date)
            h = ml.judge_h8(r.date, prev)
            flag = h["H8"] if winners_only else h["H8_all"]
            if flag is None:
                continue
            f = facts.get((prev[1], x.horse_id))
            if f is None:
                continue
            pop = f["pop"]
            rows.append({"race_id": r.race_id, "date": r.date, "horse_id": x.horse_id, "flag": bool(flag), "exp3": x.exp3,
                         "y": float(x.top3) - x.exp3, "pop_band": 0 if pop <= 3 else (1 if pop <= 6 else 2),
                         "prev_class": f["class"], "cur_class": None, "head_band": 0 if f["head"] <= 10 else (1 if f["head"] <= 14 else 2),
                         **{k: f[k] for k in FEATS}, "F5": f["F5"], "prev_finish": prev[2]})
            rows[-1]["cur_class"] = r.cur_class
    return rows


def _setup(end):
    conn, races, _ = ml.prepare(end, fixed_market=json.loads(P37.read_text(encoding="utf-8"))["market"])
    dirs, conds = tb.load_meta(conn)
    names = {rid: n for rid, n in conn.execute("SELECT race_id, race_name FROM races")}
    for r in races:
        r.cur_class = class_of(conds.get(r.race_id), names.get(r.race_id))
    return conn, races, ml.all_runs(conn), ml.nar_horses(), dirs, all_facts(conn, end)


def quintile_edges(rows) -> dict:
    out = {}
    for fn in ("F2", "F3", "F4", "F6"):
        v = [rw[fn] for rw in rows if rw[fn] is not None]
        out[fn] = [float(x) for x in np.quantile(v, [0.2, 0.4, 0.6, 0.8])]
    return out


def complete(rows):
    return [rw for rw in rows if all(rw[k] is not None for k in FEATS)]


def null_mde(rows, edges, deciles, n: int = N_NULL, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    p = np.array([rw["exp3"] for rw in rows])
    ds = []
    for _ in range(n):
        y = (rng.random(len(p)) < p).astype(float) - p
        ds.append(delta_beta(rows, y, edges, deciles, None, 0)["delta"])
    sd = float(np.std(ds))
    return {"n_null": n, "sd_delta": sd, "mde": 2.8 * sd}


def _write(name, obj):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def run_counts() -> dict:
    conn, races, runs, nar, dirs, facts = _setup(DEV[1])
    rows = build_rows(races, DEV, runs, nar, dirs, facts)
    deciles = np.quantile([rw["exp3"] for rw in rows], np.linspace(0.1, 0.9, 9))
    cc = complete(rows)
    edges = quintile_edges(cc)
    miss = {fn: {"flag": sum(1 for rw in rows if rw[fn] is None and rw["flag"]), "ctrl": sum(1 for rw in rows if rw[fn] is None and not rw["flag"])}
            for fn in FEATS}
    yA = np.array([rw["y"] for rw in rows])
    b_full = delta_beta(rows, yA, edges, deciles, None, 0, missing_as_dummy=True)["beta_A"]
    b_cc = delta_beta(cc, np.array([rw["y"] for rw in cc]), edges, deciles, None, 0)["beta_A"]
    out = {"commit": ml.git_head(), "rows": len(rows), "rows_flag": sum(rw["flag"] for rw in rows), "complete_rows": len(cc),
           "complete_flag": sum(rw["flag"] for rw in cc), "missing": miss, "beta_A_full": b_full, "beta_A_complete": b_cc,
           "representative": abs(b_full - b_cc) <= 0.005, "edges": edges, "deciles": deciles.tolist(),
           "null_mde": null_mde(cc, edges, deciles)}
    out["test_allowed"] = out["null_mde"]["mde"] <= MDE_LIMIT
    _write("counts.json", out)
    return out


def run_dev(out_name: str = "dev.json") -> dict:
    if (OUT_DIR / out_name).exists():
        raise RuntimeError(f"{out_name} が既にあります(1回だけ)")
    cnt = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    edges, deciles = cnt["edges"], np.array(cnt["deciles"])
    conn, races, runs, nar, dirs, facts = _setup(DEV[1])
    rows = build_rows(races, DEV, runs, nar, dirs, facts)
    cc = complete(rows)
    y = np.array([rw["y"] for rw in cc])
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    main = delta_beta(cc, y, edges, deciles, rng(), N_BOOT)
    pre_ok = not (main["beta_A_ci95"][0] <= 0 <= main["beta_A_ci95"][1])
    if not pre_ok:
        verdict = "判定しない(全部そろう行で β_A の区間が 0 を含む)"
    elif not cnt["test_allowed"]:
        verdict = "記述だけ(見分けられる最小の差が 2pt を超える)"
    else:
        lo, hi = main["delta_ci95"]
        same = main["delta"] * main["beta_A"] > 0
        verdict = ("前走の中身で一部を説明できる" if (lo > 0 or hi < 0) and same else
                   "今回のデータからは説明できることを確認できない")
        if (lo > 0 or hi < 0) and not same:
            verdict = "逆向き(中身を入れると過大評価が大きくなる)"
    # 副指標: 前走逃げ勝ちの馬の中で F1・F3 の1次の係数(調整つき)
    fl = [rw for rw in cc if rw["flag"]]
    sec = {}
    for fn in ("F1", "F3"):
        X = design(fl, edges, deciles, False)
        X[:, 1] = [rw[fn] for rw in fl]  # flag の列を F に置き換える(flag は全部 1)
        yy = np.array([rw["y"] for rw in fl])
        keys = sorted({rw["date"] for rw in fl})
        pos = {k: i for i, k in enumerate(keys)}
        s = block_sums(X, yy, np.array([pos[rw["date"]] for rw in fl]), len(keys))
        b = solve_flag(s.sum(0), X.shape[1])[0]
        bb = solve_flag(bootstrap(s, rng(), N_BOOT), X.shape[1])
        sec[fn] = {"coef": float(b), "ci95": [float(np.quantile(bb, 0.025)), float(np.quantile(bb, 0.975))],
                   "p_two_sided": float(min(1.0, 2 * min((bb <= 0).mean(), (bb >= 0).mean())))}
    adj = ml.bh({k: v["p_two_sided"] for k, v in sec.items()})
    for k in sec:
        sec[k]["p_bh"] = adj[k]
    sens = {"linear": delta_beta(cc, y, edges, deciles, rng(), 1_000, linear=True),
            "horse_block": delta_beta(cc, y, edges, deciles, rng(), 1_000, cluster="horse"),
            "full_rows_missing_dummy": delta_beta(rows, np.array([rw["y"] for rw in rows]), edges, deciles, rng(), 1_000, missing_as_dummy=True)}
    rows_all = build_rows(races, DEV, runs, nar, dirs, facts, winners_only=False)
    sens["all_with_prev(参考)"] = delta_beta(rows_all, np.array([rw["y"] for rw in rows_all]), edges, deciles, rng(), 1_000,
                                            missing_as_dummy=True)
    loo = {fn: delta_beta(cc, y, edges, deciles, None, 0, drop=fn)["delta"] for fn in FEATS}
    f5 = {}
    for v, nm in ((0, "単独の逃げ"), (1, "他にも最初の値 1 の馬")):
        sub = [rw for rw in fl if (rw["F5"] == 0) == (v == 0)]
        f5[nm] = {"n": len(sub), "excess_top3": float(np.mean([rw["y"] for rw in sub])) if sub else None}
    out = {"commit": ml.git_head(), "period": DEV, "main": main, "verdict": verdict, "secondary_within_flag": sec,
           "sensitivity": sens, "leave_one_out_delta(参考)": loo, "F5_reference(参考)": f5, "edges": edges,
           "note": "2025 の準確認は区間を記録するだけで合否に使わない。H003 系列で開発期間の3回目の検定"}
    _write(out_name, out)
    return out


def main(argv):
    if "--counts" in argv:
        res = run_counts()
    elif "--dev-classfix" in argv:
        # 2026-10-09: クラスの判定を直して既存の Dev を集計し直す(独立した追試ではない。phase41 10章)
        global CLASS_FIXED
        CLASS_FIXED = True
        res = run_dev("dev_classfix.json")
    elif "--dev" in argv:
        res = run_dev()
    else:
        print(__doc__)
        return
    print(json.dumps(res, ensure_ascii=False, indent=1, default=float)[:9000])


if __name__ == "__main__":
    main(sys.argv[1:])
