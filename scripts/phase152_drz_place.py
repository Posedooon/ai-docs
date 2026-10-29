"""phase152: 単勝から複勝の公正価格を作り、割安な複勝を見る(Dr. Z 型、中央 2021-01〜2023-09、Stage 1 の探索)。

    uv run python scripts/phase152_drz_place.py counts    # 結果を読まない。2020 で M-a を固定し、印・対照の件数と指紋を出し candidates.json を作る
    uv run python scripts/phase152_drz_place.py dry-run   # 結果を読まない。帰無(複勝の市場が正しい)10 種と、期待回収率 1.10 の検出力 200 回
    uv run python scripts/phase152_drz_place.py run       # 1 回だけ。コード・candidates がコミット済みで台帳に sha256 があり、dry-run が合格のとき

v = e3 × place_low(T−10 の複勝の最低)。e3 は 2020 の T−10 と結果で当てはめた M-a(窓の外)を窓の T−10 に当てた 3着内の見込み。
主 = 印(v ≥ 1.0)の複勝の回収率(確定の払戻)、比べ = 同じレース × 同じ単勝の帯で v < 0.9 の重み付けた対照。設計 reports/phase152_drz_place_design.md。
読む物は phase146 と同じ(keiba_hist・keiba_jv_odds の odds_ts・post_times.json)。日付の上限 2023-09-30。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402

LOGS = ROOT / "reports" / "phase152_logs"
CANDS = LOGS / "candidates.json"
THIS = Path(__file__).resolve()
SEED = 152
FIT_YEAR = ("2020-01-01", "2020-12-31")  # M-a の母数を当てはめる年(窓の外)
V_MAIN = 1.0
V_CTRL_MAX = 0.9
TOP_SHARE = 0.10
MIN_SUM_E3 = 50.0  # 主の印の Σe3 がこれ未満なら主を上位 10% に繰り上げる(結果を読まずに決まる)
V_BANDS = ((0.0, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.0), (1.0, math.inf))
PLACE_FLAGS = ("ok", "cap")
MIN_RUNNERS = 8  # 出走が 7 頭以下(2着まで)のレースは外す
MAX_WIN_ODDS = 50.0  # v1.2: T−10 の単勝がこれ以上の馬は印にも対照にもしない(v1.1 の dry-run で検出力不足。結果を読む前の変更)
ALT_ROI = 1.10  # 検出力の対立: 印の期待回収率
DRY_SEEDS = tuple(range(1, 11))
POWER_SIMS = 200
POWER_BOOT = 500
DRY_CRITERIA = {"null_keep_max": 1, "null_cover_min": 8, "power_min": 0.5}

CANDIDATES = {
    "version": "phase152 v1.2",
    "ledger": "H110",
    "max_win_odds": f"T−10 の単勝 {MAX_WIN_ODDS} 倍以上の馬は印・対照から外す(v1.1 の dry-run 検出力 0.295 の後、結果を読む前の変更。再試は 1 回だけ)",
    "window": list(pr.WINDOW), "date_cap": pr.DATE_CAP, "fit_year": list(FIT_YEAR),
    "population": "phase146 と同じ(平地・予定の時刻が 1 つ・T−10 で生きている馬 ≥ 8)。複勝の値段(place_low・place_high、印 ok/cap)の無い馬は外す。"
                  "出走が 7 頭以下になったレースは run で外す",
    "market": "M-a(1÷単勝の正規化 → Harville λ2・λ3 → 3着内のロジスティック校正 → 合計 3)。母数は 2020 の T−10 と 2020 の結果で当てはめ、"
              "counts で固定(下の ma_2020)。窓では当てるだけ",
    "v": "e3 × place_low(T−10 の複勝の最低)。副: place_low と place_high の幾何平均",
    "mark_main": f"v ≥ {V_MAIN}(counts で印の Σe3 < {MIN_SUM_E3} なら v の上位 {int(TOP_SHARE * 100)}% に繰り上げ。繰り上げは main_rule に書く)",
    "mark_sub": f"v の上位 {int(TOP_SHARE * 100)}%(閾値は counts で固定)",
    "control": f"同じレース × 同じ T−10 の単勝の帯(<5・5〜10・10〜20・20〜50・≥50)で v < {V_CTRL_MAX}。組ごとに対照の e3 の合計を印にそろえる重み。対照 0 頭の組の印は外す",
    "metric": f"主 = 印の複勝の回収率(100 円均等・確定払戻・T−10 後の取消は返還・競走中止は負け)。比べ = 印 ÷ 重み付けた対照(開催日ブロックのブートストラップ 95%、{pr.N_BOOT} 回、seed {SEED})",
    "keep_rule": f"比の 95% 区間の下限 > 1 かつ 印の回収率の点 ≥ {V_MAIN}",
    "list_rule": "印の回収率の 95% 上限 < 1.0 なら回収率の筋なし",
    "dry_run": {"null": "複勝の市場が正しい: 幾何平均の逆数を 3 に正規化した重みでレースごとに 3 頭を順に引く。払戻は幾何平均",
                "null_seeds": list(DRY_SEEDS), "alt_roi": ALT_ROI, "power_sims": POWER_SIMS, "criteria": DRY_CRITERIA},
    "secondary": "3着内の R(印・対照、2020 の M-a と窓で当てた M-a)、v の帯・年・単勝の帯ごとの回収率、幾何平均の v の印、上位 10%、単勝の回収率、最高額 1 件を除いた値",
    "after": "残す → 名簿(14.5)と Forward の登録の相談だけ、表示に出さない。落ちる → H110 P-終了、2024 で見直さない、副から新しい仮説を立てない",
}


# ---- 値段・見込み -------------------------------------------------------------------
def place_price(r: pr.Race, n: int) -> tuple[float, float] | None:
    """T−10 の複勝の (最低, 幾何平均)。印が ok/cap でない・値が無い馬は None。"""
    h = (r.t10_raw or {}).get(n) or {}
    lo, hi = h.get("place_low"), h.get("place_high")
    fl = h.get("place_flag") or ("ok" if lo is not None else "blank")
    if fl not in PLACE_FLAGS or lo is None or lo <= 0:
        return None
    hi = hi if hi and hi >= lo else lo
    return float(lo), float(math.sqrt(lo * hi))


def e3_fixed(r: pr.Race, par: dict) -> dict[int, float]:
    """固定した M-a の母数で、T−10 の単勝から 3着内の見込み(合計 3)。"""
    q = pr.normalize(r.t10)
    raw = pr.harville_top3(q, par["lam2"], par["lam3"])
    e3, _ew = pr.apply_ma(q, raw, par)
    return e3


def v_values(r: pr.Race, e3: dict[int, float], geo: bool = False) -> dict[int, float]:
    out = {}
    for n, e in e3.items():
        pp = place_price(r, n)
        if pp is not None:
            out[n] = e * (pp[1] if geo else pp[0])
    return out


def v_band(v: float) -> int:
    for k, (lo, hi) in enumerate(V_BANDS):
        if lo <= v < hi:
            return k
    return len(V_BANDS) - 1


def top_threshold(vals: list[float], share: float = TOP_SHARE) -> float:
    return float(np.quantile(np.array(vals, float), 1.0 - share)) if vals else math.inf


# ---- 印・対照 -------------------------------------------------------------------
@dataclass
class Group:
    race: pr.Race
    band: int
    mark: list[int] = field(default_factory=list)
    ctrl: list[int] = field(default_factory=list)


def race_groups(r: pr.Race, e3: dict[int, float], v: dict[int, float], thr: float) -> tuple[list[Group], Counter]:
    """同じレース × 同じ T−10 の単勝の帯。印 = v ≥ thr、対照 = v < V_CTRL_MAX。対照 0 頭の組の印は外す。"""
    c = Counter()
    by_band: dict[int, Group] = {}
    for n in e3:
        if r.t10[n] >= MAX_WIN_ODDS:
            c["over_max_win_odds"] += 1
            continue
        if n not in v:
            c["no_place_price"] += 1
            continue
        g = by_band.setdefault(pr.band_of(r.t10[n]), Group(r, pr.band_of(r.t10[n])))
        if v[n] >= thr:
            g.mark.append(n); c["mark"] += 1
        elif v[n] < V_CTRL_MAX:
            g.ctrl.append(n); c["ctrl"] += 1
    groups = []
    for g in by_band.values():
        if not g.mark:
            continue
        if not g.ctrl:
            c["mark_without_control"] += len(g.mark)
            continue
        groups.append(g)
    return groups, c


def weighted_rows(groups: list[Group], e3s: dict[str, dict[int, float]], pays: dict[str, dict[int, float | None]],
                  real_runners: dict[str, int] | None = None) -> tuple[list, list, Counter]:
    """(印の行, 重み付けた対照の行, 件数)。行 = (開催日, 払戻, 賭け金)。pays[rid][n] = 払戻(円、外れは 0、返還は None)。
    real_runners があれば出走 < MIN_RUNNERS のレースを外す。"""
    mrows, crows, c = [], [], Counter()
    for g in groups:
        r = g.race
        if real_runners is not None and real_runners.get(r.rid, 0) < MIN_RUNNERS:
            c["race_under_8_runners"] += 1
            continue
        pay = pays.get(r.rid, {})
        e = e3s[r.rid]
        mk = [n for n in g.mark if pay.get(n) is not None]
        ct = [n for n in g.ctrl if pay.get(n) is not None]
        c["refunded"] += (len(g.mark) - len(mk)) + (len(g.ctrl) - len(ct))
        if not mk:
            continue
        if not ct:
            c["mark_without_control"] += len(mk)
            continue
        w = sum(e[n] for n in mk) / sum(e[n] for n in ct)
        mrows += [(r.date, float(pay[n]), 100.0) for n in mk]
        crows += [(r.date, w * float(pay[n]), w * 100.0) for n in ct]
        c["mark"] += len(mk); c["ctrl"] += len(ct)
    return mrows, crows, c


def stats(groups, e3s, pays, rng, real_runners=None, n_boot: int = pr.N_BOOT) -> dict:
    mr, cr, c = weighted_rows(groups, e3s, pays, real_runners)
    a = pr.ratio_ci(mr, rng, n_boot)
    ctl = pr.ratio_ci(cr, rng, n_boot)
    rel = pr.paired_ratio_ci(mr, cr, rng, n_boot)
    keep = bool(a.get("R") is not None and a["R"] >= V_MAIN and rel.get("ci95") and rel["ci95"][0] > 1.0)
    mx = max((p for _d, p, _s in mr), default=0.0)
    S = sum(s for _d, _p, s in mr); P = sum(p for _d, p, _s in mr)
    return {"mark": a, "control_weighted": ctl, "mark_over_control": rel, "keep": keep, "counts": dict(c),
            "roi_without_max": round((P - mx) / S, 4) if S > 0 else None}


# ---- 払戻(本物・帰無) -------------------------------------------------------------------
def real_pays(r: pr.Race) -> tuple[dict[int, float | None], int]:
    """本物: 複勝の払戻(円)。T−10 の後の取消は None(返還)。(払戻, 出走頭数)。"""
    out = {}
    for n in r.t10:
        o = pr.outcome(r, n)
        out[n] = None if o is None else float(r.pay.get("複勝", {}).get(str(n), 0))
    runners = sum(1 for x in r.runners.values() if not x.scratched)
    return out, runners


def null_weights(r: pr.Race) -> dict[int, float]:
    """帰無: 複勝の市場が正しい。幾何平均の逆数を 3 に正規化(上限 0.999)。"""
    inv = {n: 1.0 / pp[1] for n in r.t10 if (pp := place_price(r, n)) is not None}
    s = sum(inv.values())
    if s <= 0:
        return {}
    return {n: min(0.999, 3.0 * x / s) for n, x in inv.items()}


def simulate_pays(r: pr.Race, rng: np.random.Generator, boost: set[int] | None = None, factor: float = 1.0) -> dict[int, float | None]:
    """帰無の重み(boost の馬は factor 倍)でレースごとに 3 頭を順に引き、当たりの払戻は幾何平均 × 100 円。結果・取消は読まない。"""
    w = null_weights(r)
    if len(w) < 3:
        return {}
    nums = list(w)
    p = np.array([w[n] * (factor if boost and n in boost else 1.0) for n in nums])
    hits = []
    for _ in range(3):
        k = int(rng.choice(len(nums), p=p / p.sum()))
        hits.append(nums[k]); p[k] = 0.0
    return {n: (place_price(r, n)[1] * 100.0 if n in hits else 0.0) for n in nums}


# ---- 読み込み -------------------------------------------------------------------
def place_fingerprint(pop: list[pr.Race]) -> str:
    rows = [[r.rid, sorted((n, pp[0], (r.t10_raw.get(n) or {}).get("place_high")) for n in r.t10 if (pp := place_price(r, n)) is not None)]
            for r in sorted(pop, key=lambda x: x.rid)]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def fit_ma_2020(hist, jv) -> dict:
    """2020 の T−10 と 2020 の結果で M-a の母数を当てはめる(窓の外)。"""
    races = pr.load_races(hist, *FIT_YEAR)
    pr.attach_post(races)
    pr.attach_odds(jv, races, with_tstar=False)
    pr.attach_results(hist, races)
    pop = [r for r in races.values() if r.main_pop()]
    outcomes = {r.rid: pr.real_outcome(r) for r in pop}
    par, _exp = pr.expectations(pop, "t10", outcomes)
    par["n_races_2020"] = len(pop)
    return par


def build(dry: bool):
    races, hist, jv = pr.load_window(with_tstar=False)  # 取得中(jvlink.lock)なら開かずに止まる
    pr.check_input_same(races)  # phase146 の S0 と同じ 0B41 の入力か
    if dry:
        pr.attach_ids(hist, races)
    else:
        pr.attach_results(hist, races)
    pop = [r for r in races.values() if r.main_pop()]
    if CANDS.exists():
        par = json.loads(CANDS.read_text(encoding="utf-8"))["ma_2020"]
    else:
        par = fit_ma_2020(hist, jv)
    e3s = {r.rid: e3_fixed(r, par) for r in pop}
    vs = {r.rid: v_values(r, e3s[r.rid]) for r in pop}
    return races, hist, jv, pop, par, e3s, vs


def make_groups(pop, e3s, vs, thr: float) -> tuple[list[Group], Counter]:
    groups, cnt = [], Counter()
    for r in pop:
        gs, c = race_groups(r, e3s[r.rid], vs[r.rid], thr)
        groups += gs; cnt.update(c)
    return groups, cnt


def meta(extra: dict | None = None) -> dict:
    m = pr.meta(extra)
    m["script_sha256"] = pr.sha256_file(THIS)
    m["phase146_retro_sha256"] = pr.sha256_file(ROOT / "scripts" / "phase146_retro.py")
    m["candidates_sha256"] = pr.sha256_file(CANDS) if CANDS.exists() else None
    return m


def write(out: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: v for k, v in obj.items() if k != "detail"}, ensure_ascii=False, indent=1, default=float)[:8000])


def check_place_same(pop) -> str:
    fp = place_fingerprint(pop)
    ref = json.loads((LOGS / "counts.json").read_text(encoding="utf-8"))["place_fingerprint"]
    if fp != ref:
        raise SystemExit(f"複勝の値段の入力が counts と違う({fp[:16]} ≠ {ref[:16]})。止める")
    return fp


# ---- 段 -------------------------------------------------------------------
def cmd_counts() -> int:
    out = LOGS / "counts.json"
    if out.exists():
        raise SystemExit("counts.json が既にある")
    races, hist, jv, pop, par, e3s, vs = build(dry=True)
    all_v = [v for r in pop for n, v in vs[r.rid].items() if r.t10[n] < MAX_WIN_ODDS]
    thr_top = top_threshold(all_v)
    g_main, c_main = make_groups(pop, e3s, vs, V_MAIN)
    sum_e3_main = sum(e3s[g.race.rid][n] for g in g_main for n in g.mark)
    main_rule = "v>=1.0" if sum_e3_main >= MIN_SUM_E3 else f"top{int(TOP_SHARE * 100)}"
    thr_main = V_MAIN if main_rule == "v>=1.0" else thr_top
    groups, cnt = (g_main, c_main) if main_rule == "v>=1.0" else make_groups(pop, e3s, vs, thr_top)
    by_year, by_band, by_vband = Counter(), Counter(), Counter()
    for g in groups:
        by_year[g.race.year] += len(g.mark); by_band[g.band] += len(g.mark)
    for v in all_v:
        by_vband[v_band(v)] += 1
    no_price_races = sum(1 for r in pop if not vs[r.rid])
    cands = dict(CANDIDATES, ma_2020={k: v for k, v in par.items() if k != "_raws"}, top_threshold=round(thr_top, 6),
                 main_rule=main_rule, main_threshold=thr_main)
    if not CANDS.exists():
        LOGS.mkdir(parents=True, exist_ok=True)
        CANDS.write_text(json.dumps(cands, ensure_ascii=False, indent=1), encoding="utf-8")
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races)}), "place_fingerprint": place_fingerprint(pop),
                "races": len(pop), "horses_with_price": len(all_v), "races_without_price": no_price_races,
                "main_rule": main_rule, "main_threshold": thr_main, "top_threshold": thr_top,
                "marks": cnt.get("mark", 0), "controls": cnt.get("ctrl", 0), "marks_without_control": cnt.get("mark_without_control", 0),
                "no_place_price_horses": cnt.get("no_place_price", 0), "sum_e3_marks_v1": round(sum_e3_main, 2),
                "marks_v1": c_main.get("mark", 0), "marks_by_year": dict(sorted(by_year.items())), "marks_by_win_band": dict(sorted(by_band.items())),
                "v_distribution": {f"band{k}": n for k, n in sorted(by_vband.items())},
                "v_quantiles": {q: round(float(np.quantile(all_v, q)), 4) for q in (0.5, 0.9, 0.95, 0.99)} if all_v else {},
                "ma_2020": cands["ma_2020"]})
    return 0


def cmd_dry_run() -> int:
    out = LOGS / "dry_run.json"
    races, hist, jv, pop, par, e3s, vs = build(dry=True)
    check_place_same(pop)
    cand = json.loads(CANDS.read_text(encoding="utf-8"))
    groups, cnt = make_groups(pop, e3s, vs, cand["main_threshold"])
    runs, keeps, cover, null_roi = {}, 0, 0, []
    for seed in DRY_SEEDS:
        rng_sim = np.random.default_rng(SEED * 1000 + seed)
        pays = {r.rid: simulate_pays(r, rng_sim) for r in pop}
        s = stats(groups, e3s, pays, np.random.default_rng(SEED + seed))
        rel = s["mark_over_control"].get("ci95")
        cov = bool(rel and rel[0] <= 1.0 <= rel[1])
        keeps += s["keep"]; cover += cov
        null_roi.append(s["mark"].get("R") or 0.0)
        runs[f"null_{seed}"] = {"roi": s["mark"].get("R"), "ctrl": s["control_weighted"].get("R"), "rel": s["mark_over_control"].get("ratio"),
                                "keep": s["keep"], "covers_1": cov}
    base = float(np.mean(null_roi)) if null_roi else 0.0
    factor = ALT_ROI / base if base > 0 else None
    marks = defaultdict(set)
    for g in groups:
        marks[g.race.rid].update(g.mark)
    passes, rois = 0, []
    if factor:
        for s_ in range(POWER_SIMS):
            rng_sim = np.random.default_rng(SEED * 100000 + s_)
            pays = {r.rid: simulate_pays(r, rng_sim, marks.get(r.rid, set()), factor) for r in pop}
            s = stats(groups, e3s, pays, np.random.default_rng(s_), n_boot=POWER_BOOT)
            passes += s["keep"]; rois.append(s["mark"].get("R") or 0.0)
    power = passes / POWER_SIMS
    verdict = {"null_keep": keeps, "null_cover": cover, "null_roi_mean": round(base, 4), "alt_factor": factor, "power_at_alt": power,
               "criteria": DRY_CRITERIA,
               "pass": keeps <= DRY_CRITERIA["null_keep_max"] and cover >= DRY_CRITERIA["null_cover_min"] and power >= DRY_CRITERIA["power_min"]}
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races), "dry_run": True}), "runs": runs,
                "power": {"sims": POWER_SIMS, "boot": POWER_BOOT, "passes": passes, "roi_mean": float(np.mean(rois)) if rois else None},
                "verdict": verdict})
    return 0 if verdict["pass"] else 3


def guard_run(out: Path) -> dict:
    if out.exists():
        raise SystemExit("run.json が既にある(1 回だけ)")
    for p in (THIS, CANDS, ROOT / "scripts" / "phase146_retro.py"):
        if not pr.committed_clean(p):
            raise SystemExit(f"{p.relative_to(ROOT).as_posix()} がコミットされていないか変更がある")
    prefix = pr.sha256_file(CANDS)[:16]
    if prefix not in pr.LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"oos_ledger に candidates の sha256 の先頭 {prefix} を書いた開始の行が無い")
    dry = LOGS / "dry_run.json"
    v = json.loads(dry.read_text(encoding="utf-8"))["verdict"] if dry.exists() else None
    if not v or not v["pass"]:
        raise SystemExit(f"dry_run.json の合否が通っていない(検出力不足なら回さない): {v}")
    return v


def r3_rows(groups, e3s, outcomes, which: str, real_runners) -> tuple[list, list]:
    """3着内の R の行(印・重み付けた対照)。which = e3s のキー。"""
    mr, cr = [], []
    for g in groups:
        r = g.race
        if real_runners.get(r.rid, 0) < MIN_RUNNERS or r.rid not in outcomes:
            continue
        fl = outcomes[r.rid]["flags"]; e = e3s[r.rid]
        mk = [n for n in g.mark if n in fl and n in e]; ct = [n for n in g.ctrl if n in fl and n in e]
        if not mk or not ct:
            continue
        w = sum(e[n] for n in mk) / sum(e[n] for n in ct)
        mr += [(r.date, float(fl[n][0]), e[n]) for n in mk]
        cr += [(r.date, w * float(fl[n][0]), w * e[n]) for n in ct]
    return mr, cr


def cmd_run() -> int:
    out = LOGS / "run.json"
    v = guard_run(out)
    races, hist, jv, pop, par, e3s, vs = build(dry=False)
    check_place_same(pop)
    cand = json.loads(CANDS.read_text(encoding="utf-8"))
    pays, runners = {}, {}
    for r in pop:
        pays[r.rid], runners[r.rid] = real_pays(r)
    rng = np.random.default_rng(SEED)
    groups, cnt = make_groups(pop, e3s, vs, cand["main_threshold"])
    main = stats(groups, e3s, pays, rng, runners)
    no_path = bool(main["mark"].get("ci95") and main["mark"]["ci95"][1] < 1.0)
    result = "切る(P-終了)" if not main["keep"] else ("残るが回収率の筋なし" if no_path else "残る(名簿と Forward の相談だけ。表示に出さない)")
    outcomes = {r.rid: pr.real_outcome(r) for r in pop}
    par_w, exp_w = pr.expectations(pop, "t10", outcomes)
    e3_window = {rid: e for rid, (e, _w) in exp_w.items()}
    rng2 = np.random.default_rng(SEED + 1)
    detail = {"market_2020": {k: x for k, x in par.items() if k != "_raws"}, "market_window": par_w,
              "top3_R_2020_ma": {k: pr.ratio_ci(rows, rng2) for k, rows in zip(("mark", "control"), r3_rows(groups, e3s, outcomes, "e3", runners))},
              "top3_R_window_ma": {k: pr.ratio_ci(rows, rng2) for k, rows in zip(("mark", "control"), r3_rows(groups, e3_window, outcomes, "e3", runners))},
              "by_year": {y: stats([g for g in groups if g.race.year == y], e3s, pays, rng2, runners)["mark"] for y in ("2021", "2022", "2023")},
              "by_win_band": {b: stats([g for g in groups if g.band == b], e3s, pays, rng2, runners)["mark"] for b in range(len(pr.BANDS3))}}
    vb = defaultdict(list)
    for r in pop:
        if runners.get(r.rid, 0) < MIN_RUNNERS:
            continue
        for n, x in vs[r.rid].items():
            if pays[r.rid].get(n) is not None and r.t10[n] < MAX_WIN_ODDS:
                vb[v_band(x)].append((r.date, pays[r.rid][n], 100.0))
    detail["roi_by_v_band"] = {f"band{k}": pr.ratio_ci(rows, rng2) for k, rows in sorted(vb.items())}
    vs_geo = {r.rid: v_values(r, e3s[r.rid], geo=True) for r in pop}
    g_geo, _ = make_groups(pop, e3s, vs_geo, cand["main_threshold"])
    detail["geo_mean_marks"] = stats(g_geo, e3s, pays, rng2, runners)
    g_top, _ = make_groups(pop, e3s, vs, cand["top_threshold"])
    detail["top10_marks"] = stats(g_top, e3s, pays, rng2, runners)
    win_pays = {r.rid: {n: (None if p is None else float(r.pay.get("単勝", {}).get(str(n), 0))) for n, p in pays[r.rid].items()} for r in pop}
    detail["win_roi"] = stats(groups, e3s, win_pays, rng2, runners)["mark"]
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races), "place_fingerprint": place_fingerprint(pop)}),
                "summary": {"main_rule": cand["main_rule"], "roi": main["mark"].get("R"), "roi_ci95": main["mark"].get("ci95"),
                            "control_roi": main["control_weighted"].get("R"), "mark_over_control": main["mark_over_control"],
                            "keep": main["keep"], "result": result, "counts": main["counts"], "roi_without_max": main["roi_without_max"],
                            "dry_run": v},
                "detail": detail})
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["counts", "dry-run", "run"])
    a = ap.parse_args(argv)
    return {"counts": cmd_counts, "dry-run": cmd_dry_run, "run": cmd_run}[a.cmd]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
