"""phase152 K3(H111): 横山和生・岩田望来の T−10 の 1〜3 番人気の 3着内を T−10 の値段で下見する(中央 2021-01〜2023-09、Stage 1)。
設計 reports/phase152_k2_k3_design.md。

使い方(各段 1 回。出力が既にあれば止まる):
    uv run python scripts/phase152_k3_jockey.py counts    # 結果を読まない。candidates.json を作る
    uv run python scripts/phase152_k3_jockey.py dry-run   # 乱数の着順で、帰無 10 種と検出力(印の 3着内を要る R 倍にして 200 回)
    uv run python scripts/phase152_k3_jockey.py run       # 1 回だけ(dry-run の合格・台帳の開始の行が要る)
部品は phase146_retro(窓・予定の時刻・as_of・M-a・比の区間・要る R)と phase151_blinker_t10(組・重み・比べ・乱数の引き方)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase146_retro as pr  # noqa: E402
import phase151_blinker_t10 as pb  # noqa: E402

LOGS = ROOT / "reports" / "phase152_logs" / "k3"
CANDS = LOGS / "candidates.json"
THIS = Path(__file__).resolve()
SEED = 152
JOCKEYS = {"01140": "横山和生", "01174": "岩田望来"}
POP_MAX = 3
DRY_SEEDS = tuple(range(1, 11))
POWER_SIMS = 200
POWER_BOOT = 500
DRY_CRITERIA = {"null_keep_max": 1, "null_cover_min": 8, "power_min": 0.5}

CANDIDATES = {
    "version": "phase152 K3 v1",
    "hypothesis": "H111(ユーザーの勘 K3、ヒアリング 2026-10-29)",
    "window": list(pr.WINDOW), "date_cap": pr.DATE_CAP,
    "mark": f"T−10 の単勝オッズの順(同じなら馬番)で 1〜{POP_MAX} 番人気、騎手(出走表の jockey_id)が {JOCKEYS}",
    "group": "同じレース × T−10 の帯(<5・5〜10・10〜20・20〜50・≥50)。印のいる組で、対照が 0 頭の組の印は R と比の両方から外す",
    "control": "組の中の、騎手が上の 2 人でない馬(騎手が分からない馬は外す)",
    "control_weight": "組ごとに、対照の見込みの合計を印の見込みの合計にそろえる重み(phase151 と同じ)",
    "population": "phase146 と同じ(平地・予定の時刻が 1 つ・T−10 で生きている馬 ≥ 8)",
    "market": "M-a を窓の T−10 で当てはめ(phase146 と同じ手順)",
    "metric": "3着内の R = Σ3着内 ÷ Σ3着内の見込み。主の比べ = 印の R ÷ 重み付けた対照の R(開催日で組にしたブートストラップ 95%、2,000 回、seed 152)",
    "keep_rule": "比の 95% 区間の下限 > 1 かつ 印の 3着内の R の下限 > 1",
    "list_rule": "印の 3着内の R の上限 < 要る R なら「複勝で 100% に届く筋なし」。要る R は phase146 の power_gate と同じ式"
                 "(λ = 1 の 3着内の見込みで重み付けた 1 ÷ 複勝の帯の回収率、20 倍未満 0.811・以上 0.674)",
    "power_gate": f"乱数の着順で印の勝ちの確率を f 倍(印の 3着内の見込みの合計が要る R 倍になる f を二分法)にして {POWER_SIMS} 回引き、"
                  "残す規則が通る割合 < 0.5 なら「検出力不足で回さず」",
    "after": "通らない → P-待機の案(窓では市場どおり。今の 2 人は確かめていない。ユーザーの決め 2026-10-29)。"
             "通るが名簿の規則で筋なし → P-待機の案(窓では複勝で 100% に届かない。今の 2 人は確かめていない)。"
             "どちらも見直しの期限は 2027-03-31(共通の見直し)、2027-04 のブロックの相談の候補。"
             "通り筋あり → Stage 3 の Forward の相談(窓は登録の後だけ。勘の元の 2025 年以降の過去は使わない)。"
             "表示・道具には出さない。副からこの窓で新しい仮説を立てない",
    "secondary": "複勝の回収率(T−10 で選び確定払戻、最高額 1 件を除いた値も)、単勝の回収率、騎手ごと、年ごと、T−10 の 1 番人気・2〜3 番人気、勝ちの R",
    "dry_run": {"null_seeds": list(DRY_SEEDS), "power_sims": POWER_SIMS, "criteria": DRY_CRITERIA},
    "impression": "勘は 2025 年以降のレースから(ユーザーの回答 2026-10-29)。この窓は勘とは別のデータだが、両騎手の立場は今と違う",
}


def load_jockeys(conn: sqlite3.Connection, races: dict[str, pr.Race]) -> dict[tuple[str, int], str | None]:
    """(race_id, 馬番) → 出走表の jockey_id(発走前に分かる列だけ。着順は読まない)。"""
    out = {}
    for rid, num, jid in conn.execute("SELECT race_id, horse_number, jockey_id FROM entries"):
        if rid in races and num is not None:
            out[(rid, int(num))] = jid or None
    return out


def t10_rank(r: pr.Race) -> dict[int, int]:
    """T−10 の単勝オッズの順(同じなら馬番)。phase151 の副の人気と同じ並べ方。"""
    return {n: i + 1 for i, n in enumerate(sorted(r.t10, key=lambda n: (r.t10[n], n)))}


def race_groups(r: pr.Race, jockeys: dict) -> tuple[list[pb.Group], Counter]:
    """印のいる (レース, 帯) の組。印 = 1〜3 番人気で騎手が 2 人のどちらか、対照 = 同じ帯の他の騎手の馬。"""
    c = Counter()
    rank = t10_rank(r)
    marks, ctrl = [], []
    for n in r.t10:
        jid = jockeys.get((r.rid, n))
        if jid is None:
            c["no_jockey"] += 1
        elif jid in JOCKEYS:
            if rank[n] <= POP_MAX:
                marks.append(n); c["mark"] += 1
            else:
                c["k3_rank_gt3"] += 1  # 印でも対照でもない
        else:
            ctrl.append(n)
    groups: dict[int, pb.Group] = {}
    for n in marks:
        band = pr.band_of(r.t10[n])
        groups.setdefault(band, pb.Group(r, band)).mark.append(n)
    for n in ctrl:
        g = groups.get(pr.band_of(r.t10[n]))
        if g is not None:
            g.ctrl.append(n)
    return list(groups.values()), c


def top3_items(groups: list[pb.Group]) -> list[tuple[float, float]]:
    """(λ = 1 の 3着内の見込み, T−10 の単勝オッズ)。対照のいる組の印だけ。結果を読まない。"""
    items = []
    for g in groups:
        if g.ctrl:
            t3 = pr.harville_top3(pr.normalize(g.race.t10))
            items += [(t3[n], g.race.t10[n]) for n in g.mark]
    return items


def boost_factor(groups: list[pb.Group], target: float, lo: float = 1.0, hi: float = 50.0, iters: int = 30) -> dict:
    """印の勝ちの確率を f 倍(正規化の前)にしたときの λ = 1 の 3着内の見込みの合計 ÷ 元の合計が target になる f(二分法)。"""
    races = [(g.race, set(g.mark)) for g in groups if g.ctrl]
    by_race: dict[str, tuple[pr.Race, set[int]]] = {}
    for r, ms in races:
        by_race.setdefault(r.rid, (r, set()))[1].update(ms)
    base = sum(pr.harville_top3(pr.normalize(r.t10))[n] for r, ms in by_race.values() for n in ms)

    def ratio(f: float) -> float:
        s = 0.0
        for r, ms in by_race.values():
            q = pr.normalize(r.t10)
            b = {n: p * (f if n in ms else 1.0) for n, p in q.items()}
            t = sum(b.values())
            t3 = pr.harville_top3({n: p / t for n, p in b.items()})
            s += sum(t3[n] for n in ms)
        return s / base

    if ratio(hi) < target:
        return {"factor": hi, "ratio": ratio(hi), "reached": False}
    for _ in range(iters):
        mid = (lo + hi) / 2
        if ratio(mid) < target:
            lo = mid
        else:
            hi = mid
    return {"factor": hi, "ratio": ratio(hi), "reached": True}


def marks_sha(groups: list[pb.Group]) -> str:
    rows = sorted((g.race.rid, n, g.band, len(g.ctrl)) for g in groups for n in g.mark)
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def build(dry: bool):
    races, hist, jv = pr.load_window(with_tstar=False)  # 取得中(jvlink.lock)なら開かずに止まる
    pr.check_input_same(races)  # phase146 の S0 と同じ 0B41 の入力か
    if dry:
        pr.attach_ids(hist, races)
    else:
        pr.attach_results(hist, races)
    pop = [r for r in races.values() if r.main_pop()]
    jockeys = load_jockeys(hist, races)
    groups, cnt, by_year = [], Counter(), Counter()
    for r in pop:
        gs, c = race_groups(r, jockeys)
        cnt.update(c)
        groups += gs
        by_year[r.year] += c.get("mark", 0)
    return races, hist, jv, pop, groups, cnt, by_year, jockeys


def meta(extra: dict | None = None) -> dict:
    m = pr.meta(extra)
    m["script_sha256"] = pr.sha256_file(THIS)
    m["phase146_retro_sha256"] = pr.sha256_file(ROOT / "scripts" / "phase146_retro.py")
    m["phase151_blinker_t10_sha256"] = pr.sha256_file(ROOT / "scripts" / "phase151_blinker_t10.py")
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
    races, hist, jv, pop, groups, cnt, by_year, jockeys = build(dry=True)
    with_ctrl = [g for g in groups if g.ctrl]
    no_ctrl = [g for g in groups if not g.ctrl]
    gate = pr.power_gate(top3_items(groups))
    by_jockey, by_band = Counter(), Counter()
    for g in groups:
        by_band[f"band{g.band}_{'ctrl' if g.ctrl else 'no_ctrl'}"] += len(g.mark)
        for n in g.mark:
            by_jockey[JOCKEYS[jockeys[(g.race.rid, n)]]] += 1
    if not CANDS.exists():
        LOGS.mkdir(parents=True, exist_ok=True)
        CANDS.write_text(json.dumps(CANDIDATES, ensure_ascii=False, indent=1), encoding="utf-8")
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races)}), "classes": dict(cnt),
                "marks_by_year": dict(sorted(by_year.items())), "marks_by_jockey": dict(by_jockey),
                "marks_with_control": sum(len(g.mark) for g in with_ctrl), "marks_without_control": sum(len(g.mark) for g in no_ctrl),
                "controls": sum(len(g.ctrl) for g in with_ctrl), "marks_by_band": dict(sorted(by_band.items())),
                "power_gate_analytic": gate, "needed_R": gate["needed_R"], "marks_sha256": marks_sha(groups)})
    return 0


def evaluate(pop, groups, outcomes, rng, real: bool, jockeys: dict | None = None, exp_fixed=None, n_boot: int = pr.N_BOOT) -> dict:
    if exp_fixed is None:
        par, exp = pr.expectations(pop, "t10", outcomes)
    else:
        par, exp = exp_fixed
    res = {"market_t10": par, "top3": pb.stats(groups, outcomes, exp, rng, "e3", n_boot=n_boot)}
    if real:
        rank = {r.rid: t10_rank(r) for r in pop}
        res["win"] = pb.stats(groups, outcomes, exp, rng, "ew")
        res["top3_pop1"] = pb.stats(groups, outcomes, exp, rng, "e3", rank_filter=lambda r, n: rank[r.rid][n] == 1)
        res["top3_pop2_3"] = pb.stats(groups, outcomes, exp, rng, "e3", rank_filter=lambda r, n: rank[r.rid][n] >= 2)
        res["top3_by_jockey"] = {name: pb.stats(groups, outcomes, exp, rng, "e3", rank_filter=lambda r, n, j=jid: jockeys[(r.rid, n)] == j)
                                 for jid, name in JOCKEYS.items()}
        res["top3_by_year"] = {y: pb.stats([g for g in groups if g.race.year == y], outcomes, exp, rng, "e3")
                               for y in ("2021", "2022", "2023")}
        pairs = [(g.race, n) for g in groups if g.ctrl for n in g.mark]
        res["roi_place"] = pr.roi_summary(pairs, "複勝", rng)
        res["roi_win"] = pr.roi_summary(pairs, "単勝", rng)
        res["roi_place_by_jockey"] = {name: pr.roi_summary([(r, n) for r, n in pairs if jockeys[(r.rid, n)] == jid], "複勝", rng)
                                      for jid, name in JOCKEYS.items()}
    return res


def cmd_dry_run() -> int:
    out = LOGS / "dry_run.json"
    if out.exists():
        raise SystemExit("dry_run.json が既にある")
    races, hist, jv, pop, groups, cnt, by_year, jockeys = build(dry=True)
    runs, keeps, cover = {}, 0, 0
    fixed = None
    for seed in DRY_SEEDS:
        rng_sim = np.random.default_rng(SEED * 1000 + seed)
        outcomes = {r.rid: pr.simulate(r, rng_sim) for r in pop}
        par, exp = pr.expectations(pop, "t10", outcomes)
        if fixed is None:
            fixed = (par, exp)
        t = evaluate(pop, groups, outcomes, np.random.default_rng(SEED + seed), real=False, exp_fixed=(par, exp))["top3"]
        rel = t["mark_over_control"].get("ci95")
        cov = bool(rel and rel[0] <= 1.0 <= rel[1])
        keeps += t["keep"]; cover += cov
        runs[f"null_{seed}"] = {"R": t["mark"].get("R"), "rel": t["mark_over_control"].get("ratio"), "keep": t["keep"], "covers_1": cov}
    need = pr.power_gate(top3_items(groups))["needed_R"]
    bf = boost_factor(groups, need)
    marks: dict[str, set[int]] = {}
    for g in groups:
        if g.ctrl:
            marks.setdefault(g.race.rid, set()).update(g.mark)
    passes, rels = 0, []
    for s in range(POWER_SIMS):
        rng_sim = np.random.default_rng(SEED * 100000 + s)
        outcomes = {r.rid: pb.boosted(r, rng_sim, marks.get(r.rid, set()), bf["factor"]) for r in pop}
        t = evaluate(pop, groups, outcomes, np.random.default_rng(s), real=False, exp_fixed=fixed, n_boot=POWER_BOOT)["top3"]
        passes += t["keep"]
        rels.append(t["mark_over_control"].get("ratio"))
    power = passes / POWER_SIMS
    verdict = {"null_keep": keeps, "null_cover": cover, "power_at_needed_R": power, "needed_R": need, "boost": bf, "criteria": DRY_CRITERIA,
               "pass": keeps <= DRY_CRITERIA["null_keep_max"] and cover >= DRY_CRITERIA["null_cover_min"] and power >= DRY_CRITERIA["power_min"]}
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races), "dry_run": True, "marks_sha256": marks_sha(groups)}),
                "runs": runs,
                "power": {"sims": POWER_SIMS, "boot": POWER_BOOT, "passes": passes, "rel_mean": float(np.mean([x for x in rels if x])),
                          "note": "M-a は帰無の種 1 の当てはめを固定で使う(phase151 と同じ)"},
                "verdict": verdict})
    return 0 if verdict["pass"] else 3


def guard_run(out: Path) -> dict:
    if out.exists():
        raise SystemExit("run.json が既にある(1 回だけ)")
    for p in (THIS, CANDS, ROOT / "scripts" / "phase146_retro.py", ROOT / "scripts" / "phase151_blinker_t10.py"):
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
    races, hist, jv, pop, groups, cnt, by_year, jockeys = build(dry=False)
    counted = json.loads((LOGS / "counts.json").read_text(encoding="utf-8"))["marks_sha256"]
    if marks_sha(groups) != counted:
        raise SystemExit("印の集まりが counts と違う(入力が変わった)")
    outcomes = {r.rid: pr.real_outcome(r) for r in pop}
    ev = evaluate(pop, groups, outcomes, np.random.default_rng(SEED), real=True, jockeys=jockeys)
    t = ev["top3"]
    need = v["needed_R"]
    no_path = bool(t["mark"].get("ci95") and t["mark"]["ci95"][1] < need)
    result = ("窓では市場どおり(P-待機の案、期限 2027-03-31。今の 2 人は確かめていない)" if not t["keep"]
              else "窓では残るが複勝で 100% に届く筋なし(P-待機の案、期限 2027-03-31)" if no_path
              else "残る(Stage 3 の Forward の相談だけ。表示・道具には出さない)")
    write(out, {"meta": meta({"fingerprints": pr.fingerprints(jv, hist, races)}),
                "summary": {"top3_R": t["mark"].get("R"), "top3_ci95": t["mark"].get("ci95"), "control_top3_R": t["control_weighted"].get("R"),
                            "mark_over_control": t["mark_over_control"], "keep": t["keep"], "needed_R": need, "result": result,
                            "roi_place": ev["roi_place"], "counts": t["counts"]},
                "detail": ev})
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["counts", "dry-run", "run"])
    a = ap.parse_args(argv)
    return {"counts": cmd_counts, "dry-run": cmd_dry_run, "run": cmd_run}[a.cmd]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
