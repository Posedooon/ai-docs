"""phase196 発走 10 分前(T−10)の馬連の票のずれは、同じ時点の単勝の市場(M0)に上乗せするか(記述、Stage 1)。
設計 reports/phase196_umaren_t10_design.md。読み取りのみ・ネットワークなし。どの DB にも書かない(出力は reports/phase196_logs/ の JSON だけ)。

使い方:
  uv run python scripts/phase196_umaren_t10_explore.py counts   T−10 の単勝・馬連のそろい方と記述の集合の頭数(着順・払戻を読まない)
  uv run python scripts/phase196_umaren_t10_explore.py run      本物の着順で 1 回(umaren_t10.json があれば止まる)

- 単勝・特徴・着順は phase131 の market_d_explore.load_all の主の版。当てはめは phase194 の compare。確定の票・複勝の払戻は phase195 の読み込み。
- 馬連は keiba_jv_umaren.db の as_of_umaren(T−10)。発表が T−10 − 窓より古ければ欠け(単勝と同じ窓)。
- keiba.db は平日の夜だけ。0B41・0B42 の DB は check_jv_free を通ってから開く。2025 以降は読まない。
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_d_explore as mde  # noqa: E402
import phase194_tm_explore as p194  # noqa: E402
import phase195_votes_explore as p195  # noqa: E402
import train_nar as tn  # noqa: E402
from jvodds import db_umaren as udb  # noqa: E402
from jvodds.r1_umaren import check_jv_free  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402

LOGS = ROOT / "reports" / "phase196_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "umaren_t10.json"
THIS = Path(__file__).resolve()
ALIVE_FLAGS = ("ok", "cap")
SHARE_FLOOR = 1e-5
MAX_MISSING = 0.05  # counts: T−10 の馬連の欠けがこれを超えたら止めて相談


def umaren_t10(conn, rid: str, t10: str, window_min: float) -> tuple[str | None, dict | None, str]:
    """T−10 以前で最新の区分 1 の馬連。発表が t10 − 窓より古ければ欠け。(発表時刻, {組: 値}, 理由)。"""
    r = udb.as_of_umaren(conn, rid, t10)
    if r is None:
        return None, None, "no_umaren"
    at, pairs = r
    if md.minutes_between(at, t10) > window_min:
        return None, None, "stale"
    return at, pairs, "ok"


def umaren_share(pairs: dict[str, dict], nums: list[int]) -> tuple[np.ndarray | None, str]:
    """生きている馬どうしの組だけで、票 ∝ 1 ÷ オッズ(無投票は 0)。その馬を含む組の和 ÷ 全体(馬の和は 2)。組の欠け・取消の印は None。"""
    pos = {n: i for i, n in enumerate(nums)}
    acc, tot = np.zeros(len(nums)), 0.0
    for a, b in itertools.combinations(nums, 2):
        v = pairs.get(f"{a:02d}-{b:02d}")
        if v is None:
            return None, "pair_missing"
        f = v.get("flag")
        if f == "no_vote":
            w = 0.0
        elif f in ALIVE_FLAGS and v.get("odds"):
            w = 1.0 / float(v["odds"])
        else:
            return None, f"pair_{f}"
        acc[pos[a]] += w
        acc[pos[b]] += w
        tot += w
    if tot <= 0:
        return None, "no_votes"
    return np.maximum(acc / tot, SHARE_FLOOR), "ok"


def centered_log(share: np.ndarray) -> np.ndarray:
    x = np.log(share)
    return (x - x.mean()).reshape(-1, 1)


def set_masks(q: np.ndarray, share: np.ndarray, nums: list[int]) -> dict[str, np.ndarray]:
    """T−10 の記述の集合(phase195 と同じ規則。人気は単勝の q、順位は馬連の割合)。"""
    pop, rk = md.pop_ranks(q, nums), md.pop_ranks(share, nums)
    return {"fade_umaren_t10": (pop <= p195.FADE_POP_MAX) & (rk >= pop + p195.FADE_GAP),
            "under_umaren_t10": (pop >= p195.UNDER_POP_MIN) & (rk <= pop - p195.UNDER_GAP),
            "pop1to3_all": pop <= p195.FADE_POP_MAX, "pop6plus_all": pop >= p195.UNDER_POP_MIN}


def attach_umaren(items: list[tuple[str, str | None, list[int]]], conn, window_min: float) -> tuple[dict[str, np.ndarray], dict]:
    """[(race_id, t10, 生きている馬)] → {race_id: 馬連の割合}。理由・発表の遅れ(T−10 − 発表、分)を数える。"""
    out, why, lag = {}, Counter(), []
    for rid, t10, nums in items:
        if t10 is None:
            why["no_t10"] += 1
            continue
        at, pairs, r = umaren_t10(conn, rid, t10, window_min)
        if r != "ok":
            why[r] += 1
            continue
        share, r2 = umaren_share(pairs, nums)
        why[r2] += 1
        if share is not None:
            out[rid] = share
            lag.append(md.minutes_between(at, t10))
    q = np.quantile(lag, [0, 0.5, 0.9, 0.99, 1]).round(2).tolist() if lag else []
    return out, {"reasons": dict(why), "lag_min_q0_50_90_99_100": q, "n": len(out)}


# ---- counts(着順・払戻を読まない)------------------------------------------------------------
def run_counts() -> dict:
    cfg, _ = mde.load_config()
    quiet = mde.check_quiet_time(cfg)
    check_jv_free()
    conn, win_info = mde.open_window(cfg, with_results=False)
    meta = mde.race_meta(conn)
    conn.close()
    posts, post_info = mde.load_post_table(cfg, meta)
    odds, odds_info = mde.load_odds(meta, posts, cfg)
    win = cfg["time_point"]["main"]["window_min"]
    items, by_q = [], {}
    for rid in sorted(meta):
        o = odds[rid]
        if not meta[rid]["flat"] or o.main is None:
            continue
        al = md.alive_odds(o.main)
        nums = sorted(al)
        if len(nums) < cfg["population"]["min_runners"]:
            continue
        items.append((rid, o.t10, nums))
        by_q[rid] = md.market_q(al, nums)
    uconn = udb.connect_ro()
    try:
        shares, info = attach_umaren(items, uconn, win)
    finally:
        uconn.close()
    by_year: dict[str, dict] = {}
    for rid, nums in ((r, n) for r, _, n in items):
        y = by_year.setdefault(rid[:4], {"races_t10_win": 0, "with_umaren": 0, "sets": Counter()})
        y["races_t10_win"] += 1
        if rid in shares:
            y["with_umaren"] += 1
            for name, m in set_masks(by_q[rid], shares[rid], nums).items():
                y["sets"][name] += int(m.sum())
    for y in by_year.values():
        y["sets"] = dict(y["sets"])
        y["missing_share"] = round(1 - y["with_umaren"] / y["races_t10_win"], 4) if y["races_t10_win"] else None
    dev = [v for k, v in by_year.items() if "2021" <= k <= "2024"]
    miss = 1 - sum(v["with_umaren"] for v in dev) / max(1, sum(v["races_t10_win"] for v in dev))
    out = {"kind": "counts", "made_at": datetime.now(md.JST).isoformat(timespec="seconds"), "quiet_check": quiet,
           "window": {k: win_info[k] for k in ("max_date",) if k in win_info}, "post_table": post_info["counts"],
           "odds_ts": {k: odds_info[k] for k in ("races_queried", "races_with_intermediate", "max_announced_at")},
           "umaren": info, "by_year": by_year, "missing_share_2021_2024": round(miss, 4), "stop": miss > MAX_MISSING,
           "note": "着順・払戻は読んでいない(keiba.db は着順の列を写さない窓)"}
    _write(COUNTS, out)
    return out


def _write(p: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=mde._json_default), encoding="utf-8")


# ---- run ---------------------------------------------------------------------------------------
def real_samples(data: dict, version: str) -> tuple[list, list, dict]:
    keep, yy, c = [], [], Counter()
    for d in data["samples"][version]:
        y, why = mde.real_y(data["bases"][d.race_id], d)
        c[why] += 1
        if y is not None:
            keep.append(d); yy.append(y)
    return keep, yy, dict(c)


def describe_sets(drs, shares: dict, cols: p195.Cols) -> dict:
    masks: dict[str, list] = {}
    for d in drs:
        for name, m in set_masks(d.q, shares[d.race_id], d.nums).items():
            masks.setdefault(name, []).append(m)
    mk = {name: np.concatenate(v) for name, v in masks.items()}
    out = {}
    for yv in sorted(set(cols.year.tolist())) + ["all"]:
        ym = np.ones(len(cols.year), bool) if yv == "all" else cols.year == yv
        out[yv] = {name: p195._stats(ym & m, cols) for name, m in mk.items()}
    return out


def persistence(drs, shares: dict, votes: dict) -> dict:
    """T−10 の fade のうち、確定の票(phase195 の規則)でも fade の馬の数。確定の票の馬の集合が違うレースは数えない。"""
    c = Counter()
    for d in drs:
        m10 = set_masks(d.q, shares[d.race_id], d.nums)["fade_umaren_t10"]
        v = votes.get(d.race_id)
        if v is None or v.status != "ok" or v.nums != list(d.nums):
            c["fade_t10_race_not_comparable"] += int(m10.sum())
            continue
        mf = p195.set_masks(v)["fade_umaren"]
        c["fade_t10"] += int(m10.sum())
        c["fade_t10_and_final"] += int((m10 & mf).sum())
        c["fade_final"] += int(mf.sum())
    return dict(c)


def tails_2024(cmp: dict, cols: p195.Cols, keys: list, tail: float) -> dict:
    """V1 の 2024: (M0 + 馬連 の勝率 ÷ q)の上下 tail。"""
    rvb = cmp["_rvb"]
    m, use = cmp["_models"]["new"]
    probs = tn.probs_of(m, rvb.rows((), use))
    pos = {k: i for i, k in enumerate(keys)}
    idx, ratio = [], []
    for d, pw in zip(rvb.drs, probs):
        for j, n in enumerate(d.nums):
            idx.append(pos[(d.race_id, n)])
            ratio.append(float(pw[j] / d.q[j]))
    idx, ratio = np.array(idx), np.array(ratio)
    sub = p195.Cols(**{k: getattr(cols, k)[idx] for k in p195.Cols.__dataclass_fields__})
    hi, lo = np.quantile(ratio, 1 - tail), np.quantile(ratio, tail)
    return {"cut": {"top": float(hi), "bottom": float(lo)}, "top": p195._stats(ratio >= hi, sub),
            "bottom": p195._stats(ratio <= lo, sub), "all": p195._stats(np.ones(len(ratio), bool), sub)}


def run_explore() -> dict:
    if OUT.exists():
        raise SystemExit(f"{OUT} がある(run は 1 回だけ)")
    head, dirty = mde.git_state()
    if not mde.committed_clean(THIS):
        raise SystemExit("このスクリプトに未コミットの変更がある")
    cfg, cfg_sha = mde.load_config()
    quiet = mde.check_quiet_time(cfg)
    check_jv_free()
    t0 = time.time()
    tn.check_central_freeze()
    votes, v_info = p195.load_votes()
    v_info.pop("order_check")
    pay, pay_info = p195.load_place_pay()
    data = mde.load_all(cfg, store_finish=True)
    main, ys_main, y_main = real_samples(data, "main")
    final, ys_final, y_final = real_samples(data, "final")
    win = cfg["time_point"]["main"]["window_min"]
    check_jv_free()
    uconn = udb.connect_ro()
    try:
        shares, u_info = attach_umaren([(d.race_id, data["odds"][d.race_id].t10, list(d.nums)) for d in main], uconn, win)
    finally:
        uconn.close()
    keep = [(d, y) for d, y in zip(main, ys_main) if d.race_id in shares]
    drs, ys = [k[0] for k in keep], [k[1] for k in keep]
    feat = {d.race_id: centered_log(shares[d.race_id]) for d in drs}
    sp = mde.split(drs, ys, cfg)
    v1 = p194.compare(sp, feat, (), cfg)
    v2 = p194.compare(sp, feat, ("G3", "G2"), cfg)
    kept_ids = set(feat)
    fin = [(d, y) for d, y in zip(final, ys_final) if d.race_id in kept_ids]
    fdrs, fys, f_why = p195.filter_votes([k[0] for k in fin], [k[1] for k in fin], votes)
    ffeat = {d.race_id: p195.features(votes[d.race_id], ("umaren",)) for d in fdrs}
    v3 = p194.compare(mde.split(fdrs, fys, cfg), ffeat, (), cfg)
    rest = (sp["valid_a"][0] + sp["valid_b"][0], sp["valid_a"][1] + sp["valid_b"][1])
    exp3, ma_par = mde.ma_expected(sp["train"], rest, cfg["periods"]["train"])
    dev = (sp["train"][0] + rest[0], sp["train"][1] + rest[1])
    cols, keys = p195.horse_cols(dev[0], dev[1], exp3, data["bases"], pay)
    sets = describe_sets(dev[0], shares, cols)
    tails = tails_2024(v1, cols, keys, cfg["describe"]["ratio_tail"])
    clean = lambda r: {k: v for k, v in r.items() if not k.startswith("_")}  # noqa: E731
    out = {"kind": "run", "made_at": datetime.now(md.JST).isoformat(timespec="seconds"), "commit": head, "dirty_other_files": dirty,
           "code_sha256": hashlib.sha256(THIS.read_bytes()).hexdigest(), "config_sha256": cfg_sha, "quiet_check": quiet,
           "votes_inputs": v_info, "place_pay_inputs": pay_info, "fingerprint": data["fingerprint"], "max_date_read": data["max_date_read"],
           "y_rows": {"main": y_main, "final": y_final}, "umaren_t10": u_info, "final_votes_filter": f_why,
           "V1_M0_vs_M0_umaren_t10": clean(v1), "V2_D_vs_D_umaren_t10": clean(v2), "V3_final_same_races_ref": clean(v3),
           "V4_2023_ref": {"V1": v1["effect_a_ref"], "V2": v2["effect_a_ref"], "V3": v3["effect_a_ref"]},
           "ma_params": ma_par, "sets_by_year": sets, "persistence": persistence(dev[0], shares, votes), "tails_V1_2024": tails,
           "seconds": round(time.time() - t0),
           "note": "記述(Stage 1、研究方針 15.3 A2・A6)。選ぶのは T−10 の情報だけ、払戻は確定。2021〜2024 は phase131・194・195 で結果を読んだ期間の使い回し。確認と呼ばない"}
    _write(OUT, out)
    tn.check_central_freeze()
    return out


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("counts", "run"))
    a = ap.parse_args(argv)
    out = run_counts() if a.cmd == "counts" else run_explore()
    if a.cmd == "counts":
        print(json.dumps({"umaren": out["umaren"], "missing_share_2021_2024": out["missing_share_2021_2024"], "stop": out["stop"],
                          "by_year": out["by_year"]}, ensure_ascii=False, default=mde._json_default))
    else:
        s = {k: out[k]["effect_b"] for k in ("V1_M0_vs_M0_umaren_t10", "V2_D_vs_D_umaren_t10", "V3_final_same_races_ref")}
        print(json.dumps({"effect_b": s, "umaren_t10": out["umaren_t10"], "seconds": out["seconds"]}, ensure_ascii=False,
                         default=mde._json_default))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
