"""phase156: 要る元手の計算(地方、市場の平均の形だけ。仮説ではない)。

- 窓: 地方 2024-01-01〜2026-06-30(load_window_nar。ばんえい 65・芝を除く)。確定の人気・オッズ・払戻。2026-07〜09 は温存。
- 形(1 点 100 円、同じ人気は馬番の小さい順): F1 複勝 1 番人気 / F2 馬単 1 番人気 → 2・3・4 番人気 3 点 /
  F3 = F2 を S1(1 番人気の単勝 < 1.5)に限る / F4 複勝 抜けた馬(S1)。モデル・ハナ・馬場は使わない。
- 月 1 万円の買い方(6 か月、1 万本の経路、レースを復元抽出)で損益・最大の減り・要る元手を出す。
出力: reports/phase156_logs/bankroll.json。実行は 1 回。設計 reports/phase156_bankroll_design.md。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from db_window import TABLES, describe  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402
from market_band_roi import MIN_OVERROUND, MIN_STARTERS, summarize  # noqa: E402

START, END = "2024-01-01", "2026-06-30"
BANEI = "65"
S1_ODDS = 1.5
OUT = ROOT / "reports" / "phase156_logs" / "bankroll.json"
FORMS = {
    "F1_place_fav": "複勝 1 番人気 1 点(全レース)",
    "F2_exacta_fav_234": "馬単 1 番人気 → 2・3・4 番人気 3 点(全レース)",
    "F3_exacta_s1_234": "馬単 抜けた馬(1 番人気の単勝 < 1.5)→ 2・3・4 番人気 3 点(S1 のレース)",
    "F4_place_s1": "複勝 抜けた馬 1 点(S1 のレース)",
    "F5_exacta_234_s1": "馬単 2・3・4 番人気 → 抜けた馬 3 点(S1 のレース、裏)",
    "F6_exacta_s1_multi": "馬単 抜けた馬 ⇄ 2・3・4 番人気 マルチ 6 点(S1 のレース)",
}
POINTS = {"F1_place_fav": 1, "F2_exacta_fav_234": 3, "F3_exacta_s1_234": 3, "F4_place_s1": 1,
          "F5_exacta_234_s1": 3, "F6_exacta_s1_multi": 6}
# (名前, 形, 1 点の円, 月のレース数)。月の掛け金は 1 万円前後
PLANS = [
    ("A_exacta_s1_100", "F3_exacta_s1_234", 100, 33),
    ("A2_exacta_s1_300", "F3_exacta_s1_234", 300, 11),
    ("B_place_fav_100x100", "F1_place_fav", 100, 100),
    ("C_exacta_fav_100", "F2_exacta_fav_234", 100, 33),
    ("D_exacta_234_s1_100", "F5_exacta_234_s1", 100, 33),  # v1.1 裏
    ("E_exacta_s1_multi_100", "F6_exacta_s1_multi", 100, 16),  # v1.1 マルチ(600 円/R)
]
MONTHS, PATHS, SEED = 6, 10_000, 156
Z_80V100 = 1.6449 + 0.8416  # 片側 5%・検出力 80%


def race_forms(rows: list[tuple], pay: dict) -> dict[str, int] | None:
    """1 レース分。rows = [(馬番, 着順, 単勝オッズ, 人気)]、pay = {券種: {組番: 払戻}}。
    返り値 {形: 100 円 × 点数を買ったときの払戻の合計(円)}。対象外なら None。馬単の形は払戻が無ければ入れない。"""
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < MIN_STARTERS or sum(1.0 / r[2] for r in st) < MIN_OVERROUND:
        return None
    if "単勝" not in pay or "複勝" not in pay:
        return None
    st.sort(key=lambda r: (r[3], r[0]))
    fav = st[0]
    place = pay["複勝"].get(str(fav[0]), 0) or 0
    out = {"F1_place_fav": place}
    ex = pay.get("馬単")
    if ex is not None and len(st) >= 4:
        out["F2_exacta_fav_234"] = sum(ex.get(f"{fav[0]}-{s[0]}", 0) or 0 for s in st[1:4])
    if fav[2] < S1_ODDS:
        out["F4_place_s1"] = place
        if "F2_exacta_fav_234" in out:
            out["F3_exacta_s1_234"] = out["F2_exacta_fav_234"]
            out["F5_exacta_234_s1"] = sum(ex.get(f"{s[0]}-{fav[0]}", 0) or 0 for s in st[1:4])
            out["F6_exacta_s1_multi"] = out["F3_exacta_s1_234"] + out["F5_exacta_234_s1"]
    return out


def simulate(pool: np.ndarray, k: int, yen: int, races_per_month: int, rng: np.random.Generator) -> dict:
    """pool = 1 レースの払戻(100 円 × k 点)の配列。レースを復元抽出して MONTHS か月の経路を PATHS 本。"""
    n = MONTHS * races_per_month
    idx = rng.integers(0, len(pool), size=(PATHS, n))
    pl = pool[idx] * (yen / 100.0) - k * yen
    cum = np.cumsum(pl, axis=1)
    peak = np.maximum.accumulate(np.maximum(cum, 0.0), axis=1)
    dd = (peak - cum).max(axis=1)
    final = cum[:, -1]
    stake = k * yen * n
    roi6 = (stake + final) / stake
    q = lambda a, p: float(np.percentile(a, p))  # noqa: E731
    return {"points_per_race": k, "yen_per_point": yen, "races_per_month": races_per_month,
            "stake_per_month": k * yen * races_per_month, "stake_6m": stake,
            "final_pl_p5": q(final, 5), "final_pl_p50": q(final, 50), "final_pl_p95": q(final, 95),
            "max_drawdown_p50": q(dd, 50), "max_drawdown_p95": q(dd, 95),
            "p_final_ge_0": float((final >= 0).mean()),
            "bankroll_needed_yen": int(math.ceil(q(dd, 95) / 1000.0) * 1000),
            "roi_6m_mean": float(roi6.mean()), "roi_6m_sd": float(roi6.std())}


def tally(conn) -> tuple[dict, dict, dict]:
    """窓の全レースを形ごとに集める。返り値 (件数, 形 → 日 → [購入, 払戻, 点数, 的中], 形 → [払戻 …])。"""
    races = {rid: d for rid, d, tc, surf in conn.execute("SELECT race_id, date, track_code, surface FROM races")
             if tc != BANEI and surf == "ダート"}
    ent = defaultdict(list)
    for rid, hn, fp, wo, pop in conn.execute(
            "SELECT race_id, horse_number, finish_position, win_odds, popularity FROM entries"):
        if rid in races:
            ent[rid].append((hn, fp, wo, pop))
    pay = defaultdict(lambda: defaultdict(dict))
    for rid, bt, comb, yen in conn.execute(
            "SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE bet_type IN ('単勝', '複勝', '馬単')"):
        if rid in races:
            pay[rid][bt][comb] = (pay[rid][bt].get(comb, 0) or 0) + (yen or 0)  # 同着は足す
    counts = {"dirt_races": len(races), "used": 0, "skipped": 0, "no_exacta": 0, "s1": 0}
    by_day = {f: defaultdict(lambda: [0, 0, 0, 0]) for f in FORMS}
    pools = {f: [] for f in FORMS}
    for rid, d in sorted(races.items()):
        c = race_forms(ent.get(rid, []), pay.get(rid, {}))
        if c is None:
            counts["skipped"] += 1
            continue
        counts["used"] += 1
        counts["no_exacta"] += "F2_exacta_fav_234" not in c
        counts["s1"] += "F4_place_s1" in c
        for f, yen in c.items():
            v = by_day[f][d]
            v[0] += 100 * POINTS[f]
            v[1] += yen
            v[2] += POINTS[f]
            v[3] += int(yen > 0)
            pools[f].append(yen)
    return counts, by_day, pools


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="要る元手の計算(phase156、地方、市場の平均の形だけ)")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    conn = load_window_nar(START, END)
    info = describe(conn, START, END, TABLES)
    counts, by_day, pools = tally(conn)
    conn.close()
    rng = np.random.default_rng(SEED)
    forms = {}
    for f, label in FORMS.items():
        pool = np.asarray(pools[f], dtype=float)
        s = summarize(by_day[f])
        r = pool / (100.0 * POINTS[f])  # 1 レースの R(掛け金 1 あたり)
        sd = float(r.std()) if len(r) else float("nan")
        forms[f] = {"label": label, "races": int(len(pool)), **s, "sd_R_per_race": round(sd, 3),
                    "races_for_80v100": int(math.ceil((Z_80V100 * sd / 0.2) ** 2)) if len(r) else None,
                    "pool_sha256": hashlib.sha256(pool.tobytes()).hexdigest()}
    plans = {name: {"form": f, **simulate(np.asarray(pools[f], dtype=float), POINTS[f], yen, rpm, rng)}
             for name, f, yen, rpm in PLANS}
    out = {"phase": "phase156", "made_at": datetime.now().isoformat(timespec="seconds"),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "window": info, "counts": counts, "months": MONTHS, "paths": PATHS, "seed": SEED,
           "forms": forms, "plans": plans}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"counts": counts, "forms": {f: {k: v[k] for k in ("races", "hit_rate", "roi", "lo", "hi", "sd_R_per_race", "races_for_80v100")} for f, v in forms.items()},
                      "plans": {n: {k: p[k] for k in ("stake_per_month", "final_pl_p5", "final_pl_p50", "final_pl_p95", "max_drawdown_p95", "p_final_ge_0", "bankroll_needed_yen", "roi_6m_sd")} for n, p in plans.items()}},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
