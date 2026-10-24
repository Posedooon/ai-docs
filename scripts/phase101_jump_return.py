"""phase101 障害から平地に戻った馬は人気より走るか(reports/phase101_jump_return_design.md)。読み取りのみ・ネットワークなし。

- 探索(α なし)。H075(中央): 直近 2 走のどちらかが障害で今回が平地の馬の 3着内 − 期待(人気順 × 頭数の帯)。
- 使い方: python scripts/phase101_jump_return.py --counts / --run(1 回だけ、reports/phase101_logs/explore.json)
- v2(設計 8 章): 頭数 = 出走頭数(着順あり または オッズあり)。--heads-check(件数だけ、heads_check.json)/
  --run-v2(段 1 で再集計になったときだけ、explore_v2.json)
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
OUT_V2 = ROOT / "reports" / "phase101_logs" / "explore_v2.json"
OUT_HC = ROOT / "reports" / "phase101_logs" / "heads_check.json"
B_MAX = 0.001  # 設計 8 章: 期待の変化の上限 B ≤ 0.1pt なら v1 を確定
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


def starters(entries) -> Counter:
    """設計 8 章: 出走頭数 = (race_id, 着順, 単勝オッズ) のうち 着順あり または オッズあり の行の数。
    取消・除外(両方なし)は数えない。horse_id は問わない。"""
    return Counter(rid for rid, fin, odds in entries if fin is not None or odds is not None)


def finishers(entries) -> Counter:
    """v1 の頭数: horse_id のある行(呼び出し側で絞る)のうち着順のある行の数。"""
    return Counter(rid for rid, fin, _odds in entries if fin is not None)


def cell_bounds(pairs: list[tuple]) -> dict:
    """(v1 のキー, v2 のキー) の列(期待の母集団)から、v2 のセルごとの |Δ率| の上限 (入る + 出る) / v2 の件数。"""
    n2, mv = Counter(), Counter()
    for k1, k2 in pairs:
        n2[k2] += 1
        if k1 != k2:
            mv[k1] += 1
            mv[k2] += 1
    return {k: mv[k] / n for k, n in n2.items()}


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
def load_rows(heads_def: str = "v1", with_dnf: bool = False) -> tuple[list[dict], dict]:
    """heads_def: 'v1' = 着順のある馬の数 / 'v2' = 出走頭数(設計 8 章)。行には両方の頭数とキー(pk1・pk2)を付ける。
    with_dnf: 着順なし・オッズありの平地の走(中止・失格)も dnf=True の行として返す(段 1 の件数だけ。期待・主には入れない)。"""
    conn = db_window.load_window(*LOAD)
    q = """SELECT r.race_id, r.date, r.surface, r.race_name, r.conditions, r.head_count,
                  e.horse_id, e.finish_position, e.popularity, e.win_odds
           FROM entries e JOIN races r USING(race_id) WHERE e.horse_id IS NOT NULL ORDER BY r.date, r.race_id"""
    data = conn.execute(q).fetchall()
    meta_describe = db_window.describe(conn, *LOAD)
    all_e =conn.execute("SELECT race_id, finish_position, win_odds FROM entries").fetchall()
    meta = {"max_date": max(d[1] for d in data),
            "jump_races": len({d[0] for d in data if is_jump(d[2])}),
            "jump_races_named": len({d[0] for d in data if is_jump(d[2]) and "障害" in ((d[3] or "") + (d[4] or ""))}),
            "named_but_flat": len({d[0] for d in data if not is_jump(d[2]) and "障害" in ((d[3] or "") + (d[4] or ""))})}
    h1 = finishers([(d[0], d[7], d[9]) for d in data])
    h2 = starters(all_e)
    heads = h2 if heads_def == "v2" else h1
    meta["heads_def"] = heads_def
    meta["_describe"] = meta_describe
    meta["_h1"], meta["_h2"] = h1, h2
    meta["_race"] = {d[0]: (d[1], d[2], d[5]) for d in data}
    meta["_no_odds"] = {e[0] for e in all_e} - {e[0] for e in all_e if e[2] is not None}
    hist: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    jstats: dict[str, list[tuple[str, bool]]] = defaultdict(list)  # 障害の (日付, 勝ったか)
    for d in data:
        hist[d[6]].append((d[1], is_jump(d[2])))
        if is_jump(d[2]):
            jstats[d[6]].append((d[1], d[7] == 1))
    rows = []
    for rid, date, surf, _nm, _cd, _hc, hid, fin, pop, odds in data:
        if not (PERIOD[0] <= date <= PERIOD[1]) or is_jump(surf) or pop is None:
            continue
        dnf = fin is None
        if dnf and not (with_dnf and odds is not None):
            continue
        h = hist[hid]
        cls = classify(h, date)
        if dnf:
            rows.append({"race_id": rid, "date": date, "year": date[:4], "horse_id": hid, "cls": cls, "dnf": True})
            continue
        js = [j for j in jstats[hid] if j[0] < date]
        cb = class_band(_nm, _cd)
        rows.append({"race_id": rid, "date": date, "year": date[:4], "horse_id": hid, "surface": surf, "dnf": False,
                     "pk1": pop_key(pop, h1[rid], cb), "pk2": pop_key(pop, h2[rid], cb),
                     "pop": int(pop), "pk": pop_key(pop, heads[rid], cb), "top3": int(1 <= fin <= 3), "win": int(fin == 1),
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
            "win_actual": float(np.mean([r["win"] for r in sel])), "win_expected": float(np.mean([tab[r["pk"]][1] for r in sel])),
            "win_diff": mw, "win_ci": [lw, uw],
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


def heads_check(rows: list[dict], meta: dict) -> dict:
    """設計 8 章 段 1: 件数だけ(3着内・勝ち・オッズの値は出さない)。"""
    h1, h2, race, no_odds = meta["_h1"], meta["_h2"], meta["_race"], meta["_no_odds"]
    flat = {rid: v for rid, v in race.items() if PERIOD[0] <= v[0] <= PERIOD[1] and not is_jump(v[1])}
    by_year = defaultdict(lambda: Counter())
    for rid, (date, _s, hc) in flat.items():
        y = by_year[date[:4]]
        y["races"] += 1
        y["heads_differ"] += h1[rid] != h2[rid]
        y["band_changed"] += head_band(h1[rid]) != head_band(h2[rid])
        y["head_count_ne_starters"] += hc is not None and hc != h2[rid]
        y["head_count_null"] += hc is None
        y["no_odds_races"] += rid in no_odds
    fin = [r for r in rows if not r["dnf"]]
    exp_side = [r for r in fin if r["cls"] is None]
    main = [r for r in fin if r["cls"] in ("J1", "J2")]
    changed = lambda r: r["pk1"] != r["pk2"] or r["race_id"] in no_odds  # noqa: E731
    bounds = cell_bounds([(r["pk1"], r["pk2"]) for r in exp_side])

    def b_of(sel: list[dict]) -> dict:
        bs = [float("inf") if changed(r) else bounds.get(r["pk2"], float("inf")) for r in sel]
        return {"n": len(sel), "changed": sum(changed(r) for r in sel), "B": float(np.mean(bs)) if bs else None}

    keep_pk = [r["pk"] for r in main]
    for r in main:  # 層の分け方(subsets)は pk を使うので、ここだけ v2 のキーで数える
        r["pk"] = r["pk2"]
    layers = {k: b_of(v) for k, v in subsets(fin).items() if k not in ("undeterminable", "ref_long_rest")}
    for r, k in zip(main, keep_pk):
        r["pk"] = k
    dnf_rate = {}
    for nm, keep in (("main", ("J1", "J2")), ("expected_side", (None,))):
        d = sum(1 for r in rows if r["dnf"] and r["cls"] in keep)
        n = sum(1 for r in rows if r["cls"] in keep)
        dnf_rate[nm] = {"dnf": d, "all": n, "rate": d / n if n else None}
    dnf_year = Counter(r["year"] for r in rows if r["dnf"])
    m = b_of(main)
    decision = "B" if m["changed"] == 0 and m["B"] <= B_MAX else "C"
    return {"by_year": {y: dict(c) for y, c in sorted(by_year.items())},
            "expected_side": {"n": len(exp_side), "changed": sum(changed(r) for r in exp_side)},
            "main": m, "layers": layers, "dnf_rate": dnf_rate, "dnf_by_year": dict(sorted(dnf_year.items())),
            "B_MAX": B_MAX, "decision": decision}


def _plain(x):
    """JSON に書いて読み戻した形(保存済みの JSON と比べるため)。"""
    return json.loads(json.dumps(x, ensure_ascii=False, default=float))


def v2_guard(hc_now: dict, hc_saved: dict, rows_n: int, cnt: dict, v1: dict) -> None:
    """段 2 の守り(2026-10-24 のユーザーのレビュー): 段 1 の判定が C、段 1 の件数を計算し直して保存と完全一致、
    対象の行数と各層の件数・頭数が v1 の explore.json と完全一致。どれかが違えば止まる(何も書かない)。"""
    if hc_saved.get("decision") != "C":
        raise SystemExit("段 1 の判定が C のときだけ(設計 8 章)")
    if _plain(hc_now) != hc_saved:
        raise SystemExit("段 1 の件数が保存(heads_check.json)と違う(入力か定義が変わった)")
    if rows_n != v1["rows"] or _plain(cnt) != v1["counts"]:
        raise SystemExit("対象の行・層の件数が v1(explore.json)と違う")


def run(counts_only: bool = False, version: str = "v1", check: bool = False) -> dict:
    out_path = OUT_HC if check else (OUT_V2 if version == "v2" else OUT)
    if not counts_only and out_path.exists():
        raise SystemExit(f"{out_path.name} がある(1 回だけ)")
    t0 = time.time()
    v2_run = version == "v2" and not counts_only
    rows, meta = load_rows("v2" if version == "v2" else "v1", with_dnf=check or v2_run)
    if meta["max_date"] > LOAD[1]:
        raise SystemExit(f"期間の外を読んだ: {meta['max_date']}")
    guard = None
    if v2_run:
        hc_now = heads_check(rows, meta)
        rows = [r for r in rows if not r["dnf"]]
        guard = (hc_now, meta["_describe"])
    if check:
        out = {"commit": ml.git_head(), "period": PERIOD, "load": LOAD, "max_date": meta["max_date"],
               "check": heads_check(rows, meta),
               "note": "設計 8 章 段 1。件数だけ(3着内・勝ち・オッズの値は出さない)。B の単位は割合(0.001 = 0.1pt)"}
        out["elapsed_sec"] = round(time.time() - t0, 1)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
        return out
    meta = {k: v for k, v in meta.items() if not k.startswith("_")}
    subs = subsets(rows)
    cnt = {k: {"n": len(v), "horses": len({r["horse_id"] for r in v})} for k, v in subs.items()}
    if counts_only:
        return {"meta": meta, "rows": len(rows), "counts": cnt}
    if guard:
        v2_guard(guard[0], json.loads(OUT_HC.read_text(encoding="utf-8"))["check"], len(rows), cnt,
                 json.loads(OUT.read_text(encoding="utf-8")))
    tab = expect_table(rows)
    rng = np.random.default_rng(SEED)
    res = {k: summarize(v, tab, rng) for k, v in subs.items() if k != "undeterminable"}
    out = {"commit": ml.git_head(), "period": PERIOD, "load": LOAD, "meta": meta, "rows": len(rows), "counts": cnt,
           "results": res, "map": {"H075": "main"}, "note": "探索(α なし)。単位は割合(0.01 = 1pt)。回収率は確定オッズの参考"}
    if guard:
        out["input"] = guard[1]
        out["guard"] = "段 1 の件数が heads_check.json と一致・対象の行と層の件数が explore.json と一致(実行の前に確認)"
    out["elapsed_sec"] = round(time.time() - t0, 1)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(run(counts_only=True), ensure_ascii=False))
    elif "--heads-check" in sys.argv:
        print(json.dumps(run(check=True)["check"]["main"], ensure_ascii=False), "ok", OUT_HC)
    elif "--run-v2" in sys.argv:
        if not (OUT_HC.exists() and OUT.exists()):
            raise SystemExit("heads_check.json と explore.json が要る(設計 8 章)")
        run(version="v2")
        import hashlib
        print("ok", OUT_V2, "sha256", hashlib.sha256(OUT_V2.read_bytes()).hexdigest())
    elif "--run" in sys.argv:
        run()
        print("ok", OUT)
    else:
        print(__doc__)
