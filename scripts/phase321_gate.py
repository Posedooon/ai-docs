"""phase321 門(設計 reports/phase321_bias_marks_design.md 6 章)。当日の偏りの Δ を、予想の画面の 3着内率 p に足すと
良くなる向きかを、過去の地方で 1 回だけ確かめる。測るだけで、予想・画面・記録は変えない。

  uv run python scripts/phase321_gate.py counts [--off-hours]   件数と入力の指紋(結果は読まない。重い。平日 7:30〜21:30)
  uv run python scripts/phase321_gate.py run                     κ と合否(1 回だけ。台帳 6 章の開始の行のコミットが要る。軽い)

- p = phase306 の読み込み(_prepare)と phase308 の model_p3(nar_v1 + 表示の補正の最新版)。import して呼ぶだけ(変えない)。
  場の特徴・馬場の足し引きは入れない(Δ は普段を引いた当日の分。過去のレースに場の特徴の群を当てる道具は重いので作らない)。
- Δ = 表示と同じ決め: dev.json の市場の物差しと γ(nar_bias_check.display_stage)、前日までの普段の差(track_bias_live.PastBaseline)、
  同じ日・場・芝ダの前の確定レースで b(track_bias_live.b_day)、馬ごとは track_bias_live.sides。主は前のレース全部、参考に R−2 以前だけ。
- 期間: 主 2026-01-01〜06-30(今の地方の予想の学習の外)、参考 2025-07-01〜12-31。2026-07-01 以降は読まない。
- 合否(回す前に固定): 主の期間・主の Δ・場 × 日ブロックで、κ の 95% 区間の下限 > 0 かつ κ の点推定 ≥ 0.5。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import track_bias_check as tb  # noqa: E402
import track_bias_live as tbl  # noqa: E402

THIS = Path(__file__).resolve()
OUT_DIR = ROOT / "reports" / "phase321_logs"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_CH6 = "## 6. 表示が登録"
LEDGER_MARK = "phase321 門 run の開始の行"
MAIN = ("2026-01-01", "2026-06-30")
REF = ("2025-07-01", "2025-12-31")
PERIODS = {"主": MAIN, "参考": REF}
LAST_READ = "2026-06-30"  # 2026-07〜09 は地方の取り置き
KAPPA_MIN = 0.5  # 足したときの二乗誤差の変化は ΣΔ²(1 − 2κ)。これ未満は足すと悪くなる
N_BOOT = 2000
SEED = 0
EPS = 1e-3
JST = timezone(timedelta(hours=9))
CODE_FILES = (THIS, ROOT / "scripts" / "track_bias_live.py", ROOT / "scripts" / "track_bias_check.py", ROOT / "scripts" / "nar_bias_check.py",
              ROOT / "scripts" / "horse_aptitude.py", ROOT / "scripts" / "phase306_nar_going.py", ROOT / "scripts" / "phase308_nar_going_elements.py")


# ---- 部品(テストあり) -------------------------------------------------------------------------------
def check_periods(periods: dict) -> None:
    """どの期間も 2026-06-30 までで終わる(取り置きを読まない守り)。"""
    for name, (lo, hi) in periods.items():
        if hi > LAST_READ or lo > hi:
            raise SystemExit(f"期間 {name} {lo}〜{hi} は読まない(2026-07-01 以降は取り置き)")


def passes(lo: float | None, kappa: float | None) -> bool:
    """合否: κ の 95% 区間の下限 > 0 かつ κ の点推定 ≥ 0.5。"""
    return lo is not None and kappa is not None and lo > 0 and kappa >= KAPPA_MIN


def bias_rows(races, start: str, end: str) -> dict:
    """race_id → {date, track, nums, b_all, b_r2}。表示(nar_bias_live.compute)と同じ決め: 普段の差は前日まで、
    b は同じ日・場・芝ダで今回より前の、r のある確定レース(主 = 全部、参考 = R−2 以前だけ)。races は市場の物差しを当てた後。"""
    pb = tbl.PastBaseline()
    by_day = defaultdict(list)
    for r in races:
        if r.date <= end:
            by_day[r.date].append(r)
    out = {}
    for day in sorted(by_day):
        recs = [(r, tbl.race_r(r, False), pb.base(tbl.course_key(r))) for r in by_day[day]]
        if day >= start:
            groups = defaultdict(list)
            for r, rr, base in recs:
                groups[(r.track, r.surface)].append((tb.rnum(r.race_id), rr, base, r))
            for g in groups.values():
                for R, _rr, _base, r in g:
                    prior = [(x[1], x[2]) for x in g if x[0] < R and x[1] is not None]
                    prior_r2 = [(x[1], x[2]) for x in g if x[0] <= R - 2 and x[1] is not None]
                    out[r.race_id] = {"date": day, "track": r.track, "nums": sorted(int(z.number) for z in r.runners),
                                      "b_all": tbl.b_day(prior), "b_r2": tbl.b_day(prior_r2)}
        for r, rr, _base in recs:
            if rr is not None:
                pb.add(tbl.course_key(r), rr)
    return out


def kappa_stats(delta: np.ndarray, resid: np.ndarray, blocks: np.ndarray, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """κ = ΣΔ·残り / ΣΔ² と、ブロックを引き直した 95% 区間。"""
    a, d = delta * resid, delta ** 2
    ub, inv = np.unique(blocks, return_inverse=True)
    A, D = np.bincount(inv, a, len(ub)), np.bincount(inv, d, len(ub))
    if D.sum() <= 0:
        return {"kappa": None, "ci95": [None, None], "n_blocks": int(len(ub))}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(ub), size=(n_boot, len(ub)))
    kb = A[idx].sum(axis=1) / np.maximum(D[idx].sum(axis=1), 1e-18)
    return {"kappa": float(A.sum() / D.sum()), "ci95": [float(np.quantile(kb, 0.025)), float(np.quantile(kb, 0.975))],
            "n_blocks": int(len(ub))}


def loss_diffs(p: np.ndarray, delta: np.ndarray, y: np.ndarray, blocks: np.ndarray, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """参考: 1 頭あたりの(足した後 − 足す前)の二乗誤差と対数損失の差と、ブロックを引き直した 95% 区間(先例 nar_top3_display_fit と同じ向き)。"""
    q = np.clip(p + delta, EPS, 1 - EPS)
    p0 = np.clip(p, EPS, 1 - EPS)
    br = (q - y) ** 2 - (p0 - y) ** 2
    ll = -(y * np.log(q) + (1 - y) * np.log(1 - q)) + (y * np.log(p0) + (1 - y) * np.log(1 - p0))
    ub, inv = np.unique(blocks, return_inverse=True)
    n = np.bincount(inv, None, len(ub))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(ub), size=(n_boot, len(ub)))
    out = {}
    for name, v in (("二乗誤差", br), ("対数損失", ll)):
        S = np.bincount(inv, v, len(ub))
        boot = S[idx].sum(axis=1) / n[idx].sum(axis=1)
        out[name] = {"mean": float(v.mean()), "ci95": [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))]}
    return out


# ---- 守り ----------------------------------------------------------------------------------------
def _sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def code_hashes() -> dict:
    return {str(f.relative_to(ROOT)).replace("\\", "/"): _sha(f) for f in CODE_FILES}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def ledger_guard(text: str) -> None:
    at6 = text.find(LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK), (text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0)
    if n_all != 1 or n6 != 1:
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")


def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def _now() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


# ---- counts(結果は読まない) ------------------------------------------------------------------------
def run_counts(off_hours: bool = False, log=print) -> dict:
    import horse_aptitude as ha
    import nar_bias_check as nbc
    import phase306_nar_going as p306
    import phase308_nar_going_elements as p308
    from keiba_ai import nar_model as nm

    if (OUT_DIR / "run_started.json").exists() or (OUT_DIR / "run.json").exists():
        raise SystemExit("run が始まっている。counts はもう作り直さない")
    check_periods(PERIODS)
    guard = p306.resource_guard(off_hours)
    stage = nbc.display_stage()
    if stage.get("stage") != "full" or stage.get("gamma") is None or not stage.get("market"):
        raise SystemExit(f"表示の段階が full でない・γ か市場の物差しが無い: {stage.get('stage')}")
    conn, races, _dirs, _conds = nbc.load(LAST_READ)
    conn.close()
    ha.market(races, fixed=stage["market"])
    bias = bias_rows(races, REF[0], MAIN[1])
    log(f"偏りの行 {len(bias)} レース")
    art, data, _prod = p306._prepare(False, nm.NAR_DB, nm.JRA_DBS, log)
    p3 = p308.model_p3(data, art, p306.latest_iso())
    rows = []
    for i in np.flatnonzero(data.block >= 0):
        meta = data.rows[i]
        bi = bias.get(meta.race_id)
        per = next((k for k, (lo, hi) in PERIODS.items() if lo <= meta.date <= hi), None)
        if bi is None or per is None or bi["b_all"] is None:
            continue
        d_all = {h["number"]: h["delta_pt"] / 100 for h in tbl.sides(bi["nums"], bi["b_all"], stage["gamma"])}
        d_r2 = ({h["number"]: h["delta_pt"] / 100 for h in tbl.sides(bi["nums"], bi["b_r2"], stage["gamma"])}
                if bi["b_r2"] is not None else {})
        for j in range(int(data.n[i])):
            num, p = int(data.num[i, j]), float(p3[i, j])
            if not data.mask[i, j] or num not in d_all or not np.isfinite(p):
                continue
            rows.append((per, meta.race_id, meta.date, str(bi["track"]), num, round(p, 10), round(d_all[num], 10),
                         None if num not in d_r2 else round(d_r2[num], 10)))
    rows.sort(key=lambda x: (x[1], x[4]))
    blob = pickle.dumps(rows, protocol=4)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "inputs.pkl").write_bytes(blob)
    out = {"generated_at": _now(), "head": git("rev-parse", "--short", "HEAD").strip(), "guard": guard,
           "periods": PERIODS, "gamma": stage["gamma"], "market_sha256": hashlib.sha256(json.dumps(stage["market"], sort_keys=True).encode()).hexdigest(),
           "inputs_sha256": hashlib.sha256(blob).hexdigest(), "code_sha256": code_hashes(),
           "counts": {k: {"races": len({r[1] for r in rows if r[0] == k}), "horses": sum(1 for r in rows if r[0] == k),
                          "horses_r2": sum(1 for r in rows if r[0] == k and r[7] is not None)} for k in PERIODS}}
    _write("counts.json", out)
    return out


# ---- run(1 回だけ。ここで初めて結果を読む) ------------------------------------------------------------------
def results(race_ids: list[str]) -> dict:
    """(race_id, 馬番) → 3着内なら 1(着順なし = 中止は 0)。keiba_nar.db を読むだけ。"""
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba_nar.db').as_posix()}?mode=ro", uri=True, timeout=30)
    out = {}
    try:
        for k in range(0, len(race_ids), 500):
            chunk = race_ids[k:k + 500]
            q = f"SELECT race_id, horse_number, finish_position FROM entries WHERE race_id IN ({','.join('?' * len(chunk))})"
            for rid, num, fin in conn.execute(q, chunk):
                try:
                    f = int(fin) if fin is not None else None
                except (TypeError, ValueError):
                    f = None
                out[(rid, int(num))] = 1.0 if f is not None and 1 <= f <= 3 else 0.0
    finally:
        conn.close()
    return out


def run_run(log=print) -> dict:
    if (OUT_DIR / "run_started.json").exists() or (OUT_DIR / "run.json").exists():
        raise SystemExit("run_started.json か run.json が既にある(run は 1 回だけ)")
    counts = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    blob = (OUT_DIR / "inputs.pkl").read_bytes()
    if hashlib.sha256(blob).hexdigest() != counts["inputs_sha256"]:
        raise SystemExit("inputs.pkl が counts の時点と違う")
    if code_hashes() != counts["code_sha256"]:
        raise SystemExit("道具のコードが counts の時点と違う")
    ledger_guard(LEDGER.read_text(encoding="utf-8"))
    ledger_guard(git("show", "HEAD:reports/oos_ledger.md"))  # 書いただけでコミットしていない開始の行では回さない
    _write("run_started.json", {"started_at": _now(), "head": git("rev-parse", "--short", "HEAD").strip()})
    rows = pickle.loads(blob)
    y_of = results(sorted({r[1] for r in rows}))
    y_sha = hashlib.sha256("\n".join(f"{k[0]}:{k[1]}:{int(v)}" for k, v in sorted(y_of.items())).encode()).hexdigest()
    out = {"generated_at": _now(), "head": git("rev-parse", "--short", "HEAD").strip(), "counts_inputs_sha256": counts["inputs_sha256"],
           "results_sha256": y_sha, "gamma": counts["gamma"], "variants": {}}
    for name, per, col, by_week in (("主", "主", 6, False), ("参考: 場×週", "主", 6, True), ("参考: R−2 以前だけ", "主", 7, False),
                                    ("参考: 2025-07〜12", "参考", 6, False)):
        sel = [r for r in rows if r[0] == per and r[col] is not None and (r[1], r[4]) in y_of]
        if not sel:
            out["variants"][name] = {"horses": 0}
            continue
        p = np.array([r[5] for r in sel])
        d = np.array([r[col] for r in sel])
        y = np.array([y_of[(r[1], r[4])] for r in sel])
        if by_week:
            blocks = np.array([f"{r[3]}:{_date.fromisoformat(r[2]).isocalendar()[0]}-{_date.fromisoformat(r[2]).isocalendar()[1]}" for r in sel])
        else:
            blocks = np.array([f"{r[3]}:{r[2]}" for r in sel])
        ks = kappa_stats(d, y - p, blocks)
        out["variants"][name] = {"horses": len(sel), "races": len({r[1] for r in sel}), **ks, "loss": loss_diffs(p, d, y, blocks)}
    main = out["variants"]["主"]
    out["pass"] = passes(main.get("ci95", [None])[0], main.get("kappa"))
    _write("run.json", out)
    return out


def report(res: dict) -> str:
    lines = [f"合否: {'通る' if res['pass'] else '通らない'}(主: κ の 95% 区間の下限 > 0 かつ κ ≥ {KAPPA_MIN})"]
    for name, v in res["variants"].items():
        if not v.get("horses"):
            lines.append(f"- {name}: 馬なし")
            continue
        lo, hi = v["ci95"]
        lines.append(f"- {name}: {v['races']} レース・{v['horses']} 頭、κ {v['kappa']:+.2f}(95% {lo:+.2f}〜{hi:+.2f}、ブロック {v['n_blocks']})"
                     f"、二乗誤差の差 {v['loss']['二乗誤差']['mean']:+.6f}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("counts")
    c.add_argument("--off-hours", action="store_true")
    sub.add_parser("run")
    a = ap.parse_args(argv)
    if a.cmd == "counts":
        print(json.dumps(run_counts(off_hours=a.off_hours)["counts"], ensure_ascii=False))
    else:
        print(report(run_run()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
