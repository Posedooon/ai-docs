"""phase83 ユーザーの経験則 5 件の探索(reports/phase83_lore_explore_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし、正式な判定なし)。量は「当てはまる馬の超過 3着内率」と「対照との差」(ha.matched_diff)。
- 中央: phase37 の物差し(開発 2021〜2024)。地方: phase52 の物差し(市場は 2023-10〜2025-06 で推定、期間 2023-10〜2026-06)。
- 使い方: python scripts/phase83_lore_explore.py --run   → reports/phase83_logs/explore.json(あれば止まる、1 回だけ)
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402

OUT = ROOT / "reports" / "phase83_logs" / "explore.json"
JRA_DEV = ("2021-01-01", "2024-12-31")
NAR_FIT = ("2023-10-01", "2025-06-30")
NAR_PERIOD = ("2023-10-01", "2026-06-30")  # 2026-07〜09 は phase28 の判定の取り置き、10〜 は前向き
HEAVY = ("重", "不良")
LIGHT_KG = 480
SIRES = ("パイロ", "コパノリッキー")
NORI, NAKAYAMA = "横山典", "06"
YAMAMOTO, MORIOKA_MIZUSAWA = "山本聡哉", ("35", "36")
TATSUSHIRO, OI = "達城龍次", "44"
N_BOOT, N_SENS = 10_000, 1_000


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def j_weight(cond: str | None, bw, want_heavy: bool = True) -> bool | None:
    """H038: 道悪(want_heavy=False なら良)の馬場で、馬体重 ≤ 480kg か。対象外は None。"""
    ok = (cond in HEAVY) if want_heavy else (cond == "良")
    if not ok or bw is None:
        return None
    return bw <= LIGHT_KG


def j_sire(cond: str | None, sire: str | None, want_heavy: bool = True) -> bool | None:
    ok = (cond in HEAVY) if want_heavy else (cond == "良")
    if not ok or not sire:
        return None
    return sire in SIRES


def j_nori(track: str | None, jockey: str | None, pp) -> bool | None:
    """H040 主: 中山の横山典の騎乗で、1〜2 枠か(対照は 3 枠以上)。"""
    if track != NAKAYAMA or not (jockey or "").startswith(NORI) or not pp:
        return None
    return pp <= 2


def j_nori_vs_others(track: str | None, jockey: str | None, pp) -> bool | None:
    """H040 参考: 中山の 1〜2 枠で、横山典か(対照は他の騎手)。"""
    if track != NAKAYAMA or not pp or pp > 2:
        return None
    return (jockey or "").startswith(NORI)


def j_yamamoto(track: str | None, jockey: str | None, pop: int, max_pop: int = 3, tracks=MORIOKA_MIZUSAWA) -> bool | None:
    if track not in tracks or pop > max_pop:
        return None
    return jockey == YAMAMOTO


def j_tatsushiro(track: str | None, dist, jockey: str | None, min_dist: int = 1800) -> bool | None:
    if track != OI or not dist or dist < min_dist:
        return None
    return jockey == TATSUSHIRO


def pop_band(pop: int) -> str:
    return "1〜3" if pop <= 3 else ("4〜5" if pop <= 5 else "6以下")


# ---- 行を作る ---------------------------------------------------------------------------------
def make_rows(races, period, ents: dict, sires: dict | None, flag_fns: dict) -> list[ha.Row]:
    """flag_fns: 名前 → f(race, runner, entry, sire, pop) → True/False/None。"""
    rows = []
    for r in races:
        if not (period[0] <= r.date <= period[1]):
            continue
        ranks = {x.horse_id: 1 + sum(1 for y in r.runners if y.odds < x.odds) for x in r.runners}
        for x in r.runners:
            e = ents.get((r.race_id, x.horse_id), {})
            s = sires.get(x.horse_id) if sires else None
            row = ha.Row(r.race_id, r.date, x.horse_id, x.exp3, x.expw, x.top3, x.win,
                         (r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else float("nan"),
                         (r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else float("nan"))
            f = {k: fn(r, x, e, s, ranks[x.horse_id]) for k, fn in flag_fns.items()}
            f.update({"year": r.date[:4], "pop": ranks[x.horse_id], "surface": r.surface, "track": r.track})
            row.flags = f
            rows.append(row)
    return rows


def flag_excess(rows, h: str, rng, n_boot: int) -> dict:
    """当てはまる馬だけの 実際 − 見込み(3着内)の平均と、開催日ブロックの区間。"""
    sel = [rw for rw in rows if rw.flags.get(h)]
    if not sel:
        return {"n": 0}
    import market_lore_check as ml
    v = np.array([float(rw.top3) - rw.exp3 for rw in sel])
    return ml.block_mean_ci(v, [rw.date for rw in sel], rng, n_boot)


def summarize(rows, h: str, deciles, by_pop: bool = False) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    out = {"flag_excess_top3": flag_excess(rows, h, rng(), N_BOOT),
           "matched": ha.matched_diff(rows, h, deciles, rng(), N_BOOT),
           "matched_horse_block": ha.matched_diff(rows, h, deciles, rng(), N_SENS, cluster="horse").get("excess_top3"),
           "by_year": {}}
    for y in sorted({rw.flags["year"] for rw in rows if rw.flags.get(h)}):
        sub = [rw for rw in rows if rw.flags["year"] == y]
        md = ha.matched_diff(sub, h, deciles, rng(), 200)  # 年ごとは向きだけを見る(区間は使わない)
        out["by_year"][y] = {"n": md.get("n", 0), "diff": (md.get("excess_top3") or {}).get("diff")}
    if by_pop:
        acc = defaultdict(lambda: [0, 0.0, 0.0])
        for rw in rows:
            if rw.flags.get(h):
                a = acc[pop_band(rw.flags["pop"])]
                a[0] += 1
                a[1] += float(rw.top3)
                a[2] += rw.exp3
        out["by_pop(記述)"] = {k: {"n": n, "actual_top3": t / n, "expected_top3": ex / n} for k, (n, t, ex) in sorted(acc.items())}
    return out


# ---- 実行 -------------------------------------------------------------------------------------
def run_jra() -> dict:
    import market_lore_check as ml
    conn, races, mk = ml.prepare(JRA_DEV[1])
    ents = ml.load_entries(conn)
    ex = sqlite3.connect(f"file:{(ROOT / 'keiba_extra.db').as_posix()}?mode=ro", uri=True)
    sires = {h: s for h, s in ex.execute("SELECT horse_id, sire_name FROM pedigree WHERE sire_name IS NOT NULL")}
    ex.close()
    fns = {
        "H038": lambda r, x, e, s, p: j_weight(r.condition, e.get("bw")),
        "H038_good": lambda r, x, e, s, p: j_weight(r.condition, e.get("bw"), False),
        "H038_turf": lambda r, x, e, s, p: j_weight(r.condition, e.get("bw")) if r.surface == "芝" else None,
        "H038_dirt": lambda r, x, e, s, p: j_weight(r.condition, e.get("bw")) if r.surface == "ダート" else None,
        "H039": lambda r, x, e, s, p: j_sire(r.condition, s),
        "H039_good": lambda r, x, e, s, p: j_sire(r.condition, s, False),
        "H039_dirt": lambda r, x, e, s, p: j_sire(r.condition, s) if r.surface == "ダート" else None,
        "H040": lambda r, x, e, s, p: j_nori(r.track, e.get("jockey"), e.get("pp")),
        "H040_vs_others": lambda r, x, e, s, p: j_nori_vs_others(r.track, e.get("jockey"), e.get("pp")),
    }
    rows = make_rows(races, JRA_DEV, ents, sires, fns)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    return {"market": mk, "n_rows": len(rows),
            "results": {h: summarize(rows, h, deciles, by_pop=h.startswith("H040")) for h in fns}}


def run_nar() -> dict:
    import market_lore_check as ml
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba_nar.db').as_posix()}?mode=ro", uri=True)
    races = [r for r in ha.load_races(conn, end=NAR_PERIOD[1]) if r.track != "65"]
    mk = ha.market(races, fit_period=NAR_FIT)
    ents = ml.load_entries(conn)
    dist = {rid: d for rid, d in conn.execute("SELECT race_id, distance_m FROM races")}
    conn.close()
    fns = {
        "H041": lambda r, x, e, s, p: j_yamamoto(r.track, e.get("jockey"), p),
        "H041_fav1": lambda r, x, e, s, p: j_yamamoto(r.track, e.get("jockey"), p, max_pop=1),
        "H041_morioka": lambda r, x, e, s, p: j_yamamoto(r.track, e.get("jockey"), p, tracks=("35",)),
        "H041_mizusawa": lambda r, x, e, s, p: j_yamamoto(r.track, e.get("jockey"), p, tracks=("36",)),
        "H042": lambda r, x, e, s, p: j_tatsushiro(r.track, dist.get(r.race_id), e.get("jockey")),
        "H042_2000": lambda r, x, e, s, p: j_tatsushiro(r.track, dist.get(r.race_id), e.get("jockey"), 2000),
    }
    rows = make_rows(races, NAR_PERIOD, ents, None, fns)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    return {"market": mk, "n_rows": len(rows),
            "results": {h: summarize(rows, h, deciles, by_pop=h.startswith("H042")) for h in fns}}


def run() -> dict:
    if OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out = {"commit": head, "jra_period": JRA_DEV, "nar_period": NAR_PERIOD, "nar_market_fit": NAR_FIT,
           "jra": run_jra(), "nar": run_nar(), "elapsed_sec": None,
           "note": "探索(α なし)。開発のデータの上の記述で、効果の有無を判定しない。単位は割合(0.01 = 1pt)"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
