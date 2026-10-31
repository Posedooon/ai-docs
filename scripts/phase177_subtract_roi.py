"""phase177 買う形から危ない馬(サイトの消し候補 R≥2)を引いたときの回収率(記述、reports/phase177_subtract_roi_design.md)。

  uv run python scripts/phase177_subtract_roi.py --counts   # 件数だけ(着順・払戻は読まない)
  uv run python scripts/phase177_subtract_roi.py --run      # 1 回だけ。reports/phase177_logs/subtract.json

窓は phase116 と同じ(地方 2024-01〜2026-06、中央 2021〜2024)。R はサイトと同じ数え方(地方 R1〜R7 + R8、中央 R1〜R4 + R9、phase143)。
人気・抜けた馬(S1 = 1 番人気の単勝 < 1.5)は確定の単勝オッズ。1 点 = 1(払戻は 100 円あたりの倍率)。α なし・判定なし。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
import phase142_v4_value_bands as p142  # noqa: E402
import phase143_danger_add as p143  # noqa: E402

LOG = ROOT / "reports" / "phase177_logs"
OUT, COUNTS = LOG / "subtract.json", LOG / "counts.json"
S1_ODDS, R_CUT, SEED, N_BOOT = 1.5, 2, 177, 2_000
CELLS = {"P1_place_fav": ("all", "cut_main"), "P2_place_s1": ("all", "cut_main"),
         "P3_exacta_s1_234": ("all", "cut_main", "cut_legs", "cut_both")}


# ---- 1 レース分(テストあり) ------------------------------------------------------------------
def r_site(x: dict) -> int:
    return p143.r_new(x["R_sum"], x.get("add"))


def race_bets(s: dict) -> dict[str, dict[str, tuple[float, float] | None]]:
    """{形: {引き方: (掛け金の点数, 払戻の倍率の合計) / None(買わない)}}。対象外の形は入れない。"""
    rs = sorted(s["runners"], key=lambda x: x["pop"])
    if not rs or rs[0]["pop"] != 1:
        return {}
    fav = rs[0]
    main_ok = r_site(fav) < R_CUT
    out: dict[str, dict] = {}
    if fav["place_ret"] is not None:
        one = (1.0, fav["place_ret"])
        out["P1_place_fav"] = {"all": one, "cut_main": one if main_ok else None}
        if fav["odds"] is not None and fav["odds"] < S1_ODDS:
            out["P2_place_s1"] = {"all": one, "cut_main": one if main_ok else None}
    if fav["odds"] is not None and fav["odds"] < S1_ODDS and "馬単" in s["have"] and len(rs) >= 4:
        legs = rs[1:4]
        pay = lambda ls: (float(len(ls)), sum(s["pays"].get(("馬単", f"{fav['num']}-{x['num']}"), 0) / 100.0 for x in ls))  # noqa: E731
        kept = [x for x in legs if r_site(x) < R_CUT]
        out["P3_exacta_s1_234"] = {"all": pay(legs), "cut_main": pay(legs) if main_ok else None,
                                   "cut_legs": pay(kept) if kept else None,
                                   "cut_both": pay(kept) if (kept and main_ok) else None}
    return out


# ---- 集計 ---------------------------------------------------------------------------------
def ratio_ci(num: dict, den: dict, rng) -> dict:
    keys = sorted(den)
    if not keys:
        return {"n_days": 0}
    a, b = np.array([num.get(k, 0.0) for k in keys]), np.array([den[k] for k in keys])
    idx = rng.integers(0, len(keys), size=(N_BOOT, len(keys)))
    r = a[idx].sum(axis=1) / np.maximum(b[idx].sum(axis=1), 1e-9)
    return {"roi": float(a.sum() / b.sum()), "ci95": [float(np.quantile(r, 0.025)), float(np.quantile(r, 0.975))],
            "stake": float(b.sum()), "n_days": len(keys)}


def analyze(reg: dict) -> dict:
    sums = {f: {c: (defaultdict(float), defaultdict(float), [0]) for c in cs} for f, cs in CELLS.items()}
    excl = {f: (defaultdict(float), defaultdict(float), [0]) for f in CELLS}
    by_r = {f: {k: (defaultdict(float), defaultdict(float), [0]) for k in ("0", "1", "2+")} for f in ("P1_place_fav", "P2_place_s1")}
    for s in reg["races"]:
        d = s["date"]
        fav = min(s["runners"], key=lambda x: x["pop"]) if s["runners"] else None
        for f, cells in race_bets(s).items():
            for c, v in cells.items():
                if v is not None:
                    n, m, k = sums[f][c]
                    m[d] += v[0]; n[d] += v[1]; k[0] += 1
            a, cm = cells["all"], cells["cut_main"]
            if cm is None:  # 主の馬が R≥2 で外したレース
                n, m, k = excl[f]
                m[d] += a[0]; n[d] += a[1]; k[0] += 1
            if f in by_r:
                n, m, k = by_r[f][p143.stratum(r_site(fav))]
                m[d] += a[0]; n[d] += a[1]; k[0] += 1
    rng = lambda: np.random.default_rng(SEED)  # noqa: E731
    res = {}
    for f, cs in sums.items():
        n_all, m_all, _k = cs["all"]
        res[f] = {c: {**ratio_ci(n, m, rng()), "races": k[0],
                      **({"diff_vs_all": p116.boot_diff(n, m, n_all, m_all, rng(), N_BOOT)} if c != "all" else {})}
                  for c, (n, m, k) in cs.items()}
        n, m, k = excl[f]
        res[f]["excluded_main"] = {**ratio_ci(n, m, rng()), "races": k[0]}
    for f, d in by_r.items():
        res[f]["by_main_R"] = {g: {**ratio_ci(n, m, rng()), "races": k[0]} for g, (n, m, k) in d.items()}
    return res


def counts(reg: dict) -> dict:
    """件数だけ: 形ごとの対象のレース数と、主の馬の R の分布(払戻・着順は使わない)。"""
    c = Counter()
    rdist = {"P1": Counter(), "S1": Counter()}
    for s in reg["races"]:
        rs = sorted(s["runners"], key=lambda x: x["pop"])
        if not rs or rs[0]["pop"] != 1:
            continue
        fav = rs[0]
        c["races"] += 1
        rdist["P1"][p143.stratum(r_site(fav))] += 1
        if fav["odds"] is not None and fav["odds"] < S1_ODDS:
            c["s1_races"] += 1
            rdist["S1"][p143.stratum(r_site(fav))] += 1
            if "馬単" in s["have"] and len(rs) >= 4:
                c["s1_exacta_races"] += 1
    return {**c, "main_R": {k: dict(v) for k, v in rdist.items()}}


def run(counts_only: bool) -> dict:
    LOG.mkdir(parents=True, exist_ok=True)
    if not counts_only and OUT.exists():
        raise SystemExit("subtract.json がある(1 回だけ)")
    t0 = time.time()
    ids = p142.window_ids("2023-10-01", p86.PERIOD[1])
    nar = p116.load_nar(with_model=False)
    p142.check_in_window((s["rid"] for s in nar["races"]), ids)
    jra = p116.load_jra(with_model=True)
    for reg, hi, name in ((nar, p116.NAR_PERIOD[1], "地方"), (jra, p116.JRA_PERIOD[1], "中央")):
        for k, v in reg["loaded"].items():
            if v is not None and v > hi:
                raise SystemExit(f"{name}の読み込みの上限を超えた: {k} = {v}")
    rd = p143.nar_run_dates()
    if max((d for v in rd.values() for d in v), default="") > p86.PERIOD[1]:
        raise SystemExit("走歴が期間の外")
    p143.add_flags_nar(nar, rd)
    p143.add_flags_jra(jra)
    base = {"commit": ml.git_head(), "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "period": {"nar": p116.NAR_PERIOD, "jra": p116.JRA_PERIOD}, "loaded": {"nar": nar["loaded"], "jra": jra["loaded"]},
            "input_hash": nar["hash"], "counts": {"nar": counts(nar), "jra": counts(jra)}}
    if counts_only:
        base["seconds"] = round(time.time() - t0, 1)
        COUNTS.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
        return base
    base["nar"], base["jra"] = analyze(nar), analyze(jra)
    base["note"] = ("記述(α なし、判定なし)。roi は払戻 ÷ 掛け金。diff_vs_all は引いた − 全部(同じ開催日の並びの 95%)。"
                    "excluded_main は主の馬が R≥2 で買わなかったレースだけの回収率。人気・S1 は確定オッズ")
    base["seconds"] = round(time.time() - t0, 1)
    OUT.write_text(json.dumps(base, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return base


if __name__ == "__main__":
    if "--counts" in sys.argv:
        r = run(counts_only=True)
        print(json.dumps({k: r[k] for k in ("counts", "loaded", "seconds")}, ensure_ascii=False, indent=1))
    elif "--run" in sys.argv:
        r = run(counts_only=False)
        print("ok", OUT, r["seconds"])
    else:
        print(__doc__)
