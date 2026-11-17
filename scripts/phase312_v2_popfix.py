"""phase312: 予想2 の画面の数字を人気で直す係数の当てはめ(2021-01-01〜2023-12-31)と門(2024-01-01〜2024-03-29)。

設計 reports/phase312_v2_popularity_fix_design.md v0.2(ユーザー 11/18「設計に進める」「Fable は復帰次第再レビュー、今はざっくりでも進める」)。
- p = 凍結の予想2 の勝つ見込み(phase286 の v2_probs、温度の後)。芝で確定の馬場が重・不良のレースは phase297 の割り引き
  (温度の前に戻す = p^(1/τ) を合計 1)を先に当てる。
- q = 0B41 の発走 T 分前以前で最新の単勝の市場(生きている馬の 1/オッズ を合計 1、予想3 と同じ関数。既定 T = 60、120 分前より古ければ欠け)。
  走った馬のうち 1 頭でも q が無ければ、そのレースは数えない。
- 直した見込み: p' ∝ p^a · q^b(合計 1)。2・3 着内は p' で当て直した λ2'・λ3'。◎ は直す前の予想2 の順のまま。
- 比べる相手「市場だけ」: q^c と、q^c で当てた λ2m・λ3m。「直す前」: p と凍結の λ2・λ3(今の画面)。
- fit: a・b(1 着の条件付きロジット、1 着が 1 頭のレース)→ λ2'・λ3'(1〜3 着が 1 頭ずつのレース)→ c → λ2m・λ3m を 1 回で当てる。
  出力に当てはめた窓の表(全体と芝・重不良)・◎ が最大でない割合・当てはめの後の決め(設計 1 章)。fit.json が既にあれば止まる。
- gate: 門 1〜4(設計 1 章)。芝・重不良のレースは数えない。**Fable の再レビューの後だけ**(--after-review を付けないと止まる)。
  fit の決めで「門に進める」でなければ止まる。gate.json が既にあれば止まる。
使い方: .venv\\Scripts\\python.exe scripts/phase312_v2_popfix.py counts | fit | gate --after-review
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

FIT_LOAD, FIT_WINDOW = ("2020-01-01", "2023-12-31"), ("2021-01-01", "2023-12-31")
GATE_LOAD, GATE_WINDOW = ("2020-01-01", "2024-03-29"), ("2024-01-01", "2024-03-29")
V2_TRAIN_START = "2024-03-30"
T_MAIN, T_ALT = 60, (90, 120)
BANDS = (("1", 1, 1), ("2-3", 2, 3), ("4-7", 4, 7), ("8+", 8, 10**6))
LINE = (0.85, 1.15)
N_BOOT, SEED = 2000, 0
OUT_DIR = ROOT / "reports" / "phase312_logs"
JV_DB = ROOT / "keiba_jv.db"
WET = ("重", "不良")


def check_windows() -> None:
    if not FIT_WINDOW[1] < GATE_WINDOW[0]:
        raise RuntimeError("当てはめの窓が門の窓に重なる")
    if not GATE_WINDOW[1] < V2_TRAIN_START:
        raise RuntimeError("門の窓が予想2 の学び(2024-03-30〜)に入る")
    if not (FIT_LOAD[1] < GATE_WINDOW[0]):
        raise RuntimeError("当てはめの読み込みの写しが門の窓に入る")


def band_of(pop: int) -> str:
    for name, lo, hi in BANDS:
        if lo <= pop <= hi:
            return name
    raise ValueError(pop)


def combine(p, q, a: float, b: float):
    """p' ∝ p^a · q^b(合計 1)。係数 (1, 0) なら p に戻る。"""
    import numpy as np
    lp = a * np.log(np.clip(p, 1e-12, None)) + b * np.log(np.clip(q, 1e-12, None))
    lp -= lp.max()
    w = np.exp(lp)
    return w / w.sum()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(load_w, window) -> tuple[list, dict, dict]:
    import db_window as dw
    from keiba_ai import model_v2 as m2
    from keiba_ai.model import HorseRaceAdvisor
    check_windows()
    conn = dw.load_window(*load_w)
    try:
        info = dw.describe(conn, *load_w)
        meta = {rid: (s, g) for rid, s, g in conn.execute("SELECT race_id, surface, track_condition FROM races")}
        rows = m2.build_dataset(conn, HorseRaceAdvisor().score)
    finally:
        conn.close()
    rows = [r for r in rows if window[0] <= r.date <= window[1]]
    return rows, meta, info


def market(rows, t_min: int) -> tuple[dict, Counter]:
    """レースごとの {馬番: 単勝} と {馬番: 人気}(発走 t_min 分前、生きている馬)。結果は読まない。"""
    import yosou3_features as yf
    from jvodds import db as jodb
    yf.check_lock()
    post = {}
    c = sqlite3.connect(f"file:{JV_DB.as_posix()}?mode=ro", uri=True)
    try:
        dates = {r.date for r in rows}
        for rid, d, pt in c.execute("SELECT race_id, date, post_time FROM races_jv WHERE date BETWEEN ? AND ?",
                                    (min(dates), max(dates))):
            if d in dates and pt and ":" in pt:
                post[rid] = yf.iso_post(d, pt)
    finally:
        c.close()
    out, reasons = {}, Counter()
    conn = jodb.connect_ro()
    try:
        for r in rows:
            p = post.get(r.race_id)
            if p is None:
                reasons["発走時刻なし"] += 1
                continue
            res = jodb.as_of(conn, r.race_id, (p - timedelta(minutes=t_min)).isoformat(timespec="seconds"))
            alive, _at, why = yf.alive_from_asof(res, p, t_min, t_min + yf.WINDOW)
            if alive is None:
                reasons[why] += 1
                continue
            nums = [int(r.horse_numbers[k]) for k in r.keys]
            if any(n not in alive for n in nums):
                reasons["走った馬の単勝が欠ける"] += 1
                continue
            block = yf.market_block(alive, 0)
            out[r.race_id] = ({n: alive[n] for n in nums}, {n: block[n]["pop"] for n in nums})
            reasons["ok"] += 1
    finally:
        conn.close()
    return out, reasons


def race_inputs(rows, meta, mk) -> list[dict]:
    """1 レース 1 件: p(割り引き後の予想2 の勝つ見込み)・q・人気・◎(直す前の順)。結果の列は y・yw(fit・gate だけが使う)。"""
    import numpy as np
    import phase286_going as p286
    from keiba_ai.probabilities import _normalized_power
    model, idx, cal, art = p286.frozen_v2()
    tau = float(cal.get("tau", 1.0))
    out = []
    for r in rows:
        if r.race_id not in mk:
            continue
        odds, pops = mk[r.race_id]
        pw, p3 = p286.v2_probs({"row": r}, model, idx, cal)
        surf, going = meta.get(r.race_id, (None, None))
        wet = surf == "芝" and going in WET
        if wet:
            pw = _normalized_power(np.asarray(pw), 1.0 / tau)  # phase297: 温度の前に戻す
        nums = [int(r.horse_numbers[k]) for k in r.keys]
        q = np.array([1.0 / odds[n] for n in nums])
        q = q / q.sum()
        out.append({"date": r.date, "keys": list(r.keys), "nums": nums, "p": np.asarray(pw, dtype=float), "q": q,
                    "pop": [pops[n] for n in nums], "hon": p286.pick_honmei(p3, pw, nums), "wet": wet,
                    "fin": [r.finish[k] for k in r.keys], "cal": cal})
    return out


def top3_of(pwin, lam2: float, lam3: float) -> "list[float]":
    from keiba_ai.probabilities import compute_finish_probabilities
    keys = [str(i) for i in range(len(pwin))]
    fp = compute_finish_probabilities(dict(zip(keys, pwin.tolist())), lam2, lam3)
    return [fp.top3[k] for k in keys] if fp.top3 else [fp.top2[k] for k in keys]


def market_c(q, c: float):
    from keiba_ai.probabilities import _normalized_power
    return _normalized_power(q, c)


def variants(x, prm: dict) -> dict:
    """1 レースの 3着内の見込み: 前(今の画面)・後(直した後)・後_凍結λ(参考)・市場(比べる相手)。"""
    cal = x["cal"]
    pn = combine(x["p"], x["q"], prm["a"], prm["b"])
    return {"前": top3_of(x["p"], cal["lam2"], cal["lam3"]),
            "後": top3_of(pn, prm["lam2_new"], prm["lam3_new"]),
            "後_凍結λ": top3_of(pn, cal["lam2"], cal["lam3"]),
            "市場": top3_of(market_c(x["q"], prm["c"]), prm["lam2_mkt"], prm["lam3_mkt"])}


def winner_of(x) -> int | None:
    w = [i for i, f in enumerate(x["fin"]) if f == 1]
    return w[0] if len(w) == 1 else None


def top3_order(x) -> list[int] | None:
    """1・2・3 着の位置(同着・欠けがあれば None)。"""
    pos = {}
    for i, f in enumerate(x["fin"]):
        if f in (1, 2, 3):
            if f in pos:
                return None
            pos[f] = i
    return [pos[1], pos[2], pos[3]] if sorted(pos) == [1, 2, 3] else None


def nll(params, races) -> float:
    a, b = params
    s = 0.0
    for x in races:
        w = winner_of(x)
        if w is not None:
            s -= math.log(max(combine(x["p"], x["q"], a, b)[w], 1e-12))
    return s


def fit_ab(races) -> tuple[float, float, dict]:
    from scipy.optimize import minimize
    res = minimize(nll, x0=[1.0, 0.0], args=(races,), method="L-BFGS-B")
    return float(res.x[0]), float(res.x[1]), {"converged": bool(res.success), "nll": float(res.fun), "iters": int(res.nit)}


def fit_all(races) -> tuple[dict, dict]:
    """a・b → λ2'・λ3'(p' で)→ c → λ2m・λ3m(q^c で)を同じ窓で当てる。"""
    from keiba_ai.probabilities import fit_place_lambdas, fit_temperature
    a, b, how = fit_ab(races)
    tops = [(x, t) for x in races if (t := top3_order(x)) is not None]
    lam2n, lam3n = fit_place_lambdas([({str(i): v for i, v in enumerate(combine(x["p"], x["q"], a, b))}, [str(i) for i in t])
                                      for x, t in tops])
    c = fit_temperature([({str(i): v for i, v in enumerate(x["q"])}, str(w)) for x in races if (w := winner_of(x)) is not None])
    lam2m, lam3m = fit_place_lambdas([({str(i): v for i, v in enumerate(market_c(x["q"], c))}, [str(i) for i in t])
                                      for x, t in tops])
    prm = {"a": a, "b": b, "lam2_new": lam2n, "lam3_new": lam3n, "c": c, "lam2_mkt": lam2m, "lam3_mkt": lam3m}
    return prm, {**how, "1〜3 着が 1 頭ずつのレース": len(tops)}


def cells(races, prm: dict) -> dict:
    """前・後・後_凍結λ・市場 の 3着内の人気の帯 4 マスと ◎ の 実際 ÷ 見込み、3着内の対数損失(1 頭ずつの 2 値、1 頭あたり)。"""
    acc = defaultdict(lambda: [0.0, 0.0])
    ll = Counter()
    for x in races:
        v = variants(x, prm)
        for i, f in enumerate(x["fin"]):
            y = 1.0 if f <= 3 else 0.0
            band = band_of(x["pop"][i])
            for tag, t in v.items():
                acc[f"{tag}_3着内_{band}"][0] += y
                acc[f"{tag}_3着内_{band}"][1] += t[i]
                if i == x["hon"]:
                    acc[f"{tag}_◎"][0] += y
                    acc[f"{tag}_◎"][1] += t[i]
                pt = min(max(t[i], 1e-9), 1 - 1e-9)
                ll[tag] -= y * math.log(pt) + (1 - y) * math.log(1 - pt)
            ll["n"] += 1
    n = max(ll.pop("n", 0), 1)
    return {"レース": len(races), "帯": {k: round(v[0] / v[1], 4) if v[1] else None for k, v in sorted(acc.items())},
            "対数損失(1 頭あたり)": {k: round(v / n, 6) for k, v in ll.items()}}


def hon_not_max(races, prm: dict) -> dict:
    """◎(直す前の順)が直した 3着内の最大でないレースの割合。着順は使わない。"""
    k = 0
    for x in races:
        t = variants(x, prm)["後"]
        k += t[x["hon"]] < max(t) - 1e-12  # ◎ が最大と同じ値なら数えない
    return {"レース": len(races), "◎ が最大でない": k, "割合": round(k / max(len(races), 1), 4)}


def five_in_line(c: dict, tag: str = "後") -> bool:
    keys = [f"{tag}_3着内_{b}" for b, _, _ in BANDS] + [f"{tag}_◎"]
    return all(c["帯"].get(k) is not None and LINE[0] <= c["帯"][k] <= LINE[1] for k in keys)


def ll_boot(races, prm: dict) -> dict:
    """門 1・2: 3着内の対数損失(1 頭あたり)の差 後 − 前・後 − 市場 と、開催日のまとまり 2,000 回・種 0 の 95%。"""
    import numpy as np
    day = defaultdict(lambda: np.zeros(4))  # 前・後・市場・頭数
    for x in races:
        v = variants(x, prm)
        ts = (v["前"], v["後"], v["市場"])
        for i, f in enumerate(x["fin"]):
            y = 1.0 if f <= 3 else 0.0
            for j, t in enumerate(ts):
                pt = min(max(t[i], 1e-9), 1 - 1e-9)
                day[x["date"]][j] -= y * math.log(pt) + (1 - y) * math.log(1 - pt)
            day[x["date"]][3] += 1
    days = sorted(day)
    m = np.array([day[d] for d in days])
    rng = np.random.default_rng(SEED)

    def est(mm):
        n = mm[:, 3].sum()
        return (mm[:, 1].sum() - mm[:, 0].sum()) / n, (mm[:, 1].sum() - mm[:, 2].sum()) / n

    draws = np.array([est(m[rng.integers(0, len(days), size=len(days))]) for _ in range(N_BOOT)])
    e = est(m)
    ci = [[float(np.quantile(draws[:, k], 0.025)), float(np.quantile(draws[:, k], 0.975))] for k in range(2)]
    return {"門1 後 − 前": [round(e[0], 6), [round(v, 6) for v in ci[0]]], "門1 通る": ci[0][1] < 0,
            "門2 後 − 市場": [round(e[1], 6), [round(v, 6) for v in ci[1]]], "門2 通る": ci[1][1] < 0}


def counts() -> dict:
    out = {}
    for name, (lw, w) in (("当てはめ", (FIT_LOAD, FIT_WINDOW)), ("門", (GATE_LOAD, GATE_WINDOW))):
        rows, meta, _info = load(lw, w)
        mk, reasons = market(rows, T_MAIN)
        wet = sum(1 for r in rows if r.race_id in mk and meta.get(r.race_id, (None, None))[0] == "芝"
                  and meta[r.race_id][1] in WET)
        out[name] = {"窓": w, "行(レース)": len(rows), "60 分前の単勝": dict(reasons),
                     "欠けの割合": round(1 - reasons["ok"] / max(len(rows), 1), 4), "芝・重不良(単勝あり)": wet}
    out["道具の sha256"] = sha256_file(Path(__file__))
    return out


def fit() -> dict:
    path = OUT_DIR / "fit.json"
    if path.exists():
        raise RuntimeError(f"{path} が既にある(1 回だけ)")
    t0 = time.monotonic()
    rows, meta, info = load(FIT_LOAD, FIT_WINDOW)
    mk, reasons = market(rows, T_MAIN)
    races = race_inputs(rows, meta, mk)
    wet = [x for x in races if x["wet"]]
    prm, how = fit_all(races)
    tab = {"全体": cells(races, prm), "芝・重不良": cells(wet, prm)}
    res = {"窓": FIT_WINDOW, "レース": len(races), "芝・重不良のレース": len(wet), "60 分前の単勝": dict(reasons),
           "係数": {k: round(v, 6) for k, v in prm.items()}, "凍結の λ2・λ3": [races[0]["cal"]["lam2"], races[0]["cal"]["lam3"]],
           "当てはめ": how,
           "窓の中の表(当てはめに使った窓の読み。門ではない)": tab,
           "◎ が直した 3着内の最大でない割合(着順を使わない)": {"全体": hon_not_max(races, prm), "芝・重不良": hon_not_max(wet, prm)},
           "当てはめの後の決め(読む前に固定、設計 1 章)": {
               "全体の 5 マスが線の中(偽なら門に進まない)": five_in_line(tab["全体"]),
               "芝・重不良の ◎ が線の中(偽なら門の前に phase297 との順を決め直す)":
                   tab["芝・重不良"]["帯"].get("後_◎") is not None and LINE[0] <= tab["芝・重不良"]["帯"]["後_◎"] <= LINE[1]},
           "道具の sha256": sha256_file(Path(__file__)), "model_v2.json の sha256": sha256_file(ROOT / "config" / "model_v2.json"),
           "window": info, "秒": round(time.monotonic() - t0, 1), "作った時刻": datetime.now().isoformat(timespec="seconds")}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def gate(after_review: bool) -> dict:
    if not after_review:
        raise RuntimeError("門は Fable の再レビューの後だけ(--after-review)")
    path = OUT_DIR / "gate.json"
    if path.exists():
        raise RuntimeError(f"{path} が既にある(1 回だけ)")
    fitres = json.loads((OUT_DIR / "fit.json").read_text(encoding="utf-8"))
    if not fitres["当てはめの後の決め(読む前に固定、設計 1 章)"]["全体の 5 マスが線の中(偽なら門に進まない)"]:
        raise RuntimeError("当てはめた窓の 5 マスが線の外なので門に進まない(設計 1 章)")
    prm = fitres["係数"]
    rows, meta, info = load(GATE_LOAD, GATE_WINDOW)
    res = {"窓": GATE_WINDOW, "係数": prm, "芝・重不良は数えない": True}
    for t in (T_MAIN,) + T_ALT:
        mk, reasons = market(rows, t)
        races = [x for x in race_inputs(rows, meta, mk) if not x["wet"]]
        c = cells(races, prm)
        res[f"{t} 分前"] = {"単勝": dict(reasons), **c, "門3 通る": five_in_line(c)}
        if t == T_MAIN:
            res["門1・門2"] = ll_boot(races, prm)
    main_ok = res["門1・門2"]["門1 通る"] and res["門1・門2"]["門2 通る"] and res[f"{T_MAIN} 分前"]["門3 通る"]
    res["門4 通る"] = all(res[f"{t} 分前"]["門3 通る"] for t in T_ALT)
    res["全部の門を通る(画面に出す候補)"] = bool(main_ok and res["門4 通る"])
    res["道具の sha256"] = sha256_file(Path(__file__))
    res["window"] = info
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("counts", "fit", "gate"):
        print(__doc__)
        return 2
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if argv[0] == "counts":
        res = counts()
        (OUT_DIR / "counts.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    elif argv[0] == "fit":
        res = fit()
    else:
        res = gate("--after-review" in argv)
    print(json.dumps({k: v for k, v in res.items() if k != "window"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
