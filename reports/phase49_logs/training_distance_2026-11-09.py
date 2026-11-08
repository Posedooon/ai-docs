"""調教の速さ・本数・種類 × 芝ダ × 距離と成績(記述)。読むだけ。

2026-11-09 のユーザーの問い「タイム×距離では見ていない。短距離ならラスト1Fが速いほど来やすい、長距離ならタイムが出なくても
負荷に耐えられる調教を積んだ方が成績が良い、など」、案への答え「芝ダートで分けてみましょう。それ以外はもらった条件のまま」。
数え方は回す前に固定(結果を見て足さない):

- 窓: 中央 2020-01-01〜2024-12-31 の芝・ダート(keiba_jv.db、15.3 A6 の使用済みの開発の窓。2025 以降は読まない)。
  馬は slope_fast_2026-11-09*.py と同じ(取消・競走除外を外し、中止・失格は外れ)。
- 距離の帯: 芝 〜1400・1500〜1800・1900〜2200・2300〜、ダート 〜1400・1500〜1800・1900〜。
- 速さ(直前の週 D−7〜D−1 の一番速い 1 本。keiba_training.db): 坂路のラスト1F・坂路の 4F・ウッドのラスト1F。
  1 本ごとに、その日の同じトレセン(ウッドは同じコース・周りも)の時計の取れた全頭の中での順位の割合(0 に近いほど速い。
  同じ時計は平均の順位、10 頭未満の組は使わない)を付け、週の中の最小を馬の値にする。値で出走馬を 3 等分(速い・中・遅い。
  境は窓のその物差しのある全出走馬の値の 1/3・2/3 の点で、成績を見ずに決まる)。ウッドは 2022-01-01 以降のレースだけ。
- 負荷: 14 日 D−14〜D−1 の時計の取れた本数(坂路・ウッドとも 4F のある 1 本)。0 本は「記録なし」で別に並べ、1 本以上を
  3 段(少ない・中・多い。境は 1 本以上の出走馬の本数の 1/3・2/3 の点 q1・q2 で、少ない = q1 以下・多い = q2 以上)。
  対象は 2022-01-01〜2024-12-31 のレースで、14 日が美浦の坂路の記録なし(2023-05-29〜09-27)にかかる 2023-05-30〜10-11 を除く。
- 速さ × 負荷: 坂路のラスト1F と坂路の 4F それぞれで、速い・遅い × 多い・少ない の 4 マス(負荷と同じ対象、速さの境は上と同じ)。
- 種類: 14 日の形 坂路だけ・ウッドだけ・両方(1 本以上の馬、負荷と同じ対象)。
- 量: 頭数・勝率・複勝率・人気(確定)から見た見込みとの差(見込み = 同じ芝ダ・距離の帯の中の人気の順位ごとの全馬の 3着内率)・
  単複の回収率(確定の払戻、1 点 100 円)。区間は開催日のまとまりのブートストラップ 2,000 回の 95%(全部の群で同じ引き直し)。
- 比べ(見込みとの差と複勝の回収率の差、その区間):
  帯ごとに 速い − 遅い(速さ 3 つ)、多い − 少ない(負荷)、遅い×多い − 速い×少ない(4 マス 2 つ)、
  ウッドだけ − 坂路だけ・両方 − 坂路だけ(種類)。
  距離で効き方が違うか: 芝は 〜1400 の差 − 2300〜 の差、ダートは 〜1400 の差 − 1900〜 の差。
  前半・後半の点推定(坂路の速さ 2020〜22 / 2023〜24、ウッド・負荷・4 マス・種類 2022〜23 / 2024)。

  .venv\\Scripts\\python.exe reports\\phase49_logs\\training_distance_2026-11-09.py <要約の書き出し先>
"""
from __future__ import annotations

import json
import sqlite3
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
JV = ROOT / "keiba_jv.db"
TR = ROOT / "keiba_training.db"
OUT = Path(__file__).with_suffix(".json")
FROM, TO = "2020-01-01", "2024-12-31"
WOOD_FROM = "2022-01-01"
LOAD_GAP = ("2023-05-30", "2023-10-11")
N_BOOT, SEED = 2000, 20261111
MIN_GROUP = 10
BANDS = {"芝": (("〜1400", 0, 1400), ("1500〜1800", 1401, 1800), ("1900〜2200", 1801, 2200), ("2300〜", 2201, 9999)),
         "ダート": (("〜1400", 0, 1400), ("1500〜1800", 1401, 1800), ("1900〜", 1801, 9999))}
SHORT_LONG = {"芝": ("〜1400", "2300〜"), "ダート": ("〜1400", "1900〜")}
HALVES = {"slope": (("2020〜22", "2020-01-01", "2022-12-31"), ("2023〜24", "2023-01-01", "2024-12-31")),
          "wood": (("2022〜23", "2022-01-01", "2023-12-31"), ("2024", "2024-01-01", "2024-12-31"))}
SPEEDS = (("l1", "坂路のラスト1F", "slope"), ("f4", "坂路の4F", "slope"), ("wl1", "ウッドのラスト1F", "wood"))
OUT_LABELS = {"取消", "出走取消", "競走除外", "発走除外"}
LOSS_LABELS = {"中止", "失格"}


def ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def band_of(surf: str, dist: int) -> str | None:
    for nm, lo, hi in BANDS[surf]:
        if lo <= dist <= hi:
            return nm
    return None


def load_runners() -> list[dict]:
    c = ro(JV)
    pay = {}
    for rid, bt, comb, yen in c.execute(
            """select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r using(race_id)
               where r.date between ? and ? and r.surface in ('芝','ダート') and p.bet_type in ('単勝','複勝')""", (FROM, TO)):
        pay[(rid, bt, int(comb))] = int(yen or 0)
    rows = []
    for rid, d, surf, dist, num, hid, fin, pop, ab in c.execute(
            """select e.race_id, r.date, r.surface, r.distance_m, e.horse_number, e.horse_id, e.finish_position, e.popularity, j.abnormal
               from entries e join races r using(race_id)
               left join entries_jv j on j.race_id = e.race_id and j.horse_number = e.horse_number
               where r.date between ? and ? and r.surface in ('芝','ダート')""", (FROM, TO)):
        ab = (ab or "").strip()
        if ab in OUT_LABELS or (fin is None and ab not in LOSS_LABELS):
            continue
        f = int(fin) if fin is not None else 99
        rows.append({"race_id": rid, "date": d, "surf": surf, "band": band_of(surf, int(dist)), "num": int(num), "horse_id": hid,
                     "fin": f, "pop": int(pop) if pop is not None else None,
                     "win_pay": pay.get((rid, "単勝", int(num)), 0) if f == 1 else 0,
                     "place_pay": pay.get((rid, "複勝", int(num)), 0)})
    c.close()
    return rows


def pct_ranks(vals: list[float]) -> list[float]:
    """順位の割合 (平均の順位 − 0.5) / n。小さいほど速い。"""
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i])
    pr = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            pr[order[k]] = (avg - 0.5) / n
        i = j + 1
    return pr


def group_pr(grp: list[tuple], col: int) -> list[float | None]:
    idx = [i for i, g in enumerate(grp) if g[col] is not None]
    out: list[float | None] = [None] * len(grp)
    if len(idx) >= MIN_GROUP:
        for i, p in zip(idx, pct_ranks([grp[i][col] for i in idx])):
            out[i] = p
    return out


def load_training(kind: str) -> tuple[dict, Counter]:
    """馬ごとに ([日の通し番号], [(日の通し番号, ラスト1F の割合, 4F の割合, 4F があるか)])。"""
    c = ro(TR)
    if kind == "slope":
        d0 = (date.fromisoformat(FROM) - timedelta(days=15)).isoformat()
        q = "select date, horse_id, lap1, f4, center from training_slope where date between ? and ? order by date, center"
    else:
        d0 = (date.fromisoformat(WOOD_FROM) - timedelta(days=15)).isoformat()
        q = ("select date, horse_id, lap1, f4, center || '|' || coalesce(course,'') || '|' || coalesce(direction,'') "
             "from training_wood where date between ? and ? order by date, center, course, direction")
    by = defaultdict(list)
    stat = Counter()
    key, grp = None, []

    def flush() -> None:
        if not grp:
            return
        p1, p4 = group_pr(grp, 2), group_pr(grp, 3)
        for g, a, b in zip(grp, p1, p4):
            by[g[1]].append((g[0], a, b, g[3] is not None))
            stat["rows"] += 1
            stat["l1_pr"] += a is not None
            stat["f4_pr"] += b is not None
            stat["f4_any"] += g[3] is not None

    for d, h, l1, f4, k in c.execute(q, (d0, TO)):
        if (d, k) != key:
            flush()
            key, grp = (d, k), []
        grp.append((date.fromisoformat(d).toordinal(), h, l1, f4))
    flush()
    c.close()
    out = {}
    for h, recs in by.items():
        recs.sort(key=lambda x: x[0])
        out[h] = ([x[0] for x in recs], recs)
    return out, stat


def attach(rows: list[dict], slope: dict, wood: dict) -> None:
    for r in rows:
        D = date.fromisoformat(r["date"]).toordinal()
        sk, sr = slope.get(r["horse_id"], ([], []))
        wk, wr = wood.get(r["horse_id"], ([], []))
        sw = sr[bisect_left(sk, D - 7):bisect_right(sk, D - 1)]
        l1 = [x[1] for x in sw if x[1] is not None]
        f4 = [x[2] for x in sw if x[2] is not None]
        r["l1"] = min(l1) if l1 else None
        r["f4"] = min(f4) if f4 else None
        r["wl1"] = None
        if r["date"] >= WOOD_FROM:
            ww = wr[bisect_left(wk, D - 7):bisect_right(wk, D - 1)]
            w1 = [x[1] for x in ww if x[1] is not None]
            r["wl1"] = min(w1) if w1 else None
        r["load_ok"] = WOOD_FROM <= r["date"] <= TO and not (LOAD_GAP[0] <= r["date"] <= LOAD_GAP[1])
        r["n14"] = r["kind"] = None
        if r["load_ok"]:
            ns = sum(x[3] for x in sr[bisect_left(sk, D - 14):bisect_right(sk, D - 1)])
            nw = sum(x[3] for x in wr[bisect_left(wk, D - 14):bisect_right(wk, D - 1)])
            r["n14"] = ns + nw
            r["kind"] = None if ns + nw == 0 else ("両方" if ns and nw else ("坂路だけ" if ns else "ウッドだけ"))


class Boot:
    def __init__(self, rows: list[dict]):
        cnt = defaultdict(lambda: [0, 0])
        for r in rows:
            if r["pop"] is not None:
                cnt[(r["surf"], r["band"], r["pop"])][0] += 1
                cnt[(r["surf"], r["band"], r["pop"])][1] += r["fin"] <= 3
        self.base = {k: t / n for k, (n, t) in cnt.items() if n}
        self.days = sorted({r["date"] for r in rows})
        self.idx = {d: i for i, d in enumerate(self.days)}
        k = len(self.days)
        rng = np.random.default_rng(SEED)
        self.C = rng.multinomial(k, np.full(k, 1.0 / k), size=N_BOOT).astype(float)
        self.n_cells = 0

    def exp(self, r: dict) -> float | None:
        return self.base.get((r["surf"], r["band"], r["pop"])) if r["pop"] is not None else None

    def point(self, rs: list[dict]) -> dict:
        n = len(rs)
        if n == 0:
            return {"n": 0}
        known = [(r, e) for r in rs if (e := self.exp(r)) is not None]
        d3 = sum((r["fin"] <= 3) - e for r, e in known)
        return {"n": n, "win": round(100 * sum(r["fin"] == 1 for r in rs) / n, 2),
                "top3": round(100 * sum(r["fin"] <= 3 for r in rs) / n, 2),
                "exp_diff": round(100 * d3 / len(known), 2) if known else None,
                "win_roi": round(sum(r["win_pay"] for r in rs) / n, 1), "place_roi": round(sum(r["place_pay"] for r in rs) / n, 1)}

    def cell(self, rs: list[dict]) -> tuple[dict, dict | None]:
        out = self.point(rs)
        if not out["n"]:
            return out, None
        self.n_cells += 1
        k = len(self.days)
        a = {x: np.zeros(k) for x in ("n", "n3", "d3", "wp", "pp")}
        for r in rs:
            i = self.idx[r["date"]]
            a["n"][i] += 1
            a["wp"][i] += r["win_pay"]
            a["pp"][i] += r["place_pay"]
            e = self.exp(r)
            if e is not None:
                a["n3"][i] += 1
                a["d3"][i] += (r["fin"] <= 3) - e
        C = self.C
        nn, n3 = C @ a["n"], C @ a["n3"]
        with np.errstate(divide="ignore", invalid="ignore"):
            rep = {"d": 100 * (C @ a["d3"]) / n3, "p": (C @ a["pp"]) / nn, "w": (C @ a["wp"]) / nn}
        out["ci"] = {"exp_diff": q95(rep["d"]), "place_roi": q95(rep["p"]), "win_roi": q95(rep["w"])}
        rep["pt"] = {"d": out["exp_diff"], "p": out["place_roi"], "w": out["win_roi"]}
        return out, rep


def q95(v: np.ndarray) -> list[float]:
    v = v[np.isfinite(v)]
    return [round(float(x), 1) for x in np.percentile(v, [2.5, 97.5])] if v.size else [None, None]


def contrast(reps: list[dict | None], signs: list[int]) -> dict | None:
    """sum(sign × 群) の点推定と区間(見込みとの差 d・複勝の回収率 p)。"""
    if any(r is None or r["pt"]["d"] is None for r in reps):
        return None
    out = {}
    for key in ("d", "p"):
        pt = sum(s * r["pt"][key] for r, s in zip(reps, signs))
        v = sum(s * r[key] for r, s in zip(reps, signs))
        ci = q95(v)
        out[key] = {"pt": round(pt, 2), "ci": ci, "off0": ci[0] is not None and (ci[0] > 0 or ci[1] < 0)}
    return out


def tert_cut(vals: list[float]) -> tuple[float, float]:
    q1, q2 = np.quantile(np.asarray(vals, dtype=float), [1 / 3, 2 / 3])
    return float(q1), float(q2)


def main(summary_path: str | None) -> None:
    rows = load_runners()
    slope, s_stat = load_training("slope")
    wood, w_stat = load_training("wood")
    attach(rows, slope, wood)
    bt = Boot(rows)
    txt = [f"runners={len(rows)} slope={dict(s_stat)} wood={dict(w_stat)}"]
    out: dict = {"window": [FROM, TO], "runners": len(rows), "slope_stat": dict(s_stat), "wood_stat": dict(w_stat),
                 "bands": {}, "cuts": {}, "cells": {}, "contrasts": {}, "dist_diff": {}, "halves": {}}
    for s in BANDS:
        for nm, _lo, _hi in BANDS[s]:
            out["bands"][f"{s} {nm}"] = sum(r["surf"] == s and r["band"] == nm for r in rows)

    # 段の付け方(成績を見ずに決まる)
    for m, _lab, _src in SPEEDS:
        out["cuts"][m] = tert_cut([r[m] for r in rows if r[m] is not None])
    load_rows = [r for r in rows if r["load_ok"]]
    q1, q2 = tert_cut([r["n14"] for r in load_rows if r["n14"] >= 1])
    out["cuts"]["n14"] = [q1, q2]
    out["n14_dist"] = sorted(Counter(min(r["n14"], 15) for r in load_rows).items())

    def speed_lv(r: dict, m: str) -> str | None:
        v = r[m]
        if v is None:
            return None
        a, b = out["cuts"][m]
        return "速い" if v <= a else ("遅い" if v > b else "中")

    def load_lv(r: dict) -> str | None:
        if not r["load_ok"]:
            return None
        n = r["n14"]
        return "記録なし" if n == 0 else ("少ない" if n <= q1 else ("多い" if n >= q2 else "中"))

    for r in rows:
        for m, _lab, _src in SPEEDS:
            r["lv_" + m] = speed_lv(r, m)
        r["lv_load"] = load_lv(r)

    groupings = []  # (名前, 段の関数, 段の並び, 前半後半の種類)
    for m, lab, src in SPEEDS:
        groupings.append((lab, (lambda m: lambda r: r["lv_" + m])(m), ("速い", "中", "遅い"), src))
    groupings.append(("本数", lambda r: r["lv_load"], ("記録なし", "少ない", "中", "多い"), "wood"))
    for m, lab in (("l1", "坂路のラスト1F"), ("f4", "坂路の4F")):
        def f(r, m=m):
            sp, ld = r["lv_" + m], r["lv_load"]
            if sp in ("速い", "遅い") and ld in ("多い", "少ない"):
                return f"{sp}×{ld}"
            return None
        groupings.append((f"{lab}×本数", f, ("速い×多い", "速い×少ない", "遅い×多い", "遅い×少ない"), "wood"))
    groupings.append(("種類", lambda r: r["kind"], ("坂路だけ", "ウッドだけ", "両方"), "wood"))
    CONTRASTS = {"坂路のラスト1F": [("速い − 遅い", ("速い", "遅い"))], "坂路の4F": [("速い − 遅い", ("速い", "遅い"))],
                 "ウッドのラスト1F": [("速い − 遅い", ("速い", "遅い"))], "本数": [("多い − 少ない", ("多い", "少ない"))],
                 "坂路のラスト1F×本数": [("遅い×多い − 速い×少ない", ("遅い×多い", "速い×少ない"))],
                 "坂路の4F×本数": [("遅い×多い − 速い×少ない", ("遅い×多い", "速い×少ない"))],
                 "種類": [("ウッドだけ − 坂路だけ", ("ウッドだけ", "坂路だけ")), ("両方 − 坂路だけ", ("両方", "坂路だけ"))]}

    reps: dict = {}
    n_con = n_off_d = n_off_p = 0
    for gname, fn, levels, src in groupings:
        out["cells"][gname] = {}
        for s in BANDS:
            for bn, _lo, _hi in BANDS[s]:
                sub = [r for r in rows if r["surf"] == s and r["band"] == bn]
                key = f"{s} {bn}"
                out["cells"][gname][key] = {}
                for lv in levels:
                    c, rep = bt.cell([r for r in sub if fn(r) == lv])
                    out["cells"][gname][key][lv] = c
                    reps[(gname, key, lv)] = rep
                    ci = c.get("ci", {})
                    txt.append(f"{gname} {key} {lv}: n={c['n']} 勝{c.get('win')} 複{c.get('top3')} 見込み差{c.get('exp_diff')}{ci.get('exp_diff', '')} "
                               f"単{c.get('win_roi')}{ci.get('win_roi', '')} 複回{c.get('place_roi')}{ci.get('place_roi', '')}")
        for cname, (a, b) in CONTRASTS[gname]:
            ck = f"{gname} {cname}"
            out["contrasts"][ck] = {}
            out["halves"][ck] = {}
            for s in BANDS:
                for bn, _lo, _hi in BANDS[s]:
                    key = f"{s} {bn}"
                    con = contrast([reps[(gname, key, a)], reps[(gname, key, b)]], [1, -1])
                    out["contrasts"][ck][key] = con
                    if con:
                        n_con += 1
                        n_off_d += con["d"]["off0"]
                        n_off_p += con["p"]["off0"]
                        txt.append(f"比べ {ck} {key}: 見込み差 {con['d']['pt']}{con['d']['ci']} 複回 {con['p']['pt']}{con['p']['ci']}")
                    hv = {}
                    for hn, h0, h1 in HALVES[src]:
                        sub = [r for r in rows if r["surf"] == s and r["band"] == bn and h0 <= r["date"] <= h1]
                        pa, pb = bt.point([r for r in sub if fn(r) == a]), bt.point([r for r in sub if fn(r) == b])
                        hv[hn] = (round(pa["exp_diff"] - pb["exp_diff"], 2)
                                  if pa.get("exp_diff") is not None and pb.get("exp_diff") is not None else None)
                    out["halves"][ck][key] = hv
                    txt.append(f"  前後半 {ck} {key}: {hv}")
                sh, lg = SHORT_LONG[s]
                dd = contrast([reps[(gname, f"{s} {sh}", a)], reps[(gname, f"{s} {sh}", b)],
                               reps[(gname, f"{s} {lg}", a)], reps[(gname, f"{s} {lg}", b)]], [1, -1, -1, 1])
                out["dist_diff"][f"{ck} {s} {sh} − {lg}"] = dd
                if dd:
                    n_con += 1
                    n_off_d += dd["d"]["off0"]
                    n_off_p += dd["p"]["off0"]
                    txt.append(f"距離の差 {ck} {s} {sh} − {lg}: 見込み差 {dd['d']['pt']}{dd['d']['ci']} 複回 {dd['p']['pt']}{dd['p']['ci']}")
    out["n_cells"] = bt.n_cells
    out["n_contrasts"] = n_con
    out["n_off0"] = {"exp_diff": n_off_d, "place_roi": n_off_p}
    txt.append(f"段の境 {out['cuts']} 本数の分布 {out['n14_dist']}")
    txt.append(f"セル {bt.n_cells} 比べ {n_con} 区間が 0 を外れた 見込み差 {n_off_d}・複回 {n_off_p}(偶然なら {round(0.05 * n_con, 1)} 前後)")
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if summary_path:
        Path(summary_path).write_text("\n".join(txt) + "\n", encoding="utf-8")
    print(f"ok cells={bt.n_cells} contrasts={n_con} -> {OUT.name}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
