"""phase311 下調べ: 予想2(凍結)の見込みの、人気の帯ごとのずれ(中央 2021-01-01〜2023-12-31、記述)。

設計 reports/phase311_central_output_fix_design.md v0.4 の 3 章(読む前に固定した窓・線・数える物)。ユーザーの了承 11/18「2は進めても良い」。
- 窓: 2021-01-01〜2023-12-31。読み込みの写し(db_window)は 2020-01-01〜2023-12-31 で、2024 年は写さない
  (B-2・B-3 を作るときの門の窓 2024-01〜03 を残す)。
- 予想2: config/model_v2.json(凍結・読むだけ)を phase286 と同じ関数・同じ順で当てる(勝つ見込み → 温度 → 1・2・3着)。
  当てはめの始め(2024-03-30)が窓の終わりより後であることを確かめる。
- 人気: 0B41 の発走 60 分前以前で最新の中間オッズ(120 分前より古ければ欠け、予想3 と同じ関数)。その時点で生きている馬の中の順位。
  帯は 1・2〜3・4〜7・8 以下。走った馬(build_dataset の行)のうち 1 頭でも 60 分前の単勝が無ければ、そのレースは数えない。
- 数える物: 3着内の見込みの帯 4 マス・◎ の 3着内 1 マス・勝つ見込みの帯 4 マス(参考)。どれも 実際 ÷ 見込み。
  区間は開催日のまとまり 2,000 回・種 0 の 95%(参考。線には使わない)。◎ = 3着内の見込みが最大(phase286 の pick_honmei)。
- 線(読む前に固定): 3着内の 4 マスと ◎ の 1 マスのどれかが 0.85〜1.15 の外 → B-2 の候補 / ◎ が中なら B-3 は候補にしない /
  勝つ見込みの 4 マスだけが外なら、勝率の表示だけを直すかを別に聞く。
- 結果(着順)を読むのは run の 1 回だけ。counts は結果を読まない(レース数と 60 分前の単勝の欠けだけ)。

使い方(プロジェクトの直下で):
  .venv\\Scripts\\python.exe scripts/phase311_v2_band_check.py counts
  .venv\\Scripts\\python.exe scripts/phase311_v2_band_check.py run
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

LOAD = ("2020-01-01", "2023-12-31")
WINDOW = ("2021-01-01", "2023-12-31")
GATE_WINDOW_START = "2024-01-01"  # B-2・B-3 の門の窓の始め。ここ以降は読まない
T_MIN, MAX_AGE = 60, 120
BANDS = (("1", 1, 1), ("2-3", 2, 3), ("4-7", 4, 7), ("8+", 8, 10**6))
LINE = (0.85, 1.15)
N_BOOT, SEED = 2000, 0
OUT_DIR = ROOT / "reports" / "phase311_logs"
JV_DB = ROOT / "keiba_jv.db"


def check_bounds(load: tuple[str, str] = LOAD, window: tuple[str, str] = WINDOW) -> None:
    """読み込みの写しと窓の終わりが、門の窓(2024-01-01〜)に入らないこと。窓が写しの中にあること。"""
    if not (load[1] < GATE_WINDOW_START and window[1] < GATE_WINDOW_START):
        raise RuntimeError(f"読み込み {load} か窓 {window} の終わりが門の窓 {GATE_WINDOW_START}〜 に入る")
    if not (load[0] <= window[0] <= window[1] <= load[1]):
        raise RuntimeError(f"窓 {window} が読み込みの写し {load} の中に無い")


def band_of(pop: int) -> str:
    for name, lo, hi in BANDS:
        if lo <= pop <= hi:
            return name
    raise ValueError(f"人気 {pop} の帯が無い")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def post_times(dates: set[str]) -> dict[str, datetime]:
    import yosou3_features as yf
    out = {}
    conn = sqlite3.connect(f"file:{JV_DB.as_posix()}?mode=ro", uri=True)
    try:
        for rid, d, pt in conn.execute("SELECT race_id, date, post_time FROM races_jv WHERE date BETWEEN ? AND ?", WINDOW):
            if d in dates and pt and ":" in pt:
                out[rid] = yf.iso_post(d, pt)
    finally:
        conn.close()
    return out


def market_pops(rows: list) -> tuple[dict[str, dict[int, int]], Counter]:
    """レースごとの {馬番: 60 分前の人気}(生きている馬の中の順位)。欠けの理由も数える。結果は読まない。"""
    import yosou3_features as yf
    from jvodds import db as jodb
    yf.check_lock()
    post = post_times({r.date for r in rows})
    reasons: Counter = Counter()
    out: dict[str, dict[int, int]] = {}
    conn = jodb.connect_ro()
    try:
        for r in rows:
            p = post.get(r.race_id)
            if p is None:
                reasons["発走時刻なし"] += 1
                continue
            res = jodb.as_of(conn, r.race_id, (p - timedelta(minutes=T_MIN)).isoformat(timespec="seconds"))
            alive, _at, why = yf.alive_from_asof(res, p, T_MIN, MAX_AGE)
            if alive is None:
                reasons[why] += 1
                continue
            nums = [int(r.horse_numbers[k]) for k in r.keys]
            if any(n not in alive for n in nums):
                reasons["走った馬の単勝が欠ける"] += 1
                continue
            block = yf.market_block(alive, 0)
            out[r.race_id] = {n: block[n]["pop"] for n in nums}
            reasons["ok"] += 1
    finally:
        conn.close()
    return out, reasons


def load_rows() -> tuple[list, dict]:
    """窓の build_dataset の行(結果の列はこの中にあるが、counts では読まない)。"""
    import db_window as dw
    from keiba_ai import model_v2 as m2
    from keiba_ai.model import HorseRaceAdvisor
    check_bounds()
    conn = dw.load_window(*LOAD)
    try:
        info = dw.describe(conn, *LOAD)
        rows = m2.build_dataset(conn, HorseRaceAdvisor().score)
    finally:
        conn.close()
    rows = [r for r in rows if WINDOW[0] <= r.date <= WINDOW[1]]
    return rows, info


def ratio_cells(recs: list[dict]) -> dict[str, tuple[float, float]]:
    """マスごとの (実際の合計, 見込みの合計)。recs は 1 頭 1 行(band・y3・p3・yw・pw・hon)。"""
    acc: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for x in recs:
        acc[f"3着内_{x['band']}"][0] += x["y3"]
        acc[f"3着内_{x['band']}"][1] += x["p3"]
        acc[f"勝ち_{x['band']}"][0] += x["yw"]
        acc[f"勝ち_{x['band']}"][1] += x["pw"]
        if x["hon"]:
            acc["◎_3着内"][0] += x["y3"]
            acc["◎_3着内"][1] += x["p3"]
    return {k: (v[0], v[1]) for k, v in acc.items()}


def boot(recs: list[dict]) -> dict[str, list[float]]:
    import numpy as np
    by_day: dict[str, list[dict]] = defaultdict(list)
    for x in recs:
        by_day[x["date"]].append(x)
    days = sorted(by_day)
    per_day = [ratio_cells(by_day[d]) for d in days]
    keys = sorted({k for c in per_day for k in c})
    num = np.array([[c.get(k, (0.0, 0.0))[0] for k in keys] for c in per_day])
    den = np.array([[c.get(k, (0.0, 0.0))[1] for k in keys] for c in per_day])
    rng = np.random.default_rng(SEED)
    draws = []
    for _ in range(N_BOOT):
        idx = rng.integers(0, len(days), size=len(days))
        draws.append(num[idx].sum(axis=0) / np.maximum(den[idx].sum(axis=0), 1e-12))
    arr = np.array(draws)
    return {k: [float(np.quantile(arr[:, i], 0.025)), float(np.quantile(arr[:, i], 0.975))] for i, k in enumerate(keys)}


def read_line(cells: dict[str, float]) -> dict:
    lo, hi = LINE
    out_of = {k: v for k, v in cells.items() if not (lo <= v <= hi)}
    top3_keys = [f"3着内_{b}" for b, _, _ in BANDS] + ["◎_3着内"]
    win_keys = [f"勝ち_{b}" for b, _, _ in BANDS]
    b2 = any(k in out_of for k in top3_keys)
    b3_possible = "◎_3着内" in out_of
    win_only = (not b2) and any(k in out_of for k in win_keys)
    return {"外のマス": sorted(out_of), "B-2 の候補": b2, "B-3 を候補にできる(◎ が外)": b3_possible,
            "勝つ見込みだけ外(勝率の表示だけ直すかを別に聞く)": win_only}


def counts() -> dict:
    t0 = time.monotonic()
    rows, info = load_rows()
    pops, reasons = market_pops(rows)
    by_year = Counter(r.date[:4] for r in rows)
    ok_by_year = Counter(r.date[:4] for r in rows if r.race_id in pops)
    n = len(rows)
    out = {"窓": WINDOW, "読み込み": LOAD, "行(レース)": n, "年ごと": dict(by_year), "60 分前の人気が取れたレース": dict(ok_by_year),
           "理由": dict(reasons), "欠けの割合": round(1 - sum(ok_by_year.values()) / max(n, 1), 4), "window": info,
           "秒": round(time.monotonic() - t0, 1), "道具の sha256": sha256_file(Path(__file__))}
    return out


def run() -> dict:
    import numpy as np
    import phase286_going as p286
    out_path = OUT_DIR / "run.json"
    if out_path.exists():
        raise RuntimeError(f"{out_path} が既にある(1 回だけ)")
    t0 = time.monotonic()
    model, idx, cal, art = p286.frozen_v2()
    if not WINDOW[1] < art["train_period"][0]:
        raise RuntimeError(f"窓の終わり {WINDOW[1]} が予想2 の当てはめの始め {art['train_period'][0]} より前でない")
    rows, info = load_rows()
    pops, reasons = market_pops(rows)
    recs = []
    for r in rows:
        if r.race_id not in pops:
            continue
        pw, p3 = p286.v2_probs({"row": r}, model, idx, cal)
        nums = [int(r.horse_numbers[k]) for k in r.keys]
        hon = p286.pick_honmei(p3, pw, nums)
        for j, k in enumerate(r.keys):
            fin = r.finish[k]
            recs.append({"date": r.date, "band": band_of(pops[r.race_id][nums[j]]), "p3": float(p3[j]), "pw": float(pw[j]),
                         "y3": 1.0 if fin <= 3 else 0.0, "yw": 1.0 if fin == 1 else 0.0, "hon": j == hon})
    sums = ratio_cells(recs)
    cells = {k: (a / b if b else float("nan")) for k, (a, b) in sums.items()}
    ci = boot(recs)
    n_races = len(pops)
    result = {"窓": WINDOW, "レース": n_races, "馬": len(recs), "理由": dict(reasons),
              "マス(実際 ÷ 見込み)": {k: round(v, 4) for k, v in sorted(cells.items())},
              "マスの実際と見込みの合計": {k: [round(a, 2), round(b, 2)] for k, (a, b) in sorted(sums.items())},
              "区間(参考、開催日のまとまり 2,000 回)": {k: [round(v[0], 4), round(v[1], 4)] for k, v in sorted(ci.items())},
              "線": {"幅": LINE, **read_line(cells)}, "予想2": art, "window": info,
              "道具の sha256": sha256_file(Path(__file__)), "model_v2.json の sha256": sha256_file(ROOT / "config" / "model_v2.json"),
              "秒": round(time.monotonic() - t0, 1), "作った時刻": datetime.now().isoformat(timespec="seconds")}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("counts", "run"):
        print(__doc__)
        return 2
    if argv[0] == "counts":
        res = counts()
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "counts.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "window"}, ensure_ascii=False, indent=1))
        return 0
    res = run()
    print(json.dumps({k: v for k, v in res.items() if k not in ("window", "予想2")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
