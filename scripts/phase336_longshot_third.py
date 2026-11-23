"""phase336 人気薄で3着に寄る騎手はいるか(記述)。設計 reports/phase336_longshot_third_design.md

問い 1: 黛(01109)の 10番人気以下の 1・2・3着の実際と、(人気の順位 × 頭数)の区分ごとの全騎手の率からの見込み。
問い 2(主): 騎手ごとの「偏り」=(3着の超過)−(1・2着の超過)が前半(2020〜22)から後半(2023〜24)へ続くか。
使い方: --counts(騎乗・騎手の数だけ。着順は読まない)/ --run(1 回だけ。run.json があれば止まる)。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import sources  # noqa: E402
from phase214_sale_price import MIN_RUNNERS, NOT_STARTED, VALID_FINISH, _ro, ranks_of  # noqa: E402
from phase334_jockey_distance import persist  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase336_logs"
WINDOW, SPLIT = ("2020-01-01", "2024-12-31"), "2023-01-01"
TARGET = "01109"  # 黛弘人
MAIN_RANK, SENS_RANK = 10, 6  # 10番人気以下(主)・6番人気以下(感度)
MIN_HALF = 200  # 問い 2: 前半・後半それぞれの騎乗数
MIN_LIST = 300  # 問い 1 の並べ: 5 年での騎乗数
N_BOOT, SEED = 10_000, 0


def load(results: bool, window=WINDOW, path: Path | None = None):
    """→ [(日付, 騎手コード, 人気の順位, 頭数, 着順 or None)]。results=False は着順を読まない。"""
    d0, d1 = window
    if path is None:
        path = sources.central_db("research", until=d1).path
    conn = _ro(path)
    races = {rid: d for rid, d in conn.execute(
        "SELECT race_id, date FROM races WHERE date BETWEEN ? AND ? AND surface IN ('芝', 'ダート')", (d0, d1))}
    fin = "e.finish_position" if results else "NULL"
    ents = conn.execute(
        f"SELECT e.race_id, e.horse_number, e.jockey_id, e.win_odds, j.abnormal, {fin} FROM entries e "
        "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number "
        "JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?", (d0, d1)).fetchall()
    conn.close()
    dates = list(races.values())
    if dates and (min(dates) < d0 or max(dates) > d1):
        raise SystemExit(f"窓の外の日付を読んだ({min(dates)}〜{max(dates)})")
    by_race = defaultdict(list)
    for rid, num, jid, odds, abn, f in ents:
        if rid in races and num is not None and abn not in NOT_STARTED and odds and odds > 0:
            by_race[rid].append((int(num), str(jid or "").strip(), float(odds), abn, f))
    rows = []
    for rid, v in by_race.items():
        if len(v) < MIN_RUNNERS:
            continue
        rk = ranks_of({e[0]: e[2] for e in v})
        for num, jid, _o, abn, f in v:
            if not jid:
                continue
            pos = int(f) if (results and abn in VALID_FINISH and f and f > 0) else None
            rows.append((races[rid], jid, rk[num], len(v), pos))
    return rows


def excess(rows, min_rank: int) -> dict:
    """同じ半分の中の (人気の順位, 頭数) の区分ごとの全騎手の 1・2・3着の率で見込む。
    → 騎手 → [騎乗数, 1着, 2着, 3着, 見込み 1着, 見込み 2着, 見込み 3着]。"""
    sel = [r for r in rows if r[2] >= min_rank]
    cell = defaultdict(lambda: np.zeros(4))
    for r in sel:
        c = cell[(r[2], r[3])]
        c[0] += 1
        if r[4] in (1, 2, 3):
            c[r[4]] += 1
    out = defaultdict(lambda: np.zeros(7))
    for r in sel:
        c = cell[(r[2], r[3])]
        o = out[r[1]]
        o[0] += 1
        if r[4] in (1, 2, 3):
            o[r[4]] += 1
        o[4:7] += c[1:4] / c[0]
    return out


def bias_cells(rows, min_rank: int):
    """persist() に渡す形: 騎手 → (騎乗数, 偏りの和, 0)。偏り = (3着 − 見込み) − (1・2着 − 見込み)。"""
    return {(j,): (o[0], (o[3] - o[6]) - (o[1] + o[2] - o[4] - o[5]), 0.0) for j, o in excess(rows, min_rank).items()}


def halves(rows, min_rank: int):
    a = bias_cells([r for r in rows if r[0] < SPLIT], min_rank)
    b = bias_cells([r for r in rows if r[0] >= SPLIT], min_rank)
    keys = sorted(k for k in a if k in b and a[k][0] >= MIN_HALF and b[k][0] >= MIN_HALF)
    return a, b, keys


def target_part(rows, min_rank: int) -> dict:
    """問い 1: 黛の実際・見込みと、3着内のうち 3着の割合の区間(騎乗ごとの復元抽出)。"""
    sel = [r for r in rows if r[2] >= min_rank]
    cell = defaultdict(lambda: np.zeros(4))
    for r in sel:
        cell[(r[2], r[3])][0] += 1
        if r[4] in (1, 2, 3):
            cell[(r[2], r[3])][r[4]] += 1
    mine = [r for r in sel if r[1] == TARGET]
    act = np.array([[r[4] == k for k in (1, 2, 3)] for r in mine], float)
    exp = np.array([cell[(r[2], r[3])][1:4] / cell[(r[2], r[3])][0] for r in mine])
    a, e = act.sum(0), exp.sum(0)
    rng = np.random.default_rng(SEED)
    bs = []
    for _ in range(N_BOOT):
        i = rng.integers(0, len(mine), len(mine))
        s = act[i].sum(0)
        if s.sum() > 0:
            bs.append(s[2] / s.sum())
    all_j = excess(rows, min_rank)
    share = {j: (o[3] / o[1:4].sum() - o[6] / o[4:7].sum()) for j, o in all_j.items() if o[0] >= MIN_LIST and o[1:4].sum() > 0}
    me = share.get(TARGET)
    return {"rides": len(mine), "actual_1_2_3": [int(v) for v in a], "expected_1_2_3": [float(v) for v in e],
            "third_share_actual": float(a[2] / a.sum()) if a.sum() else None,
            "third_share_expected": float(e[2] / e.sum()),
            "third_share_ci95": [float(v) for v in np.quantile(bs, [0.025, 0.975])] if bs else None,
            "jockeys_listed": len(share), "jockeys_at_or_above_target": sum(1 for v in share.values() if me is not None and v >= me)}


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def write(name: str, out: dict) -> str:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    data = json.dumps(out, ensure_ascii=False, indent=1, default=float).encode("utf-8")
    (OUT_DIR / name).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def main(mode: str) -> dict:
    if mode == "run" and (OUT_DIR / "run.json").exists():
        raise SystemExit("run.json がある(1 回だけ)")
    t0 = time.time()
    rows = load(results=(mode == "run"))
    out = {"commit": git_head(), "mode": mode, "window": WINDOW, "split": SPLIT, "rows": len(rows),
           "max_date": max(r[0] for r in rows), "min_half": MIN_HALF}
    counts = {}
    for name, mr in (("main_10plus", MAIN_RANK), ("sens_6plus", SENS_RANK)):
        n = defaultdict(lambda: [0, 0])
        for r in rows:
            if r[2] >= mr:
                n[r[1]][int(r[0] >= SPLIT)] += 1
        keep = [j for j, (x, y) in n.items() if x >= MIN_HALF and y >= MIN_HALF]
        counts[name] = {"rides": sum(x + y for x, y in n.values()), "jockeys": len(keep),
                        "target_rides_first_second": n.get(TARGET, [0, 0])}
    out["counts"] = counts
    if mode == "counts":
        out["elapsed_sec"] = round(time.time() - t0, 1)
        out["sha256"] = write("counts.json", out)
        return out
    prev = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))  # 守り: 前の段と件数が同じ
    if (prev["rows"], prev["counts"]) != (len(rows), json.loads(json.dumps(counts))):
        raise SystemExit("counts.json と件数が合わない")
    res = {"q1_target_10plus": target_part(rows, MAIN_RANK)}
    for name, mr in (("q2_main_10plus", MAIN_RANK), ("q2_sens_6plus", SENS_RANK)):
        a, b, keys = halves(rows, mr)
        res[name] = persist(keys, a, b, N_BOOT, SEED)
    out["results"] = res
    out["note"] = "記述(α なし)。値は割合(0.01 = 1pt)、*_pt は pt。主は q2_main_10plus の相関"
    out["elapsed_sec"] = round(time.time() - t0, 1)
    sha = write("run.json", out)
    return {**out, "sha256": sha}


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(main("counts"), ensure_ascii=False, indent=1, default=float))
    elif "--run" in sys.argv:
        r = main("run")
        print(json.dumps({"sha256": r["sha256"], "elapsed_sec": r["elapsed_sec"]}, ensure_ascii=False))
    else:
        raise SystemExit("--counts か --run")
