"""phase151 初ブリンカーの勝ちを T−10 の値段で見直す(中央 2021-01〜2023-09、Stage 1)。設計 reports/phase151_blinker_t10_design.md v1.1。

使い方(各段 1 回。出力が既にあれば止まる):
    uv run python scripts/phase151_blinker_t10.py counts    # 結果を読まない。candidates.json を作る
    uv run python scripts/phase151_blinker_t10.py dry-run   # 乱数の着順で、帰無 10 種と検出力(印の勝率 × 要る R を 200 回)
    uv run python scripts/phase151_blinker_t10.py run       # 1 回だけ(dry-run の合格・検出力 ≥ 0.5・台帳の開始の行が要る)
部品は phase146_retro(窓・予定の時刻・as_of・M-a・比の区間)。初ブリンカーの判定は blinker_check.classify(phase35)を使う。
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase146_retro as pr  # noqa: E402
from blinker_check import classify as bc_classify  # noqa: E402  phase35 の定義そのもの

LOGS = ROOT / "reports" / "phase151_logs"
CANDS = LOGS / "candidates.json"
EXTRA_DB = ROOT / "keiba_extra.db"
THIS = Path(__file__).resolve()
SEED = 151
ROI_WIN_BAND = {"lt20": 0.818, "ge20": 0.658}  # roi_issues_2026-10-28_logs/roi_out2.txt の単勝の帯の回収率
DRY_SEEDS = tuple(range(1, 11))
POWER_SIMS = 200
POWER_BOOT = 500
DRY_CRITERIA = {"null_keep_max": 1, "null_cover_min": 8, "power_min": 0.5}

CANDIDATES = {
    "version": "phase151 v1.1",
    "window": list(pr.WINDOW), "date_cap": pr.DATE_CAP,
    "first_blinker": "blinker_check.classify の first(phase35 と同じ): 今回着用(blinker=1、blinker_races が ok)で、今回より前の中央の走"
                     "(2020-01 以降・障害を含む・単勝オッズのある走)が 1 走以上、全部の情報がそろい全部非着用。欠けた走があれば外す。"
                     "horse_id が生年の 4 桁で始まらない馬(外国産・外国馬)も外す(phase35 と同じ)。地方の走での除外はしない(後の走で選ぶため)",
    "group": "同じレース × T−10 の帯(<5・5〜10・10〜20・20〜50・≥50)。印のいる組で、対照が 0 頭の組の印は R と比の両方から外す",
    "control_main": "組の中の、今回非着用で前走の情報がそろう馬(classify の first = False)",
    "control_sub": "そのうち一度も着用していない馬(classify の never_ctrl = False)",
    "control_weight": "組ごとに、対照の見込みの合計を印の見込みの合計にそろえる重み(実際と見込みの両方に掛ける)",
    "population": "phase146 と同じ(平地・予定の時刻が 1 つ・T−10 で生きている馬 ≥ 8)",
    "market": "M-a を窓の T−10 で当てはめ(phase146 と同じ手順。勝ちの見込みは勝ちで校正したロジスティック)",
    "metric": "勝ちの R = Σ勝ち ÷ Σ勝ちの見込み。主の比べ = 印の R ÷ 重み付けた対照の R(開催日で組にしたブートストラップ 95%、2,000 回、seed 151)",
    "keep_rule": "比の 95% 区間の下限 > 1 かつ 印の勝ちの R の下限 > 1",
    "list_rule": "印の勝ちの R の上限 < 要る R なら回収率の筋なし。要る R = 1 ÷ 単勝の帯の回収率(20 倍未満 0.818・以上 0.658)を q で重み付け",
    "power_gate": f"乱数の着順で印の勝率を要る R 倍にして {POWER_SIMS} 回引き、残す規則が通る割合 < 0.5 なら「検出力不足で回さず」",
    "after": "残す → Forward の登録(同じ定義・試した本数を入れた α)の相談だけ。表示・道具には出さない。発走前に着用が分かると確かめるまで Forward にも進めない。"
             "落ちる → P-終了、2024 で見直さない。副からこの窓で新しい仮説を立てない",
    "secondary": "3着内の R(phase35 の主)、単勝・複勝の回収率(最高額 1 件を除いた値も)、T−10 の人気 1〜5 番・6 番以下、年ごと、一度も着用していない対照",
    "dry_run": {"null_seeds": list(DRY_SEEDS), "power_sims": POWER_SIMS, "criteria": DRY_CRITERIA},
    "re_exploration": "phase35(確定オッズ、2021〜2025 の合計だけ)の副の勝ちの気配を見た後の再探索。読み方は落ちたら切るだけ",
}


def load_blinker(path: Path = EXTRA_DB) -> tuple[set, dict]:
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    ok = {r[0] for r in c.execute("SELECT race_id FROM blinker_races WHERE status='ok'")}
    b = {(rid, int(num)): int(bl) for rid, num, bl in c.execute("SELECT race_id, horse_number, blinker FROM blinker") if num is not None}
    c.close()
    return ok, b


def all_runs(conn: sqlite3.Connection, hi: str) -> dict[str, list[tuple[str, str, int]]]:
    """馬 → [(日付, race_id, 馬番)](単勝オッズのある走 = 取消・除外を除く、障害も含む、日付順)。blinker_check.all_runs と同じ条件。"""
    pr.check_cap(hi)
    runs: dict[str, list] = defaultdict(list)
    for hid, rid, num, d in conn.execute(
            "SELECT e.horse_id, e.race_id, e.horse_number, r.date FROM entries e JOIN races r ON r.race_id = e.race_id "
            "WHERE e.horse_id IS NOT NULL AND e.win_odds > 0 AND r.date IS NOT NULL AND r.date <= ?", (hi,)):
        if num is not None:
            runs[hid].append((d, rid, int(num)))
    for v in runs.values():
        v.sort()
    return runs


def status_of(rid: str, num: int, ok: set, b: dict) -> int | None:
    """着用 1 / なし 0 / 分からない None(blinker_check.status_of と同じ)。"""
    if rid not in ok or (rid, num) not in b:
        return None
    return b[(rid, num)]


@dataclass
class Group:
    race: pr.Race
    band: int
    mark: list[int] = field(default_factory=list)
    ctrl: list[int] = field(default_factory=list)
    never: list[int] = field(default_factory=list)


def race_groups(r: pr.Race, runs, ok, b) -> tuple[list[Group], Counter]:
    """印のいる (レース, 帯) の組。印・対照(主)・一度も着用なしの対照。"""
    c = Counter()
    first, ctrl, never = [], [], []
    for n in (r.t10 or {}):
        hid = pr.horse_id_of(r, n)
        if not hid or not hid[:4].isdigit():  # phase35 と同じ: 生年の 4 桁で始まらない id(外国産・外国馬)は外す
            c["no_id_or_foreign"] += 1
            continue
        prior = [status_of(rid, num, ok, b) for d, rid, num in runs.get(hid, []) if d < r.date]
        f = bc_classify(status_of(r.rid, n, ok, b), prior)
        if f["first"] is True:
            first.append(n); c["first"] += 1
        elif f["first"] is False:
            ctrl.append(n); c["ctrl"] += 1
            if f["never_ctrl"] is False:
                never.append(n)
        else:
            c["unknown_or_repeat"] += 1
    groups = {}
    for n in first:
        g = groups.setdefault(pr.band_of(r.t10[n]), Group(r, pr.band_of(r.t10[n])))
        g.mark.append(n)
    for n in ctrl:
        g = groups.get(pr.band_of(r.t10[n]))
        if g is not None:
            g.ctrl.append(n)
            if n in never:
                g.never.append(n)
    return list(groups.values()), c


def weighted_rows(groups: list[Group], flags: dict, exp: dict, which: str, ctrl_attr: str = "ctrl",
                  rank_filter=None) -> tuple[list, list, Counter]:
    """(印の行, 重み付けた対照の行, 件数)。行 = (開催日, 実際, 見込み)。対照が 0 頭の組の印は外す。"""
    k = 1 if which == "ew" else 0
    mrows, crows, c = [], [], Counter()
    for g in groups:
        r = g.race
        if r.rid not in exp:
            continue
        e = exp[r.rid][k]
        fl = flags.get(r.rid, {}).get("flags", {})
        mk = [n for n in g.mark if n in fl and n in e and (rank_filter is None or rank_filter(r, n))]
        ct = [n for n in getattr(g, ctrl_attr) if n in fl and n in e]
        if not mk:
            continue
        if not ct:
            c["mark_without_control"] += len(mk)
            continue
        em, ec = sum(e[n] for n in mk), sum(e[n] for n in ct)
        w = em / ec
        idx = 1 if which == "ew" else 0
        mrows += [(r.date, float(fl[n][idx]), e[n]) for n in mk]
        crows += [(r.date, w * float(fl[n][idx]), w * e[n]) for n in ct]
        c["mark"] += len(mk); c["ctrl"] += len(ct)
    return mrows, crows, c


def stats(groups, flags, exp, rng, which: str = "ew", ctrl_attr: str = "ctrl", rank_filter=None, n_boot: int = pr.N_BOOT) -> dict:
    mr, cr, c = weighted_rows(groups, flags, exp, which, ctrl_attr, rank_filter)
    a = pr.ratio_ci(mr, rng, n_boot)
    ctl = pr.ratio_ci(cr, rng, n_boot)
    rel = pr.paired_ratio_ci(mr, cr, rng, n_boot)
    keep = bool(a.get("R") is not None and a["ci95"][0] > 1.0 and rel.get("ci95") and rel["ci95"][0] > 1.0)
    return {"mark": a, "control_weighted": ctl, "mark_over_control": rel, "keep": keep, "counts": dict(c)}


def needed_R(items: list[tuple[float, float]]) -> float:
    s = sum(q for q, _o in items)
    return s / sum(q * (ROI_WIN_BAND["lt20"] if o < 20.0 else ROI_WIN_BAND["ge20"]) for q, o in items)


def build(dry: bool):
    races, hist, jv = pr.load_window(with_tstar=False)  # 取得中(jvlink.lock)なら開かずに止まる
    pr.check_input_same(races)  # phase146 の S0 と同じ 0B41 の入力か
    if dry:
        pr.attach_ids(hist, races)
    else:
        pr.attach_results(hist, races)
    pop = [r for r in races.values() if r.main_pop()]
    ok, b = load_blinker()
    runs = all_runs(hist, pr.WINDOW[1])
    groups, cnt, by_year = [], Counter(), Counter()
    for r in pop:
        gs, c = race_groups(r, runs, ok, b)
        cnt.update(c)
        groups += gs
        by_year[r.year] += c.get("first", 0)
    return races, hist, jv, pop, groups, cnt, by_year


def meta(extra: dict | None = None) -> dict:
    m = pr.meta(extra)
    m["script_sha256"] = pr.sha256_file(THIS)
    m["phase146_retro_sha256"] = pr.sha256_file(ROOT / "scripts" / "phase146_retro.py")
    m["blinker_check_sha256"] = pr.sha256_file(ROOT / "scripts" / "blinker_check.py")
    m["candidates_sha256"] = pr.sha256_file(CANDS) if CANDS.exists() else None
    return m


def write(out: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: v for k, v in obj.items() if k != "detail"}, ensure_ascii=False, indent=1, default=float)[:8000])


def cmd_counts() -> int:
    out = LOGS / "counts.json"
    if out.exists():
        raise SystemExit("counts.json が既にある")
    races, hist, jv, pop, groups, cnt, by_year = build(dry=True)
    with_ctrl = [g for g in groups if g.ctrl]
    no_ctrl = [g for g in groups if not g.ctrl]
    items = [(pr.normalize(g.race.t10)[n], g.race.t10[n]) for g in with_ctrl for n in g.mark]
    by_band = Counter()
    for g in groups:
        by_band[f"band{g.band}_{'ctrl' if g.ctrl else 'no_ctrl'}"] += len(g.mark)
    if not CANDS.exists():
        LOGS.mkdir(parents=True, exist_ok=True)
        CANDS.write_text(json.dumps(CANDIDATES, ensure_ascii=False, indent=1), encoding="utf-8")
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races)}), "classes": dict(cnt),
                "first_by_year": dict(sorted(by_year.items())),
                "marks_with_control": sum(len(g.mark) for g in with_ctrl), "marks_without_control": sum(len(g.mark) for g in no_ctrl),
                "controls": sum(len(g.ctrl) for g in with_ctrl), "never_controls": sum(len(g.never) for g in with_ctrl),
                "marks_by_band": dict(sorted(by_band.items())), "needed_R": round(needed_R(items), 4), "sum_q_marks": round(sum(q for q, _ in items), 2),
                "phase35_check": {"phase35_first_plus_nar_2021_2025": 2755 + 2952, "per_year": round((2755 + 2952) / 5, 1),
                                  "note": "phase35 は年ごとの件数を出していない。合計の年平均と、この窓の年ごとの初ブリンカーの数を並べるだけ"}})
    return 0


def evaluate(pop, groups, outcomes, rng, real: bool, exp_fixed=None, n_boot: int = pr.N_BOOT) -> dict:
    if exp_fixed is None:
        par, exp = pr.expectations(pop, "t10", outcomes)
    else:
        par, exp = exp_fixed
    res = {"market_t10": par, "win": stats(groups, outcomes, exp, rng, "ew", n_boot=n_boot)}
    if real:
        res["top3"] = stats(groups, outcomes, exp, rng, "e3")
        res["win_vs_never"] = stats(groups, outcomes, exp, rng, "ew", ctrl_attr="never")
        rank = {}
        for r in pop:
            rank[r.rid] = {n: i + 1 for i, n in enumerate(sorted(r.t10, key=lambda n: (r.t10[n], n)))}
        res["win_pop1_5"] = stats(groups, outcomes, exp, rng, "ew", rank_filter=lambda r, n: rank[r.rid][n] <= 5)
        res["win_pop6_"] = stats(groups, outcomes, exp, rng, "ew", rank_filter=lambda r, n: rank[r.rid][n] >= 6)
        res["win_by_year"] = {y: stats([g for g in groups if g.race.year == y], outcomes, exp, rng, "ew")["mark"] for y in ("2021", "2022", "2023")}
        pairs = [(g.race, n) for g in groups if g.ctrl for n in g.mark]
        res["roi_win"] = pr.roi_summary(pairs, "単勝", rng)
        res["roi_place"] = pr.roi_summary(pairs, "複勝", rng)
    return res


def boosted(r: pr.Race, rng, marks: set[int], factor: float) -> dict:
    """勝ちの確率を印だけ factor 倍(正規化の前)にして上位 3 頭を引く(結果を読まない)。"""
    q = pr.normalize(r.t10)
    nums = list(q)
    p = np.array([q[n] * (factor if n in marks else 1.0) for n in nums])
    order = []
    for _ in range(min(3, len(nums))):
        k = int(rng.choice(len(nums), p=p / p.sum()))
        order.append(nums[k]); p[k] = 0.0
    return {"flags": {n: (int(n in order), int(n == order[0])) for n in nums}, "order": order}


def cmd_dry_run() -> int:
    out = LOGS / "dry_run.json"
    races, hist, jv, pop, groups, cnt, by_year = build(dry=True)
    runs, keeps, cover = {}, 0, 0
    fixed = None
    for seed in DRY_SEEDS:
        rng_sim = np.random.default_rng(SEED * 1000 + seed)
        outcomes = {r.rid: pr.simulate(r, rng_sim) for r in pop}
        par, exp = pr.expectations(pop, "t10", outcomes)
        if fixed is None:
            fixed = (par, exp)
        w = evaluate(pop, groups, outcomes, np.random.default_rng(SEED + seed), real=False, exp_fixed=(par, exp))["win"]
        rel = w["mark_over_control"].get("ci95")
        cov = bool(rel and rel[0] <= 1.0 <= rel[1])
        keeps += w["keep"]; cover += cov
        runs[f"null_{seed}"] = {"R": w["mark"].get("R"), "rel": w["mark_over_control"].get("ratio"), "keep": w["keep"], "covers_1": cov}
    marks = defaultdict(set)
    items = []
    for g in groups:
        if g.ctrl:
            marks[g.race.rid].update(g.mark)
            items += [(pr.normalize(g.race.t10)[n], g.race.t10[n]) for n in g.mark]
    need = needed_R(items)
    passes, rels = 0, []
    for s in range(POWER_SIMS):
        rng_sim = np.random.default_rng(SEED * 100000 + s)
        outcomes = {r.rid: boosted(r, rng_sim, marks.get(r.rid, set()), need) for r in pop}
        w = evaluate(pop, groups, outcomes, np.random.default_rng(s), real=False, exp_fixed=fixed, n_boot=POWER_BOOT)["win"]
        passes += w["keep"]
        rels.append(w["mark_over_control"].get("ratio"))
    power = passes / POWER_SIMS
    verdict = {"null_keep": keeps, "null_cover": cover, "power_at_needed_R": power, "needed_R": round(need, 4), "criteria": DRY_CRITERIA,
               "pass": keeps <= DRY_CRITERIA["null_keep_max"] and cover >= DRY_CRITERIA["null_cover_min"] and power >= DRY_CRITERIA["power_min"]}
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races), "dry_run": True}), "runs": runs,
                "power": {"sims": POWER_SIMS, "boot": POWER_BOOT, "passes": passes, "rel_mean": float(np.mean([x for x in rels if x])),
                          "note": "M-a は帰無の種 1 の当てはめを固定で使う(印は全体の数 % なので当てはめはほぼ変わらない)"},
                "verdict": verdict})
    return 0 if verdict["pass"] else 3


def guard_run(out: Path) -> dict:
    if out.exists():
        raise SystemExit("run.json が既にある(1 回だけ)")
    for p in (THIS, CANDS, ROOT / "scripts" / "phase146_retro.py", ROOT / "scripts" / "blinker_check.py"):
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


def cmd_run() -> int:
    out = LOGS / "run.json"
    v = guard_run(out)
    races, hist, jv, pop, groups, cnt, by_year = build(dry=False)
    outcomes = {r.rid: pr.real_outcome(r) for r in pop}
    ev = evaluate(pop, groups, outcomes, np.random.default_rng(SEED), real=True)
    w = ev["win"]
    need = v["needed_R"]
    no_path = bool(w["mark"].get("ci95") and w["mark"]["ci95"][1] < need)
    result = "切る(P-終了)" if not w["keep"] else ("残るが回収率の筋なし" if no_path else "残る(Forward の相談だけ。表示・道具には出さない)")
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races)}),
                "summary": {"win_R": w["mark"].get("R"), "win_ci95": w["mark"].get("ci95"), "control_win_R": w["control_weighted"].get("R"),
                            "mark_over_control": w["mark_over_control"], "keep": w["keep"], "needed_R": need, "result": result,
                            "counts": w["counts"]},
                "detail": ev})
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["counts", "dry-run", "run"])
    a = ap.parse_args(argv)
    return {"counts": cmd_counts, "dry-run": cmd_dry_run, "run": cmd_run}[a.cmd]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
