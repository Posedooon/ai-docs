"""phase114 地方の危険な人気馬の候補(reports/phase114_nar_transfer_design.md、Issue #37)。読み取りのみ・ネットワークなし。

- 探索(α なし、地方の開発の再使用、H044 を見た後の一般化)。物差し・量は phase83(make_rows・summarize)と同じ。
- H088(主 1 本): 転入後の地方の 1〜3 走目で、中央の最後の走の人気 ≤5 vs ≥6。参考と記述(休み明け・乗り替わり・転入初戦)は設計 2 章。
- 使い方: python scripts/phase114_nar_transfer.py --counts / --run(1 回だけ、reports/phase114_logs/explore.json)
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import time
from bisect import bisect_left
from collections import Counter
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
from h003_content_check import class_of_fixed  # noqa: E402

LOG = ROOT / "reports" / "phase114_logs"
OUT = LOG / "explore.json"
COUNTS = LOG / "counts.json"
J_FROM = "2023-10-01"  # 地方の DB の開始。中央の最後の走がこれより前の馬は地方の何走目かを数えきれない
REST_FROM = "2024-04-01"  # 休み明けの判定(直前の走が DB に見える)の開始
HI, LO = 5, 6  # 中央の最後の人気 ≤5 / ≥6
REST_LONG, REST_NORM = 90, (14, 60)
LOW_CLASSES = ("新馬", "未勝利")
SS = "シルバーステート"
MAIN = ("H088",)


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def days_between(a: str, b: str) -> int:
    return (_date.fromisoformat(b) - _date.fromisoformat(a)).days


def transfer_info(d: str, jra: list[tuple], nar_dates: list[str]) -> dict | None:
    """その地方の走の時点の転入の情報。jra = [(日付, 人気, クラス)] 日付順、nar_dates = 地方の走の日付(日付順)。
    None = 転入馬でない(その日より前に中央の走が無い)。"""
    i = bisect_left([j[0] for j in jra], d)
    if i == 0:
        return None
    jd, jpop, jcls = jra[i - 1]
    # J より後の地方の走 = (jd, d) の開区間(同じ日は数えない)
    k = sum(1 for x in nar_dates if jd < x < d) + 1
    return {"j_date": jd, "j_pop": jpop, "j_class": jcls, "k": k, "in_window": jd >= J_FROM}


def j_main(ti: dict | None, pop: int, max_pop: int | None = None, kmin: int = 1, kmax: int = 3,
           hi: int = HI, lo: int = LO, sire: str | None = None, drop_ss: bool = False) -> bool | None:
    """H088 と参考の版。True = J の人気 ≤ hi / False = ≥ lo / None = 外す。"""
    if ti is None or not ti["in_window"] or not (kmin <= ti["k"] <= kmax):
        return None
    if max_pop is not None and pop > max_pop:
        return None
    if drop_ss and sire == SS:
        return None
    jp = ti["j_pop"]
    if jp is None:
        return None
    return True if jp <= hi else (False if jp >= lo else None)


def j_class(ti: dict | None, kmax: int = 3) -> bool | None:
    """参考 (e): J が 1勝クラス以上 vs 新馬・未勝利(k ≤ kmax)。"""
    if ti is None or not ti["in_window"] or ti["k"] > kmax or not ti["j_class"]:
        return None
    return ti["j_class"] not in LOW_CLASSES


def last_run(d: str, jra_dates: list[str], nar: list[tuple]) -> tuple[str, str | None, str] | None:
    """直前の走(中央・地方を合わせる)。(日付, 騎手名 or None, "nar"/"jra")。nar = [(日付, 騎手名)] 日付順。"""
    i = bisect_left(jra_dates, d)
    lj = jra_dates[i - 1] if i else None
    k = bisect_left([x[0] for x in nar], d)
    ln = nar[k - 1] if k else None
    if ln is None and lj is None:
        return None
    if ln is not None and (lj is None or ln[0] >= lj):
        return (ln[0], ln[1], "nar")
    return (lj, None, "jra")


def j_rest(d: str, lr: tuple | None, pop: int, max_pop: int | None = None) -> bool | None:
    """L1: 直前の走から ≥ 90 日 vs 14〜60 日。REST_FROM より前の走は外す。"""
    if d < REST_FROM or lr is None or (max_pop is not None and pop > max_pop):
        return None
    g = days_between(lr[0], d)
    return True if g >= REST_LONG else (False if REST_NORM[0] <= g <= REST_NORM[1] else None)


def j_jockey(lr: tuple | None, jockey: str | None, pop: int, max_pop: int | None = None) -> bool | None:
    """L2: 地方の前走と騎手名が違う vs 同じ。前走が中央・騎手名の欠けは外す。"""
    if lr is None or lr[2] != "nar" or not lr[1] or not jockey or (max_pop is not None and pop > max_pop):
        return None
    return lr[1].strip() != jockey.strip()


def j_first(ti: dict | None, d: str, pop: int, max_pop: int | None = None) -> bool | None:
    """L3: 転入初戦(k = 1、J ≥ 2023-10)vs 転入馬でない馬の走(REST_FROM 以降)。"""
    if d < REST_FROM or (max_pop is not None and pop > max_pop):
        return None
    if ti is None:
        return False
    return True if ti["in_window"] and ti["k"] == 1 else None


# ---- 読む ---------------------------------------------------------------------------------
def load_jra(until: str) -> tuple[dict[str, list[tuple]], str]:
    """horse_id → [(日付, 人気, クラス)](同じ日は先の DB を採る)と、読んだ行のハッシュ。"""
    acc: dict[str, dict[str, tuple]] = {}
    for db in ("keiba_hist.db", "keiba.db"):
        c = sqlite3.connect(f"file:{(ROOT / db).as_posix()}?mode=ro", uri=True)
        for h, d, pop, cond, name in c.execute(
                "SELECT e.horse_id, r.date, e.popularity, r.conditions, r.race_name FROM entries e JOIN races r USING(race_id) "
                "WHERE e.horse_id IS NOT NULL AND e.win_odds IS NOT NULL AND r.date < ?", (until,)):
            acc.setdefault(h, {}).setdefault(d, (d, pop, class_of_fixed(cond, name)))
        c.close()
    out = {h: sorted(v.values()) for h, v in acc.items()}
    hs = hashlib.sha256()
    for h in sorted(out):
        hs.update(repr((h, out[h])).encode("utf-8"))
    return out, hs.hexdigest()


def load_nar_hist(conn, until: str) -> dict[str, list[tuple]]:
    out: dict[str, list] = {}
    for h, d, jn in conn.execute("SELECT e.horse_id, r.date, e.jockey_name FROM entries e JOIN races r USING(race_id) "
                                 "WHERE e.horse_id IS NOT NULL AND e.win_odds IS NOT NULL AND r.date < ?", (until,)):
        out.setdefault(h, []).append((d, jn))
    return {h: sorted(set(v)) for h, v in out.items()}


def fn_table() -> dict:
    """名前 → f(ti, lr, d, pop, sire, jockey)。"""
    return {
        "H088": lambda ti, lr, d, p, s, j: j_main(ti, p),
        "H088_p3": lambda ti, lr, d, p, s, j: j_main(ti, p, max_pop=3),
        "H088_k1": lambda ti, lr, d, p, s, j: j_main(ti, p, kmax=1),
        "H088_k4to10": lambda ti, lr, d, p, s, j: j_main(ti, p, kmin=4, kmax=10),
        "H088_noSS": lambda ti, lr, d, p, s, j: j_main(ti, p, sire=s, drop_ss=True),
        "H088_class": lambda ti, lr, d, p, s, j: j_class(ti),
        "H088_pop3": lambda ti, lr, d, p, s, j: j_main(ti, p, hi=3),
        "L1_rest": lambda ti, lr, d, p, s, j: j_rest(d, lr, p),
        "L1_rest_p3": lambda ti, lr, d, p, s, j: j_rest(d, lr, p, 3),
        "L2_jockey": lambda ti, lr, d, p, s, j: j_jockey(lr, j, p),
        "L2_jockey_p3": lambda ti, lr, d, p, s, j: j_jockey(lr, j, p, 3),
        "L3_first": lambda ti, lr, d, p, s, j: j_first(ti, d, p),
        "L3_first_p3": lambda ti, lr, d, p, s, j: j_first(ti, d, p, 3),
        # 件数だけ
        "jpop_missing": lambda ti, lr, d, p, s, j: (None if ti is None or not ti["in_window"] or ti["k"] > 3
                                                     else ti["j_pop"] is None),
        "out_of_window": lambda ti, lr, d, p, s, j: None if ti is None else not ti["in_window"],
    }


def load() -> dict:
    conn, races, _dirs, _conds = nbc.load(p86.PERIOD[1])
    ha.market(races, fit_period=le.NAR_FIT)
    ents = ml.load_entries(conn)
    nar = load_nar_hist(conn, p86.UNTIL)
    nar_hash = nbc.period_hash(conn, ("2023-10-01", p86.PERIOD[1]))
    conn.close()
    jra, jra_hash = load_jra(p86.UNTIL)
    ex = sqlite3.connect(f"file:{(ROOT / 'keiba_extra.db').as_posix()}?mode=ro", uri=True)
    sires = {h: s for h, s in ex.execute("SELECT horse_id, sire_name FROM pedigree WHERE sire_name IS NOT NULL")}
    ex.close()
    nar_dates = {h: [x[0] for x in v] for h, v in nar.items()}
    jra_dates = {h: [x[0] for x in v] for h, v in jra.items()}
    info: dict = {}
    for r in races:
        if not (p86.PERIOD[0] <= r.date <= p86.PERIOD[1]):
            continue
        for x in r.runners:
            h = x.horse_id
            info[(r.race_id, h)] = (transfer_info(r.date, jra.get(h, []), nar_dates.get(h, [])),
                                    last_run(r.date, jra_dates.get(h, []), nar.get(h, [])))
    tbl = fn_table()
    fns = {k: (lambda r, x, e, s, p, fn=fn: fn(*info.get((r.race_id, x.horse_id), (None, None)), r.date, p, s, e.get("jockey")))
           for k, fn in tbl.items()}
    rows = le.make_rows(races, p86.PERIOD, ents, sires, fns)
    loaded = {"nar_rows": max(rw.date for rw in rows), "nar_races": max(r.date for r in races),
              "nar_hist": max((x[0] for v in nar.values() for x in v), default=None),
              "jra_runs": max((x[0] for v in jra.values() for x in v), default=None)}
    return {"rows": rows, "fns": tbl, "loaded": loaded, "hash": {"nar_period": nar_hash, "jra_runs": jra_hash}}


def counts(reg: dict) -> dict:
    out = {}
    for h in reg["fns"]:
        cc = Counter(rw.flags.get(h) for rw in reg["rows"])
        out[h] = {"true": cc[True], "false": cc[False], "horses_true": len({rw.horse_id for rw in reg["rows"] if rw.flags.get(h)})}
    return out


def check_dates(loaded: dict) -> None:
    for k, v in loaded.items():
        if v is not None and v >= p86.UNTIL:
            raise SystemExit(f"読み込みの上限を超えた: {k} = {v}")


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    reg = load()
    check_dates(reg["loaded"])
    cn = counts(reg)
    base = {"commit": ml.git_head(), "period": p86.PERIOD, "loaded": reg["loaded"], "input_hash": reg["hash"], "counts": cn,
            "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    LOG.mkdir(parents=True, exist_ok=True)
    if counts_only:
        COUNTS.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
        return base
    rows = reg["rows"]
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    skip = {"jpop_missing", "out_of_window"}
    res = {h: le.summarize(rows, h, deciles, by_pop=h in MAIN or h.startswith("L")) for h in reg["fns"]
           if h not in skip and any(rw.flags.get(h) for rw in rows)}
    after = [rw for rw in rows if rw.date > le.NAR_FIT[1]]  # 市場の推定期間の外(2025-07〜、記述)
    res["after_fit(記述)"] = {h: (ha.matched_diff(after, h, deciles, np.random.default_rng(0), le.N_SENS).get("excess_top3") or {})
                             for h in MAIN}
    out = {**base, "results": res, "market_fit": le.NAR_FIT,
           "note": "探索(α なし、H044 を見た後の一般化、確認に使わない)。単位は割合(0.01 = 1pt)",
           "elapsed_sec": round(time.time() - t0, 1)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True)["counts"], ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
