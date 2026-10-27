"""phase142 地方 v4 の「市場とのずれ」の帯ごとの回収率(Stage 1 の参考の試算、α なし、結論は出さない)。
reports/phase142_nar_v4_value_bands_design.md。

使い方:
  python scripts/phase142_v4_value_bands.py --run   1 回だけ(reports/phase142_logs/explore.json があれば止まる)

- M0・v4 を学習 2024-01〜2025-12 だけで当てはめ直す(群・L2 は phase122 explore.json の値)。Forward の固定のモデルは使わない。
- 主の評価 2026-04〜06、副 2026-01〜03。2026-07-01 以降は読まない。確定オッズ・確定の払戻。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window_nar as dwn  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import nar_v4_explore as nve  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
import train_nar as tn  # noqa: E402
import train_nar_market as tm  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.model_v2 import fit_conditional_logit  # noqa: E402

OUT = ROOT / "reports" / "phase142_logs" / "explore.json"
P122 = ROOT / "reports" / "phase122_logs" / "explore.json"
TRAIN = nve.TRAIN
MAIN_P, SUB_P = ("2026-04-01", "2026-06-30"), ("2026-01-01", "2026-03-31")
UNTIL = "2026-06-30"
BANDS = p116.RATIO_BANDS
POP_BANDS = ((1, 2, "1"), (2, 3, "2"), (3, 8, "3-7"), (8, 11, "8-10"), (11, 100, "11+"))  # [lo, hi)
VALUE_RATIO, VALUE_WIN_MIN = 1.3, 0.05  # 直前画面と同じ規則
N_BOOT = 10_000


# ---- 計算(テストあり) -------------------------------------------------------------------------
def market_win(odds: list[float]) -> np.ndarray:
    inv = np.array([1.0 / o for o in odds], dtype=float)
    return inv / inv.sum()


def band_of(v: float, bands=BANDS) -> str | None:
    return p116.band_of(v, bands)


def is_value(ratio: float, win: float) -> bool:
    return ratio >= VALUE_RATIO and win >= VALUE_WIN_MIN


def window_ids(start: str, end: str) -> set[str]:
    """research_policy 14.7: load_window_nar で窓の race_id の集合を作る(end > 2026-06-30 なら WindowError)。"""
    conn = dwn.load_window_nar(start, end, tables={"races": "race_id, date"})
    try:
        return {r[0] for r in conn.execute("SELECT race_id FROM races")}
    finally:
        conn.close()


def check_in_window(race_ids, ids: set[str]) -> None:
    bad = sorted(set(race_ids) - ids)
    if bad:
        raise SystemExit(f"窓の外のレースを読んだ: {bad[:5]} ほか {len(bad)} 件")


def boot_roi(per_day: dict[str, list[float]], rng, n_boot: int = N_BOOT) -> dict:
    """per_day[日] = [払戻の合計(100 円あたりの倍), 件数]。合計 ÷ 件数 の開催日ブロックの 95%。"""
    keys = sorted(per_day)
    if not keys:
        return {"n": 0}
    a = np.array([per_day[k][0] for k in keys])
    b = np.array([per_day[k][1] for k in keys])
    idx = rng.integers(0, len(keys), size=(n_boot, len(keys)))
    bs = a[idx].sum(axis=1) / np.maximum(b[idx].sum(axis=1), 1e-9)
    return {"n": int(b.sum()), "roi": float(a.sum() / b.sum()), "ci95": [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))],
            "days": len(keys)}


def pop_matched(recs: list[dict], key: str, rng, n_boot: int = N_BOOT) -> dict:
    """当てはまる馬(rec["value"])の回収率 − 同じ人気の帯の全馬の回収率(当てはまる馬の人気の帯の分布で重みづけ)。開催日ブロック。"""
    days = sorted({r["date"] for r in recs})
    pos = {d: i for i, d in enumerate(days)}
    bands = [b[2] for b in POP_BANDS]
    bi = {b: i for i, b in enumerate(bands)}
    nb = len(bands)
    arr = np.zeros((len(days), 4 * nb))  # flag の払戻・件数、全馬の払戻・件数
    for r in recs:
        if r[key] is None or r["pop_band"] is None:
            continue
        d, j = pos[r["date"]], bi[r["pop_band"]]
        arr[d, nb * 2 + j] += r[key]
        arr[d, nb * 3 + j] += 1
        if r["value"]:
            arr[d, j] += r[key]
            arr[d, nb + j] += 1

    def stat(t):
        t = np.atleast_2d(t)
        fs, fn, als, aln = (t[:, nb * k:nb * (k + 1)] for k in range(4))
        roi_f = fs.sum(1) / np.maximum(fn.sum(1), 1e-9)
        w = fn / np.maximum(fn.sum(1, keepdims=True), 1e-9)
        roi_ref = (w * (als / np.maximum(aln, 1e-9))).sum(1)
        return roi_f, roi_ref

    f, ref = stat(arr.sum(0))
    idx = rng.integers(0, len(days), size=(n_boot, len(days)))
    bf, bref = stat(arr[idx].sum(axis=1))
    d = bf - bref
    return {"n": int(arr[:, nb:2 * nb].sum()), "roi_value": float(f[0]), "roi_same_pop": float(ref[0]), "diff": float(f[0] - ref[0]),
            "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))]}


def band_table(recs: list[dict], ratio_key: str, rng) -> dict:
    by = defaultdict(lambda: {"win": defaultdict(lambda: [0.0, 0]), "place": defaultdict(lambda: [0.0, 0]), "p": [], "act": [], "q": []})
    for r in recs:
        b = band_of(r[ratio_key])
        if b is None:
            continue
        for kind in ("win", "place"):
            if r[f"{kind}_ret"] is not None:
                c = by[b][kind][r["date"]]
                c[0] += r[f"{kind}_ret"]
                c[1] += 1
        by[b]["p"].append(r["p_v4"]), by[b]["act"].append(r["won"]), by[b]["q"].append(r["q"])
    out = {}
    for _lo, _hi, b in BANDS:
        if b not in by:
            continue
        e = by[b]
        out[b] = {"n": len(e["p"]), "v4_win_mean": float(np.mean(e["p"])), "actual_win": float(np.mean(e["act"])),
                  "market_win_mean": float(np.mean(e["q"])), "win_roi": boot_roi(dict(e["win"]), rng), "place_roi": boot_roi(dict(e["place"]), rng)}
    return out


def overall(recs: list[dict], rng, sel=lambda r: True) -> dict:
    out = {}
    for kind in ("win", "place"):
        pd_ = defaultdict(lambda: [0.0, 0])
        for r in recs:
            if sel(r) and r[f"{kind}_ret"] is not None:
                pd_[r["date"]][0] += r[f"{kind}_ret"]
                pd_[r["date"]][1] += 1
        out[f"{kind}_roi"] = boot_roi(dict(pd_), rng)
    return out


# ---- 本番 -----------------------------------------------------------------------------------------
def code_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def p122_settings() -> dict:
    ex = json.loads(P122.read_text(encoding="utf-8"))
    chosen = tuple(ex["chosen"])
    kept = [s for s in ex["steps"][1:] if s.get("kept")]
    l2_v4 = kept[-1]["l2"] if kept else ex["steps"][0]["l2"]
    return {"chosen": chosen, "l2_v4": float(l2_v4), "l2_m0": float(ex["steps"][0]["l2"]), "p122_commit": ex.get("commit")}


def records(pairs, rows_v4, rows_m0, m_v4, m_m0, races_map, art) -> list[dict]:
    import nar_predict as npd

    pv4, pm0 = tn.probs_of(m_v4, rows_v4), tn.probs_of(m_m0, rows_m0)
    out = []
    for (r, _q), a, b in zip(pairs, pv4, pm0):
        keys = r.keys
        odds = [r.win_odds[k] for k in keys]
        q = market_win(odds)
        nums = [r.horse_numbers[k] for k in keys]
        pops = p116.pop_ranks(odds, nums)
        v1 = npd.race_probs(art, r.X)[0] if art is not None else [None] * len(keys)
        rec = races_map.get(r.race_id)
        for i, k in enumerate(keys):
            n = nums[i]
            out.append({"date": r.date, "rid": r.race_id, "p_v4": float(a[i]), "p_m0": float(b[i]), "q": float(q[i]),
                        "p_v1": None if v1[i] is None else float(v1[i]),
                        "r_q": float(a[i] / q[i]), "r_m0": float(a[i] / b[i]), "r_m0q": float(b[i] / q[i]),
                        "r_v1": None if v1[i] is None else float(v1[i] / q[i]),
                        "won": 1.0 if r.finish[k] == 1 else 0.0, "pop": pops[i],
                        "pop_band": next((nm_ for lo, hi, nm_ in POP_BANDS if lo <= pops[i] < hi), None),
                        "win_ret": (rec.win_pay.get(n, 0) / 100.0) if rec is not None and rec.has_win_pay else None,
                        "place_ret": (rec.place_pay.get(n, 0) / 100.0) if rec is not None and rec.has_place_pay else None})
    for x in out:
        x["value"] = is_value(x["r_q"], x["p_v4"])
        x["value_m0"] = is_value(x["r_m0q"], x["p_m0"])
    return out


def period_part(recs: list[dict]) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    v1 = [dict(x, r_v1b=x["r_v1"]) for x in recs if x["r_v1"] is not None]
    m0 = [dict(x, value=x["value_m0"]) for x in recs]  # レビュー重大1: M0 だけの同じ規則(人気の偏りの直しだけで出る分)
    return {"overall": overall(recs, rng()), "bands_v4_vs_market": band_table(recs, "r_q", rng()),
            "bands_m0_vs_market(比べる相手)": band_table(recs, "r_m0q", rng()),
            "bands_v4_vs_m0(副)": band_table(recs, "r_m0", rng()),
            "bands_v1_vs_market(記述)": band_table(v1, "r_v1b", rng()),
            "soon_rule_v4": {**overall(recs, rng(), lambda r: r["value"]), "n": sum(1 for r in recs if r["value"]),
                             "pop_matched_win": pop_matched(recs, "win_ret", rng()), "pop_matched_place": pop_matched(recs, "place_ret", rng())},
            "soon_rule_m0": {**overall(m0, rng(), lambda r: r["value"]), "n": sum(1 for r in m0 if r["value"]),
                             "pop_matched_win": pop_matched(m0, "win_ret", rng()), "pop_matched_place": pop_matched(m0, "place_ret", rng())}}


def run() -> dict:
    if OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    st = p122_settings()
    ids = window_ids("2023-10-01", UNTIL)  # 14.7 の窓(履歴の慣らしを含む)
    rows = nm.build_dataset(end=UNTIL, rows_from=TRAIN[0])
    mx = max(r.date for r in rows)
    if mx > UNTIL:
        raise SystemExit(f"期間の外を読んだ: {mx}")
    check_in_window((r.race_id for r in rows), ids)
    aux, info = nve.load_aux(rows)
    tr, drop_tr = nve.prepare(tn.in_period(rows, TRAIN))
    knots = tm.knots_of(tr)
    rows_tr_v4 = nve.as_rows(tr, knots, st["chosen"], aux)
    rows_tr_m0 = nve.as_rows(tr, knots, (), aux)
    names = lambda rs: [f"c{i}" for i in range(rs[0].X.shape[1])]  # noqa: E731
    m_v4 = fit_conditional_logit(rows_tr_v4, st["l2_v4"], feature_names=names(rows_tr_v4), stage_weights=tn.STAGE_WEIGHTS)
    m_m0 = fit_conditional_logit(rows_tr_m0, st["l2_m0"], feature_names=names(rows_tr_m0), stage_weights=tn.STAGE_WEIGHTS)
    conn, races_all, _d, _c = nbc.load(UNTIL)
    conn.close()
    check_in_window((r.race_id for r in races_all), ids)
    races_map = {r.race_id: r for r in races_all}
    art, sha = p116._check_nar_artifact()
    res = {}
    for name, p in (("main_2026Q2", MAIN_P), ("sub_2026Q1", SUB_P)):
        pairs, dropped = nve.prepare(tn.in_period(rows, p))
        recs = records(pairs, nve.as_rows(pairs, knots, st["chosen"], aux), nve.as_rows(pairs, knots, (), aux), m_v4, m_m0, races_map, art)
        res[name] = {"races": len(pairs), "dropped_no_odds": dropped, **period_part(recs)}
    out = {"phase": "phase142", "settings": {**st, "chosen": list(st["chosen"])}, "train": TRAIN, "periods": {"main": MAIN_P, "sub": SUB_P},
           "max_date_rows": mx, "loaded": info, "nar_model_sha256": sha, "code_sha256": code_hash(), "commit": nve.git_head()[0],
           "results": res, "seconds": round(time.time() - t0),
           "note": "Stage 1 の参考の試算(確定オッズ・確定の払戻)。結論は出さない。v4 の Forward のデータ・固定のモデルは使っていない"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return out


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", required=True)
    ap.parse_args(argv)
    out = run()
    print(json.dumps({"written": str(OUT), "seconds": out["seconds"]}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
