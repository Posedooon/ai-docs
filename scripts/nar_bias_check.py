"""地方での連番(N-H6)と当日の内外の偏り(N-H6a)の検証(reports/phase52_nar_bias_design.md v2、6章を優先)。読み取りのみ・ネットワークなし。

中央の定義・計算をそのまま使う(market_lore_check の H6、track_bias_check の build・carry・placebo・effect_size、
horse_aptitude の load_races・market、track_bias_live の過去だけの普段の差)。中央のスクリプトは変えない。

使い方:
  python scripts/nar_bias_check.py --counts                件数だけ(何度でも可。量は出さない)
  python scripts/nar_bias_check.py --dev                   開発(2023-10-01〜2025-06-30、1回だけ)
  python scripts/nar_bias_check.py --confirm --confirmed   準確認(2025-07-01〜2026-06-30、開発で通ったものだけ、1回だけ・ユーザーの確認の後)
- 対象: 地方のダート(芝 63 レースと帯広は外す)、新馬・5頭未満を除く(load_races の規則)。2026-07-01 以降は読まない。
- 準確認は Stage 1 の追加の参考(期間は phase26・28 で使用済み)。前向きの検定は別の事前登録で決める。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import track_bias_check as tb  # noqa: E402
import track_bias_live as tbl  # noqa: E402
from undervalued_factors import bootstrap, holm  # noqa: E402

NAR_DB = ROOT / "keiba_nar.db"
DEV = ("2023-10-01", "2025-06-30")
CONF = ("2025-07-01", "2026-06-30")
LAST_READ = "2026-06-30"  # 2026-07〜09 は地方モデルの合否の判定のために読まない
WARMUP_END = "2023-12-31"  # 過去だけの普段の差の慣らし(γ の計算から外す)
OUT_DIR = ROOT / "reports" / "phase52_logs"
N_BOOT = 10_000
N_SENS = 1_000
HEAD_GROUPS = ((5, 8), (9, 11), (12, 99))
FAR_DAYS = 7


# ---- 読み込み ------------------------------------------------------------------------
def load(end: str, db: Path = NAR_DB):
    if end > LAST_READ:
        raise RuntimeError("2026-07-01 以降は読まない(地方モデルの判定の期間)")
    conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    races = [r for r in ha.load_races(conn, end=end) if r.surface == "ダート" and r.track != "65"]
    dirs, conds = tb.load_meta(conn)
    return conn, races, dirs, conds


def period_hash(conn, period) -> str:
    """期間の races・entries の行(主キー順)のハッシュ(DB 全体は毎日変わるため。中6)。"""
    h = hashlib.sha256()
    for row in conn.execute("SELECT * FROM races WHERE date BETWEEN ? AND ? ORDER BY race_id", period):
        h.update(repr(row).encode("utf-8"))
    for row in conn.execute("SELECT e.* FROM entries e JOIN races r USING(race_id) WHERE r.date BETWEEN ? AND ? "
                            "ORDER BY e.race_id, e.horse_number", period):
        h.update(repr(row).encode("utf-8"))
    return h.hexdigest()


# ---- 過去だけの普段の差での γ(表示と同じ定義。中1) ---------------------------------------
def past_only(races, period, warmup_end: str = WARMUP_END) -> dict:
    """普段の差 = 前日までの同じ場×芝ダ×距離の r の平均(30 件未満は 0)。γ と |b| の上位 25% の境目。慣らしの期間は γ から外す。"""
    pb = tbl.PastBaseline()
    rows, cur, buf = [], None, []
    for r in sorted(races, key=lambda r: (r.date, r.race_id)):
        if r.date > period[1]:
            break
        if r.date != cur:
            for k, v in buf:
                pb.add(k, v)
            buf, cur = [], r.date
        rr = tbl.race_r(r, False)
        base = pb.base(tbl.course_key(r))
        if r.date >= period[0]:
            rows.append({"race": r, "r": rr, "base": base})
        if rr is not None:
            buf.append((tbl.course_key(r), rr))
    by_day = defaultdict(list)
    for x in rows:
        by_day[(x["race"].date, x["race"].track, x["race"].surface)].append(x)
    num = den = 0.0
    bs = []
    per_day = defaultdict(lambda: [0.0, 0.0])
    for v in by_day.values():
        v.sort(key=lambda x: tb.rnum(x["race"].race_id))
        for i, x in enumerate(v):
            prior = [(y["r"], y["base"]) for y in v[:i] if y["r"] is not None]
            b = tbl.b_day(prior)
            r = x["race"]
            if b is None or r.date <= warmup_end:
                continue
            bs.append(abs(b))
            c = tb.positions([z.number for z in r.runners])
            e = np.array([float(z.top3) - z.exp3 for z in r.runners])
            y = e - x["base"] * c
            a, d = float((b * c * y).sum()), float(((b * c) ** 2).sum())
            num += a
            den += d
            per_day[r.date][0] += a
            per_day[r.date][1] += d
    if not den:
        return {"n_races": 0}
    arr = np.array(list(per_day.values()))
    gb = bootstrap(arr, np.random.default_rng(0), N_SENS)
    gb = gb[:, 0] / gb[:, 1]
    return {"gamma": num / den, "ci95": [float(np.quantile(gb, 0.025)), float(np.quantile(gb, 0.975))],
            "strong_abs_b": float(np.quantile(bs, 0.75)), "n_races": len(bs), "n_days": len(per_day)}


# ---- 感度(中7) -----------------------------------------------------------------------
def carry_blocks(rs: list[dict], key: str, block, n_boot: int = N_SENS) -> dict:
    """carry と同じ γ を、別のブロック(例: 場×週)で区間を作る。"""
    sel = [x for x in rs if x.get(key) is not None]
    acc = defaultdict(lambda: [0.0, 0.0])
    for x in sel:
        xx = x[key] * x["c"]
        y = x["e"] - x["base"] * x["c"]
        acc[block(x)][0] += float((xx * y).sum())
        acc[block(x)][1] += float((xx * xx).sum())
    arr = np.array(list(acc.values()))
    g = float(arr[:, 0].sum() / arr[:, 1].sum())
    gb = bootstrap(arr, np.random.default_rng(0), n_boot)
    gb = gb[:, 0] / gb[:, 1]
    return {"gamma": g, "n_blocks": len(acc), "ci95": [float(np.quantile(gb, 0.025)), float(np.quantile(gb, 0.975))]}


def track_week(x: dict) -> tuple:
    y, w, _ = _date.fromisoformat(x["date"]).isocalendar()
    return (x["track"], y, w)


def placebo_far(rs: list[dict], key: str, gamma: float, n: int = tb.N_PLACEBO, seed: int = 0, min_days: int = FAR_DAYS) -> dict:
    """参考の偽の割り当て: 同じ場×芝ダ×年の中で、min_days 日以上離れた日の b を当てる(地方の連続開催で近い日が当たらないように)。"""
    rng = np.random.default_rng(seed)
    sel = [x for x in rs if x.get(key) is not None]
    groups = defaultdict(lambda: defaultdict(list))
    for i, x in enumerate(sel):
        groups[(x["track"], x["surface"], x["date"][:4])][x["date"]].append(i)
    cy = np.array([float((x["c"] * (x["e"] - x["base"] * x["c"])).sum()) for x in sel])
    cc = np.array([float((x["c"] * x["c"]).sum()) for x in sel])
    b = np.array([x[key] for x in sel])
    R = np.array([x["R"] for x in sel])
    out = []
    for _ in range(n):
        num = den = 0.0
        for days in groups.values():
            ds = sorted(days)
            od = [_date.fromisoformat(d).toordinal() for d in ds]
            for i, d in enumerate(ds):
                far = [j for j in range(len(ds)) if abs(od[j] - od[i]) >= min_days]
                if not far:
                    continue
                src = days[ds[far[rng.integers(len(far))]]]
                by_r = {R[j]: j for j in src}
                for j in days[d]:
                    bj = b[by_r[R[j]]] if R[j] in by_r else b[src[rng.integers(len(src))]]
                    num += bj * cy[j]
                    den += bj * bj * cc[j]
        out.append(num / den if den else 0.0)
    out = np.array(out)
    return {"n": n, "min_days": min_days, "q025": float(np.quantile(out, 0.025)), "q975": float(np.quantile(out, 0.975)),
            "mean": float(out.mean()), "outside": bool(gamma > np.quantile(out, 0.975) or gamma < np.quantile(out, 0.025))}


def h6_by_head(races, period, fit_period) -> dict:
    """N-H6 の感度(中8): 頭数の群ごとに λ を当てはめた期待での S の超過。races の期待を書き換えるので最後に呼ぶ。"""
    out = {}
    for lo, hi in HEAD_GROUPS:
        sub = [r for r in races if lo <= len(r.runners) <= hi]
        if not sub:
            continue
        mk = ha.market(sub, fit_period=fit_period)
        h6 = ml.h6_rows(sub, period, (mk["lam2"], mk["lam3"]))
        if h6:
            out[f"{lo}-{hi}頭"] = ml.block_mean_ci(np.array([x["S"] - x["E"] for x in h6]), [x["date"] for x in h6],
                                                  np.random.default_rng(0), N_SENS)
    return out


# ---- モード ------------------------------------------------------------------------------
def _write(name: str, obj: dict) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _guard(name: str) -> None:
    """1回だけ(中6): 開始の印か出力があれば止まる。"""
    if (OUT_DIR / f"{name}.json").exists() or (OUT_DIR / f"{name}.started").exists():
        raise RuntimeError(f"{name} は既に開始・実行済み(1回だけ)")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"{name}.started").write_text(json.dumps({"commit": ml.git_head()}), encoding="utf-8")


def run_counts(db: Path = NAR_DB) -> dict:
    conn, races, dirs, conds = load(CONF[1], db)
    ha.market(races, fit_period=DEV)  # 件数のため(量は出さない)
    out = {"commit": ml.git_head()}
    for name, per in (("dev", DEV), ("confirm", CONF)):
        rs = tb.build(races, per, dirs, conds)["races"]
        h6 = [r for r in races if per[0] <= r.date <= per[1]
              and sum(1 for x in r.runners if x.finish is not None and x.finish <= 3) == 3]
        out[name] = {"races": len(rs), "h6_races": len(h6), "b_day_races": sum(1 for x in rs if x["b_day"] is not None),
                     "b_day_horses": sum(len(x["c"]) for x in rs if x["b_day"] is not None),
                     "b_day_days": len({x["date"] for x in rs if x["b_day"] is not None}), **tb.r_checks(races, per)}
    _write("counts.json", out)
    return out


def run_dev(db: Path = NAR_DB) -> dict:
    _guard("dev")
    conn, races, dirs, conds = load(DEV[1], db)
    mk = ha.market(races, fit_period=DEV)
    res, pv = {}, {}
    # N-H6 連番
    h6 = ml.h6_rows(races, DEV, (mk["lam2"], mk["lam3"]))
    dates = [x["date"] for x in h6]
    res["N-H6"] = {"S_excess": ml.block_mean_ci(np.array([x["S"] - x["E"] for x in h6]), dates, np.random.default_rng(0)),
                   "S_actual_mean": float(np.mean([x["S"] for x in h6])), "S_expected_mean": float(np.mean([x["E"] for x in h6]))}
    pv["N-H6"] = res["N-H6"]["S_excess"]["p_two_sided"]
    # N-H6a 当日の偏り(普段の差はその日を除く、中央と同じ)
    rs = tb.build(races, DEV, dirs, conds)["races"]
    res["N-H6a"] = tb.carry(rs, "b_day", np.random.default_rng(0))
    pv["N-H6a"] = res["N-H6a"]["p_two_sided"]
    hp = holm(pv)
    plc = tb.placebo(rs, "b_day", res["N-H6a"]["gamma"])
    rs_sd = tb.build(races, DEV, dirs, conds, same_distance=True)["races"]
    sens_a = {"same_distance_b": tb.carry(rs_sd, "b_day", np.random.default_rng(0), N_SENS),
              "track_week_block": carry_blocks(rs, "b_day", track_week),
              "placebo_far(参考)": placebo_far(rs, "b_day", res["N-H6a"]["gamma"]),
              "past_only(表示の定義)": past_only(races, DEV)}
    ref = {"N-H6": {}, "N-H6a": {"effect_size": tb.effect_size(rs, "b_day")}}
    cond = [(x["S"] - x["Ec"], x["date"]) for x in h6 if x["Ec"] is not None]
    ref["N-H6"]["S_excess_given_spread"] = ml.block_mean_ci(np.array([c[0] for c in cond]), [c[1] for c in cond], np.random.default_rng(0), N_SENS)
    ref["N-H6"]["adj_excess"] = ml.block_mean_ci(np.array([x["adj"] - x["Eadj"] for x in h6]), dates, np.random.default_rng(0), N_SENS)
    for z in ("inner", "outer", "other"):
        sub = [x for x in h6 if x["zone"] == z]
        if sub:
            ref["N-H6"][f"zone_{z}"] = ml.block_mean_ci(np.array([x["S"] - x["E"] for x in sub]), [x["date"] for x in sub],
                                                        np.random.default_rng(0), N_SENS)
    for t in sorted({x["track"] for x in rs}):
        ref["N-H6a"][f"場{t}"] = tb.carry([x for x in rs if x["track"] == t], "b_day", np.random.default_rng(0), N_SENS)
    ref["N-H6a"]["9頭以下"] = tb.carry([x for x in rs if len(x["c"]) <= 9], "b_day", np.random.default_rng(0), N_SENS)
    ref["N-H6a"]["10頭以上"] = tb.carry([x for x in rs if len(x["c"]) >= 10], "b_day", np.random.default_rng(0), N_SENS)
    sens_6 = {"head_group_lambda": h6_by_head(races, DEV, DEV)}  # races の期待を書き換えるので最後
    g = res["N-H6a"]["gamma"]
    same_a = all(v["gamma"] * g > 0 for k, v in sens_a.items() if k in ("same_distance_b", "past_only(表示の定義)") and "gamma" in v)
    verdict = {
        "N-H6": "開発で通過(準確認へ)" if hp["N-H6"] else "超過なし(開発)",
        "N-H6a": ("開発で通過(準確認へ)" if hp["N-H6a"] and plc["outside"] and same_a
                  else "Holm は通ったが偽の割り当て・感度の条件を満たさない" if hp["N-H6a"] else "超過なし(開発)")}
    n_ref = sum(len(v) for v in ref.values()) + len(sens_6["head_group_lambda"]) + len(sens_a)
    out = {"commit": ml.git_head(), "period": DEV, "data_sha256": period_hash(conn, DEV), "market": mk, "results": res,
           "holm": hp, "placebo": plc, "sensitivity": {"N-H6a": sens_a, "N-H6": sens_6}, "reference(合否を変えない)": ref,
           "exploration_scale": {"primary": 2, "reference_and_sensitivity": n_ref}, "verdict": verdict,
           "note": "地方の開発(Stage 1)。準確認は通ったものだけ・ユーザーの確認の後。前向きは別の事前登録"}
    _write("dev.json", out)
    (OUT_DIR / "dev.started").unlink(missing_ok=True)
    return out


def run_confirm(confirmed: bool, db: Path = NAR_DB) -> dict:
    dev = json.loads((OUT_DIR / "dev.json").read_text(encoding="utf-8"))
    passed = [h for h, v in dev["verdict"].items() if v.startswith("開発で通過")]
    if not passed:
        raise RuntimeError("開発で通った仮説が無いので準確認はしない")
    if not confirmed:
        raise RuntimeError("準確認はユーザーの確認の後に --confirmed を付けて実行する")
    _guard("confirm")
    conn, races, dirs, conds = load(CONF[1], db)
    ha.market(races, fixed=dev["market"])
    res = {}
    if "N-H6" in passed:
        h6 = ml.h6_rows(races, CONF, (dev["market"]["lam2"], dev["market"]["lam3"]))
        m = ml.block_mean_ci(np.array([x["S"] - x["E"] for x in h6]), [x["date"] for x in h6], np.random.default_rng(1))
        sign = 1 if dev["results"]["N-H6"]["S_excess"]["mean"] > 0 else -1
        res["N-H6"] = {**m, "pass": (m["ci90"][0] > 0) if sign > 0 else (m["ci90"][1] < 0)}
    if "N-H6a" in passed:
        rs = tb.build(races, CONF, dirs, conds)["races"]
        m = tb.carry(rs, "b_day", np.random.default_rng(1))
        sign = 1 if dev["results"]["N-H6a"]["gamma"] > 0 else -1
        res["N-H6a"] = {**m, "pass": (m["ci90"][0] > 0) if sign > 0 else (m["ci90"][1] < 0),
                        "effect_size": tb.effect_size(rs, "b_day")}
    out = {"commit": ml.git_head(), "period": CONF, "data_sha256": period_hash(conn, CONF), "results": res,
           "note": "Stage 1 の追加の参考(期間は phase26・28 で使用済み)。合格 = 開発の向きの片側 95% の下限が 0 を超える"}
    _write("confirm.json", out)
    (OUT_DIR / "confirm.started").unlink(missing_ok=True)
    return out


def display_stage(out_dir: Path = OUT_DIR) -> dict:
    """参考表示の段階(6章 中2、事前に固定): summary(結果の要約だけ)/ full(側と Δ)/ hidden(欄を出さない)。"""
    try:
        conf = json.loads((out_dir / "confirm.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        conf = None
    try:
        dev = json.loads((out_dir / "dev.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        dev = None
    po = (dev or {}).get("sensitivity", {}).get("N-H6a", {}).get("past_only(表示の定義)", {})
    base = {"gamma": po.get("gamma"), "strong_abs_b": po.get("strong_abs_b"), "market": (dev or {}).get("market")}
    if conf is not None:
        r = conf.get("results", {}).get("N-H6a")
        if r is not None and r.get("pass"):
            return {"stage": "full", **base}
        return {"stage": "hidden", **base}
    if dev is not None and not dev["verdict"]["N-H6a"].startswith("開発で通過"):
        return {"stage": "summary", "note": "地方の開発では確認できていない", **base}
    return {"stage": "summary", **base}


def main(argv: list[str]) -> None:
    if "--counts" in argv:
        print(json.dumps(run_counts(), ensure_ascii=False, indent=1))
    elif "--dev" in argv:
        out = run_dev()
        print(json.dumps({"verdict": out["verdict"], "holm": out["holm"]}, ensure_ascii=False, indent=1))
    elif "--confirm" in argv:
        out = run_confirm("--confirmed" in argv)
        print(json.dumps({k: v.get("pass") for k, v in out["results"].items()}, ensure_ascii=False))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
