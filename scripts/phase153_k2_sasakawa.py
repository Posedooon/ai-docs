"""phase153 K2(H111): 笹川翼・矢野貴之・御神本訓がそろうレースで、笹川(確定人気 ≤ 5)の 3着内を市場の見込みと比べる下見
(地方、判定は勘より前の 2023-10〜2024-12、Stage 1)。設計 reports/phase153_k2_k3_design.md v1.1。

使い方(各段 1 回。出力が既にあれば止まる):
    uv run python scripts/phase153_k2_sasakawa.py counts    # 結果を読まない。candidates.json を作る
    uv run python scripts/phase153_k2_sasakawa.py dry-run   # 乱数の 3着内で、帰無 10 種と検出力(印の確率 −10pt を 200 回)
    uv run python scripts/phase153_k2_sasakawa.py run       # 1 回だけ(dry-run の合格・台帳の開始の行が要る)
読み込みは db_window_nar.load_window_nar(〜2026-06-30)。見込みと比べ方は horse_aptitude(phase83 の H041・H042 と同じ)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
from db_window import TABLES, describe  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402
from phase146_retro import committed_clean, git, sha256_file  # noqa: E402  小道具だけ(中央の DB は開かない)

LOGS = ROOT / "reports" / "phase153_logs" / "k2"
CANDS = LOGS / "candidates.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
THIS = Path(__file__).resolve()
JST = timezone(timedelta(hours=9))
START, END = "2023-10-01", "2026-06-30"  # 地方の DB は 2023-10 から
MAIN = ("2023-10-01", "2024-12-31")  # 勘より前。判定はここだけ
SUB = ("2025-01-01", "2026-06-30")   # 勘の元と重なる。記述と P-不安定の切り分けだけ
FIT = ("2023-10-01", "2025-06-30")   # phase83 の NAR_FIT
BANEI = "65"
SASAKAWA, YANO, OMIKAMOTO = "05524", "05380", "05404"
TRIO = {SASAKAWA, YANO, OMIKAMOTO}
POP_MAX = 5
YEARS = ("2023", "2024", "2025", "2026")
TRACK_MIN_MARKS = 30
SEED = 153
N_BOOT = 2000
DROP = 0.10
DRY_SEEDS = tuple(range(1, 11))
POWER_SIMS = 200
POWER_BOOT = 500
DRY_CRITERIA = {"null_keep_max": 1, "null_cover_min": 8, "power_min": 0.5}
# counts・dry-run で写す列(着順・タイム・着差・通過順・払戻は写さない)
PRE_TABLES = {"races": "race_id, date, track_code, surface, track_condition, conditions, race_name",
              "entries": "race_id, horse_id, horse_number, jockey_id, win_odds, popularity"}

CANDIDATES = {
    "version": "phase153 K2 v1.1",
    "hypothesis": "H111(ユーザーの勘 K2、ヒアリング 2026-10-29)",
    "window": {"main": list(MAIN), "sub": list(SUB), "loader": "db_window_nar.load_window_nar"},
    "population": "ダート、ばんえい(65)を除く。horse_aptitude.load_races と同じ条件(新馬を除く・単勝のある馬 ≥ 5・horse_id の重複なし)",
    "mark": f"笹川翼 {SASAKAWA} の確定人気 ≤ {POP_MAX} の騎乗で、同じレースに矢野貴之 {YANO}・御神本訓 {OMIKAMOTO} も乗る(単勝のある馬)",
    "control": f"笹川の確定人気 ≤ {POP_MAX} の騎乗で、3 人がそろわないレース",
    "market": f"確定の単勝から M-a(horse_aptitude.market、当てはめ {FIT[0]}〜{FIT[1]}、phase83 と同じ)",
    "metric": "3着内の超過(実際 − 見込み)の差 = 印 − 対照。見込みの十分位(全期間の印と対照の行から作る)でそろえる horse_aptitude.matched_diff、"
              f"開催日のブロック {N_BOOT} 回、seed {SEED}",
    "keep_rule": f"判定は main({MAIN[0]}〜{MAIN[1]}、勘より前)だけ: 差の 95% 区間の上限 < 0、かつ印の超過(開催日のブロック)の 95% 区間の上限 < 0。"
                 f"通ったうえで sub({SUB[0]}〜{SUB[1]}、勘の元と重なる)の差の点推定 < 0 なら残る、≥ 0 なら P-不安定の案",
    "power_gate": f"main と sub の行で、見込みを生の Harville(λ = 1)にして行ごとに 3着内を乱数で引く。印の確率だけ −{DROP:.2f} にして {POWER_SIMS} 回、"
                  "残す規則が通る割合 < 0.5 なら「検出力不足で回さず」(Stage 1 は省き、前向きの記録の相談へ)",
    "after": "main で通らない → P-終了の案。main で通り sub が負でない → P-不安定の案。通る → 前向きの記録の相談(読みのボタンの「飛ぶ」を含む)。"
             "表示・道具には出さない。人気馬を外して儲ける形にはしない(phase116)。副からこの窓で新しい仮説を立てない",
    "secondary": "(記述)同じレースの笹川以外の確定人気 ≤ 5 の馬の差と、差の差。競馬場ごと(印 30 頭以上)。年ごと。確定人気 1〜3・4〜5。"
                 "複勝・単勝の回収率(確定払戻、印と対照)",
    "dry_run": {"null_seeds": list(DRY_SEEDS), "power_sims": POWER_SIMS, "criteria": DRY_CRITERIA},
    "impression": "勘は 2025 年以降のレースから(ユーザーの回答 2026-10-29)",
    "review": "reviewer 2026-10-29 の指摘 1・3 で v1 から変えた(判定を勘より前だけに、差の差の記述)",
}


def in_win(date: str, w: tuple[str, str]) -> bool:
    return w[0] <= date <= w[1]


def population(conn) -> dict[str, dict]:
    """対象のレース → {"date", "track", "runners": {horse_id: (馬番, jockey_id, 単勝, 確定人気)}}。着順は読まない。"""
    races = {}
    for rid, d, tc, surf, conds, name in conn.execute(
            "SELECT race_id, date, track_code, surface, conditions, race_name FROM races WHERE date IS NOT NULL AND date BETWEEN ? AND ?",
            (START, END)):
        if tc == BANEI or surf != "ダート" or "新馬" in (conds or "") or "新馬" in (name or ""):
            continue
        races[rid] = {"date": d, "track": tc, "runners": {}, "ids": []}
    for rid, hid, num, jid, odds, pop in conn.execute(
            "SELECT race_id, horse_id, horse_number, jockey_id, win_odds, popularity FROM entries"):
        r = races.get(rid)
        if r is None or not odds or odds <= 0 or not hid or not num:
            continue  # horse_aptitude.load_races と同じ(取消・除外は出走していない扱い)
        r["ids"].append(hid)
        r["runners"][hid] = (int(num), jid, float(odds), pop)
    return {rid: {"date": r["date"], "track": r["track"], "runners": r["runners"]} for rid, r in races.items()
            if len(r["ids"]) >= 5 and len(set(r["ids"])) == len(r["ids"])}


def k2_rows(popn: dict[str, dict], others: bool = False) -> list[dict]:
    """笹川の確定人気 ≤ 5 の騎乗(others = True なら、そのレースの笹川以外の確定人気 ≤ 5 の馬)。mark = 3 人がそろうレース。"""
    rows = []
    for rid in sorted(popn):
        r = popn[rid]
        jids = {v[1] for v in r["runners"].values()}
        if SASAKAWA not in jids or not any(v[1] == SASAKAWA and v[3] is not None and v[3] <= POP_MAX for v in r["runners"].values()):
            continue
        for hid, (num, jid, _odds, pop) in sorted(r["runners"].items(), key=lambda kv: kv[1][0]):
            if pop is None or pop > POP_MAX or (jid == SASAKAWA) == others:
                continue
            rows.append({"rid": rid, "date": r["date"], "track": r["track"], "hid": hid, "num": num, "pop": int(pop), "mark": TRIO <= jids})
    return rows


def sha_ids(ids) -> str:
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


def sha_rows(rows: list[dict]) -> str:
    return hashlib.sha256(json.dumps([(x["rid"], x["hid"], x["mark"]) for x in rows]).encode()).hexdigest()


def raw_top3(r: dict) -> dict[str, float]:
    """λ = 1 の Harville の 3着内(確定の単勝の 1÷オッズを正規化)。結果を読まない。"""
    q = {h: 1.0 / v[2] for h, v in r["runners"].items()}
    s = sum(q.values())
    return compute_finish_probabilities({h: p / s for h, p in q.items()}, 1.0, 1.0).top3


def to_rows(rows: list[dict], vals: dict[tuple[str, str], tuple]) -> list[ha.Row]:
    """vals[(race_id, horse_id)] = (exp3, expw, top3, win, win_ret, place_ret)。"""
    out = []
    for x in rows:
        e3, ew, t3, w, wr, pr_ = vals[(x["rid"], x["hid"])]
        rw = ha.Row(x["rid"], x["date"], x["hid"], e3, ew, bool(t3), bool(w), wr, pr_)
        rw.flags = {"K2": x["mark"], "year": x["date"][:4], "pop": x["pop"], "track": x["track"]}
        out.append(rw)
    return out


def deciles_of(rows: list[ha.Row]) -> np.ndarray:
    return np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))


def diff_of(md: dict, metric: str = "excess_top3"):
    return (md.get(metric) or {}).get("diff")


def judge(rows: list[ha.Row], seed: int, n_boot: int) -> dict:
    """main の差・印の超過(判定)と sub の差(切り分け)。"""
    dec = deciles_of(rows)
    main = [rw for rw in rows if in_win(rw.date, MAIN)]
    sub = [rw for rw in rows if in_win(rw.date, SUB)]
    md = ha.matched_diff(main, "K2", dec, np.random.default_rng(seed), n_boot)
    marks = [rw for rw in main if rw.flags["K2"]]
    fe = ml.block_mean_ci(np.array([float(rw.top3) - rw.exp3 for rw in marks]), [rw.date for rw in marks],
                          np.random.default_rng(seed), n_boot)
    ms = ha.matched_diff(sub, "K2", dec, np.random.default_rng(seed), n_boot)
    ex = md.get("excess_top3") or {}
    main_pass = bool(ex.get("ci95") and ex["ci95"][1] < 0 and fe["ci95"][1] < 0)
    d_sub = diff_of(ms)
    return {"main": md, "mark_excess": fe, "sub": ms, "diff_sub": d_sub, "main_pass": main_pass,
            "keep": bool(main_pass and d_sub is not None and d_sub < 0), "deciles": [float(x) for x in dec]}


def meta(extra: dict | None = None) -> dict:
    m = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git("rev-parse", "HEAD"),
         "script_sha256": sha256_file(THIS), "candidates_sha256": sha256_file(CANDS) if CANDS.exists() else None}
    for name in ("horse_aptitude.py", "market_lore_check.py", "db_window_nar.py"):
        m[f"{name}_sha256"] = sha256_file(ROOT / "scripts" / name)
    m.update(extra or {})
    return m


def write(out: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: v for k, v in obj.items() if k != "detail"}, ensure_ascii=False, indent=1, default=float)[:8000])


def load_pre():
    conn = load_window_nar(START, END, tables=PRE_TABLES)
    info = describe(conn, START, END, PRE_TABLES)
    popn = population(conn)
    return conn, info, popn, k2_rows(popn), k2_rows(popn, others=True)


def cmd_counts() -> int:
    out = LOGS / "counts.json"
    if out.exists():
        raise SystemExit("counts.json が既にある")
    _conn, info, popn, rows, others = load_pre()
    c = Counter()
    e = []
    for x in rows:
        k = "mark" if x["mark"] else "ctrl"
        w = "main" if in_win(x["date"], MAIN) else "sub"
        c[f"{w}|{k}"] += 1
        c[f"{x['date'][:4]}|{k}"] += 1
        if w == "main":
            c[f"main_pop{'1_3' if x['pop'] <= 3 else '4_5'}|{k}"] += 1
            c[f"main_track{x['track']}|{k}"] += 1
            if x["mark"]:
                e.append(raw_top3(popn[x["rid"]])[x["hid"]])
    for x in others:
        c[f"others_{'main' if in_win(x['date'], MAIN) else 'sub'}|{'mark' if x['mark'] else 'ctrl'}"] += 1
    mde = 1.96 * float(np.sqrt(sum(p * (1 - p) for p in e))) / max(len(e), 1)
    if not CANDS.exists():
        LOGS.mkdir(parents=True, exist_ok=True)
        CANDS.write_text(json.dumps(CANDIDATES, ensure_ascii=False, indent=1), encoding="utf-8")
    write(out, {"meta": meta({"describe": info}), "races": len(popn),
                "trio_races": sum(1 for r in popn.values() if TRIO <= {v[1] for v in r["runners"].values()}),
                "by": dict(sorted(c.items())), "main_mark_expected_top3_lambda1": round(float(np.mean(e)), 4) if e else None,
                "approx_mde95_main_mark_excess_pt": round(100 * mde, 2),
                "population_sha256": sha_ids(popn), "rows_sha256": sha_rows(rows), "others_sha256": sha_rows(others)})
    return 0


def simulate_rows(rows: list[dict], e3: dict, rng, drop: float = 0.0) -> list[ha.Row]:
    vals = {}
    for x in rows:
        p = e3[(x["rid"], x["hid"])]
        t = float(rng.random() < (max(0.0, p - drop) if x["mark"] else p))
        vals[(x["rid"], x["hid"])] = (p, 0.0, t, 0.0, float("nan"), float("nan"))
    return to_rows(rows, vals)


def cmd_dry_run() -> int:
    out = LOGS / "dry_run.json"
    if out.exists():
        raise SystemExit("dry_run.json が既にある")
    _conn, info, popn, rows, _others = load_pre()
    e3 = {(x["rid"], x["hid"]): raw_top3(popn[x["rid"]])[x["hid"]] for x in rows}
    runs, keeps, cover = {}, 0, 0
    for seed in DRY_SEEDS:
        j = judge(simulate_rows(rows, e3, np.random.default_rng(SEED * 1000 + seed)), SEED + seed, N_BOOT)
        ci = j["main"]["excess_top3"]["ci95"]
        cov = bool(ci[0] <= 0.0 <= ci[1])
        keeps += j["keep"]; cover += cov
        runs[f"null_{seed}"] = {"diff": diff_of(j["main"]), "ci95": ci, "keep": j["keep"], "covers_0": cov}
    passes, diffs = 0, []
    for s in range(POWER_SIMS):
        j = judge(simulate_rows(rows, e3, np.random.default_rng(SEED * 100000 + s), DROP), s, POWER_BOOT)
        passes += j["keep"]
        diffs.append(diff_of(j["main"]))
    power = passes / POWER_SIMS
    verdict = {"null_keep": keeps, "null_cover": cover, "power_at_drop": power, "drop": DROP, "criteria": DRY_CRITERIA,
               "pass": keeps <= DRY_CRITERIA["null_keep_max"] and cover >= DRY_CRITERIA["null_cover_min"] and power >= DRY_CRITERIA["power_min"]}
    write(out, {"meta": meta({"describe": info, "dry_run": True, "rows_sha256": sha_rows(rows)}), "runs": runs,
                "power": {"sims": POWER_SIMS, "boot": POWER_BOOT, "passes": passes, "main_diff_mean": float(np.mean(diffs)),
                          "note": "見込みは生の Harville(λ = 1)。本番の M-a の当てはめの段は通さない"},
                "verdict": verdict})
    return 0 if verdict["pass"] else 3


def guard_run(out: Path) -> dict:
    if out.exists():
        raise SystemExit("run.json が既にある(1 回だけ)")
    for p in (THIS, CANDS, *(ROOT / "scripts" / n for n in ("horse_aptitude.py", "market_lore_check.py", "db_window_nar.py"))):
        if not committed_clean(p):
            raise SystemExit(f"{p.relative_to(ROOT).as_posix()} がコミットされていないか変更がある")
    prefix = sha256_file(CANDS)[:16]
    if prefix not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"oos_ledger に candidates の sha256 の先頭 {prefix} を書いた開始の行が無い")
    dry = LOGS / "dry_run.json"
    v = json.loads(dry.read_text(encoding="utf-8"))["verdict"] if dry.exists() else None
    if not v or not v["pass"]:
        raise SystemExit(f"dry_run.json の合否が通っていない(検出力不足なら回さない): {v}")
    return v


def described(hrows: list[ha.Row], dec: np.ndarray, n_boot: int = 200) -> dict:
    """記述(向きだけ。区間は使わない)。"""
    md = ha.matched_diff(hrows, "K2", dec, np.random.default_rng(SEED), n_boot)
    return {"n": md.get("n", 0), "diff_top3": diff_of(md), "diff_place_roi": diff_of(md, "place_roi")}


def cmd_run() -> int:
    out = LOGS / "run.json"
    guard_run(out)
    counted = json.loads((LOGS / "counts.json").read_text(encoding="utf-8"))
    conn = load_window_nar(START, END, tables=TABLES)
    info = describe(conn, START, END, TABLES)
    popn = population(conn)
    rows, others = k2_rows(popn), k2_rows(popn, others=True)
    if (sha_ids(popn), sha_rows(rows), sha_rows(others)) != (counted["population_sha256"], counted["rows_sha256"], counted["others_sha256"]):
        raise SystemExit("母集団か印・対照の行が counts と違う(入力が変わった)")
    races = [r for r in ha.load_races(conn, end=END) if r.track != BANEI]
    mk = ha.market(races, fit_period=FIT)
    sub_ids = {r.race_id for r in races if START <= r.date <= END and r.surface == "ダート"}
    if sub_ids != set(popn):
        raise SystemExit(f"horse_aptitude.load_races と母集団が違う({len(sub_ids)} ≠ {len(popn)})")
    vals = {}
    for r in races:
        if r.race_id not in popn:
            continue
        for x in r.runners:
            wr = r.win_pay.get(x.number, 0) / 100.0 if r.has_win_pay else float("nan")
            pl = r.place_pay.get(x.number, 0) / 100.0 if r.has_place_pay else float("nan")
            vals[(r.race_id, x.horse_id)] = (x.exp3, x.expw, x.top3, x.win, wr, pl)
    hrows, horows = to_rows(rows, vals), to_rows(others, vals)
    j = judge(hrows, SEED, N_BOOT)
    dec = np.array(j["deciles"])
    deco = deciles_of(horows)
    main_rows = [rw for rw in hrows if in_win(rw.date, MAIN)]
    desc = {"by_year": {y: described([rw for rw in hrows if rw.flags["year"] == y], dec) for y in YEARS},
            "main_by_pop": {name: described([rw for rw in main_rows if f(rw.flags["pop"])], dec)
                            for name, f in (("pop1_3", lambda p: p <= 3), ("pop4_5", lambda p: p >= 4))},
            "main_by_track": {}, "others": {}}
    marks_by_track = Counter(rw.flags["track"] for rw in main_rows if rw.flags["K2"])
    for tc, n in sorted(marks_by_track.items()):
        if n >= TRACK_MIN_MARKS:
            desc["main_by_track"][tc] = described([rw for rw in main_rows if rw.flags["track"] == tc], dec)
    for name, w in (("main", MAIN), ("sub", SUB)):
        mo = ha.matched_diff([rw for rw in horows if in_win(rw.date, w)], "K2", deco, np.random.default_rng(SEED), N_BOOT)
        own = diff_of(j["main"] if name == "main" else j["sub"])
        desc["others"][name] = {"others": {k: mo.get(k) for k in ("n", "actual_top3", "expected_top3", "excess_top3")},
                                "sasakawa_diff": own, "diff_in_diff": (own - diff_of(mo)) if own is not None and diff_of(mo) is not None else None}
    ex = j["main"]["excess_top3"]
    result = ("残る(前向きの記録の相談だけ。表示・道具には出さない)" if j["keep"]
              else "勘より前では負だが、勘と重なる期間で向きが違う(P-不安定の案)" if j["main_pass"]
              else "切る(P-終了の案)")
    write(out, {"meta": meta({"describe": info, "market": mk}),
                "summary": {"main_diff_top3": ex["diff"], "main_diff_ci95": ex["ci95"], "main_mark_actual_top3": j["main"]["actual_top3"],
                            "main_mark_expected_top3": j["main"]["expected_top3"], "main_mark_excess": j["mark_excess"],
                            "sub_diff_top3": j["diff_sub"], "keep": j["keep"], "result": result,
                            "main_place_roi": j["main"].get("place_roi"), "n_main_marks": j["main"]["n"]},
                "detail": {"judge": j, "described": desc}})
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["counts", "dry-run", "run"])
    a = ap.parse_args(argv)
    return {"counts": cmd_counts, "dry-run": cmd_dry_run, "run": cmd_run}[a.cmd]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
