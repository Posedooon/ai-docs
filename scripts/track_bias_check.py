"""当日の内外の偏りを事前に見つけられるか(reports/phase38_track_bias_design.md v2、6章を優先)。読み取りのみ・ネットワークなし。

- 1レースの偏り r = Σ e·c / Σ c²(e = 超過3着内、c = 馬番の順位から作った位置 u − 0.5。r < 0 = 内が来た)。
- 普段の差 = 同じ場×芝ダ×距離の、その日を除いた全レースの r の平均(leave-one-day-out)。
- 当日の偏り b_day = Σ(前のレース(R が小さい、同じ日・場・芝ダ)の r − 普段の差)/(数 + 2)。
  前の開催日の偏り b_prev = 同じ年・場・回・芝ダの、直近の前の開催日(14 日以内)の全レースで同じ。
- 持ち越しの傾き γ = Σ x·y / Σ x²(y = e − 普段の差·c、x = b·c)。γ > 0 = 偏りが続く。
- 直線のコース(direction = '直')は使わない。発走順は race_id の末尾2桁。

使い方:
  python scripts/track_bias_check.py --counts    件数だけ(何度でも可)
  python scripts/track_bias_check.py --dev       開発期間(2021〜2024、1回だけ)
  python scripts/track_bias_check.py --confirm   準確認(2025、1回だけ・ユーザーの確認の後)
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
from undervalued_factors import bootstrap, holm  # noqa: E402

DEV, CONF = ml.DEV, ml.CONF
K = 2.0
PREV_DAYS = 14
N_BOOT = 10_000
N_PLACEBO = 200
OUT_DIR = ROOT / "reports" / "phase38_logs"
P37_MARKET = ROOT / "reports" / "phase37_logs" / "dev.json"
P31_MARKET = ROOT / "reports" / "phase31_logs" / "run.json"


def rnum(race_id: str) -> int:
    return int(race_id[10:12])


def positions(numbers: list[int]) -> np.ndarray:
    """出走した馬の中での馬番の順位から c = u − 0.5(取消があっても −0.5〜+0.5)。"""
    n = len(numbers)
    order = np.argsort(np.argsort(numbers))
    return order / (n - 1) - 0.5 if n > 1 else np.zeros(n)


def race_slope(e: np.ndarray, c: np.ndarray) -> float:
    d = float((c * c).sum())
    return float((e * c).sum() / d) if d > 0 else 0.0


def build(races, period, directions: dict, conds: dict, same_distance: bool = False) -> dict:
    """period のレースについて、各レースの r・普段の差・b_day・b_prev と馬ごとの (e, c) をまとめる。"""
    rs = []
    for r in races:
        if not (period[0] <= r.date <= period[1]) or directions.get(r.race_id) == "直":
            continue
        c = positions([x.number for x in r.runners])
        e = np.array([float(x.top3) - x.exp3 for x in r.runners])
        top3_ok = sum(1 for x in r.runners if x.finish is not None and x.finish <= 3) == 3
        rs.append({"race_id": r.race_id, "date": r.date, "track": r.track, "surface": r.surface, "distance": r.distance,
                   "R": rnum(r.race_id), "kai": r.race_id[:4] + r.race_id[4:6] + r.race_id[6:8], "c": c, "e": e,
                   "r": race_slope(e, c) if top3_ok else None, "condition": r.condition, "conditions": conds.get(r.race_id) or ""})
    # 普段の差(その日を除く)
    tot, day = defaultdict(lambda: [0.0, 0]), defaultdict(lambda: [0.0, 0])
    for x in rs:
        if x["r"] is None:
            continue
        k = (x["track"], x["surface"], x["distance"])
        tot[k][0] += x["r"]
        tot[k][1] += 1
        day[(k, x["date"])][0] += x["r"]
        day[(k, x["date"])][1] += 1
    for x in rs:
        k = (x["track"], x["surface"], x["distance"])
        s, n = tot[k]
        ds, dn = day[(k, x["date"])]
        x["base"] = (s - ds) / (n - dn) if n - dn > 0 else 0.0
        x["resid"] = (x["r"] - x["base"]) if x["r"] is not None else None
    # 当日の偏り
    by_day = defaultdict(list)
    for x in rs:
        by_day[(x["date"], x["track"], x["surface"])].append(x)
    for v in by_day.values():
        for x in v:
            prior = [y for y in v if y["R"] < x["R"] and y["resid"] is not None
                     and (not same_distance or y["distance"] == x["distance"])]
            x["b_day"] = sum(y["resid"] for y in prior) / (len(prior) + K) if prior else None
            x["n_prior"] = len(prior)
            x["prior_same_condition"] = all(y["condition"] == x["condition"] for y in prior) if prior else None
    # 前の開催日の偏り(同じ年・場・回・芝ダ)
    kai_days = defaultdict(lambda: defaultdict(list))
    for x in rs:
        kai_days[(x["kai"], x["surface"])][x["date"]].append(x)
    for days in kai_days.values():
        ds = sorted(days)
        for i, d in enumerate(ds):
            prev = None
            if i > 0 and (_date.fromisoformat(d) - _date.fromisoformat(ds[i - 1])).days <= PREV_DAYS:
                prev = [y for y in days[ds[i - 1]] if y["resid"] is not None]
            for x in days[d]:
                x["b_prev"] = sum(y["resid"] for y in prev) / (len(prev) + K) if prev else None
    return {"races": rs}


def carry(rs: list[dict], key: str, rng, n_boot: int = N_BOOT) -> dict:
    """持ち越しの傾き γ と開催日ブロックの区間。"""
    sel = [x for x in rs if x.get(key) is not None]
    if not sel:
        return {"n_races": 0}
    days = sorted({x["date"] for x in sel})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 2))
    for x in sel:
        xx = x[key] * x["c"]
        y = x["e"] - x["base"] * x["c"]
        arr[pos[x["date"]], 0] += float((xx * y).sum())
        arr[pos[x["date"]], 1] += float((xx * xx).sum())
    g = float(arr[:, 0].sum() / arr[:, 1].sum()) if arr[:, 1].sum() > 0 else 0.0
    b = bootstrap(arr, rng, n_boot)
    gb = b[:, 0] / b[:, 1]
    return {"n_races": len(sel), "n_horses": int(sum(len(x["c"]) for x in sel)), "n_days": len(days), "gamma": g,
            "ci90": [float(np.quantile(gb, 0.05)), float(np.quantile(gb, 0.95))],
            "ci95": [float(np.quantile(gb, 0.025)), float(np.quantile(gb, 0.975))],
            "p_two_sided": float(min(1.0, 2 * min((gb <= 0).mean(), (gb >= 0).mean())))}


def placebo(rs: list[dict], key: str, gamma: float, n: int = N_PLACEBO, seed: int = 0) -> dict:
    """同じ場×芝ダ×年月の中で、日を入れ替えたときの γ の分布(6章 v2: **別の日**の b が当たる)。
    日 d のレースには、入れ替え先の日 π(d)(d 自身は除く)の、同じ R のレースの b(無ければその日のレースから無作為)を当てる。
    同じ日の後のレースの b(今回の結果を含む)が当たらないようにする(v2 の実装の誤りの修正、7章)。"""
    rng = np.random.default_rng(seed)
    sel = [x for x in rs if x.get(key) is not None]
    groups = defaultdict(lambda: defaultdict(list))
    for i, x in enumerate(sel):
        groups[(x["track"], x["surface"], x["date"][:7])][x["date"]].append(i)
    cy = np.array([float((x["c"] * (x["e"] - x["base"] * x["c"])).sum()) for x in sel])
    cc = np.array([float((x["c"] * x["c"]).sum()) for x in sel])
    b = np.array([x[key] for x in sel])
    R = np.array([x["R"] for x in sel])
    usable = {g: d for g, d in groups.items() if len(d) >= 2}
    mask = np.zeros(len(sel), bool)
    for d in usable.values():
        for idx in d.values():
            mask[idx] = True
    out = []
    for _ in range(n):
        bp = np.zeros(len(sel))
        for days in usable.values():
            ds = list(days)
            while True:  # 自分の日に当たらない入れ替え
                perm = rng.permutation(len(ds))
                if all(perm[i] != i for i in range(len(ds))):
                    break
            for i, d in enumerate(ds):
                src = days[ds[perm[i]]]
                by_r = {R[j]: j for j in src}
                for j in days[d]:
                    bp[j] = b[by_r[R[j]]] if R[j] in by_r else b[src[rng.integers(len(src))]]
        out.append(float((bp[mask] * cy[mask]).sum() / (bp[mask] ** 2 * cc[mask]).sum()))
    out = np.array(out)
    return {"n": n, "q025": float(np.quantile(out, 0.025)), "q975": float(np.quantile(out, 0.975)), "mean": float(out.mean()),
            "outside": bool(gamma > np.quantile(out, 0.975) or gamma < np.quantile(out, 0.025))}


def effect_size(rs: list[dict], key: str) -> dict:
    """|b| が上位 25% のレースで、有利な側(b < 0 なら内 1/3、b > 0 なら外 1/3)と不利な側の超過3着内(pt)。"""
    sel = [x for x in rs if x.get(key) is not None]
    if not sel:
        return {}
    cut = np.quantile([abs(x[key]) for x in sel], 0.75)
    fav, unf = [], []
    for x in sel:
        if abs(x[key]) < cut or x[key] == 0:
            continue
        inner, outer = x["c"] <= -1 / 6 + 1e-9, x["c"] >= 1 / 6 - 1e-9
        f, u = (inner, outer) if x[key] < 0 else (outer, inner)
        fav.extend(x["e"][f].tolist())
        unf.extend(x["e"][u].tolist())
    return {"favored_excess": float(np.mean(fav)) if fav else None, "unfavored_excess": float(np.mean(unf)) if unf else None,
            "diff": (float(np.mean(fav) - np.mean(unf)) if fav and unf else None), "n_favored": len(fav)}


def load_meta(conn) -> tuple[dict, dict]:
    d, c = {}, {}
    for rid, di, co in conn.execute("SELECT race_id, direction, conditions FROM races"):
        d[rid], c[rid] = di, co
    return d, c


def r_checks(races, period) -> dict:
    seen = defaultdict(list)
    for r in races:
        if period[0] <= r.date <= period[1]:
            seen[(r.date, r.track)].append(rnum(r.race_id))
    dup = sum(1 for v in seen.values() if len(v) != len(set(v)))
    gaps = sum(1 for v in seen.values() if sorted(v) != list(range(min(v), min(v) + len(v))))
    return {"day_tracks": len(seen), "duplicate_R": dup, "R_gaps(load_races の除外を含む)": gaps}


def _market(path: Path, key: str) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))[key]


def _setup(end: str, market: dict):
    conn, races, _ = ml.prepare(end, fixed_market=market)
    directions, conds = load_meta(conn)
    return races, directions, conds


def run_counts() -> dict:
    races, dirs, conds = _setup(CONF[1], _market(P37_MARKET, "market"))
    out = {"commit": ml.git_head()}
    for name, per in (("dev", DEV), ("confirm", CONF)):
        rs = build(races, per, dirs, conds)["races"]
        out[name] = {"races": len(rs), "straight_excluded": sum(1 for r in races if per[0] <= r.date <= per[1] and dirs.get(r.race_id) == "直"),
                     "b_day_races": sum(1 for x in rs if x["b_day"] is not None),
                     "b_day_horses": sum(len(x["c"]) for x in rs if x["b_day"] is not None),
                     "b_day_days": len({x["date"] for x in rs if x["b_day"] is not None}),
                     "b_prev_races": sum(1 for x in rs if x["b_prev"] is not None),
                     "b_prev_days": len({x["date"] for x in rs if x["b_prev"] is not None}), **r_checks(races, per)}
    _write("counts.json", out)
    return out


def run_dev() -> dict:
    if (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev.json が既にあります(1回だけ)")
    races, dirs, conds = _setup(DEV[1], _market(P37_MARKET, "market"))
    rs = build(races, DEV, dirs, conds)["races"]
    res = {k: carry(rs, k, np.random.default_rng(0)) for k in ("b_day", "b_prev")}
    pv = {k: v["p_two_sided"] for k, v in res.items() if "p_two_sided" in v}
    hp = holm(pv)
    plc = {k: placebo(rs, k, res[k]["gamma"]) for k in pv}
    # 感度分析: phase31 の固定の物差し・同じ距離だけの b(当日のみ)
    races31, dirs31, conds31 = _setup(DEV[1], _market(P31_MARKET, "market"))
    rs31 = build(races31, DEV, dirs31, conds31)["races"]
    rs_sd = build(races, DEV, dirs, conds, same_distance=True)["races"]
    sens = {k: {"phase31_market": carry(rs31, k, np.random.default_rng(0), 1_000)} for k in pv}
    if "b_day" in sens:
        sens["b_day"]["same_distance_b"] = carry(rs_sd, "b_day", np.random.default_rng(0), 1_000)
    verdict = {}
    for k in ("b_day", "b_prev"):
        if k not in pv:
            verdict[k] = "件数なし"
            continue
        g = res[k]["gamma"]
        same = all(v["gamma"] * g > 0 for v in sens[k].values())
        if hp[k] and plc[k]["outside"] and same:
            verdict[k] = "開発期間で通過(準確認へ)"
        elif hp[k]:
            verdict[k] = "Holm は通ったが偽の割り当て・感度分析の条件を満たさない"
        else:
            verdict[k] = "超過なし(開発期間)"
    ref = {}
    for k in pv:
        ref[k] = {"effect_size": effect_size(rs, k)}
        for nm, cond in (("芝", lambda x: x["surface"] == "芝"), ("ダート", lambda x: x["surface"] == "ダート"),
                         ("前と同じ馬場", lambda x: x.get("prior_same_condition") is True),
                         ("未勝利・新馬", lambda x: "未勝利" in x["conditions"] or "新馬" in x["conditions"]),
                         ("1勝・2勝・3勝", lambda x: any(s in x["conditions"] for s in ("1勝", "2勝", "3勝"))),
                         ("オープン", lambda x: "オープン" in x["conditions"])):
            ref[k][nm] = carry([x for x in rs if cond(x)], k, np.random.default_rng(0), 1_000)
    out = {"commit": ml.git_head(), "period": DEV, "results": res, "holm": hp, "placebo": plc, "sensitivity": sens,
           "reference(合否を変えない)": ref, "verdict": verdict,
           "note": "準確認(2025)は通過した仮説だけ、開発期間の向きの片側 95%。最終の判定は 2026-10 以降の前向きのデータ"}
    _write("dev.json", out)
    return out


def run_placebo_fix() -> dict:
    """7章: dev.json の偽の割り当ての検定の実装の誤り(同じ日の後のレースの b が当たる)を直して、その部分だけ計算し直す。
    主指標 γ・Holm・感度分析は dev.json のまま。判定は直した偽の割り当てで決め直す。1回だけ。"""
    path = OUT_DIR / "dev_placebo_fix.json"
    if path.exists():
        raise RuntimeError("dev_placebo_fix.json が既にあります(1回だけ)")
    dev = json.loads((OUT_DIR / "dev.json").read_text(encoding="utf-8"))
    races, dirs, conds = _setup(DEV[1], _market(P37_MARKET, "market"))
    rs = build(races, DEV, dirs, conds)["races"]
    plc = {k: placebo(rs, k, dev["results"][k]["gamma"]) for k in dev["placebo"]}
    verdict = {}
    for k, v in dev["verdict"].items():
        if k not in plc:
            verdict[k] = v
            continue
        g = dev["results"][k]["gamma"]
        same = all(s["gamma"] * g > 0 for s in dev["sensitivity"][k].values())
        if dev["holm"][k] and plc[k]["outside"] and same:
            verdict[k] = "開発期間で通過(準確認へ)"
        elif dev["holm"][k]:
            verdict[k] = "Holm は通ったが偽の割り当て・感度分析の条件を満たさない"
        else:
            verdict[k] = "超過なし(開発期間)"
    out = {"commit": ml.git_head(), "placebo_fixed": plc, "verdict": verdict, "placebo_v2(誤り)": dev["placebo"]}
    _write(path.name, out)
    return out


FORWARD = ("2026-10-10", "2026-12-28")  # phase39 7章(ユーザーの決定 2026-10-08)


def forward_rows(races, meta, period) -> list[dict]:
    """phase39 の主の定義(普段の差は前日までの過去だけ、30 件未満は 0)で、period のレースの (date, b, c, e, base) を作る。"""
    import track_bias_live as tl

    pb = tl.PastBaseline()
    out, cur, buf = [], None, []
    day_groups = defaultdict(list)
    for r in sorted(races, key=lambda r: (r.date, r.race_id)):
        if r.date > period[1]:
            break
        if r.date != cur:
            for k, v in buf:
                pb.add(k, v)
            buf, cur = [], r.date
        if r.date < tl.HIST_FROM:
            continue
        d = meta.get(r.race_id, (None,))[0]
        straight = tl.is_straight(d, r.track, r.surface, r.distance)
        rr = tl.race_r(r, straight)
        base = pb.base(tl.course_key(r))
        if period[0] <= r.date and not straight:
            g = day_groups[(r.date, r.track, r.surface)]
            b = tl.b_day([(x[0], x[1]) for x in g])
            if b is not None:
                c = positions([x.number for x in r.runners])
                e = np.array([float(x.top3) - x.exp3 for x in r.runners])
                out.append({"date": r.date, "race_id": r.race_id, "b_day": b, "c": c, "e": e, "base": base,
                            "track": r.track, "surface": r.surface, "R": rnum(r.race_id)})
            if rr is not None:
                g.append((rr, base))
        if rr is not None:
            buf.append((tl.course_key(r), rr))
    return out


def run_forward(today: str | None = None) -> dict:
    """前向きの最終の判定(phase39 6〜7章)。期間が終わった後に1回だけ。途中では計算しない。"""
    import track_bias_live as tl

    today = today or _date.today().isoformat()
    if today <= FORWARD[1]:
        raise RuntimeError(f"前向きの判定は期間({FORWARD[0]}〜{FORWARD[1]})が終わった後に1回だけ(途中では計算しない)")
    path = OUT_DIR / "forward.json"
    if path.exists():
        raise RuntimeError("forward.json が既にあります(1回だけ)")
    races, meta = tl.history(FORWARD[1])
    rows = forward_rows(races, meta, FORWARD)
    res = carry(rows, "b_day", np.random.default_rng(0))
    lo = res["ci90"][0]
    verdict = ("合格(確認できた)" if lo > 0 else ("判定できない(向きは同じ、区間が 0 を含む)" if res["gamma"] > 0 else "逆向き(表示を外す)"))
    out = {"commit": ml.git_head(), "period": FORWARD, "definition": "普段の差は前日までの過去だけ(phase39 6章 重大1)",
           "result": res, "effect_size": effect_size(rows, "b_day"), "placebo(記録だけ)": placebo(rows, "b_day", res["gamma"]),
           "days": sorted({x["date"] for x in rows}), "verdict": verdict}
    _write(path.name, out)
    return out


def run_confirm() -> dict:
    if (OUT_DIR / "confirm.json").exists():
        raise RuntimeError("confirm.json が既にあります(1回だけ)")
    dev = json.loads((OUT_DIR / "dev.json").read_text(encoding="utf-8"))
    fix = OUT_DIR / "dev_placebo_fix.json"
    verdicts = json.loads(fix.read_text(encoding="utf-8"))["verdict"] if fix.exists() else dev["verdict"]
    go = [k for k, v in verdicts.items() if v.startswith("開発期間で通過")]
    out = {"commit": ml.git_head(), "period": CONF, "hypotheses": go, "results": {}, "verdict": {}}
    if go:
        races, dirs, conds = _setup(CONF[1], _market(P37_MARKET, "market"))
        rs = build(races, CONF, dirs, conds)["races"]
        for k in go:
            r = carry(rs, k, np.random.default_rng(0))
            sign = 1 if dev["results"][k]["gamma"] > 0 else -1
            ok = r["ci90"][0] > 0 if sign > 0 else r["ci90"][1] < 0
            out["results"][k] = {**r, "effect_size": effect_size(rs, k)}
            out["verdict"][k] = ("準確認で再現(最終の判定は前向きのデータ)" if ok else "準確認で再現せず")
    _write("confirm.json", out)
    return out


def _write(name: str, obj: dict) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def main(argv: list[str]) -> None:
    if "--counts" in argv:
        res = run_counts()
    elif "--dev" in argv:
        res = run_dev()
    elif "--forward" in argv:
        res = run_forward()
    elif "--placebo-fix" in argv:
        res = run_placebo_fix()
    elif "--confirm" in argv:
        res = run_confirm()
    else:
        print(__doc__)
        return
    print(json.dumps({k: v for k, v in res.items() if k != "reference(合否を変えない)"}, ensure_ascii=False, indent=1, default=float)[:8000])


if __name__ == "__main__":
    main(sys.argv[1:])
