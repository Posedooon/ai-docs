"""phase151 初ブリンカーの勝ちを T−10 の値段で見直す(中央 2021-01〜2023-09、Stage 1)。設計 reports/phase151_blinker_t10_design.md。

使い方(各段 1 回。出力が既にあれば止まる):
    uv run python scripts/phase151_blinker_t10.py counts    # 結果を読まない。candidates.json を作る
    uv run python scripts/phase151_blinker_t10.py dry-run   # 勝ち・3着内を T−10 の市場から引いた乱数に置き換える(帰無 10 種 + 陽性の対照)
    uv run python scripts/phase151_blinker_t10.py run       # 1 回だけ(dry-run の合格と台帳の開始の行が要る)
部品は phase146_retro(窓・予定の時刻・as_of・M-a・比の区間)。着用は keiba_extra の blinker・blinker_races(phase35 の取り込み)。
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402

LOGS = ROOT / "reports" / "phase151_logs"
CANDS = LOGS / "candidates.json"
EXTRA_DB = ROOT / "keiba_extra.db"
THIS = Path(__file__).resolve()
SEED = 151
ROI_WIN_BAND = {"lt20": 0.818, "ge20": 0.658}  # roi_issues_2026-10-28_logs/roi_out2.txt の単勝の帯の回収率
DRY_SEEDS = tuple(range(1, 11))
POSITIVE_BOOST = 1.5
DRY_CRITERIA = {"null_keep_max": 1, "null_cover_min": 8, "positive_keep": True}

CANDIDATES = {
    "version": "phase151 v1",
    "window": list(pr.WINDOW), "date_cap": pr.DATE_CAP,
    "first_blinker": "今回着用(blinker=1、blinker_races が ok)で、今回より前の中央の走(2020-01 以降・障害を含む・単勝オッズのある走)が 1 走以上、"
                     "全部の情報がそろい全部非着用。欠けた走があれば確認できないで外す(phase35 と同じ)",
    "control_main": "同じレースで T−10 の帯(<5・5〜10・10〜20・20〜50・≥50)が同じ、今回非着用で前走の情報がそろう馬",
    "control_sub": "そのうち一度も着用していない馬",
    "population": "phase146 と同じ(平地・予定の時刻が 1 つ・T−10 で生きている馬 ≥ 8)",
    "market": "M-a を窓の T−10 で当てはめ(phase146 と同じ手順)",
    "metric": "勝ちの R = Σ勝ち ÷ Σ勝ちの見込み。主の比べ = 印 ÷ 対照(開催日で組にしたブートストラップ 95%、2,000 回、seed 151)",
    "keep_rule": "印 ÷ 対照の下限 > 1 かつ 印の勝ちの R の下限 > 1",
    "list_rule": "印の勝ちの R の上限 < 要る R なら回収率の筋なし。要る R = 1 ÷ 単勝の帯の回収率(20 倍未満 0.818・以上 0.658)を q で重み付け",
    "power_gate": "T−10 の q で、要る R を片側 2.5% で見る検出力 < 0.5 なら回さない",
    "secondary": "3着内の R(phase35 の主)、単勝・複勝の回収率(最高額 1 件を除いた値も)、T−10 の人気 1〜5 番・6 番以下、年ごと、一度も着用していない対照",
    "dry_run": {"null_seeds": list(DRY_SEEDS), "positive": f"印の勝率 ×{POSITIVE_BOOST}", "criteria": DRY_CRITERIA},
    "re_exploration": "phase35(確定オッズ、2021〜2025)の副の勝ちの気配を見た後の再探索。読み方は落ちたら切るだけ",
}


def load_blinker(path: Path = EXTRA_DB) -> tuple[set, dict]:
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    ok = {r[0] for r in c.execute("SELECT race_id FROM blinker_races WHERE status='ok'")}
    b = {(rid, int(num)): int(bl) for rid, num, bl in c.execute("SELECT race_id, horse_number, blinker FROM blinker") if num is not None}
    c.close()
    return ok, b


def all_runs(conn: sqlite3.Connection, hi: str) -> dict[str, list[tuple[str, str, int]]]:
    """馬 → [(日付, race_id, 馬番)](単勝オッズのある走 = 取消・除外を除く、障害も含む、日付順)。"""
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
    """着用 1 / なし 0 / 分からない None。"""
    if rid not in ok or (rid, num) not in b:
        return None
    return b[(rid, num)]


def classify(cur: int | None, prior: list[int | None]) -> str | None:
    """'first'(初ブリンカー)/ 'ctrl_ever'(今回非着用・過去に着用あり)/ 'ctrl_never'(一度も着用なし)/
    'repeat'(継続)/ None(判定できない)。"""
    if cur is None or not prior or any(p is None for p in prior):
        return None
    ever = any(prior)
    if cur == 1:
        return "repeat" if ever else "first"
    return "ctrl_ever" if ever else "ctrl_never"


def race_marks(r: pr.Race, runs, ok, b) -> tuple[list[int], list[int], list[int], Counter]:
    """(初ブリンカー, 対照(主), 対照(一度も着用なし)) と区分の件数。対照は同じレース・同じ T−10 の帯。"""
    cls, c = {}, Counter()
    for n in (r.t10 or {}):
        hid = pr.horse_id_of(r, n)
        if not hid:
            c["no_horse_id"] += 1
            continue
        prior = [status_of(rid, num, ok, b) for d, rid, num in runs.get(hid, []) if d < r.date]
        k = classify(status_of(r.rid, n, ok, b), prior)
        cls[n] = k
        c[k or "unknown"] += 1
    first = [n for n, k in cls.items() if k == "first"]
    bands = {pr.band_of(r.t10[n]) for n in first}
    ctrl = [n for n, k in cls.items() if k in ("ctrl_ever", "ctrl_never") and pr.band_of(r.t10[n]) in bands]
    never = [n for n in ctrl if cls[n] == "ctrl_never"]
    return first, ctrl, never, c


def needed_and_gate(items: list[tuple[float, float]], years: float = 2.75) -> dict:
    """items: (T−10 の q, T−10 の単勝オッズ)。要る R = Σq ÷ Σ(q·単勝の帯の回収率)。検出力は片側 2.5%。"""
    s = sum(q for q, _o in items); v = sum(q * (1 - q) for q, _o in items)
    if s <= 0 or v <= 0:
        return {"n": len(items), "needed_R": None, "power": 0.0, "pass": False}
    need = s / sum(q * (ROI_WIN_BAND["lt20"] if o < 20.0 else ROI_WIN_BAND["ge20"]) for q, o in items)
    z = (need - 1.0) * s / math.sqrt(v) - pr.Z975
    pw = 0.5 * (1 + math.erf(z / math.sqrt(2)))
    a, vv = s / years, v / years
    return {"n": len(items), "sum_q": round(s, 2), "needed_R": round(need, 4), "power": round(pw, 4), "pass": pw >= 0.5,
            "forward_years_at_needed_R": round((pr.Z975 / (need - 1)) ** 2 * vv / a ** 2, 2),
            "forward_years_at_half_effect": round((pr.Z975 / ((need - 1) / 2)) ** 2 * vv / a ** 2, 2)}


def build(dry: bool):
    races, hist, jv = pr.load_window(with_tstar=False)
    pr.check_input_same(races)  # phase146 の S0 と同じ 0B41 の入力か
    if dry:
        pr.attach_ids(hist, races)
    else:
        pr.attach_results(hist, races)
    pop = [r for r in races.values() if r.main_pop()]
    ok, b = load_blinker()
    runs = all_runs(hist, pr.WINDOW[1])
    sets: dict[str, tuple[list, list]] = {"first": ([], []), "first_vs_never": ([], []), "first_pop1_5": ([], []), "first_pop6_": ([], [])}
    cnt = Counter()
    by_year = Counter()
    for r in pop:
        first, ctrl, never, c = race_marks(r, runs, ok, b)
        cnt.update(c)
        if not first:
            continue
        rank = {n: i + 1 for i, n in enumerate(sorted(r.t10, key=lambda n: (r.t10[n], n)))}
        sets["first"][0].extend((r, n) for n in first)
        sets["first"][1].extend((r, n) for n in ctrl)
        sets["first_vs_never"][0].extend((r, n) for n in first)
        sets["first_vs_never"][1].extend((r, n) for n in never)
        for name, cond in (("first_pop1_5", lambda k: k <= 5), ("first_pop6_", lambda k: k >= 6)):
            fm = [n for n in first if cond(rank[n])]
            if fm:
                bands = {pr.band_of(r.t10[n]) for n in fm}
                sets[name][0].extend((r, n) for n in fm)
                sets[name][1].extend((r, n) for n in ctrl if pr.band_of(r.t10[n]) in bands)
        by_year[r.year] += len(first)
    return races, hist, jv, pop, sets, cnt, by_year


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


def cmd_counts() -> int:
    out = LOGS / "counts.json"
    if out.exists():
        raise SystemExit("counts.json が既にある")
    races, hist, jv, pop, sets, cnt, by_year = build(dry=True)
    mk = sets["first"][0]
    gate = needed_and_gate([(pr.normalize(r.t10)[n], r.t10[n]) for r, n in mk])
    if not CANDS.exists():
        LOGS.mkdir(parents=True, exist_ok=True)
        CANDS.write_text(json.dumps(CANDIDATES, ensure_ascii=False, indent=1), encoding="utf-8")
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races)}), "classes": dict(cnt),
                "first_by_year": dict(sorted(by_year.items())), "sizes": {k: [len(v[0]), len(v[1])] for k, v in sets.items()},
                "gate": gate})
    return 0


def evaluate(pop, sets, outcomes, rng, real: bool) -> dict:
    par, exp = pr.expectations(pop, "t10", outcomes)
    res = {"market_t10": par, "sets": {}}
    for name, (mk, ct) in sets.items():
        st = {"win": pr.set_stats(mk, ct, outcomes, exp, rng, "ew"), "top3": pr.set_stats(mk, ct, outcomes, exp, rng, "e3")}
        if real:
            st["win_by_year"] = {y: pr.ratio_ci([x for x in pr.ratio_rows(mk, outcomes, exp, "ew") if x[0][:4] == y], rng)
                                 for y in ("2021", "2022", "2023")}
            st["roi_win"] = pr.roi_summary(mk, "単勝", rng)
            st["roi_place"] = pr.roi_summary(mk, "複勝", rng)
            st["roi_win_control"] = pr.roi_summary(ct, "単勝", rng)
        res["sets"][name] = st
    return res


def cmd_dry_run() -> int:
    out = LOGS / "dry_run.json"
    races, hist, jv, pop, sets, cnt, by_year = build(dry=True)
    runs, keeps, cover = {}, 0, 0
    for seed in DRY_SEEDS:
        rng_sim = np.random.default_rng(SEED * 1000 + seed)
        outcomes = {r.rid: pr.simulate(r, rng_sim) for r in pop}
        ev = evaluate(pop, sets, outcomes, np.random.default_rng(SEED + seed), real=False)
        w = ev["sets"]["first"]["win"]
        rel = w["mark_over_control"].get("ci95")
        cov = bool(rel and rel[0] <= 1.0 <= rel[1])
        keeps += w["keep"]
        cover += cov
        runs[f"null_{seed}"] = {"R": w["mark"].get("R"), "rel": w["mark_over_control"].get("ratio"), "keep": w["keep"], "covers_1": cov}
    boost = defaultdict(set)
    for r, n in sets["first"][0]:
        boost[r.rid].add(n)
    rng_sim = np.random.default_rng(SEED * 1000 + 99)
    outcomes = {r.rid: pr.simulate(r, rng_sim, boost.get(r.rid)) for r in pop}
    ev = evaluate(pop, sets, outcomes, np.random.default_rng(SEED + 99), real=False)
    pos = ev["sets"]["first"]["win"]
    runs["positive"] = {"R": pos["mark"].get("R"), "ci95": pos["mark"].get("ci95"), "rel": pos["mark_over_control"], "keep": pos["keep"]}
    verdict = {"null_keep": keeps, "null_cover": cover, "positive_keep": pos["keep"], "criteria": DRY_CRITERIA,
               "pass": keeps <= DRY_CRITERIA["null_keep_max"] and cover >= DRY_CRITERIA["null_cover_min"] and pos["keep"]}
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races), "dry_run": True}),
                "sizes": {k: [len(v[0]), len(v[1])] for k, v in sets.items()}, "runs": runs, "verdict": verdict})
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
    if not dry.exists() or not json.loads(dry.read_text(encoding="utf-8"))["verdict"]["pass"]:
        raise SystemExit("dry_run.json の合否が通っていない")
    gate = json.loads((LOGS / "counts.json").read_text(encoding="utf-8"))["gate"]
    if not gate["pass"]:
        raise SystemExit(f"検出力の門を通っていない(結果を見ずに切る): {gate}")
    return gate


def cmd_run() -> int:
    out = LOGS / "run.json"
    gate = guard_run(out)
    races, hist, jv, pop, sets, cnt, by_year = build(dry=False)
    outcomes = {r.rid: pr.real_outcome(r) for r in pop}
    ev = evaluate(pop, sets, outcomes, np.random.default_rng(SEED), real=True)
    w = ev["sets"]["first"]["win"]
    need = gate["needed_R"]
    no_path = bool(w["mark"].get("ci95") and w["mark"]["ci95"][1] < need)
    result = "切る" if not w["keep"] else ("残るが回収率の筋なし" if no_path else "P-有望の候補")
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races)}), "gate": gate,
                "summary": {"win_R": w["mark"].get("R"), "win_ci95": w["mark"].get("ci95"), "control_win_R": w["control"].get("R"),
                            "mark_over_control": w["mark_over_control"], "keep": w["keep"], "needed_R": need, "result": result},
                "detail": ev})
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["counts", "dry-run", "run"])
    a = ap.parse_args(argv)
    return {"counts": cmd_counts, "dry-run": cmd_dry_run, "run": cmd_run}[a.cmd]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
