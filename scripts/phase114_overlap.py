"""phase114 8 章: H088・L1・L3・H044 の重なりの数え上げ(2027-04 の地方の α の配分の材料)。読み取りのみ・ネットワークなし。

- 探索の記述(α なし、結果を見た後の分解)。行・物差し・期間は phase114 と同じ(phase114_nar_transfer.load、判定の表だけ差し替え)。
- 使い方: python scripts/phase114_overlap.py --run(1 回だけ、reports/phase114_logs/overlap.json。H088 の件数が explore.json と一致しなければ止まる)
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from collections import Counter
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase114_nar_transfer as p  # noqa: E402
import phase114_supplement as sup  # noqa: E402

OUT = p.LOG / "overlap.json"
MARKS = ("A", "L1", "L3", "SS")


# ---- 印(テストあり。結果の列は使わない) ----------------------------------------------------
def marks(ti, lr, d: str, pop: int, sire) -> dict[str, bool] | None:
    """4 つの印。REST_FROM より前・直前の走が見えない走は None(数えない)。"""
    if d < p.REST_FROM or lr is None:
        return None
    return {"A": p.j_main(ti, pop) is True,
            "L1": p.j_rest(d, lr, pop) is True,
            "L3": bool(ti is not None and ti["in_window"] and ti["k"] == 1),
            "SS": bool(ti is not None and sire == p.SS)}


def j_h088_stripped(ti, lr, d, pop, sire, gap_short: bool, drop_ss: bool, kmin: int = 2, kmax: int = 3) -> bool | None:
    """H088 から重なりを抜いた版: k の範囲(既定 2〜3 = L3 を抜く)、< 90 日だけ、SS 除く。対照は同じ版の J の人気 ≥ 6。"""
    if d < p.REST_FROM:
        return None
    if gap_short and not sup.in_gap(d, lr, False):
        return None
    return p.j_main(ti, pop, kmin=kmin, kmax=kmax, sire=sire, drop_ss=drop_ss)


def n_marks_flag(ti, lr, d, pop, sire, want: str) -> bool | None:
    """印の本数(0 / 1 / 2 / 3+)の群。本数が数えられない走は None。"""
    m = marks(ti, lr, d, pop, sire)
    if m is None:
        return None
    n = sum(m.values())
    return {"N0": n == 0, "N1": n == 1, "N2": n == 2, "N3p": n >= 3}[want]


def fn_table() -> dict:
    t = {
        "H088": lambda ti, lr, d, pp, s, j: p.j_main(ti, pp),  # 再現の確認
        "H088_k2to3": lambda ti, lr, d, pp, s, j: j_h088_stripped(ti, lr, d, pp, s, False, False),
        "H088_k2to3_gapS": lambda ti, lr, d, pp, s, j: j_h088_stripped(ti, lr, d, pp, s, True, False),
        "H088_k2to3_gapS_noSS": lambda ti, lr, d, pp, s, j: j_h088_stripped(ti, lr, d, pp, s, True, True),
        "H088_k2to3_gapS_noSS_p3": lambda ti, lr, d, pp, s, j: (j_h088_stripped(ti, lr, d, pp, s, True, True) if pp <= 3 else None),
    }
    for nm in ("N0", "N1", "N2", "N3p"):
        t[nm] = lambda ti, lr, d, pp, s, j, nm=nm: n_marks_flag(ti, lr, d, pp, s, nm)
        t[nm + "_p3"] = lambda ti, lr, d, pp, s, j, nm=nm: (n_marks_flag(ti, lr, d, pp, s, nm) if pp <= 3 else None)
    for mk in MARKS:
        t["mark_" + mk] = lambda ti, lr, d, pp, s, j, mk=mk: (lambda m: None if m is None else m[mk])(marks(ti, lr, d, pp, s))
    t["H088_ctrl"] = lambda ti, lr, d, pp, s, j: (lambda v: None if v is None else not v)(p.j_main(ti, pp))  # 対照(J の人気 ≥ 6)
    t["pop3"] = lambda ti, lr, d, pp, s, j: pp <= 3
    return t


def overlap_table(rows, base: str, pop3: bool) -> dict:
    """base(mark_A か H088_ctrl)の走のうち、各印・2 つずつ・4 つの組み合わせの走数と頭数。"""
    sel = [rw for rw in rows if rw.flags.get(base) and rw.flags.get("mark_A") is not None and (not pop3 or rw.flags.get("pop3"))]
    n = len(sel)
    out = {"n": n, "horses": len({rw.horse_id for rw in sel}), "each": {}, "pairs": {}, "combos": {}}
    for mk in MARKS:
        k = sum(1 for rw in sel if rw.flags.get("mark_" + mk))
        out["each"][mk] = {"n": k, "share": k / n if n else None}
    for a, b in combinations(MARKS, 2):
        k = sum(1 for rw in sel if rw.flags.get("mark_" + a) and rw.flags.get("mark_" + b))
        out["pairs"][f"{a}&{b}"] = k
    cc = Counter("+".join(mk for mk in MARKS if rw.flags.get("mark_" + mk)) or "(none)" for rw in sel)
    hh: dict = {}
    for rw in sel:
        hh.setdefault("+".join(mk for mk in MARKS if rw.flags.get("mark_" + mk)) or "(none)", set()).add(rw.horse_id)
    out["combos"] = {k: {"runs": v, "horses": len(hh[k])} for k, v in sorted(cc.items(), key=lambda x: -x[1])}
    return out


def run() -> dict:
    if OUT.exists():
        raise SystemExit("overlap.json がある(1 回だけ)")
    t0 = time.time()
    p.fn_table = fn_table
    reg = p.load()
    p.check_dates(reg["loaded"])
    rows = reg["rows"]
    ref = json.loads(p.OUT.read_text(encoding="utf-8"))["counts"]["H088"]
    cn = p.counts(reg)
    if (cn["H088"]["true"], cn["H088"]["false"]) != (ref["true"], ref["false"]):
        raise SystemExit(f"H088 の件数が explore.json と一致しない: {cn['H088']} != {ref}")
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    overlap = {f"{base}_{'p3' if pop3 else 'all'}": overlap_table(rows, base, pop3)
               for base in ("mark_A", "H088_ctrl") for pop3 in (False, True)}
    stripped = {h: le.summarize(rows, h, deciles) for h in fn_table() if h.startswith("H088_k2to3") and any(rw.flags.get(h) for rw in rows)}
    by_n = {h: le.flag_excess(rows, h, rng(), le.N_BOOT) for h in fn_table() if h.startswith("N") and any(rw.flags.get(h) for rw in rows)}
    out = {"commit": ml.git_head(), "period": p.p86.PERIOD, "loaded": reg["loaded"], "input_hash": reg["hash"], "counts": cn,
           "H088_reproduced": ref, "overlap(1)": overlap, "stripped(2)": stripped, "by_n_marks(3)": by_n,
           "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "note": "探索の記述(結果を見た後の分解、確認に使わない)。単位は割合(0.01 = 1pt)。印 A = H088 当てはまる、L1 = ≥90 日、L3 = 転入初戦、SS = 転入 × シルバーステート",
           "elapsed_sec": round(time.time() - t0, 1)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
