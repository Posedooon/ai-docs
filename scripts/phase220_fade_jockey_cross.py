"""phase220 地方の「消し候補 × 人気ほど来ない騎手」の重なり(記述、α なし。reports/phase220_fade_jockey_cross_design.md)。

- 窓: 地方 2024-01-01〜2026-06-30(phase116 の読み込み)。主は後半 2025-03-01〜。前半は参考。
- 騎手の札は phase189 の run.json の前半(2023-10〜2025-02)だけで縮めた値 ±1.0pt(後半の結果は選びに使わない)。
- 消し候補 R はサイトと同じ(phase116 の R1〜R7 + R8)。人気は確定の単勝オッズ。
- 使い方: `uv run python scripts/phase220_fade_jockey_cross.py counts`(件数だけ)/ `run`(1 回。run.json があれば止まる)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
import nar_jockey_track as njt  # noqa: E402
import phase86_formation_market as p86  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
import phase142_v4_value_bands as p142  # noqa: E402
import phase143_danger_add as p143  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402

LOG = ROOT / "reports" / "phase220_logs"
OUT, COUNTS = LOG / "run.json", LOG / "counts.json"
RUN189 = ROOT / "reports" / "phase189_logs" / "run.json"
SPLIT = "2025-03-01"
TAG_TH, MIN_HALF = njt.TAG_TH, njt.MIN_HALF  # ±1.0pt、前半 150 騎乗以上(phase189 half_check と同じ)
R_CUT, MAX_POP = 2, 3
SEED, N_BOOT = 220, 2_000
GROUPS = ("both", "fade_only", "minus_only", "neither")
RACE_CLASSES = ("fav_both", "fav_fade_only", "all")
HALVES = ("second", "first")


# ---- 判定(テストあり) ------------------------------------------------------------------------
def select_jockeys(cells: list[dict]) -> dict[tuple[str, str], int]:
    """前半だけで縮めた値を作り ±TAG_TH で選ぶ(phase189 half_check と同じ式)。{(場コード, jockey_id): ±1}。"""
    code = {v: k for k, v in njt.TRACK.items()}
    fh = [o for o in cells if o.get("first") and o["first"]["n"] >= MIN_HALF]
    if not fh:
        return {}
    ex = np.array([o["first"]["ex_top3"] for o in fh])
    se = np.array([o["first"]["se_top3"] for o in fh])
    tau = max(float(ex.var() - (se ** 2).mean()), 1e-6)
    out = {}
    for o, e, s in zip(fh, ex, se):
        eb = e * tau / (tau + s ** 2)
        if abs(eb) >= TAG_TH:
            out[(code[o["track"]], o["jid"])] = 1 if eb > 0 else -1
    return out


def group_of(r_site: int, jsign: int | None) -> str:
    fade = r_site >= R_CUT
    if fade and jsign == -1:
        return "both"
    if fade:
        return "fade_only"
    if jsign == -1:
        return "minus_only"
    return "neither"


def race_quantities(s: dict, jsign_of) -> dict | None:
    """1 レースの量 2。{"class": 1 番人気の群, "a".."d": [(掛け金, 払戻の倍)]}。1 番人気が無ければ None。
    (a) 2・3 番人気の複勝 (b) + 騎手の馬(1 番人気以外)の複勝 (c) ワイド 2-3 (d) + 騎手の馬(1〜3 番人気以外)× 2・3 番人気のワイド。"""
    by_pop = {x["pop"]: x for x in s["runners"]}
    fav = by_pop.get(1)
    if fav is None:
        return None
    out: dict = {"class": group_of(p143.r_new(fav["R_sum"], fav.get("add")), jsign_of(s["rid"], fav["num"])), "a": [], "b": [], "c": [], "d": []}
    legs = [by_pop[p] for p in (2, 3) if p in by_pop]
    out["a"] = [(1.0, x["place_ret"]) for x in legs if x["place_ret"] is not None]
    plus = [x for x in s["runners"] if x["pop"] != 1 and jsign_of(s["rid"], x["num"]) == 1]
    out["b"] = [(1.0, x["place_ret"]) for x in plus if x["place_ret"] is not None]
    if "ワイド" in s["have"]:
        wide = lambda a, b: s["pays"].get(("ワイド", combination_key([a["num"], b["num"]], "ワイド")), 0) / 100.0  # noqa: E731
        if len(legs) == 2:
            out["c"] = [(1.0, wide(legs[0], legs[1]))]
        out["d"] = [(1.0, wide(x, leg)) for x in plus if x["pop"] > MAX_POP for leg in legs]
    return out


# ---- 読む -----------------------------------------------------------------------------------
def jockey_map(rids: set[str]) -> dict[tuple[str, int], tuple[str, str]]:
    """{(race_id, 馬番): (場コード, jockey_id)}。窓のレースだけ読む。"""
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba_nar.db').as_posix()}?mode=ro", uri=True)
    try:
        return {(rid, int(num)): (str(tc), jid) for rid, num, jid, tc in conn.execute(
            "SELECT e.race_id, e.horse_number, e.jockey_id, r.track_code FROM entries e JOIN races r USING (race_id) "
            "WHERE r.date BETWEEN ? AND ?", p116.NAR_PERIOD) if rid in rids and num is not None}
    finally:
        conn.close()


def load() -> tuple[dict, dict, dict]:
    ids = p142.window_ids("2023-10-01", p86.PERIOD[1])
    nar = p116.load_nar(with_model=False)
    p142.check_in_window((s["rid"] for s in nar["races"]), ids)
    for k, v in nar["loaded"].items():
        if v is not None and v > p116.NAR_PERIOD[1]:
            raise SystemExit(f"地方の読み込みの上限を超えた: {k} = {v}")
    rd = p143.nar_run_dates()
    if max((d for v in rd.values() for d in v), default="") > p86.PERIOD[1]:
        raise SystemExit("走歴が期間の外")
    p143.add_flags_nar(nar, rd)
    cells = json.loads(RUN189.read_text(encoding="utf-8"))["cells"]
    signs = select_jockeys(cells)
    jm = jockey_map({s["rid"] for s in nar["races"]})
    return nar, signs, jm


def half_of(d: str) -> str:
    return "second" if d >= SPLIT else "first"


# ---- 集計 -----------------------------------------------------------------------------------
def tally(nar: dict, signs: dict, jm: dict) -> dict:
    """開催日ごとの合計。q1[半][群] = {top3, exp3, n, place_num, place_den}、q2[半][レースの群][量] = {num, den, races}。"""
    jsign_of = lambda rid, num: signs.get(jm.get((rid, num), ("", None)))  # noqa: E731
    q1 = {h: {g: {k: defaultdict(float) for k in ("top3", "exp3", "n", "place_num", "place_den")} for g in GROUPS} for h in HALVES}
    q2 = {h: {c: {k: {"num": defaultdict(float), "den": defaultdict(float), "races": 0} for k in "abcd"} for c in RACE_CLASSES} for h in HALVES}
    for s in nar["races"]:
        h, d = half_of(s["date"]), s["date"]
        for x in s["runners"]:
            if x["pop"] > MAX_POP:
                continue
            g = group_of(p143.r_new(x["R_sum"], x.get("add")), jsign_of(s["rid"], x["num"]))
            c = q1[h][g]
            c["top3"][d] += x["top3"]; c["exp3"][d] += x["exp3"]; c["n"][d] += 1
            if x["place_ret"] is not None:
                c["place_num"][d] += x["place_ret"]; c["place_den"][d] += 1
        rq = race_quantities(s, jsign_of)
        if rq is None:
            continue
        for cls in ("fav_" + rq["class"], "all"):
            if cls not in q2[h]:
                continue
            for k in "abcd":
                if rq[k]:
                    q2[h][cls][k]["races"] += 1
                    for stake, ret in rq[k]:
                        q2[h][cls][k]["num"][d] += ret; q2[h][cls][k]["den"][d] += stake
    return {"q1": q1, "q2": q2}


def counts(t: dict) -> dict:
    return {"q1": {h: {g: int(sum(c["n"].values())) for g, c in t["q1"][h].items()} for h in HALVES},
            "q2": {h: {cls: {k: {"races": v["races"], "bets": int(sum(v["den"].values()))} for k, v in t["q2"][h][cls].items()}
                       for cls in RACE_CLASSES} for h in HALVES}}


def analyze(t: dict) -> dict:
    rng = np.random.default_rng(SEED)
    out: dict = {"q1": {}, "q2": {}}
    for h in HALVES:
        out["q1"][h] = {}
        for g in GROUPS:
            c = t["q1"][h][g]
            n = sum(c["n"].values())
            ex_num = {d: c["top3"][d] - c["exp3"][d] for d in c["n"]}
            out["q1"][h][g] = {"n": int(n), "top3": float(sum(c["top3"].values()) / n) if n else None,
                               "exp3": float(sum(c["exp3"].values()) / n) if n else None,
                               "excess": p116.boot_ratio(ex_num, dict(c["n"]), rng, N_BOOT),
                               "place_roi": p116.boot_ratio(dict(c["place_num"]), dict(c["place_den"]), rng, N_BOOT)}
        a, b = t["q1"][h]["both"], t["q1"][h]["fade_only"]
        out["q1"][h]["excess_diff_both_minus_fade_only"] = p116.boot_diff(
            {d: a["top3"][d] - a["exp3"][d] for d in a["n"]}, dict(a["n"]), {d: b["top3"][d] - b["exp3"][d] for d in b["n"]}, dict(b["n"]), rng, N_BOOT)
        out["q2"][h] = {cls: {k: {"races": v["races"], "bets": int(sum(v["den"].values())),
                                  "roi": p116.boot_ratio(dict(v["num"]), dict(v["den"]), rng, N_BOOT)}
                              for k, v in t["q2"][h][cls].items()} for cls in RACE_CLASSES}
    return out


def run(counts_only: bool) -> dict:
    LOG.mkdir(parents=True, exist_ok=True)
    if not counts_only and OUT.exists():
        raise SystemExit("run.json がある(1 回だけ)")
    t0 = time.time()
    nar, signs, jm = load()
    t = tally(nar, signs, jm)
    base = {"commit": ml.git_head(), "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "period": p116.NAR_PERIOD, "split": SPLIT, "loaded": nar["loaded"], "input_hash": nar["hash"],
            "jockeys": {"plus": sum(1 for v in signs.values() if v > 0), "minus": sum(1 for v in signs.values() if v < 0),
                        "source": str(RUN189.relative_to(ROOT)), "source_sha256": hashlib.sha256(RUN189.read_bytes()).hexdigest()},
            "counts": counts(t)}
    if counts_only:
        base["seconds"] = round(time.time() - t0, 1)
        COUNTS.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
        return base
    base.update(analyze(t))
    base["note"] = ("記述(α なし、判定なし)。q1 は 1〜3 番人気の馬の群(both = 消し候補 R≥2 かつ − 騎手)、excess = 3着内 − 市場の見込み(exp3)、"
                    "roi は払戻 ÷ 掛け金(開催日のブロックの 95%)。q2 は 1 番人気の群ごとのレースで a 2・3 番人気の複勝、b + 騎手の馬の複勝、"
                    "c ワイド 2-3、d + 騎手の馬(4 番人気以下)× 2・3 番人気のワイド。騎手の札は前半 2023-10〜2025-02 だけで選んだ。主は second")
    base["seconds"] = round(time.time() - t0, 1)
    OUT.write_text(json.dumps(base, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return base


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["counts", "run"])
    a = ap.parse_args()
    res = run(a.cmd == "counts")
    print(json.dumps({k: res[k] for k in ("jockeys", "counts", "seconds") if k in res}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
