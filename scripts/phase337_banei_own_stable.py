"""phase337: ばんえいで騎手が自分の所属厩舎の馬に乗ると、市場の見込みより 3着内が多いか(記述。検定なし)。

設計 reports/phase337_banei_own_stable_design.md。読み取りだけ。
- counts: 件数だけ(着順・オッズ・払戻を集計しない)。出力 reports/phase337_logs/counts.json。
- run   : 1 回だけ(出力 run.json があれば止まる)。台帳の開始の行の commit を --start に渡す。
期間は主 2023-10-01〜2025-12-31・副 2026-02-07〜2026-06-30。load_window_nar が 2026-06-30 より後で止まる。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from db_window_nar import load_window_nar  # noqa: E402
from phase207_banei_market import starters  # noqa: E402
from phase270_banei_lane import harville_top3  # noqa: E402

from keiba_ai.nar import BANEI_TRACK_CODE  # noqa: E402

TABLE = ROOT / "config" / "banei_jockey_stable.json"
LOGS = ROOT / "reports" / "phase337_logs"
MAIN = ("2023-10-01", "2025-12-31")
SUB = ("2026-02-07", "2026-06-30")
HALVES = (("2023-10-01", "2024-12-31"), ("2025-01-01", "2025-12-31"))
EXPECT_RACES = 3892  # phase207 の banei の races_used(主の期間)
LINE = 2.0  # 読みの線(pt)
BOOT = 2000
SEED = 337
COLS = {"races": "race_id, date",
        "entries": "race_id, horse_id, horse_number, finish_position, win_odds, popularity, jockey_id, trainer_name",
        "payouts": "race_id, bet_type, combination, payout_yen"}
# 見込みの帯(単勝オッズ。run の前に固定)
BANDS = (1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 10.0, 15.0, 20.0, 30.0, 50.0, 100.0)


def norm(s: str | None) -> str:
    return "".join((s or "").replace("　", " ").split())


def load_table(path: Path = TABLE) -> dict[str, list[tuple[str, str]]]:
    """騎手 → [(根拠の日, 厩舎)] を日付の順で。今の一覧も根拠の 1 つ。"""
    t = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for e in t["evidence"]:
        out[e["jockey_id"]].append((e["as_of"], norm(e["stable"])))
    cur = t["current"]
    for jid, st in cur.items():
        if not jid.startswith("_") and jid not in ("as_of", "read"):
            out[jid].append((cur["as_of"], norm(st)))
    return {j: sorted(v) for j, v in out.items()}


def stable_on(anchors: list[tuple[str, str]] | None, d: str) -> str | None:
    """日 d の所属。前の根拠と後ろの根拠が同じ厩舎のときだけ返す。それ以外は None(確認できない)。"""
    if not anchors:
        return None
    before = [s for a, s in anchors if a <= d]
    after = [s for a, s in anchors if a >= d]
    if not before or not after or before[-1] != after[0]:
        return None
    return before[-1]


def kind(table: dict, jid: str, d: str, trainer: str | None) -> str:
    """own = 自厩舎、other = 他厩舎、unknown = 所属を確認できない。"""
    st = stable_on(table.get(jid), d)
    if st is None:
        return "unknown"
    return "own" if st == norm(trainer) else "other"


def band(o: float) -> int:
    return int(np.searchsorted(BANDS, o, side="right"))


def load(win: tuple[str, str]) -> list[dict]:
    """帯広の、phase207 と同じ除外を通ったレースの出走馬。"""
    conn = load_window_nar(win[0], win[1], tables=COLS)
    try:
        dates = dict(conn.execute("SELECT race_id, date FROM races"))
        ent = defaultdict(list)
        for r in conn.execute("SELECT race_id, horse_id, horse_number, finish_position, win_odds, popularity, jockey_id, trainer_name FROM entries"):
            ent[r[0]].append(r[1:])
        pay = defaultdict(lambda: defaultdict(dict))
        for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
            pay[rid][bt][comb] = (pay[rid][bt].get(comb, 0) or 0) + (yen or 0)
    finally:
        conn.close()
    races = []
    for rid in sorted(dates):
        if rid[4:6] != BANEI_TRACK_CODE:
            continue
        if dates[rid] > win[1]:
            raise SystemExit(f"窓の外の日付 {dates[rid]}")
        rows = ent.get(rid, [])
        st = starters([(r[1], r[2], r[3], r[4]) for r in rows])
        if st is None or "単勝" not in pay[rid] or "複勝" not in pay[rid]:
            continue
        info = {r[1]: r for r in rows}
        p = np.array([1.0 / s[2] for s in st])
        h3 = harville_top3(p / p.sum())
        races.append({"rid": rid, "date": dates[rid], "horses": [
            {"hn": hn, "horse": info[hn][0], "jid": info[hn][5], "trainer": info[hn][6], "odds": wo, "pop": pop,
             "top3": int(fp <= 3), "harv": float(h), "win": pay[rid]["単勝"].get(str(hn), 0) or 0,
             "place": pay[rid]["複勝"].get(str(hn), 0) or 0} for (hn, fp, wo, pop), h in zip(st, h3)]})
    return races


def rides(races: list[dict], table: dict) -> list[dict]:
    """出走ごとの行。乗り替わり = 同じ馬の前の出走(窓の中)と騎手が違う。"""
    last: dict[str, str] = {}
    out = []
    for rc in races:
        for h in rc["horses"]:
            prev = last.get(h["horse"]) if h["horse"] else None
            out.append({**h, "date": rc["date"], "kind": kind(table, h["jid"], rc["date"], h["trainer"]),
                        "switch": None if prev is None else prev != h["jid"]})
            if h["horse"]:
                last[h["horse"]] = h["jid"]
    return out


def band_rates(rs: list[dict]) -> dict[int, float]:
    n, s = defaultdict(int), defaultdict(int)
    for r in rs:
        b = band(r["odds"])
        n[b] += 1
        s[b] += r["top3"]
    return {b: s[b] / n[b] for b in n}


def within(a: np.ndarray) -> np.ndarray:
    """a[..., 群, 2(own・other), 2(件数・超過の和)] → 群の中の(own の平均 − other の平均)を own の件数で重み付けした平均(pt)。"""
    n_o, s_o, n_x, s_x = a[..., 0, 0], a[..., 0, 1], a[..., 1, 0], a[..., 1, 1]
    ok = (n_o > 0) & (n_x > 0)
    d = np.where(ok, s_o / np.where(n_o > 0, n_o, 1) - s_x / np.where(n_x > 0, n_x, 1), 0.0)
    w = np.where(ok, n_o, 0.0)
    return 100.0 * (d * w).sum(-1) / np.where(w.sum(-1) > 0, w.sum(-1), np.nan)


def by_date(rs: list[dict], key, exp: str) -> tuple[np.ndarray, list]:
    """日 × 群 × (own・other) × (件数・超過の和)。key(r) が None の行と unknown は入れない。"""
    use = [r for r in rs if r["kind"] != "unknown" and key(r) is not None]
    ds = sorted({r["date"] for r in use})
    gs = sorted({key(r) for r in use})
    a = np.zeros((len(ds), len(gs), 2, 2))
    di, gi = {d: i for i, d in enumerate(ds)}, {g: i for i, g in enumerate(gs)}
    for r in use:
        c = a[di[r["date"]], gi[key(r)], 0 if r["kind"] == "own" else 1]
        c[0] += 1
        c[1] += r["top3"] - r[exp]
    return a, gs


def estimate(rs: list[dict], key, exp: str = "e") -> dict:
    """点と、開催日を塊にした並べ直しの 95% 区間。"""
    a, gs = by_date(rs, key, exp)
    if not len(a):
        return {"n_own": 0}
    tot = a.sum(0)
    rng = np.random.default_rng(SEED)
    idx = rng.integers(0, len(a), (BOOT, len(a)))
    bs = within(np.stack([a[i].sum(0) for i in idx]))
    lo, hi = np.nanpercentile(bs, [2.5, 97.5])
    per = {str(g): {"n_own": int(tot[i, 0, 0]), "n_other": int(tot[i, 1, 0]),
                    "diff_pt": round(float(within(tot[i:i + 1])), 2) if tot[i, 0, 0] and tot[i, 1, 0] else None}
           for i, g in enumerate(gs)}
    return {"point_pt": round(float(within(tot)), 2), "ci95": [round(float(lo), 2), round(float(hi), 2)],
            "n_own": int(tot[:, 0, 0].sum()), "n_other": int(tot[:, 1, 0].sum()), "days": len(a), "groups": per}


def reading(est: dict) -> str:
    """設計 3.5 の 4 つ(上から順、重ならない)。"""
    lo, hi = est["ci95"]
    pt = est["point_pt"]
    if (hi - lo) / 2 > LINE:
        return "判定できない"
    if lo > 0 or hi < 0:
        if abs(pt) >= LINE:
            return "人気以上に来る向き" if pt > 0 else "人気ほど来ない向き"
        return "差はあるが線より小さい"
    return "今回のデータからは差を確認できない"


def roi(rs: list[dict]) -> dict:
    out = {}
    for k in ("own", "other"):
        g = [r for r in rs if r["kind"] == k]
        if not g:
            continue
        for bt in ("win", "place"):
            pays = sorted(r[bt] for r in g)
            out[f"{k}_{bt}"] = {"n": len(g), "roi": round(sum(pays) / len(g), 1), "hits": sum(p > 0 for p in pays),
                                "roi_drop_max": round(sum(pays[:-1]) / len(g), 1)}
    return out


def trainer_key(table: dict):
    """副 1: 厩舎の中の比べ。その日に所属の根拠がある騎手の厩舎の馬だけ。own = 所属の騎手、other = 所属が分かっている別の厩舎の騎手。"""
    stables = {s for v in table.values() for _, s in v}
    return lambda r: norm(r["trainer"]) if norm(r["trainer"]) in stables else None


def analyse(rs: list[dict], table: dict, rates: dict[int, float]) -> dict:
    for r in rs:
        r["e"] = rates.get(band(r["odds"]), float("nan"))
    known = [r for r in rs if r["kind"] != "unknown"]
    pop_n, pop_s = defaultdict(int), defaultdict(int)
    for r in rs:
        pop_n[r["pop"]] += 1
        pop_s[r["pop"]] += r["top3"]
    for r in rs:
        r["e_pop"] = pop_s[r["pop"]] / pop_n[r["pop"]]
    jk = lambda r: r["jid"]  # noqa: E731
    one = lambda r: "all"  # noqa: E731
    main = estimate(rs, jk)
    out = {"rides": len(rs), "known": len(known), "main_within_jockey": {**main, "reading": reading(main)},
           "ref_harville": estimate(rs, jk, "harv"), "ref_pop_rank": estimate(rs, jk, "e_pop"),
           "sub1_within_trainer": estimate(rs, trainer_key(table)), "sub2_pooled": estimate(rs, one),
           "sub3_roi": roi(rs), "split": {}}
    for name, f in (("year", lambda r: r["date"][:4]), ("pop", lambda r: "1-3" if r["pop"] <= 3 else "4+")):
        for v in sorted({f(r) for r in known}):
            out["split"][f"{name}:{v}"] = estimate([r for r in rs if f(r) == v], jk)
    sw = defaultdict(lambda: [0, 0.0])
    for r in known:
        if r["switch"] is not None:
            c = sw[f"{r['kind']}:{'switch' if r['switch'] else 'stay'}"]
            c[0] += 1
            c[1] += r["top3"] - r["e"]
    out["split"]["switch"] = {k: {"n": v[0], "excess_pt": round(100 * v[1] / v[0], 2)} for k, v in sorted(sw.items())}
    bn, bs = defaultdict(int), defaultdict(float)
    for r in rs:
        bn[band(r["odds"])] += 1
        bs[band(r["odds"])] += r["top3"] - r["harv"]
    out["harville_gap_by_band"] = {str(b): {"n": bn[b], "gap_pt": round(100 * bs[b] / bn[b], 2)} for b in sorted(bn)}
    return out


def counts_of(rs: list[dict], table: dict) -> dict:
    """件数だけ。着順・オッズは出さない。"""
    per = defaultdict(lambda: defaultdict(int))
    month = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
    for r in rs:
        per[r["jid"]][r["kind"]] += 1
        month[r["jid"]][r["date"][:7]][norm(r["trainer"])] += 1
    odd = []
    for jid, ms in month.items():
        for m, tr in sorted(ms.items()):
            st = stable_on(table.get(jid), m + "-15")
            top = max(tr, key=tr.get)
            if st is not None and top != st:
                odd.append({"jockey_id": jid, "month": m, "table": st, "most": top, "share": round(tr[top] / sum(tr.values()), 2)})
    tot = defaultdict(int)
    for v in per.values():
        for k, n in v.items():
            tot[k] += n
    return {"total": dict(tot), "unknown_share": round(tot["unknown"] / max(1, sum(tot.values())), 3),
            "by_jockey": {j: dict(v) for j, v in sorted(per.items())}, "table_vs_most_ridden": odd}


def h2(first: dict, second: dict) -> dict:
    """前半と後半の騎手ごとの差の順位の相関(8 人なので強く読まない。表は後から並べた物)。"""
    js = [j for j, v in first.get("groups", {}).items()
          if v["diff_pt"] is not None and second.get("groups", {}).get(j, {}).get("diff_pt") is not None]
    if len(js) < 4:
        return {"n": len(js), "spearman": None}
    rank = lambda xs: np.argsort(np.argsort(xs)).astype(float)  # noqa: E731
    a = rank([first["groups"][j]["diff_pt"] for j in js])
    b = rank([second["groups"][j]["diff_pt"] for j in js])
    return {"n": len(js), "spearman": round(float(np.corrcoef(a, b)[0, 1]), 2)}


def check_table(c: dict, table: dict) -> None:
    """前後の根拠がそろう騎手に自厩舎の騎乗が 1 つも無ければ止まる(厩舎名の書き方の違いで、自厩舎が他厩舎に数えられるのを防ぐ)。"""
    for jid, anchors in table.items():
        if len(anchors) >= 2 and anchors[0][1] == anchors[-1][1] and not c["by_jockey"].get(jid, {}).get("own"):
            raise SystemExit(f"{jid} に自厩舎の騎乗が無い(表の厩舎名 {anchors[0][1]} が DB の調教師名と合っていない疑い)")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("counts", "run"))
    ap.add_argument("--start", help="台帳の開始の行の commit(run のとき必須)")
    a = ap.parse_args(argv)
    out_path = LOGS / f"{a.mode}.json"
    if a.mode == "run":
        if out_path.exists():
            raise SystemExit(f"{out_path} がある(1 回だけ。消さずに止める)")
        if not a.start:
            raise SystemExit("--start に台帳の開始の行の commit を渡す")
        cj = json.loads((LOGS / "counts.json").read_text(encoding="utf-8"))
        if cj["table_sha256"] != sha(TABLE) or cj["code_sha256"] != sha(Path(__file__)):
            raise SystemExit("counts の後に所属の表か道具が変わっている")
    table = load_table()
    res = {"phase": "phase337", "mode": a.mode, "created_at": datetime.now().isoformat(timespec="seconds"),
           "table_sha256": sha(TABLE), "code_sha256": sha(Path(__file__)), "start_commit": a.start, "bands": list(BANDS)}
    rates = None
    for name, win in (("main", MAIN), ("sub", SUB)):
        races = load(win)
        if name == "main" and len(races) != EXPECT_RACES:
            raise SystemExit(f"使ったレース {len(races)} が phase207 の {EXPECT_RACES} と違う")
        rs = rides(races, table)
        if a.mode == "counts":
            res[name] = {"window": list(win), "races": len(races), **counts_of(rs, table)}
            if name == "main":
                check_table(res[name], table)
            continue
        if rates is None:
            rates = band_rates(rs)  # 副の期間も主の期間の帯の率で見る
        res[name] = {"window": list(win), "races": len(races), **analyse(rs, table, rates)}
        if name == "main":
            hv = [estimate([r for r in rs if h[0] <= r["date"] <= h[1]], lambda r: r["jid"]) for h in HALVES]
            res["h2_halves"] = {"first": hv[0], "second": hv[1], "rank_corr": h2(hv[0], hv[1])}
            pts = [res[name][k]["point_pt"] for k in ("main_within_jockey", "ref_harville", "ref_pop_rank")]
            res["yardsticks_same_direction"] = bool(all(p > 0 for p in pts) or all(p < 0 for p in pts))
    LOGS.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(a.mode, "->", out_path, "sha256", sha(out_path)[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
