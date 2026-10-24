"""phase101 障害から平地に戻った馬は人気より走るか(reports/phase101_jump_return_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし)。H075(中央): 直近 2 走のどちらかが障害で今回が平地の馬の 3着内 − 期待(人気順 × 頭数の帯)。
- 使い方: python scripts/phase101_jump_return.py --counts / --run(1 回だけ、reports/phase101_logs/explore.json)
"""
from __future__ import annotations

import json
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import db_window  # noqa: E402
import market_lore_check as ml  # noqa: E402

OUT = ROOT / "reports" / "phase101_logs" / "explore.json"
LOAD = ("2020-01-01", "2024-12-31")
PERIOD = ("2021-01-01", "2024-12-31")
N_BOOT = 10_000
SEED = 101
LONG_REST = 180


# ---- 判定(テストあり。結果の列は使わない) --------------------------------------------------
def is_jump(surface) -> bool:
    return surface is None


def head_band(n: int) -> str:
    return "<=10" if n <= 10 else ("11-14" if n <= 14 else "15+")


def pop_key(pop: int, heads: int, cls_band: str) -> tuple[int, str, str]:
    return min(int(pop), 18), head_band(heads), cls_band


def last2(hist: list[tuple[str, bool]], date: str) -> list[tuple[str, bool]]:
    """(日付, 障害か) の時系列から、date より前の最後の 2 走(新しい順)。"""
    prior = [h for h in hist if h[0] < date]
    return prior[-2:][::-1]


def classify(hist: list[tuple[str, bool]], date: str) -> str | None:
    """'J1' = 前走が障害 / 'J2' = 前走は平地で 2 走前が障害 / None = 当てはまらない /
    'U' = 判定できない(レビュー 1: 2020 以降の出走が 2 走未満で、前走が障害でない。対象からも期待からも外す)。"""
    l2 = last2(hist, date)
    if l2 and l2[0][1]:
        return "J1"
    if len(l2) < 2:
        return "U"
    return "J2" if l2[1][1] else None


def class_band(race_name: str | None, conditions: str | None) -> str:
    """レビュー 2: クラスの帯(新馬・未勝利 / 1勝 / 2勝 / 3勝 / OP)。"""
    s = unicodedata.normalize("NFKC", (race_name or "") + " " + (conditions or ""))
    for key, band in (("新馬", "未勝利"), ("未勝利", "未勝利"), ("1勝", "1勝"), ("2勝", "2勝"), ("3勝", "3勝")):
        if key in s:
            return band
    return "OP"


def _days(a: str, b: str) -> int:
    import datetime as dt
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def long_rest(hist: list[tuple[str, bool]], date: str) -> bool:
    """参考の比べ: 障害帰りでなく、直近 2 走のどちらかが平地の長休み明け(その走の前走から 180 日以上)。"""
    prior = [h for h in hist if h[0] < date]
    if classify(hist, date) is not None:
        return False
    for i in (len(prior) - 1, len(prior) - 2):
        if i >= 1 and _days(prior[i - 1][0], prior[i][0]) >= LONG_REST:
            return True
    return len(prior) >= 1 and _days(prior[-1][0], date) >= LONG_REST


def expect_table(rows: list[dict]) -> dict:
    """当てはまらない行(判定できない U は除く)での (人気, 頭数の帯, クラスの帯) → (3着内率, 勝率, 件数)。"""
    acc = defaultdict(lambda: [0, 0, 0])
    for r in rows:
        if r["cls"] is None:
            a = acc[r["pk"]]
            a[0] += r["top3"]
            a[1] += r["win"]
            a[2] += 1
    return {k: (v[0] / v[2], v[1] / v[2], v[2]) for k, v in acc.items()}


# ---- 作る ---------------------------------------------------------------------------------
def load_rows() -> tuple[list[dict], dict]:
    conn = db_window.load_window(*LOAD)
    q = """SELECT r.race_id, r.date, r.surface, r.race_name, r.conditions, r.head_count,
                  e.horse_id, e.finish_position, e.popularity, e.win_odds
           FROM entries e JOIN races r USING(race_id) WHERE e.horse_id IS NOT NULL ORDER BY r.date, r.race_id"""
    data = conn.execute(q).fetchall()
    meta = {"max_date": max(d[1] for d in data),
            "jump_races": len({d[0] for d in data if is_jump(d[2])}),
            "jump_races_named": len({d[0] for d in data if is_jump(d[2]) and "障害" in ((d[3] or "") + (d[4] or ""))}),
            "named_but_flat": len({d[0] for d in data if not is_jump(d[2]) and "障害" in ((d[3] or "") + (d[4] or ""))})}
    heads = Counter(d[0] for d in data if d[7] is not None)
    hist: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    jstats: dict[str, list[tuple[str, bool]]] = defaultdict(list)  # 障害の (日付, 勝ったか)
    for d in data:
        hist[d[6]].append((d[1], is_jump(d[2])))
        if is_jump(d[2]):
            jstats[d[6]].append((d[1], d[7] == 1))
    rows = []
    for rid, date, surf, _nm, _cd, _hc, hid, fin, pop, odds in data:
        if not (PERIOD[0] <= date <= PERIOD[1]) or is_jump(surf) or fin is None or pop is None:
            continue
        h = hist[hid]
        cls = classify(h, date)
        js = [j for j in jstats[hid] if j[0] < date]
        rows.append({"race_id": rid, "date": date, "year": date[:4], "horse_id": hid, "surface": surf,
                     "pop": int(pop), "pk": pop_key(pop, heads[rid], class_band(_nm, _cd)), "top3": int(1 <= fin <= 3), "win": int(fin == 1),
                     "odds": odds, "cls": cls, "long_rest": long_rest(h, date),
                     "n_jump": len(js), "jump_win": any(w for _d, w in js),
                     "gap_from_jump": _days(js[-1][0], date) if js else None})
    return rows, meta


def boot_mean(vals: np.ndarray, groups: np.ndarray, rng) -> tuple[float, float, float]:
    ug, inv = np.unique(groups, return_inverse=True)
    s = np.bincount(inv, weights=vals)
    n = np.bincount(inv)
    idx = rng.integers(0, len(ug), size=(N_BOOT, len(ug)))
    bs = s[idx].sum(1) / n[idx].sum(1)
    return float(vals.mean()), float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))


def summarize(sel: list[dict], tab: dict, rng) -> dict | None:
    if not sel:
        return None
    g = np.array([r["horse_id"] for r in sel])
    t3 = np.array([r["top3"] - tab[r["pk"]][0] for r in sel], float)
    w = np.array([r["win"] - tab[r["pk"]][1] for r in sel], float)
    ret = np.array([(r["odds"] or 0) * r["win"] for r in sel], float)
    m3, l3, u3 = boot_mean(t3, g, rng)
    mw, lw, uw = boot_mean(w, g, rng)
    return {"n": len(sel), "horses": len(set(g)),
            "top3_actual": float(np.mean([r["top3"] for r in sel])), "top3_expected": float(np.mean([tab[r["pk"]][0] for r in sel])),
            "top3_diff": m3, "top3_ci": [l3, u3],
            "win_actual": float(np.mean([r["win"] for r in sel])), "win_diff": mw, "win_ci": [lw, uw],
            "tansho_return_ref": float(ret.mean())}


def subsets(rows: list[dict]) -> dict:
    j = [r for r in rows if r["cls"] in ("J1", "J2")]
    out = {"main": j, "J1": [r for r in j if r["cls"] == "J1"], "J2": [r for r in j if r["cls"] == "J2"],
           "ref_long_rest": [r for r in rows if r["long_rest"] and r["cls"] is None], "undeterminable": [r for r in rows if r["cls"] == "U"]}
    for y in sorted({r["year"] for r in rows}):
        out[f"year_{y}"] = [r for r in j if r["year"] == y]
    for nm, lo, hi in (("pop1-3", 1, 3), ("pop4-6", 4, 6), ("pop7+", 7, 99)):
        out[nm] = [r for r in j if lo <= r["pop"] <= hi]
    for b in ("未勝利", "1勝", "2勝", "3勝", "OP"):
        out[f"class_{b}"] = [r for r in j if r["pk"][2] == b]
    for s in ("芝", "ダート"):
        out[f"surface_{s}"] = [r for r in j if r["surface"] == s]
    for nm, lo, hi in (("njump1", 1, 1), ("njump2-4", 2, 4), ("njump5+", 5, 999)):
        out[nm] = [r for r in j if lo <= r["n_jump"] <= hi]
    out["jump_winner"] = [r for r in j if r["jump_win"]]
    out["jump_nonwinner"] = [r for r in j if not r["jump_win"]]
    out["gap<=56"] = [r for r in j if r["gap_from_jump"] is not None and r["gap_from_jump"] <= 56]
    out["gap>56"] = [r for r in j if r["gap_from_jump"] is not None and r["gap_from_jump"] > 56]
    return out


def run(counts_only: bool = False) -> dict:
    if not counts_only and OUT.exists():
        raise SystemExit("explore.json がある(1 回だけ)")
    t0 = time.time()
    rows, meta = load_rows()
    if meta["max_date"] > LOAD[1]:
        raise SystemExit(f"期間の外を読んだ: {meta}")
    subs = subsets(rows)
    cnt = {k: {"n": len(v), "horses": len({r["horse_id"] for r in v})} for k, v in subs.items()}
    if counts_only:
        return {"meta": meta, "rows": len(rows), "counts": cnt}
    tab = expect_table(rows)
    rng = np.random.default_rng(SEED)
    res = {k: summarize(v, tab, rng) for k, v in subs.items() if k != "undeterminable"}
    out = {"commit": ml.git_head(), "period": PERIOD, "load": LOAD, "meta": meta, "rows": len(rows), "counts": cnt,
           "results": res, "map": {"H075": "main"}, "note": "探索(α なし)。単位は割合(0.01 = 1pt)。回収率は確定オッズの参考"}
    out["elapsed_sec"] = round(time.time() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False))
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
