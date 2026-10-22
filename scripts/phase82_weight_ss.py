"""phase82 馬体重の閾値の版(H043、結果を見た後の探索)と、転入 × シルバーステート産駒(H044)。読み取りのみ・ネットワークなし。

- reports/phase82_weight_silverstate_design.md。物差し・量は phase81 と同じ(phase81_lore_explore の部品を使う)。
- 使い方: python scripts/phase82_weight_ss.py --run   → reports/phase82_logs/explore.json(あれば止まる、1 回だけ)
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from bisect import bisect_left
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import phase81_lore_explore as le  # noqa: E402

OUT = ROOT / "reports" / "phase82_logs" / "explore.json"
SS = "シルバーステート"
FIRST_WINDOW = 180
BORN_FROM = 2018  # シルバーステートの初年度産駒の生年。これ以降の馬は中央の走が全部 DB(2020〜)にある(レビュー 1)
FIRST_FROM = "2024-04-01"  # 地方の DB の開始(2023-10)から 180 日後。転入初戦の判定が成り立つ(レビュー 2)


def born_from(horse_id: str | None, year: int) -> bool:
    """horse_id の先頭 4 桁(生年)が year 以降か。読めなければ False。"""
    try:
        return int(str(horse_id)[:4]) >= year
    except (TypeError, ValueError):
        return False


# ---- 判定(テストあり) ------------------------------------------------------------------------
def j_weight_at(cond: str | None, bw, kg: int, want_heavy: bool = True) -> bool | None:
    ok = (cond in le.HEAVY) if want_heavy else (cond == "良")
    if not ok or bw is None:
        return None
    return bw <= kg


def transfer_state(date: str, jra_dates: list[str], nar_dates: list[str]) -> str | None:
    """その走の時点の転入の状態。None = 転入馬でない(それより前に中央の走が無い)。
    "first" = 直前の走(中央・地方を合わせる)が中央で、FIRST_WINDOW 日以内。"later" = それ以外の転入馬の走。"""
    i = bisect_left(jra_dates, date)
    if i == 0:
        return None
    last_jra = jra_dates[i - 1]
    k = bisect_left(nar_dates, date)
    last_nar = nar_dates[k - 1] if k > 0 else None
    from datetime import date as _d
    gap = (_d.fromisoformat(date) - _d.fromisoformat(last_jra)).days
    if (last_nar is None or last_nar < last_jra) and gap <= FIRST_WINDOW:
        return "first"
    return "later"


def j_ss(state: str | None, sire: str | None, want: str | None = None) -> bool | None:
    """H044: 転入馬で父がシルバーステートか。want = "first"/"later" なら転入の状態で絞る。"""
    if state is None or not sire:
        return None
    if want is not None and state != want:
        return None
    return sire == SS


# ---- 実行 -------------------------------------------------------------------------------------
def run_weight() -> dict:
    import market_lore_check as ml
    conn, races, mk = ml.prepare(le.JRA_DEV[1])
    ents = ml.load_entries(conn)
    fns = {}
    for kg in (470, 460):
        fns[f"H043_{kg}"] = lambda r, x, e, s, p, kg=kg: j_weight_at(r.condition, e.get("bw"), kg)
        fns[f"H043_{kg}_good"] = lambda r, x, e, s, p, kg=kg: j_weight_at(r.condition, e.get("bw"), kg, False)
        fns[f"H043_{kg}_turf"] = lambda r, x, e, s, p, kg=kg: j_weight_at(r.condition, e.get("bw"), kg) if r.surface == "芝" else None
        fns[f"H043_{kg}_dirt"] = lambda r, x, e, s, p, kg=kg: j_weight_at(r.condition, e.get("bw"), kg) if r.surface == "ダート" else None
    rows = le.make_rows(races, le.JRA_DEV, ents, None, fns)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    return {"market": mk, "n_rows": len(rows), "results": {h: le.summarize(rows, h, deciles) for h in fns}}


def jra_run_dates() -> dict[str, list[str]]:
    out: dict[str, set] = {}
    for db in ("keiba_hist.db", "keiba.db"):
        c = sqlite3.connect(f"file:{(ROOT / db).as_posix()}?mode=ro", uri=True)
        for h, d in c.execute("SELECT e.horse_id, r.date FROM entries e JOIN races r USING(race_id) "
                              "WHERE e.horse_id IS NOT NULL AND e.win_odds IS NOT NULL"):
            out.setdefault(h, set()).add(d)
        c.close()
    return {h: sorted(v) for h, v in out.items()}


def run_ss() -> dict:
    import market_lore_check as ml
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba_nar.db').as_posix()}?mode=ro", uri=True)
    races = [r for r in ha.load_races(conn, end=le.NAR_PERIOD[1]) if r.track != "65"]
    mk = ha.market(races, fit_period=le.NAR_FIT)
    ents = ml.load_entries(conn)
    nar_dates: dict[str, list[str]] = {}
    for h, d in conn.execute("SELECT e.horse_id, r.date FROM entries e JOIN races r USING(race_id) "
                             "WHERE e.horse_id IS NOT NULL AND e.win_odds IS NOT NULL AND r.date <= ?", (le.NAR_PERIOD[1],)):
        nar_dates.setdefault(h, []).append(d)
    conn.close()
    nar_dates = {h: sorted(set(v)) for h, v in nar_dates.items()}
    jra = jra_run_dates()
    ex = sqlite3.connect(f"file:{(ROOT / 'keiba_extra.db').as_posix()}?mode=ro", uri=True)
    sires = {h: s for h, s in ex.execute("SELECT horse_id, sire_name FROM pedigree WHERE sire_name IS NOT NULL")}
    ex.close()
    state = {}
    for r in races:
        for x in r.runners:
            state[(r.race_id, x.horse_id)] = transfer_state(r.date, jra.get(x.horse_id, []), nar_dates.get(x.horse_id, []))
    st = lambda r, x: state.get((r.race_id, x.horse_id))  # noqa: E731
    young = lambda x: born_from(x.horse_id, BORN_FROM)  # noqa: E731
    fns = {
        "H044": lambda r, x, e, s, p: j_ss(st(r, x), s) if young(x) else None,
        "H044_pop1to3": lambda r, x, e, s, p: j_ss(st(r, x), s) if young(x) and p <= 3 else None,
        "H044_first": lambda r, x, e, s, p: j_ss(st(r, x), s, "first") if young(x) and r.date >= FIRST_FROM else None,
        "H044_later": lambda r, x, e, s, p: j_ss(st(r, x), s, "later") if young(x) and r.date >= FIRST_FROM else None,
        "H044_all_ages": lambda r, x, e, s, p: j_ss(st(r, x), s),
    }
    rows = le.make_rows(races, le.NAR_PERIOD, ents, sires, fns)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    return {"market": mk, "n_rows": len(rows), "results": {h: le.summarize(rows, h, deciles, by_pop=(h == "H044")) for h in fns}}


def run() -> dict:
    if OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out = {"commit": head, "jra_period": le.JRA_DEV, "nar_period": le.NAR_PERIOD, "weight": run_weight(), "silverstate": run_ss(),
           "note": "探索(α なし)。H043 は結果を見た後の閾値の版で記録だけ。単位は割合(0.01 = 1pt)"}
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
