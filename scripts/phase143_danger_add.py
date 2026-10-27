"""phase143 危険度の束(H090)に H104(地方 R8)・H105(中央 R9)を足したときの上乗せ(Stage 1 の記述、α なし)。
reports/phase143_danger_bundle_add_design.md。

使い方:
  python scripts/phase143_danger_add.py --counts   件数だけ
  python scripts/phase143_danger_add.py --run      1 回だけ(reports/phase143_logs/explore.json があれば止まる)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase109_c2_overlap as pw  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
import phase121_danger_bundle as p121  # noqa: E402
import phase141_buried_three as p141  # noqa: E402
import phase142_v4_value_bands as p142  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402

OUT = ROOT / "reports" / "phase143_logs" / "explore.json"
STRATA = ("0", "1", "2+")
DEV_YEARS = p121.DEV_YEARS
N_BOOT = 10_000


# ---- 判定(テストあり) -------------------------------------------------------------------------
def stratum(r_sum: int) -> str:
    return "0" if r_sum == 0 else ("1" if r_sum == 1 else "2+")


def r_new(r_sum: int, add: bool | None) -> int:
    """足した後の本数(判定できない = 0。phase116 の R の和と同じ扱い)。"""
    return r_sum + (1 if add else 0)


def x3_for(pop: int, top: str | None, hid: str) -> bool | None:
    """中央 R9: 1〜2 番人気でモデルの最大なら True、3 番人気は False、モデルの値が無いレースは None。"""
    if top is None:
        return None
    if pop == 3:
        return False
    return p141.j_x3(pop, top, hid)


def cell_matched(rows: list[dict], deciles: np.ndarray, rng, n_boot: int = N_BOOT) -> dict:
    """rows: {date, hid, exp3, top3, flag(bool), cell(str)}。区画(cell × 見込みの十分位)の中で 当てはまる − 対照、
    当てはまる馬の件数で重みづけ。開催日ブロックの 95%。"""
    rows = [r for r in rows if r["flag"] is not None]
    if not any(r["flag"] for r in rows):
        return {"n": 0}
    cells = sorted({r["cell"] for r in rows})
    ci = {c: i for i, c in enumerate(cells)}
    nd = len(deciles) + 1
    nb = len(cells) * nd
    days = sorted({r["date"] for r in rows})
    di = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 4 * nb))
    for r in rows:
        b = ci[r["cell"]] * nd + int(np.searchsorted(deciles, r["exp3"]))
        v = float(r["top3"]) - r["exp3"]
        k = 0 if r["flag"] else 2
        arr[di[r["date"]], nb * k + b] += 1
        arr[di[r["date"]], nb * (k + 1) + b] += v

    def stat(t):
        t = np.atleast_2d(t)
        fc, fs, cc, cs = (t[:, nb * j:nb * (j + 1)] for j in range(4))
        ok = cc > 0
        w = np.where(ok, fc, 0.0)
        mf = fs / np.maximum(fc, 1)
        mc = cs / np.maximum(cc, 1)
        return (w * (mf - mc)).sum(1) / np.maximum(w.sum(1), 1e-9)

    pt = stat(arr.sum(0))[0]
    idx = rng.integers(0, len(days), size=(n_boot, len(days)))
    bs = stat(arr[idx].sum(axis=1))
    flagged = [r for r in rows if r["flag"]]
    return {"n": len(flagged), "control": len(rows) - len(flagged), "diff": float(pt),
            "ci95": [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))]}


# ---- 読む ---------------------------------------------------------------------------------
def nar_run_dates() -> dict[str, list[str]]:
    """phase141 の load_nar と同じ走歴(地方の走 2023-10〜 と転入馬の中央の走、2026-07-01 より前)。"""
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba_nar.db').as_posix()}?mode=ro", uri=True)
    days = nf.load_nar(conn, until=p86.UNTIL)
    conn.close()
    ids = {x["horse_id"] for v in days.values() for _r, es, _p in v for x in es if x["horse_id"]}
    rd = defaultdict(set)
    for h, ds in p141.run_dates_from_days(days).items():
        rd[h].update(ds)
    for h, rs in nf.load_jra(ids).items():
        rd[h].update(r.date for r in rs if r.date < p86.UNTIL)
    return {h: sorted(v) for h, v in rd.items()}


def add_flags_nar(reg: dict, run_dates: dict) -> None:
    for s in reg["races"]:
        for x in s["runners"]:
            x["add"] = p141.j_rest2(run_dates.get(x["hid"], []), s["date"], nf.FROM)


def add_flags_jra(reg: dict) -> None:
    for s in reg["races"]:
        pwin = {(s["rid"], x["hid"]): x["p_win"] for x in s["runners"] if x["p_win"] is not None}
        top = p141.model_top_horse(pwin, s["rid"], [x["hid"] for x in s["runners"]])
        for x in s["runners"]:
            x["add"] = x3_for(x["pop"], top, x["hid"])


# ---- 集計 ---------------------------------------------------------------------------------
def eligible(region: str, pop: int, R: dict) -> bool:
    """量 1 の比べに入れる馬 = 足す材料が True になりうる馬(レビュー重大2)。地方は R4(今回が休み明け)でない、中央は 1〜2 番人気。"""
    return (R.get("R4") is not True) if region == "nar" else pop <= 2


def p3_rows(reg: dict, region: str) -> list[dict]:
    out = []
    for s in reg["races"]:
        for x in s["runners"]:
            if x["pop"] <= 3:
                out.append({"date": s["date"], "year": s["year"], "hid": x["hid"], "exp3": x["exp3"], "top3": bool(x["top3"]),
                            "R": x["R"], "R_sum": x["R_sum"], "add": x["add"], "R_new": r_new(x["R_sum"], x["add"]),
                            "eligible": eligible(region, x["pop"], x["R"])})
    return out


def tie_rank_true(reg: dict) -> int:
    """phase141 と同じ人気の付け方(同じオッズは同じ順位 = 1 + オッズが低い馬の数)での中央 R9 の True の件数(照合だけに使う)。"""
    n = 0
    for s in reg["races"]:
        pwin = {(s["rid"], x["hid"]): x["p_win"] for x in s["runners"] if x["p_win"] is not None}
        top = p141.model_top_horse(pwin, s["rid"], [x["hid"] for x in s["runners"]])
        for x in s["runners"]:
            rank = 1 + sum(1 for y in s["runners"] if y["odds"] < x["odds"])
            n += int(p141.j_x3(rank, top, x["hid"]) is True)
    return n


def counts(rows: list[dict], reg: dict, region: str = "nar") -> dict:
    all_true = tie_rank_true(reg) if region == "jra" else sum(1 for s in reg["races"] for x in s["runners"] if x["add"])
    return {"pop3": len(rows), "add_true_all_pops": all_true,
            "add_true_this_ranking": sum(1 for s in reg["races"] for x in s["runners"] if x["add"]),
            "add": dict(Counter(str(r["add"]) for r in rows)),
            "eligible": sum(1 for r in rows if r["eligible"]),
            "add_true_by_stratum": dict(Counter(stratum(r["R_sum"]) for r in rows if r["add"])),
            "R_new_dist": dict(Counter(min(r["R_new"], 3) for r in rows))}


P121_OUT = ROOT / "reports" / "phase121_logs" / "danger.json"
P141_COUNTS = {"nar": 15761, "jra": 7384}  # phase141 の H104(地方・全人気)・H105(中央・1〜2 番人気)の True の件数


def check_repro(region: str, c: dict, old: dict | None) -> dict:
    """足す材料の件数が phase141 と、足す前の束が phase121 と一致するか(レビュー重大5)。合わなければ止める。"""
    if c["add_true_all_pops"] != P141_COUNTS[region]:
        raise SystemExit(f"{region}: 足す材料の件数が phase141 と違う({c['add_true_all_pops']} / {P141_COUNTS[region]})")
    if old is None:
        return {"phase141_add_true": P141_COUNTS[region]}
    ref = json.loads(P121_OUT.read_text(encoding="utf-8"))[region]["results"]["D2_p3"]["matched"]
    ref_n, ref_d = ref["n"], ref["excess_top3"]["diff"]
    if old["n"] != ref_n or abs(old["diff"] - ref_d) > 5e-4:
        raise SystemExit(f"{region}: 足す前の束が phase121 と違う(n {old['n']} / {ref_n}、差 {old['diff']} / {ref_d})")
    return {"phase141_add_true": P141_COUNTS[region], "phase121_D2_p3": {"n": ref_n, "diff": ref_d, "got_diff": old["diff"]}}


def danger_diff(rows: list[dict], key: str, deciles, rng) -> dict:
    rr = []
    for r in rows:
        f = p121.j_danger(r[key], 1, 3)
        rr.append({**r, "flag": f, "cell": "all"})
    return cell_matched(rr, deciles, rng)


def analyze(reg: dict, region: str, all_exp3: list[float]) -> dict:
    rows = p3_rows(reg, region)
    dec = np.quantile(all_exp3, np.linspace(0.1, 0.9, 9))
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    out = {"counts": counts(rows, reg, region)}
    lay = [{**r, "flag": r["add"] if r["eligible"] else None, "cell": stratum(r["R_sum"])} for r in rows]
    out["add_weighted"] = cell_matched(lay, dec, rng())
    lay_all = [{**r, "flag": r["add"], "cell": stratum(r["R_sum"])} for r in rows]
    out["add_weighted_all_p3(副、対照に True になれない馬を含む)"] = cell_matched(lay_all, dec, rng(), 1000)
    out["add_by_stratum"] = {s: cell_matched([r for r in lay if r["cell"] == s], dec, rng()) for s in STRATA}
    out["add_by_year(向き)"] = {y: cell_matched([r for r in lay if r["year"] == y], dec, rng(), 200).get("diff")
                               for y in sorted({r["year"] for r in rows})}
    old, new = danger_diff(rows, "R_sum", dec, rng()), danger_diff(rows, "R_new", dec, rng())
    out["bundle_old"], out["bundle_new"] = old, new
    out["repro"] = check_repro(region, out["counts"], old)
    for k, e in (("power_old", old), ("power_new", new)):
        if e.get("n"):
            out[k] = pw.power_table(e["diff"], tuple(e["ci95"]), dev_years=DEV_YEARS[region])
    tru = [r for r in rows if r["add"]]
    out["overlap(記述)"] = {nm: (sum(1 for r in tru if r["R"].get(nm)) / len(tru) if tru else None) for nm in reg["names"]}
    if region == "nar":
        aft = [r for r in lay if r["date"] > le.NAR_FIT[1]]
        out["add_weighted_after_fit(記述)"] = cell_matched(aft, dec, rng(), 1000)
    return out


def code_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def run(counts_only: bool) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    ids = p142.window_ids("2023-10-01", p86.PERIOD[1])
    nar = p116.load_nar(with_model=False)
    p142.check_in_window((s["rid"] for s in nar["races"]), ids)
    jra = p116.load_jra(with_model=True)
    for k, v in nar["loaded"].items():
        if v is not None and v > p116.NAR_PERIOD[1]:
            raise SystemExit(f"地方の読み込みの上限を超えた: {k} = {v}")
    for k, v in jra["loaded"].items():
        if v is not None and v > p116.JRA_PERIOD[1]:
            raise SystemExit(f"中央の読み込みの上限を超えた: {k} = {v}")
    rd = nar_run_dates()
    add_flags_nar(nar, rd)
    add_flags_jra(jra)
    base = {"commit": ml.git_head(), "code_sha256": code_hash(), "loaded": {"nar": nar["loaded"], "jra": jra["loaded"]},
            "input_hash": nar["hash"],
            "nar_run_dates_max": max((d for v in rd.values() for d in v), default=None),
            "counts": {"nar": counts(p3_rows(nar, "nar"), nar, "nar"), "jra": counts(p3_rows(jra, "jra"), jra, "jra")}}
    if base["nar_run_dates_max"] and base["nar_run_dates_max"] > p86.PERIOD[1]:
        raise SystemExit("走歴が期間の外")
    base["repro_counts"] = {k: check_repro(k, base["counts"][k], None) for k in ("nar", "jra")}
    if counts_only:
        return base
    exp_n = [x["exp3"] for s in nar["races"] for x in s["runners"]]
    exp_j = [x["exp3"] for s in jra["races"] for x in s["runners"]]
    base["nar"], base["jra"] = analyze(nar, "nar", exp_n), analyze(jra, "jra", exp_j)
    base["note"] = "記述(α なし、phase141 の結果を見た後)。地方は R8 = H104、中央は R9 = H105。単位は割合"
    base["seconds"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(base, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return base


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--counts", action="store_true")
    g.add_argument("--run", action="store_true")
    a = ap.parse_args(argv)
    out = run(a.counts)
    print(json.dumps(out["counts"] if a.counts else {"written": str(OUT), "seconds": out["seconds"]}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
