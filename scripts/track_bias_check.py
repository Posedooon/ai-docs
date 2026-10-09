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
  python scripts/track_bias_check.py --fit-a1-ref  前向きの参考「市場 + A1」の係数を 2025 で固定(1回だけ、phase39 9.4)
  python scripts/track_bias_check.py --forward   前向きの1回目(2026-12-29 以降に1回だけ、phase39 9章)
  python scripts/track_bias_check.py --forward2  前向きの2回目(2027-06-28 以降、1回目が判定できない・判定不能のときだけ)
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


def carry(rs: list[dict], key: str, rng, n_boot: int = N_BOOT, alphas: tuple = ()) -> dict:
    """持ち越しの傾き γ と開催日ブロックの区間。alphas を渡すと、片側の下限(ブートストラップの α 点、numpy の既定の linear)と
    ブートストラップの標準偏差も返す(phase39 9章の前向きの判定)。"""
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
    out = {"n_races": len(sel), "n_horses": int(sum(len(x["c"]) for x in sel)), "n_days": len(days), "gamma": g,
           "ci90": [float(np.quantile(gb, 0.05)), float(np.quantile(gb, 0.95))],
           "ci95": [float(np.quantile(gb, 0.025)), float(np.quantile(gb, 0.975))],
           "p_two_sided": float(min(1.0, 2 * min((gb <= 0).mean(), (gb >= 0).mean())))}
    if alphas:
        out["lower_boot"] = {str(a): float(np.quantile(gb, a)) for a in alphas}
        out["upper_boot"] = {str(a): float(np.quantile(gb, 1 - a)) for a in alphas}
        out["se_boot"] = float(gb.std())
    return out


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


FORWARD = ("2026-10-10", "2026-12-28")  # 1回目(phase39 7章、ユーザーの決定 2026-10-08)
FORWARD2 = ("2026-10-10", "2027-06-27")  # 2回目(1回目が判定できない・判定不能のときだけ。phase39 9章)
ALPHA = {1: 0.01, 2: 0.04}  # 片側。ボンフェローニで全体 5% 以下(phase39 9.3)
MIN_N = {1: (300, 15), 2: (900, 40)}  # (b_day が作れたレース, その開催日)の最低(phase39 9.2)
MAX_MISSING = 0.02  # 期間の(日・場)ごとの 12 R に対する欠けの割合の上限(phase39 9章 中5)
RACES_PER_DAY = 12
A1_REF = ROOT / "config" / "track_bias_a1_ref.json"
A1_REF_TRAIN = ("2025-01-01", "2025-12-31")  # 参考の「市場 + A1」の学習(phase39 9.4、レビュー 中3 で 2025 だけ)
A1_STAGE = (1.0, 0.5, 0.25)
GAMMA_DEV = 0.104  # 開発期間(2021〜2024)の γ の推定値(phase38 dev.json 0.1041)。「最小限必要な効果」ではない(phase39 9.8)


def forward_bounds(res: dict, look: int) -> dict:
    """その回の片側 (1 − α) の信頼限界(ブートストラップの分位点と、正規近似 γ ± t(開催日数 − 1, 1 − α)·SE_boot)。"""
    from scipy.stats import t as _t

    a = ALPHA[look]
    tq = _t.ppf(1 - a, res["n_days"] - 1)
    return {"alpha": a, "t": float(tq), "lower_boot": res["lower_boot"][str(a)], "lower_norm": res["gamma"] - tq * res["se_boot"],
            "upper_boot": res["upper_boot"][str(a)], "upper_norm": res["gamma"] + tq * res["se_boot"]}


def forward_verdict(res: dict, look: int, missing_rate: float) -> str:
    """前向きの判定の規則(phase39 9.8)。順番: データの欠け → 件数 → 合格 → 逆向き → 判定できない。
    合格 = 2つの下限がどちらも 0 より上。逆向き = 推定 < 0 かつ 2つの上限がどちらも GAMMA_DEV より下
    (「γ が開発期間の推定値以上」を片側 α で退ける)。それ以外は判定できない(1回目なら2回目へ)。"""
    if missing_rate > MAX_MISSING:
        return "判定不能(データの欠け)"
    n, days = res.get("n_races", 0), res.get("n_days", 0)
    if n < MIN_N[look][0] or days < MIN_N[look][1]:
        return "判定不能(件数不足)"
    b = forward_bounds(res, look)
    if b["lower_boot"] > 0 and b["lower_norm"] > 0:
        return "合格(確認できた)"
    if res["gamma"] < 0 and b["upper_boot"] < GAMMA_DEV and b["upper_norm"] < GAMMA_DEV:
        return "逆向き(表示を外す)"
    return "判定できない(区間が 0 も開発期間の γ も含む、または推定が 0 以上で下限が 0 以下)"


def missing_rate(conn, period) -> dict:
    """period の (日, 場) ごとに、12 R に対して DB に無いレースの割合(結果は見ない。races の行の数だけ)。"""
    cnt = defaultdict(int)
    for d, tr in conn.execute("SELECT date, track_code FROM races WHERE date BETWEEN ? AND ?", period):
        cnt[(d, tr)] += 1
    miss = sum(max(0, RACES_PER_DAY - v) for v in cnt.values())
    return {"track_days": len(cnt), "missing_races": miss, "rate": miss / (RACES_PER_DAY * len(cnt)) if cnt else 1.0}


def a1_scores(end: str, start: str = "2021-01-01") -> dict:
    """(race_id, horse_id) → A1 のスコア(本番の既定の汎用の重み、前の日までの履歴、track_bias は v2 と同じく中立)。"""
    from fade_check import materialize
    from keiba_ai import model_v2 as m2
    from keiba_ai.model import HorseRaceAdvisor

    conn = materialize(end=end)
    score = HorseRaceAdvisor().score
    hist = m2.HorseHistoryV2()
    out = {}
    for d, race_ids in m2._races_by_date(conn):
        loaded = []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((race, entries, keys))
            if d < start or m2.is_jump_race(race.get("conditions")):
                continue
            runners, _ = m2.split_runners(entries)
            rk = [k for k, e in zip(keys, entries) if e in runners]
            if len(rk) < 2:
                continue
            for k, f in zip(rk, hist.features_for_race(race, runners, rk)):
                out[(rid, k)] = score({n: f[n] for n in m2.A1_FEATURES})
        hist.update_day(loaded)
    return out


def _ref_X(r, a1: dict):
    vals = [a1.get((r.race_id, x.horse_id)) for x in r.runners]
    if any(v is None for v in vals):
        return None
    return np.column_stack([np.log(np.clip([x.exp3 for x in r.runners], 1e-6, None)),
                            np.log(np.clip([x.q for x in r.runners], 1e-9, None)), np.array(vals, float)])


def run_fit_a1_ref() -> dict:
    """参考の「市場 + A1」の条件付きロジットを 2025 で学習して固定する(1回だけ。2026 は読まない)。"""
    import h009_escape_pressure as hp
    import track_bias_live as tl
    from fade_check import materialize
    import horse_aptitude as ha

    if A1_REF.exists():
        raise RuntimeError(f"{A1_REF} が既にあります(1回だけ)")
    conn = materialize(end=A1_REF_TRAIN[1])
    races = [r for r in ha.load_races(conn, end=A1_REF_TRAIN[1]) if A1_REF_TRAIN[0] <= r.date <= A1_REF_TRAIN[1]]
    ha.market(races, fixed=tl._market())
    a1 = a1_scores(A1_REF_TRAIN[1], start=A1_REF_TRAIN[0])
    Xs, rows = [], []
    for r in races:
        X = _ref_X(r, a1)
        if X is None or sum(1 for x in r.runners if x.finish == 1) != 1:
            continue
        Xs.append(X)
        rows.append(r)
    top = np.full((len(rows), 3), -1, dtype=int)
    st = hp.Stacked(Xs, top)
    for i, (s, r) in enumerate(zip(st.starts, rows)):
        order = sorted((j for j, x in enumerate(r.runners) if x.finish is not None), key=lambda j: (r.runners[j].finish, r.runners[j].number))
        for j, idx in enumerate(order[:3]):
            top[i, j] = s + idx
    st.top = top
    m = hp.fit_cl(st)
    cfg = {"columns": ["log_exp3", "log_qwin", "a1_general"], "coef": m["coef"].tolist(), "mean": m["mean"].tolist(),
           "std": m["std"].tolist(), "train": A1_REF_TRAIN, "races": len(rows), "stage": A1_STAGE, "l2": hp.L2,
           "note": "phase39 9.4 の参考(H006 の前向きの判定の γ_A1)。主の判定には使わない"}
    A1_REF.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return {k: v for k, v in cfg.items() if k not in ("mean", "std")}


def a1_reference(races, meta, rows, period) -> dict:
    """γ_A1(参考)。超過を「3着内 − 市場 + A1 の3着内率」にし、普段の差もその超過から過去だけで作り直す(主は base_A1、
    市場の普段の差を流用する版は感度)。b_day は主と同じ。"""
    import h009_escape_pressure as hp
    import track_bias_live as tl

    if not A1_REF.exists():
        return {"note": "config/track_bias_a1_ref.json が無いので出さない"}
    cfg = json.loads(A1_REF.read_text(encoding="utf-8"))
    model = {"coef": np.array(cfg["coef"]), "mean": np.array(cfg["mean"]), "std": np.array(cfg["std"])}
    a1 = a1_scores(period[1])
    ea1, base_a1 = {}, {}
    sums = defaultdict(lambda: [0.0, 0])
    cur, buf = None, []
    for r in sorted(races, key=lambda r: (r.date, r.race_id)):
        if r.date > period[1]:
            break
        if r.date != cur:
            for k, v in buf:
                sums[k][0] += v
                sums[k][1] += 1
            buf, cur = [], r.date
        if r.date < tl.HIST_FROM:
            continue
        X = _ref_X(r, a1)
        if X is None:
            continue
        p3 = hp.top3_probs(model, [X])[0]
        e = np.array([float(x.top3) for x in r.runners]) - p3
        k = tl.course_key(r)
        s, n = sums[k]
        if period[0] <= r.date:
            ea1[r.race_id] = e
            base_a1[r.race_id] = s / n if n >= tl.MIN_COURSE_N else 0.0
        d = meta.get(r.race_id, (None,))[0]
        top3_ok = sum(1 for x in r.runners if x.finish is not None and x.finish <= 3) == 3
        if top3_ok and not tl.is_straight(d, r.track, r.surface, r.distance):
            buf.append((k, race_slope(e, positions([x.number for x in r.runners]))))
    ra = [{**x, "e": ea1[x["race_id"]], "base": base_a1[x["race_id"]]} for x in rows if x["race_id"] in ea1]
    rb = [{**x, "e": ea1[x["race_id"]]} for x in rows if x["race_id"] in ea1]
    return {"rows_used": len(ra), "rows_main": len(rows), "gamma_A1(普段の差も A1 の超過から)": carry(ra, "b_day", np.random.default_rng(0)),
            "gamma_A1_市場の普段の差を流用(感度)": carry(rb, "b_day", np.random.default_rng(0)),
            "note": "参考。合格・逆向き・判定できないの判断には使わない(phase39 9.4)"}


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


def forward_guard(look: int, today: str) -> None:
    """前向きの判定を走らせてよいかの守り(phase39 9.3)。"""
    period = FORWARD if look == 1 else FORWARD2
    if today <= period[1]:
        raise RuntimeError(f"{look}回目の判定は期間({period[0]}〜{period[1]})が終わった後に1回だけ(途中では計算しない)")
    name = "forward.json" if look == 1 else "forward2.json"
    if (OUT_DIR / name).exists():
        raise RuntimeError(f"{name} が既にあります(1回だけ)")
    if look == 2:
        f1 = OUT_DIR / "forward.json"
        if not f1.exists():
            raise RuntimeError("1回目の判定(forward.json)がまだ無い")
        v = json.loads(f1.read_text(encoding="utf-8"))["verdict"]
        if not (v.startswith("判定できない") or v.startswith("判定不能")):
            raise RuntimeError(f"1回目の判定が「{v}」なので2回目は行わない(予定外の再判定はしない)")


def run_forward(look: int = 1, today: str | None = None) -> dict:
    """前向きの判定(phase39 9章)。1回目 = 2026-10-10〜12-28、2回目 = 2026-10-10〜2027-06-27(1回目が判定できない・判定不能のときだけ)。"""
    import track_bias_live as tl
    from fade_check import materialize

    today = today or _date.today().isoformat()
    forward_guard(look, today)
    period = FORWARD if look == 1 else FORWARD2
    races, meta = tl.history(period[1])
    rows = forward_rows(races, meta, period)
    res = carry(rows, "b_day", np.random.default_rng(0), alphas=(ALPHA[look],))
    miss = missing_rate(materialize(end=period[1]), period)
    verdict = forward_verdict(res, look, miss["rate"])
    out = {"commit": ml.git_head(), "look": look, "period": period, "alpha_one_sided": ALPHA[look], "min_n": MIN_N[look],
           "definition": "普段の差は前日までの過去だけ(phase39 6章 重大1)。判定の規則は phase39 9章",
           "missing": miss, "result": res, "bounds": forward_bounds(res, look) if res.get("n_days", 0) > 1 else None,
           "gamma_dev": GAMMA_DEV, "effect_size": effect_size(rows, "b_day"),
           "placebo(記録だけ)": placebo(rows, "b_day", res["gamma"]) if rows else None,
           "A1_reference(参考、判定に使わない)": a1_reference(races, meta, rows, period),
           "days": sorted({x["date"] for x in rows}), "verdict": verdict,
           "note": "JRA のカレンダーで期間の最後の日が最後の開催日かを確かめて追記する"}
    _write("forward.json" if look == 1 else "forward2.json", out)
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
    elif "--forward2" in argv:
        res = run_forward(2)
    elif "--forward" in argv:
        res = run_forward(1)
    elif "--fit-a1-ref" in argv:
        res = run_fit_a1_ref()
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
