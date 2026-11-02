"""phase174 穴の帯で回収率 120% に要る情報量の下限(穴狙い 案 6、結果を読まない、2026-10-31)。

帯の一部 S(割合 s)を完全に見分け、S の勝率を帯の典型の r 倍と知るモデルが、帯の典型に合わせた市場に対して
勝ちの対数損失をレースあたりどれだけ良くするか(KL、nats/R)。見分けが不完全なら要る情報はこれより多い(下限)。
読む物は keiba_jv_hist_dev.db の確定の単勝オッズと人気だけ(着順・タイム・払戻は読まない)。設計 reports/phase174_longshot_info_need_design.md。
出力 reports/phase174_logs/info_need.json(1 回)。
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "keiba_jv_hist_dev.db"
OUT = ROOT / "reports" / "phase174_logs" / "info_need.json"
DATE_FROM, DATE_TO = "2021-01-01", "2023-12-31"
CENTRAL = {f"{i:02d}" for i in range(1, 11)}
BANDS = {  # 名前 → (帯の回収率, 要る比 r)。設計 2 章
    "A_odds20": (0.658, 1.20 / 0.658),
    "B_pop10": (1.20 / 1.87, 1.87),
}
SHARES = (0.01, 0.02, 0.05, 0.10, 0.20, 0.50, 1.00)
R_SENS = (1.7, 2.0)
M003 = 0.0032  # nats/R(H025 の全部の群)
BENTER = 0.0178 * 2.607  # ΔR² × 一様の対数損失 ≒ 0.046 nats/R
LIMIT_X = 3.0  # 設計 3 章: s = 5% で 0.0032 の 3 倍以上なら閉じてよい

SQL = """
SELECT u.race_id, u.date, u.win_odds, u.win_pop
FROM runs u JOIN races r ON r.race_id = u.race_id
WHERE u.date BETWEEN ? AND ? AND u.kind = '7' AND r.kind = '7' AND r.is_jump = 0
  AND r.track_code IN ({tracks}) AND (u.abnormal IS NULL OR u.abnormal NOT IN ('取消', '発走除外', '競走除外'))
  AND u.win_odds > 0
"""


def kl(b_s: float, r: float) -> float:
    """S の基準の勝率の合計 b_s を r 倍にし、残りを同じ比で縮めたときの KL(p‖b)。"""
    if b_s <= 0:
        return 0.0
    return r * b_s * math.log(r) + (1 - r * b_s) * math.log((1 - r * b_s) / (1 - b_s))


def mean_kl(b_bands: list[float], s: float, r: float) -> float:
    return sum(kl(s * b, r) for b in b_bands) / len(b_bands)


def share_for(target: float, b_bands: list[float], r: float) -> float | None:
    """平均の KL が target になる s(二分法)。s = 1 でも届かなければ None。"""
    if mean_kl(b_bands, 1.0, r) < target:
        return None
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if mean_kl(b_bands, mid, r) < target else (lo, mid)
    return hi


def load(conn: sqlite3.Connection) -> dict[str, list[tuple[float, int | None]]]:
    tracks = ",".join(f"'{t}'" for t in sorted(CENTRAL))
    races: dict[str, list[tuple[float, int | None]]] = defaultdict(list)
    for rid, _date, odds, pop in conn.execute(SQL.format(tracks=tracks), (DATE_FROM, DATE_TO)):
        races[rid].append((float(odds), pop))
    return races


def in_band(name: str, odds: float, pop: int | None) -> bool:
    return odds >= 20 if name == "A_odds20" else (pop is not None and pop >= 10)


def main() -> int:
    if OUT.exists():
        print(f"{OUT} がある(1 回だけ)。消してから流すかはユーザーが決める")
        return 1
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    races = load(conn)
    years = int(DATE_TO[:4]) - int(DATE_FROM[:4]) + 1
    out: dict = {"db": DB.name, "period": [DATE_FROM, DATE_TO], "n_races": len(races),
                 "n_runs": sum(len(v) for v in races.values()), "m003": M003, "benter_nats": round(BENTER, 4), "bands": {}}
    for name, (roi, r) in BANDS.items():
        b_bands, n_band = [], 0
        for runs in races.values():
            sel = [o for o, p in runs if in_band(name, o, p)]
            n_band += len(sel)
            b_bands.append(sum(roi / o for o in sel))
        rows = []
        for s in SHARES:
            v = mean_kl(b_bands, s, r)
            rows.append({"s": s, "kl_nats_per_race": round(v, 6), "x_m003": round(v / M003, 2),
                         "bets_per_year": round(s * n_band / years), **{f"kl_r{x}": round(mean_kl(b_bands, s, x), 6) for x in R_SENS}})
        caps = {}
        for label, target in (("m003", M003), ("benter", BENTER)):
            s_cap = share_for(target, b_bands, r)
            caps[label] = None if s_cap is None else {"s": round(s_cap, 4), "bets_per_year": round(s_cap * n_band / years)}
        at5 = next(x for x in rows if x["s"] == 0.05)["kl_nats_per_race"]
        reading = ("閉じてよい" if at5 >= LIMIT_X * M003 else "総量では届くが帯に集まる必要" if at5 >= M003 else "総量からは閉じられない")
        out["bands"][name] = {"roi_band": round(roi, 4), "r": round(r, 4), "n_band_horses": n_band,
                              "band_per_race": round(n_band / len(races), 2),
                              "b_band_mean": round(sum(b_bands) / len(b_bands), 4), "rows": rows, "caps": caps,
                              "reading_at_5pct": reading}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
