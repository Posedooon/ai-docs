"""phase181 A 上限の物差し(記述。α なし。R4 に使わない)。設計 reports/phase181_ceiling_leak_design.md 1 章 A。
読み取りのみ・ネットワークなし。どの DB にも書かない(出力は reports/phase181_logs/ の JSON だけ)。

使い方:
  uv run python scripts/phase181_ceiling.py --counts   件数と入力の指紋だけ(着順・払戻の額を読まない。何度でも)→ counts.json
  uv run python scripts/phase181_ceiling.py --run      1 回(本物の着順・確定の払戻)→ ceiling.json
      守り: ceiling.json があれば止まる / scripts・src・config に未コミットの変更があれば止まる / counts.json のコードと入力の指紋が
      今と同じ / oos_ledger に「phase181」と入力の指紋の先頭 16 桁を書いた開始の行 / 再現の門(phase131 の explore.json と同じ値)。

- 入力は scripts/market_d_explore.load_all(keiba.db の静かな時間・jvlink.lock の守りもそのまま)。期間 2020〜2024 だけ。
- モデルは phase131 の explore.json の chosen・l2・l2_m0・knots で、学習 2021〜2022 に M0 と D を当てはめ直す(選び直さない)。
- 見るのは valid_b(2024)の主の版(T−10)だけ。払戻は keiba_hist.db・keiba.db の payouts(2024 だけを写す)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import market_d_explore as mde  # noqa: E402
from hist_recheck import TABLES  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402

tn = mde.tn
JST = md.JST
LOGS = ROOT / "reports" / "phase181_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "ceiling.json"
EXPLORE = ROOT / "reports" / "phase131_logs" / "explore.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
THIS = Path(__file__).resolve()
CODE_FILES = (THIS, *mde.CODE_FILES)
PAYOUT_PERIOD = ("2024-01-01", "2024-12-31")  # valid_b だけ
TOL = 1e-9  # 再現の門(explore.json の対数損失との差)
N_BOOT, SEED = 2000, 0
EV_EDGES = (0.7, 0.8, 0.9, 1.0, 1.1)
R3_EDGES = (0.9, 1.0, 1.1, 1.2)
EV_LINES = (1.0, 1.1, 1.25)
PLACE_MIN_RUNNERS = 8  # 複勝が 3 着まで払うレースだけ
# 控除率(JRA の払戻率から)。境 = ln(1 / (1 − t)):期待値が 1 に届くのに要る 市場 ÷ 見込み の比の対数
TAKEOUT = {"単勝": 0.20, "複勝": 0.20, "馬連": 0.225, "ワイド": 0.225, "3連複": 0.25, "3連単": 0.275}
ARTICLE_DLL = 0.0025  # note「競馬AI頓挫記念。」(2026-10-29)の単勝の対数損失 1.919648 → 1.917147(M0 → M2)


def log(msg: str) -> None:
    print(f"[{datetime.now(JST).strftime('%H:%M:%S')}] {msg}", flush=True)


def code_sha256() -> str:
    h = hashlib.sha256()
    for p in CODE_FILES:
        h.update(p.relative_to(ROOT).as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def input_sha(fingerprint: dict) -> str:
    return hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()


def write_json(p: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=mde._json_default), encoding="utf-8")


# ---- 量(純粋関数)-------------------------------------------------------------------------------
def theory(dll: float) -> dict:
    """上積み ΔLL(nats/レース)から普段のずれ √(2·ΔLL)。KL(p‖q) ≈ ½ Σ q (log p/q − 平均)² の 2 次の近似。"""
    rms = math.sqrt(2 * dll) if dll > 0 else 0.0
    return {"dll": dll, "rms_log_ratio": rms, "rms_ratio_pct": (math.exp(rms) - 1) * 100,
            "edge_in_rms": {bt: (math.log(1 / (1 - t)) / rms if rms else None) for bt, t in TAKEOUT.items()}}


def edges_table() -> dict:
    return {bt: {"takeout": t, "ratio_needed": 1 / (1 - t), "log_ratio_needed": math.log(1 / (1 - t))} for bt, t in TAKEOUT.items()}


def delta_stats(p0s: list[np.ndarray], p1s: list[np.ndarray]) -> dict:
    """δ = log(p1 ÷ p0)。p0 の重みでレースの中を中心にした RMS、主張の量 KL(p1‖p0) の平均、馬ごとの分位と δ ≥ ln 1.25 の割合。"""
    sq, kl, ds = [], [], []
    for p0, p1 in zip(p0s, p1s):
        d = np.log(p1 / p0)
        dc = d - float((p0 * d).sum())
        sq.append(float((p0 * dc ** 2).sum()))
        kl.append(float((p1 * np.log(p1 / p0)).sum()))
        ds.append(d)
    allv = np.concatenate(ds) if ds else np.array([])
    return {"races": len(sq), "horses": int(allv.size), "rms_centered_weighted": math.sqrt(float(np.mean(sq))) if sq else None,
            "kl_p1_p0_mean": float(np.mean(kl)) if kl else None,
            "quantiles": {str(q): float(np.quantile(allv, q / 100)) for q in (1, 5, 50, 95, 99)} if allv.size else {},
            "share_ge_ln125": float((allv >= math.log(1.25)).mean()) if allv.size else None}


def band_of(x: float, edges: tuple[float, ...]) -> str:
    lo = None
    for e in edges:
        if x < e:
            return f"<{e}" if lo is None else f"{lo}-{e}"
        lo = e
    return f">={edges[-1]}"


def band_labels(edges: tuple[float, ...]) -> list[str]:
    return [f"<{edges[0]}"] + [f"{a}-{b}" for a, b in zip(edges, edges[1:])] + [f">={edges[-1]}"]


def boot_roi(ret: np.ndarray, dates: list[str], n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """1 点 100 円の回収率(合計の払戻 ÷ 合計の投票)と開催日のまとまりのブートストラップ 95%。"""
    n = int(len(ret))
    if n == 0:
        return {"n": 0}
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    num, den = np.zeros(len(ud)), np.zeros(len(ud))
    for r, d in zip(ret, dates):
        num[pos[d]] += r
        den[pos[d]] += 100.0
    draws = np.random.default_rng(seed).integers(0, len(ud), size=(n_boot, len(ud)))
    boots = num[draws].sum(axis=1) / den[draws].sum(axis=1)
    lo, hi = np.quantile(boots, [0.025, 0.975])
    return {"n": n, "days": len(ud), "roi_pct": float(num.sum() / den.sum() * 100), "ci95_pct": [float(lo * 100), float(hi * 100)],
            "hits": int((ret > 100).sum())}


def by_band(values: np.ndarray, ret: np.ndarray, dates: list[str], edges: tuple[float, ...], extra: dict | None = None) -> dict:
    labels = np.array([band_of(float(v), edges) for v in values])
    out = {}
    for b in band_labels(edges):
        m = labels == b
        row = boot_roi(ret[m], [d for d, k in zip(dates, m) if k])
        for name, (act, exp) in (extra or {}).items():
            if m.sum():
                row[name] = {"actual": float(act[m].mean()), "expected": float(exp[m].mean()), "diff_pt": float((act[m] - exp[m]).mean() * 100)}
        out[b] = row
    return out


def shares(values: np.ndarray, groups: np.ndarray, lines=EV_LINES) -> dict:
    out = {"all": {"n": int(len(values)), **{f">={x}": float((values >= x).mean()) for x in lines}}}
    for g in sorted(set(groups.tolist())):
        m = groups == g
        out[g] = {"n": int(m.sum()), **{f">={x}": float((values[m] >= x).mean()) for x in lines}}
    return out


def pop_band(rank: int) -> str:
    return next(f"{lo}-{hi}" for lo, hi in md.POP_BANDS if lo <= rank <= hi)


def win_return(finish: int | None, final_odds: float | None, pay: int | None) -> tuple[float, str]:
    """単勝 1 点 100 円の払戻。T−10 の後の取消(確定のオッズも着順も無い)は返還。"""
    if not final_odds and not finish:
        return 100.0, "refund"
    if finish == 1:
        return float(pay or 0), "win"
    return 0.0, "lose"


# ---- 読み込みと当てはめ -------------------------------------------------------------------------
def load(cfg: dict, store_finish: bool) -> dict:
    quiet = mde.check_quiet_time(cfg)
    data = mde.load_all(cfg, store_finish=store_finish)
    data["quiet_check"] = quiet
    return data


def payout_index() -> tuple[dict, dict]:
    conn = dw.load_window(*PAYOUT_PERIOD, tables={"races": TABLES["races"], "payouts": TABLES["payouts"]})
    pays, have = {}, {}
    for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
        if bt in ("単勝", "複勝"):
            pays[(rid, bt, comb)] = yen
            have.setdefault(rid, set()).add(bt)
    info = dw.describe(conn, *PAYOUT_PERIOD, tables={"races": TABLES["races"], "payouts": TABLES["payouts"]})
    conn.close()
    return pays, {"have": have, "window": info}


def fit_valid_b(data: dict, cfg: dict, exp: dict) -> dict:
    """主の版の本物の y → 学習で M0・D を explore.json の値で当てはめ直し → valid_b の勝率。再現の門の値も返す。"""
    keep, ys, why = [], [], Counter()
    for d in data["samples"]["main"]:
        y, r = mde.real_y(data["bases"][d.race_id], d)
        why[r] += 1
        if y is not None:
            keep.append(d)
            ys.append(y)
    sp = mde.split(keep, ys, cfg)
    (dtr, ytr), (dvb, yvb) = sp["train"], sp["valid_b"]
    knots = md.knots_of([np.log(d.q) for d in dtr])
    stage, chosen = tuple(cfg["fit"]["stage_weights"]), tuple(exp["chosen"])
    ptr, pvb = mde.Prep(dtr, knots), mde.Prep(dvb, knots)
    m0 = mde.fit_one(ptr.rows(ytr, ()), exp["l2_m0"], stage)
    m1 = mde.fit_one(ptr.rows(ytr, chosen), exp["l2"], stage)
    r0, r1 = pvb.rows(yvb, ()), pvb.rows(yvb, chosen)
    ll0, ll1 = mde.ll_of(m0, r0), mde.ll_of(m1, r1)
    gate = {"races_b": len(dvb), "races_b_explore": exp["rows"]["valid_b"],
            "knots_max_abs_diff": float(np.max(np.abs(knots - np.array(exp["knots"])))),
            "logloss_b": {"M0": float(ll0.mean()), "D": float(ll1.mean())}, "logloss_b_explore": exp["logloss_b"]}
    gate["pass"] = (gate["races_b"] == gate["races_b_explore"] and gate["knots_max_abs_diff"] < TOL
                    and abs(gate["logloss_b"]["M0"] - exp["logloss_b"]["M0"]) < TOL
                    and abs(gate["logloss_b"]["D"] - exp["logloss_b"]["D"]) < TOL)
    return {"dvb": dvb, "yvb": yvb, "p0": tn.probs_of(m0, r0), "p1": tn.probs_of(m1, r1), "train": (dtr, ytr),
            "dll": float((ll0 - ll1).mean()), "gate": gate, "y_rows": dict(why)}


def horse_rows(data: dict, fit: dict, pays: dict, have: dict) -> tuple[list[dict], dict]:
    lam = mde.market_lambdas(*fit["train"])
    rows, c = [], Counter()
    for d, y, p0, p1 in zip(fit["dvb"], fit["yvb"], fit["p0"], fit["p1"]):
        base = data["bases"][d.race_id]
        alive = md.alive_odds(data["odds"][d.race_id].main)
        odds = np.array([float(alive[n]) for n in d.nums])
        ranks = md.pop_ranks(d.q, d.nums)
        place = d.n >= PLACE_MIN_RUNNERS and "複勝" in have.get(d.race_id, ())
        has_win = "単勝" in have.get(d.race_id, ())  # 単勝の払戻の記録が無いレースは回収率から外す(補わない)
        c["races"] += 1
        c["races_no_win_payout"] += not has_win
        c["races_place"] += bool(place)
        t0 = mde.harville_top3(p0, d.keys, lam) if place else None
        t1 = mde.harville_top3(p1, d.keys, lam) if place else None
        for j, (n, k) in enumerate(zip(d.nums, d.keys)):
            h = base.horses[n]
            wr, kind = win_return(h.finish, h.final_odds, pays.get((d.race_id, "単勝", combination_key([n], "単勝"))))
            c[f"win_{kind}"] += 1
            if kind == "win" and h.final_odds and abs(wr - round(h.final_odds * 100)) > 0.5:
                c["win_pay_vs_final_odds_mismatch"] += 1
            if not has_win:
                wr = None
            pr = None
            if place:
                pr = 100.0 if kind == "refund" else float(pays.get((d.race_id, "複勝", combination_key([n], "複勝")), 0))
            rows.append({"race_id": d.race_id, "date": d.date, "pop": pop_band(int(ranks[j])), "q": float(d.q[j]), "p0": float(p0[j]),
                         "p1": float(p1[j]), "odds": float(odds[j]), "win_ret": wr, "top3": float(y[k] <= 3),
                         "t0": float(t0[j]) if place else None, "t1": float(t1[j]) if place else None, "place_ret": pr})
    return rows, {"lambda_market": {"lam2": lam[0], "lam3": lam[1]}, **dict(c)}


def measures(rows: list[dict], p0s, p1s, dll: float) -> dict:
    arr = {k: np.array([r[k] for r in rows]) for k in ("q", "p0", "p1", "odds")}
    pops = np.array([r["pop"] for r in rows])
    ev0, ev1 = arr["p0"] * arr["odds"], arr["p1"] * arr["odds"]
    shape = {g: float(np.log(arr["p0"][pops == g] / arr["q"][pops == g]).mean()) for g in sorted(set(pops.tolist()))}
    w = np.array([r["win_ret"] is not None for r in rows])
    win_ret = np.array([r["win_ret"] for r in rows if r["win_ret"] is not None], dtype=float)
    dates = [r["date"] for r in rows if r["win_ret"] is not None]
    pl = [r for r in rows if r["place_ret"] is not None]
    pa = {k: np.array([r[k] for r in pl]) for k in ("t0", "t1", "top3", "place_ret")}
    r3 = pa["t1"] / pa["t0"]
    return {
        "a1_theory": {"ours_D_vs_M0": theory(dll), "article_M2_vs_M0": theory(ARTICLE_DLL), "edges": edges_table()},
        "a2_delta": {"D_vs_M0": delta_stats(p0s, p1s), "market_shape_log_p0_over_q_by_pop": shape},
        "a3_ev_shares": {"M0": shares(ev0, pops), "D": shares(ev1, pops)},
        "a4_win_roi_by_ev": {"all_horses": boot_roi(win_ret, dates),
                             "M0": by_band(ev0[w], win_ret, dates, EV_EDGES), "D": by_band(ev1[w], win_ret, dates, EV_EDGES)},
        "a5_place_by_r3": {"horses": len(pl), "all_horses": boot_roi(pa["place_ret"], [r["date"] for r in pl]),
                           "bands": by_band(r3, pa["place_ret"], [r["date"] for r in pl], R3_EDGES,
                                            extra={"top3": (pa["top3"], pa["t0"])})},
    }


# ---- 実行 -------------------------------------------------------------------------------------
def run_counts() -> dict:
    cfg, cfg_sha = mde.load_config()
    t0 = time.time()
    data = load(cfg, store_finish=False)
    main_b = [d for d in data["samples"]["main"] if mde.in_period(d.date, cfg["periods"]["valid_b"])]
    head, dirty = mde.git_state()
    out = {"kind": "counts", "made_at": datetime.now(JST).isoformat(timespec="seconds"), "commit": head, "dirty": dirty,
           "code_sha256": code_sha256(), "config_sha256": cfg_sha, "quiet_check": data["quiet_check"],
           "fingerprint": data["fingerprint"], "input_sha256": input_sha(data["fingerprint"]),
           "max_date_read": data["max_date_read"], "assemble": data["assemble"],
           "valid_b_main_races_before_y": len(main_b), "seconds": round(time.time() - t0),
           "note": "着順・払戻の額は読まない(load_all の store_finish=False、payouts は読まない)"}
    write_json(COUNTS, out)
    return out


def guard_run() -> dict:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} が既にある(--run は 1 回だけ)。やり直すなら台帳に行を足して別の版で")
    head, dirty = mde.git_state()
    if dirty or not mde.committed_clean(THIS):
        raise SystemExit("scripts・src・config に未コミットの変更がある")
    if not COUNTS.exists() or not EXPLORE.exists():
        raise SystemExit("counts.json か phase131 の explore.json が無い")
    counts = json.loads(COUNTS.read_text(encoding="utf-8"))
    if counts["code_sha256"] != code_sha256():
        raise SystemExit("counts.json の時点とコードが違う(--counts を作り直す)")
    sha16 = counts["input_sha256"][:16]
    if not any("phase181" in line and sha16 in line for line in LEDGER.read_text(encoding="utf-8").splitlines()):
        raise SystemExit(f"oos_ledger に phase181 の開始の行(入力の指紋の先頭 {sha16})が無い")
    return {"head": head, "counts": counts}


def run() -> dict:
    g = guard_run()
    cfg, cfg_sha = mde.load_config()
    exp = json.loads(EXPLORE.read_text(encoding="utf-8"))
    t0 = time.time()
    tn.check_central_freeze()
    data = load(cfg, store_finish=True)
    if data["fingerprint"] != g["counts"]["fingerprint"]:
        raise SystemExit("入力の指紋が counts の時点と違う(--counts を作り直す)")
    fp_same_as_explore = data["fingerprint"] == exp["fingerprint"]
    fit = fit_valid_b(data, cfg, exp)
    base = {"kind": "run", "made_at": datetime.now(JST).isoformat(timespec="seconds"), "commit": g["head"],
            "code_sha256": g["counts"]["code_sha256"], "config_sha256": cfg_sha, "quiet_check": data["quiet_check"],
            "fingerprint": data["fingerprint"], "fingerprint_same_as_explore": fp_same_as_explore,
            "max_date_read": data["max_date_read"], "y_rows": fit["y_rows"], "gate": fit["gate"]}
    if not (fit["gate"]["pass"] and fp_same_as_explore):
        write_json(OUT, {**base, "stopped": "再現の門を通らない(phase131 の explore.json と違う)。量は出さない。相談"})
        raise SystemExit("再現の門を通らない。ceiling.json に門の値だけを書いた")
    pays, pinfo = payout_index()
    rows, rinfo = horse_rows(data, fit, pays, pinfo["have"])
    out = {**base, "payouts_window": pinfo["window"], "rows_info": rinfo, "dll_D_vs_M0": fit["dll"],
           **measures(rows, fit["p0"], fit["p1"], fit["dll"]), "seconds": round(time.time() - t0),
           "note": "記述(α なし、R4 に使わない)。2024 は phase131 の効果量・phase176・177 で使用済み。D の登録・M は変えない"}
    write_json(OUT, out)
    tn.check_central_freeze()
    return out


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    gr = ap.add_mutually_exclusive_group(required=True)
    gr.add_argument("--counts", action="store_true")
    gr.add_argument("--run", action="store_true")
    a = ap.parse_args(argv)
    if a.counts:
        out = run_counts()
        print(json.dumps({k: out[k] for k in ("input_sha256", "valid_b_main_races_before_y", "seconds")}, ensure_ascii=False))
        return 0
    out = run()
    print(json.dumps({"gate": out["gate"]["pass"], "dll": out["dll_D_vs_M0"], "seconds": out["seconds"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
