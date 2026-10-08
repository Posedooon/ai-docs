"""前走逃げ勝ち(H8)の作り直し: 今回も逃げを再現できるか(reports/phase40_h8_rework_design.md v2、5章を優先)。
読み取りのみ・ネットワークなし。GitHub issue: Posedooon/ai-docs #3。

- 当てはまる馬 = phase37 H8(前走逃げ勝ち)、対照 = 前走で逃げずに1着。
- 逃げ候補 = 過去3走(今回より前、365 日以内、障害でない、通過順位が2つ以上の走の直近3つ)に最初の値 1 の走がある馬。
  判定できる走が2つ未満なら「不明」。競合の数 k = 当てはまる馬を除いた今回の逃げ候補の数。今回が直線のレースは対象外。
- 主指標(差の差): 群ごとの「当てはまる − 対照」(期待3着内率の十分位で重みづけ)の群の間の差。H8b = 競合あり − 単騎濃厚、H8c = 外 − 内。

使い方:
  python scripts/h8_rework_check.py --counts    件数・k の分布・群の分け方の決定・見分けられる最小の差(結果は見ない)
  python scripts/h8_rework_check.py --dev       開発期間 2021〜2024(1回だけ)
  python scripts/h8_rework_check.py --confirm   準確認 2025(1回だけ・ユーザーの確認の後)
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import track_bias_check as tb  # noqa: E402
from undervalued_factors import bootstrap, holm  # noqa: E402

DEV, CONF = ml.DEV, ml.CONF
OUT_DIR = ROOT / "reports" / "phase40_logs"
P37 = ROOT / "reports" / "phase37_logs" / "dev.json"
P31 = ROOT / "reports" / "phase31_logs" / "run.json"
N_BOOT = 10_000
N_SENS = 1_000
MDE_LIMIT = 0.08
Z_MDE = 2.241 + 0.842  # 両側 0.05/2(Holm の最も厳しい段)、検出力 80%
MIN_HEAD_H8C = 8


# ---- 部品(テストあり) -------------------------------------------------------------
def escape_status(runs: list[tuple], date: str, min_values: int = 2) -> tuple[bool | None, int]:
    """(逃げ候補か(判定できる走が2つ未満なら None), 判定できる走の数)。runs は ml.all_runs の形、日付順。"""
    ok = []
    for r in runs:
        if r[0] >= date:
            break
        if ml.days_between(r[0], date) > ml.PREV_WINDOW or r[6] not in ("芝", "ダート"):
            continue
        fp = ml.first_pos(r[3])
        if fp is None or fp[1] < min_values:
            continue
        ok.append(fp[0])
    last3 = ok[-3:]
    if len(last3) < 2:
        return None, len(last3)
    return any(v == 1 for v in last3), len(last3)


def tercile(c: float) -> str:
    return "内" if c <= -1 / 6 + 1e-9 else ("外" if c >= 1 / 6 - 1e-9 else "中")


def straight_race(meta_dir: str | None, r) -> bool:
    return meta_dir == "直" or (r.track == "04" and r.surface == "芝" and r.distance == 1000)


def build_rows(races, period, runs, nar, directions) -> list[ha.Row]:
    rows = []
    for r in races:
        if not (period[0] <= r.date <= period[1]) or straight_race(directions.get(r.race_id), r):
            continue
        status = {x.horse_id: escape_status(runs.get(x.horse_id, []), r.date) for x in r.runners}
        status13 = {x.horse_id: escape_status(runs.get(x.horse_id, []), r.date, min_values=3)[0] for x in r.runners}
        c = tb.positions([x.number for x in r.runners])
        h8 = {}
        for x in r.runners:
            prev = ml.prev_run(runs.get(x.horse_id, []), r.date)
            f = ml.judge_h8(r.date, prev)["H8"]
            h8[x.horse_id] = None if ml.nar_before(nar, x.horse_id, r.date) else f
        n_flag = sum(1 for v in h8.values() if v)
        unknown = sum(1 for v in status.values() if v[0] is None)
        for x, ci in zip(r.runners, c):
            if h8[x.horse_id] is None:
                continue
            k = sum(1 for y in r.runners if y.horse_id != x.horse_id and status[y.horse_id][0])
            k13 = sum(1 for y in r.runners if y.horse_id != x.horse_id and status13[y.horse_id])
            row = ha.Row(r.race_id, r.date, x.horse_id, x.exp3, x.expw, x.top3, x.win,
                         (r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else float("nan"),
                         (r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else float("nan"))
            row.flags = {"H8": h8[x.horse_id], "k": k, "k13": k13, "unknown_in_race": unknown, "multi_flag": n_flag >= 2,
                         "head": len(r.runners), "tercile": tercile(ci), "surface": r.surface, "number": x.number}
            rows.append(row)
    return rows


def did(rows: list[ha.Row], group_of, deciles: np.ndarray, rng, n_boot: int, cluster: str = "date") -> dict:
    """群 0・1 のそれぞれで「当てはまる − 対照」(十分位の重みづけ)、その差(群1 − 群0)。同じブロックの抜き方で同時に計算する。"""
    sel = [(rw, group_of(rw)) for rw in rows if rw.flags.get("H8") is not None]
    sel = [(rw, g) for rw, g in sel if g in (0, 1)]
    if not sel:
        return {"n": 0}
    keys = sorted({(rw.date if cluster == "date" else rw.horse_id) for rw, _ in sel})
    pos = {k: i for i, k in enumerate(keys)}
    nd = len(deciles) + 1
    arr = np.zeros((len(keys), 2 * 4 * nd))
    counts = defaultdict(int)
    for rw, g in sel:
        b = pos[rw.date if cluster == "date" else rw.horse_id]
        d = int(np.searchsorted(deciles, rw.exp3))
        e = float(rw.top3) - rw.exp3
        j = 0 if rw.flags["H8"] else 2
        base = g * 4 * nd
        arr[b, base + j * nd + d] += 1
        arr[b, base + (j + 1) * nd + d] += e
        counts[(g, bool(rw.flags["H8"]))] += 1

    def stat(tot):
        tot = np.atleast_2d(tot)
        res = []
        for g in (0, 1):
            o = g * 4 * nd
            mc, ms, cc, cs = (tot[:, o + nd * j:o + nd * (j + 1)] for j in range(4))
            mean_m = ms.sum(1) / np.maximum(mc.sum(1), 1)
            w = mc / np.maximum(mc.sum(1, keepdims=True), 1)
            mean_c = (w * (cs / np.maximum(cc, 1))).sum(1)
            res.append(mean_m - mean_c)
        return res

    g0, g1 = stat(arr.sum(0))
    b0, b1 = stat(bootstrap(arr, rng, n_boot))
    d = b1 - b0
    return {"n": {f"g{g}_{'flag' if f else 'ctrl'}": v for (g, f), v in sorted(counts.items())},
            "g0_diff": float(g0[0]), "g1_diff": float(g1[0]), "did": float(g1[0] - g0[0]),
            "g0_ci95": [float(np.quantile(b0, 0.025)), float(np.quantile(b0, 0.975))],
            "g1_ci95": [float(np.quantile(b1, 0.025)), float(np.quantile(b1, 0.975))],
            "ci90": [float(np.quantile(d, 0.05)), float(np.quantile(d, 0.95))],
            "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))],
            "p_two_sided": float(min(1.0, 2 * min((d <= 0).mean(), (d >= 0).mean())))}


def current_escape(conn) -> dict:
    """第一段階の確かめ専用(5章 中2): 今回のレースで実際に逃げたか((race_id, horse_id) → bool)。判定の行には入れない。"""
    out = {}
    for rid, hid, po in conn.execute("SELECT race_id, horse_id, passing_order FROM entries"):
        fp = ml.first_pos(po)
        if fp is not None:
            out[(rid, hid)] = fp[0] == 1
    return out


# ---- 群の分け方・見分けられる最小の差 --------------------------------------------------
def split_rule(flag_rows: list[ha.Row]) -> dict:
    ks = [rw.flags["k"] for rw in flag_rows]
    share0 = sum(1 for k in ks if k == 0) / max(len(ks), 1)
    cut = 1 if share0 >= 0.25 else 2  # k < cut が「単騎濃厚」側
    return {"share_k0": share0, "cut": cut, "label": "k = 0 / k ≥ 1" if cut == 1 else "k ≤ 1 / k ≥ 2"}


def did_mde(rows, group_of) -> float | None:
    n = defaultdict(int)
    ps = []
    for rw in rows:
        g = group_of(rw)
        if g in (0, 1) and rw.flags["H8"] is not None:
            n[(g, bool(rw.flags["H8"]))] += 1
            ps.append(rw.exp3)
    if min((n[(g, f)] for g in (0, 1) for f in (True, False)), default=0) == 0:
        return None
    p = np.array(ps)
    sd = float(np.sqrt(np.mean(p * (1 - p))))
    se = sd * math.sqrt(sum(1 / n[(g, f)] for g in (0, 1) for f in (True, False)))
    return Z_MDE * se * 1.15


def groups(cut: int) -> dict:
    return {"H8b": lambda rw: 1 if rw.flags["k"] >= cut else 0,
            "H8c": lambda rw: (None if rw.flags["head"] < MIN_HEAD_H8C else {"内": 0, "外": 1}.get(rw.flags["tercile"]))}


def _setup(end, market):
    conn, races, _ = ml.prepare(end, fixed_market=market)
    dirs, _ = tb.load_meta(conn)
    return conn, races, ml.all_runs(conn), ml.nar_horses(), dirs


def _market(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))["market"]


def _write(name, obj):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def run_counts() -> dict:
    conn, races, runs, nar, dirs = _setup(CONF[1], _market(P37))
    out = {"commit": ml.git_head()}
    for name, per in (("dev", DEV), ("confirm", CONF)):
        rows = build_rows(races, per, runs, nar, dirs)
        flag = [rw for rw in rows if rw.flags["H8"]]
        rule = split_rule([rw for rw in build_rows(races, DEV, runs, nar, dirs) if rw.flags["H8"]]) if name == "dev" else out["dev"]["split"]
        g = groups(rule["cut"])
        kd = defaultdict(int)
        for rw in flag:
            kd[min(rw.flags["k"], 3)] += 1
        out[name] = {"flag": len(flag), "control": sum(1 for rw in rows if rw.flags["H8"] is False),
                     "k_dist(3=3以上)": dict(sorted(kd.items())), "split": rule,
                     "tercile": {t: sum(1 for rw in flag if rw.flags["tercile"] == t) for t in ("内", "中", "外")},
                     "exp3_by_group": {h: {str(v): float(np.mean([rw.exp3 for rw in flag if fn(rw) == v] or [np.nan])) for v in (0, 1)}
                                       for h, fn in g.items()},
                     "mde_did": {h: did_mde(rows, fn) for h, fn in g.items()},
                     "multi_flag_rows": sum(1 for rw in flag if rw.flags["multi_flag"]),
                     "rows_with_unknown_in_race": sum(1 for rw in flag if rw.flags["unknown_in_race"] > 0)}
    _write("counts.json", out)
    return out


def run_dev() -> dict:
    if (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev.json が既にあります(1回だけ)")
    cnt = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    cut = cnt["dev"]["split"]["cut"]
    conn, races, runs, nar, dirs = _setup(DEV[1], _market(P37))
    rows = build_rows(races, DEV, runs, nar, dirs)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    g = groups(cut)
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    res, pv, explore = {}, {}, {}
    for h, fn in g.items():
        m = cnt["dev"]["mde_did"][h]
        res[h] = did(rows, fn, deciles, rng(), N_BOOT)
        if m is None or m > MDE_LIMIT:
            explore[h] = f"見分けられる最小の差 {m} > {MDE_LIMIT} のため探索(検定しない)"
        else:
            pv[h] = res[h]["p_two_sided"]
    hp = holm(pv) if pv else {}
    # 感度分析(件数が同じもの): phase31 の物差し、馬ごとのブロック、候補の定義(1・2角だけ)
    _, races31, runs31, _, _ = _setup(DEV[1], _market(P31))
    rows31 = build_rows(races31, DEV, runs31, nar, dirs)
    sens = {}
    for h, fn in g.items():
        k13 = (lambda rw: 1 if rw.flags["k13"] >= cut else 0) if h == "H8b" else fn
        sens[h] = {"phase31_market": did(rows31, fn, deciles, rng(), N_SENS),
                   "horse_block": did(rows, fn, deciles, rng(), N_SENS, cluster="horse"),
                   "escape_1_2corner_only": did(rows, k13, deciles, rng(), N_SENS),
                   "参考_unknown_none": did([rw for rw in rows if rw.flags["unknown_in_race"] == 0], fn, deciles, rng(), N_SENS),
                   "参考_single_flag": did([rw for rw in rows if not rw.flags["multi_flag"]], fn, deciles, rng(), N_SENS)}
    verdict = {}
    for h in g:
        if h in explore:
            verdict[h] = "探索(検定しない)"
            continue
        dd = res[h]["did"]
        same = all(sens[h][s].get("did", 0) * dd > 0 for s in ("phase31_market", "horse_block", "escape_1_2corner_only"))
        hb = sens[h]["horse_block"]["ci95"]
        expected_sign = -1  # 予想: 競合あり・外がマイナス
        if hp.get(h) and same and (hb[0] > 0 or hb[1] < 0):
            verdict[h] = "開発期間で通過(準確認へ)" if dd * expected_sign > 0 else "逆向きに有意(通過とせず記録だけ)"
        elif hp.get(h):
            verdict[h] = "Holm は通ったが感度分析で向き・区間がそろわない"
        else:
            verdict[h] = "差なし(開発期間)"
    # 第一段階の確かめ: k・枠が今回実際に逃げた割合を分けるか(着順は使わない)
    esc = current_escape(conn)
    stage1 = {}
    for h, fn in g.items():
        t = {}
        for v in (0, 1):
            xs = [esc.get((rw.race_id, rw.horse_id)) for rw in rows if rw.flags["H8"] and fn(rw) == v]
            xs = [x for x in xs if x is not None]
            t[str(v)] = {"n": len(xs), "escaped_share": float(np.mean(xs)) if xs else None}
        stage1[h] = t
    # 参考: k を 0/1/2+ に分けた当てはまる馬の超過、頭数帯、芝ダ、回収率(上位 1% を除く値も)
    ref = {"k3": {}, "head": {}, "surface": {}, "roi": {}}
    for kv in (0, 1, 2):
        sub = [rw for rw in rows if rw.flags["H8"] and (rw.flags["k"] == kv if kv < 2 else rw.flags["k"] >= 2)]
        ref["k3"][str(kv)] = {"n": len(sub), "excess_top3": float(np.mean([rw.top3 - rw.exp3 for rw in sub])) if sub else None}
    for lo, hi, nm in ((0, 10, "〜10"), (11, 14, "11〜14"), (15, 99, "15〜")):
        ref["head"][nm] = did([rw for rw in rows if lo <= rw.flags["head"] <= hi], g["H8b"], deciles, rng(), N_SENS)
    for s in ("芝", "ダート"):
        ref["surface"][s] = did([rw for rw in rows if rw.flags["surface"] == s], g["H8b"], deciles, rng(), N_SENS)
    for h, fn in g.items():
        for v in (0, 1):
            w = np.array([rw.win_ret for rw in rows if rw.flags["H8"] and fn(rw) == v and not math.isnan(rw.win_ret)])
            if len(w):
                cutv = np.quantile(w, 0.99)
                ref["roi"][f"{h}_g{v}"] = {"win_roi": float(w.mean()), "without_top1pct": float(w[w <= cutv].mean())}
    out = {"commit": ml.git_head(), "period": DEV, "split": cnt["dev"]["split"], "deciles": deciles.tolist(), "results": res, "holm": hp, "explore": explore,
           "sensitivity": sens, "stage1_escape_share": stage1, "reference(探索・合否を変えない)": ref, "verdict": verdict}
    _write("dev.json", out)
    return out


def run_confirm() -> dict:
    if (OUT_DIR / "confirm.json").exists():
        raise RuntimeError("confirm.json が既にあります(1回だけ)")
    dev = json.loads((OUT_DIR / "dev.json").read_text(encoding="utf-8"))
    go = [h for h, v in dev["verdict"].items() if v.startswith("開発期間で通過")]
    out = {"commit": ml.git_head(), "period": CONF, "hypotheses": go, "results": {}, "verdict": {}}
    if go:
        conn, races, runs, nar, dirs = _setup(CONF[1], _market(P37))
        rows = build_rows(races, CONF, runs, nar, dirs)
        deciles = np.array(dev["deciles"])  # 開発期間で決めた境目
        g = groups(dev["split"]["cut"])
        for h in go:
            r = did(rows, g[h], deciles, np.random.default_rng(0), N_BOOT)
            sign = 1 if dev["results"][h]["did"] > 0 else -1
            ok = r["ci90"][0] > 0 if sign > 0 else r["ci90"][1] < 0
            out["results"][h] = r
            out["verdict"][h] = "準確認で再現(状態は保留のまま、前向きで判定)" if ok else "準確認で再現せず(保留のまま)"
    _write("confirm.json", out)
    return out


def main(argv):
    if "--counts" in argv:
        res = run_counts()
    elif "--dev" in argv:
        res = run_dev()
    elif "--confirm" in argv:
        res = run_confirm()
    else:
        print(__doc__)
        return
    print(json.dumps({k: v for k, v in res.items() if not k.startswith("reference")}, ensure_ascii=False, indent=1, default=float)[:9000])


if __name__ == "__main__":
    main(sys.argv[1:])
