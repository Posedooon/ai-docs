"""phase114 補足: H088 は休み明けの言い換えか(設計 7 章)。読み取りのみ・ネットワークなし。

- 探索の記述(α なし、結果を見た後の分解)。物差し・行・期間は phase114 と同じ(phase114_nar_transfer.load を使い、判定の表だけ差し替える)。
- 使い方: python scripts/phase114_supplement.py --run(1 回だけ、reports/phase114_logs/supplement.json)
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase114_nar_transfer as p  # noqa: E402

OUT = p.LOG / "supplement.json"
GAP_SPLIT = 90


def gap(d: str, lr: tuple | None) -> int | None:
    return None if lr is None else p.days_between(lr[0], d)


def in_gap(d: str, lr: tuple | None, long: bool) -> bool:
    """直前の走からの日数が GAP_SPLIT 以上(long)/ 未満か。直前の走が無ければ False。"""
    g = gap(d, lr)
    return g is not None and (g >= GAP_SPLIT) == long


def j_h088_gap(ti, lr, d, pop, long: bool, kmax: int = 3) -> bool | None:
    """H088 を休み明けの帯(< 90 日 / ≥ 90 日)の中だけで比べる。"""
    return p.j_main(ti, pop, kmax=kmax) if in_gap(d, lr, long) else None


def j_rest_group(ti, lr, d, pop, transfer: bool) -> bool | None:
    """L1 を 転入後 k ≤ 3 の馬(transfer)/ 転入馬でない馬 に分ける。"""
    if transfer:
        ok = ti is not None and ti["in_window"] and ti["k"] <= 3
    else:
        ok = ti is None
    return p.j_rest(d, lr, pop) if ok else None


def j_long_share(ti, lr, d, pop) -> bool | None:
    """件数の記述: H088 の当てはまる・対照のうち ≥ 90 日の割合を見るための印(H088 の対象だけ)。"""
    return None if p.j_main(ti, pop) is None else in_gap(d, lr, True)


def fn_table() -> dict:
    return {
        "H088_gapS": lambda ti, lr, d, pp, s, j: j_h088_gap(ti, lr, d, pp, False),
        "H088_gapL": lambda ti, lr, d, pp, s, j: j_h088_gap(ti, lr, d, pp, True),
        "H088_k1_gapS": lambda ti, lr, d, pp, s, j: j_h088_gap(ti, lr, d, pp, False, kmax=1),
        "H088_k1_gapL": lambda ti, lr, d, pp, s, j: j_h088_gap(ti, lr, d, pp, True, kmax=1),
        "L1_transfer_k3": lambda ti, lr, d, pp, s, j: j_rest_group(ti, lr, d, pp, True),
        "L1_nontransfer": lambda ti, lr, d, pp, s, j: j_rest_group(ti, lr, d, pp, False),
        "H088": lambda ti, lr, d, pp, s, j: p.j_main(ti, pp),  # 再現の確認(explore.json の件数と一致しなければ止まる)
        "long_in_H088": lambda ti, lr, d, pp, s, j: j_long_share(ti, lr, d, pp),
    }


def run() -> dict:
    if OUT.exists():
        raise SystemExit("supplement.json がある(1 回だけ)")
    t0 = time.time()
    p.fn_table = fn_table  # 行・物差しは phase114 と同じ。判定の表だけ差し替える
    reg = p.load()
    p.check_dates(reg["loaded"])
    rows = reg["rows"]
    ref = json.loads(p.OUT.read_text(encoding="utf-8"))["counts"]["H088"]
    cn = p.counts(reg)
    if (cn["H088"]["true"], cn["H088"]["false"]) != (ref["true"], ref["false"]):
        raise SystemExit(f"H088 の件数が explore.json と一致しない: {cn['H088']} != {ref}")
    # H088 の当てはまる・対照ごとの ≥ 90 日の割合
    share = {}
    for grp, want in (("true", True), ("false", False)):
        sel = [rw for rw in rows if rw.flags.get("H088") is want]
        share[grp] = {"n": len(sel), "long_share": float(np.mean([bool(rw.flags.get("long_in_H088")) for rw in sel])) if sel else None}
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    skip = {"long_in_H088", "H088"}
    res = {h: le.summarize(rows, h, deciles) for h in reg["fns"] if h not in skip and any(rw.flags.get(h) for rw in rows)}
    out = {"commit": ml.git_head(), "period": p.p86.PERIOD, "loaded": reg["loaded"],
           "input_hash": reg["hash"], "counts": cn, "H088_reproduced": ref, "long_share(記述)": share, "results": res,
           "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "note": "探索の記述(結果を見た後の分解、確認に使わない)。単位は割合(0.01 = 1pt)",
           "elapsed_sec": round(time.time() - t0, 1)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
