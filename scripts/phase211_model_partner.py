"""phase211 v1.1 案 c(1 番人気の危ない印)とモデルで選ぶ相手(記述、Stage 1。仮説の検定ではない)。設計 reports/phase211_partner_wide_design.md 7 章。

- 読み込みは phase116 の load_jra・load_nar(危険度 R とモデルの確率)をそのまま使う。中央 2021〜2024(A1 の walk-forward、人気の主は発走 10 分前・
  副は確定)、地方 2024-01〜2026-06 のダート(ばんえい除く、確定)。地方のモデルの形は 2026-01〜06(モデルの検証の期間)だけ。
- 地方は運用が書く keiba_nar.db を長く読まないよう、snapshot で 2026-06-30 までの races・entries・payouts を月ごとの短い問い合わせで写し、
  run はその写しだけを読む。
- 読み取りだけ・ネットワークなし。出力 reports/phase211_logs/model_partner.json(あれば止まる)。
使い方:
  uv run python scripts/phase211_model_partner.py snapshot --out <写しの .db>
  uv run python scripts/phase211_model_partner.py run --snapshot <写しの .db>
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import datetime
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase116_payout_explore as p116  # noqa: E402
import phase211_partner_wide as p211  # noqa: E402
from market_band_roi import months  # noqa: E402

OUT = ROOT / "reports" / "phase211_logs" / "model_partner.json"
SNAP_TABLES = ("races", "entries", "payouts")
NAR_MODEL_WIN = ("2026-01-01", "2026-06-30")  # 地方モデルの検証の期間(学習は 2024〜2025)
DANGER_K = (1, 2, 3)
H116_KEYS = ("R2", "R3", "R4")
FORMS = {"W23": "市場の 2-3 番人気のワイド 1 点", "W234": "市場の 2〜4 番人気の BOX 3 点", "Q23": "市場の 2-3 番人気の馬連 1 点",
         "P1": "1 番人気の複勝 1 点", "M23": "1 番人気を除くモデルの上位 2 頭のワイド 1 点(主)", "M234": "同じく上位 3 頭の BOX 3 点",
         "M23T5": "市場の 2〜5 番人気の中のモデルの上位 2 頭のワイド 1 点"}
MODEL_PAIRS = (("M23", "W23"), ("M234", "W234"), ("M23T5", "W23"))
FLAG_FORMS = ("W23", "M23", "Q23", "P1")


# ---- 判定(テストあり) -----------------------------------------------------------------------------

def pay_dict(pays: dict, have: set) -> dict:
    """phase116 の {(券種, 組番): 円} → {券種: {組番: 円}}(払戻の行がある券種は空でも入れる)。"""
    out: dict[str, dict] = {bt: {} for bt in have}
    for (bt, comb), yen in pays.items():
        out.setdefault(bt, {})[comb] = yen
    return out


def model_order(runners: list[dict], exclude: int, cands: set[int] | None = None) -> list[int] | None:
    """exclude(市場の 1 番人気)を除いた馬をモデルの 3着内の確率の順に(同じなら馬番の小さい方)。確率の無い馬がいれば None。"""
    rs = [x for x in runners if x["num"] != exclude and (cands is None or x["num"] in cands)]
    if not rs or any(x.get("p_top3") is None for x in rs):
        return None
    return [x["num"] for x in sorted(rs, key=lambda x: (-x["p_top3"], x["num"]))]


def forms_for(order: list[int], mo: list[int] | None, mo5: list[int] | None) -> dict[str, list[tuple[str, tuple[int, ...]]]]:
    """形 → [(券種, 馬番の組)]。order = 市場の人気の順、mo・mo5 = モデルの順(無ければモデルの形を作らない)。"""
    pts = {"W23": [("ワイド", (order[1], order[2]))],
           "W234": [("ワイド", p) for p in combinations(order[1:4], 2)],
           "Q23": [("馬連", (order[1], order[2]))],
           "P1": [("複勝", (order[0],))]}
    if mo is not None and len(mo) >= 3:
        pts["M23"] = [("ワイド", (mo[0], mo[1]))]
        pts["M234"] = [("ワイド", p) for p in combinations(mo[:3], 2)]
    if mo5 is not None and len(mo5) >= 2:
        pts["M23T5"] = [("ワイド", (mo5[0], mo5[1]))]
    return pts


def harville_top3(inv_odds: dict[int, float], i: int) -> float:
    """1/単勝オッズを正規化した勝率で、馬 i の 3着内の Harville の見込み。"""
    s = sum(inv_odds.values())
    p = {k: v / s for k, v in inv_odds.items()}
    pi, t2, t3 = p[i], 0.0, 0.0
    for j, pj in p.items():
        if j == i:
            continue
        t2 += pj * pi / (1 - pj)
        for k, pk in p.items():
            if k not in (i, j):
                t3 += pj * pk / (1 - pj) * pi / (1 - pj - pk)
    return pi + t2 + t3


def danger_groups(fx: dict | None, region: str) -> list[str]:
    """1 番人気の印の群の名前(「R>=2 yes」など)。中央は H116 の形も。"""
    if fx is None:
        return []
    rs = fx.get("R_sum") or 0
    out = [f"R>={k} {'yes' if rs >= k else 'no'}" for k in DANGER_K]
    if region == "jra":
        h = sum(1 for k in H116_KEYS if (fx.get("R") or {}).get(k)) >= 2
        out.append(f"H116 {'yes' if h else 'no'}")
    return out


# ---- 集計 -----------------------------------------------------------------------------------------

class Tally:
    """抜けたレースの群(全体・モデルあり・印あり / なし)ごとの形、モデルの形と市場の形の同じレースの差、印あり − なし。"""

    def __init__(self, region: str):
        self.region = region
        self.acc = defaultdict(lambda: defaultdict(p211.Acc))
        self.model_diff = defaultdict(p211.Diff)
        self.flag_diff = defaultdict(p211.Diff)
        self.fav = defaultdict(lambda: [0, 0.0, 0.0])  # 群 → [レース, 1 番人気の 3着内(実際), 見込み]
        self.same = [0, 0]  # [M23 のあるレース, W23 と同じ組]
        self.year = defaultdict(p211.Acc)  # (年, 形)、モデルのあるレースだけ
        self.why: dict[str, int] = defaultdict(int)
        self.max_date: str | None = None

    def add(self, s: dict, order: list[int], odds: dict[int, float], pay: dict, starters: set[int], fin: dict[int, int]):
        fav, d = order[0], s["date"]
        if not p211.is_standout(self.region, odds[fav]):
            return
        self.max_date = max(self.max_date or d, d)
        by = {x["num"]: x for x in s["runners"]}
        mo = model_order(s["runners"], fav)
        mo5 = model_order(s["runners"], fav, set(order[1:5]))
        pts = forms_for(order, mo, mo5)
        res = {f: p211.price(v, pay, starters) for f, v in pts.items()}
        flags = danger_groups(by.get(fav), self.region)
        self.why["standout"] += 1
        self.why["fav_scratched_later"] += int(fav not in by)
        groups = ["standout"] + (["standout_model"] if "M23" in pts else []) + flags
        exp_f, act_f = harville_top3({n: 1.0 / o for n, o in odds.items()}, fav), fin.get(fav, 99) <= 3
        for g in groups:
            for f, r in res.items():
                self.acc[g][f].add(d, len(pts[f]), r)
            v = self.fav[g]
            v[0] += 1
            v[1] += act_f
            v[2] += exp_f
        if "M23" in pts:
            for a, b in MODEL_PAIRS:
                if res.get(a) is not None and res.get(b) is not None:
                    self.model_diff[f"{a}-{b}"].add(d, 100 * len(pts[a]), res[a][0], 100 * len(pts[b]), res[b][0])
            self.same[0] += 1
            self.same[1] += int(set(pts["M23"][0][1]) == {order[1], order[2]})
            for f in ("W23", "M23", "W234", "M234"):
                self.year[(d[:4], f)].add(d, len(pts[f]), res[f])
        for g in flags:
            name, yn = g.rsplit(" ", 1)
            for f in FLAG_FORMS:
                r = res.get(f)
                if r is None:
                    continue
                cost = 100 * len(pts[f])
                self.flag_diff[f"{name} {f}"].add(d, *((cost, r[0], 0, 0) if yn == "yes" else (0, 0, cost, r[0])))

    def out(self) -> dict:
        fav = {g: {"races": v[0], "actual": round(v[1] / v[0], 4) if v[0] else None, "harville": round(v[2] / v[0], 4) if v[0] else None}
               for g, v in self.fav.items()}
        return {"max_date": self.max_date, "counts": dict(self.why),
                "groups": {g: {"forms": {f: a.out() for f, a in fs.items()}, "fav_top3": fav[g]} for g, fs in sorted(self.acc.items())},
                "model_diffs_same_races": {k: x.out() for k, x in self.model_diff.items()},
                "model_same_pair_as_w23": {"races": self.same[0], "share": round(self.same[1] / self.same[0], 4) if self.same[0] else None},
                "flag_yes_minus_no": {k: x.out() for k, x in sorted(self.flag_diff.items())},
                "model_by_year": {f"{y} {f}": a.out() for (y, f), a in sorted(self.year.items())}}


def race_basics(s: dict) -> tuple[dict, set[int], dict[int, int], dict[int, float]]:
    """(払戻, 確定で走った馬, 着順(着順なし・中止は 99), 確定の単勝)。"""
    rs = s["runners"]
    return (pay_dict(s["pays"], s["have"]), {x["num"] for x in rs},
            {x["num"]: (x["fin"] if x["fin"] and x["fin"] > 0 else 99) for x in rs},
            {x["num"]: x["odds"] for x in rs if x["odds"] and x["odds"] > 0})


# ---- 地方の写し ------------------------------------------------------------------------------------

def build_snapshot(dst: Path, src: Path = p211.NAR_DB, until: str = p211.NAR_LIMIT, pause: float = 0.2) -> dict:
    """src の races・entries・payouts の until までを、月ごとの短い問い合わせ(1 文ごとにコミット)で dst に写す。dst があれば止まる。"""
    if dst.exists():
        raise SystemExit(f"{dst} がある(上書きしない)")
    t0 = time.time()
    conn = sqlite3.connect(f"file:{Path(dst).as_posix()}", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{Path(src).as_posix()}?mode=ro' AS n")
    for t in SNAP_TABLES:
        conn.execute(conn.execute("SELECT sql FROM n.sqlite_master WHERE type = 'table' AND name = ?", (t,)).fetchall()[0][0])
    lo = conn.execute("SELECT MIN(date) FROM n.races WHERE date IS NOT NULL").fetchall()[0][0]
    conn.commit()
    for d0, d1 in months(lo, until):
        conn.execute("INSERT INTO races SELECT * FROM n.races WHERE date BETWEEN ? AND ?", (d0, d1))
        conn.commit()
        for t in ("entries", "payouts"):
            conn.execute(f"INSERT INTO {t} SELECT * FROM n.{t} WHERE race_id IN (SELECT race_id FROM races WHERE date BETWEEN ? AND ?)", (d0, d1))
            conn.commit()
        time.sleep(pause)
    conn.execute("DETACH DATABASE n")
    meta = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchall()[0][0] for t in SNAP_TABLES}
    meta["min_date"], meta["max_date"] = conn.execute("SELECT MIN(date), MAX(date) FROM races").fetchall()[0]
    conn.close()
    if (meta["max_date"] or "") > until:
        raise SystemExit(f"写しに上限より後の日付 {meta['max_date']} がある")
    meta.update({"source": Path(src).name, "until": until, "made_at": datetime.now(p211.JST).isoformat(timespec="seconds"),
                 "seconds": round(time.time() - t0, 1)})
    return meta


# ---- 読み込みと実行 --------------------------------------------------------------------------------

def run_jra() -> dict:
    d = p116.load_jra(with_model=True)
    posts = json.loads(p211.POSTS.read_text(encoding="utf-8"))["races"]
    if p211.JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({p211.JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    jv = p211.jdb.connect_ro()
    tal = {"t10": Tally("jra"), "final": Tally("jra")}
    for i, s in enumerate(d["races"]):
        if i % 500 == 0 and p211.JV_LOCK.exists():
            raise SystemExit("読んでいる間に JV-Link の lock ができた。止める")
        pay, starters, fin, odds = race_basics(s)
        of = p211.order_of(odds)
        if of is None:
            tal["final"].why["few_or_overround"] += 1
        else:
            tal["final"].add(s, of, odds, pay, starters, fin)
        o10, why = p211.t10_odds(jv, s["rid"], posts.get(s["rid"]))
        ot = p211.order_of(o10) if o10 is not None else None
        if ot is None:
            tal["t10"].why[why if o10 is None else "few_or_overround"] += 1
            continue
        tal["t10"].add(s, ot, o10, pay, starters, fin)
    jv.close()
    for v in tal.values():
        if (v.max_date or "") > p116.JRA_PERIOD[1]:
            raise SystemExit(f"中央: 上限より後の日付 {v.max_date} を読んだ")
    return {"period": list(p116.JRA_PERIOD), "loaded": d["loaded"], "model": d["model"], "races": len(d["races"]),
            "versions": {k: v.out() for k, v in tal.items()}}


def run_nar(snap: Path) -> dict:
    import nar_predict as npd
    from keiba_ai import nar_model as nm
    if Path(snap).resolve() == p211.NAR_DB.resolve():
        raise SystemExit("運用の keiba_nar.db は直接読まない(snapshot の写しを渡す)")
    orig = p116.nbc.load
    p116.nbc.load = functools.partial(orig, db=Path(snap))  # phase116 の読み込みを写しに向ける
    try:
        d = p116.load_nar(with_model=False)
    finally:
        p116.nbc.load = orig
    art, sha = p116._check_nar_artifact()
    pt3: dict[tuple[str, str], float] = {}
    rows = 0
    for r in nm.build_dataset(end=NAR_MODEL_WIN[1], nar_db=Path(snap), rows_from=NAR_MODEL_WIN[0]):
        if NAR_MODEL_WIN[0] <= r.date <= NAR_MODEL_WIN[1]:
            _w, _t2, t3 = npd.race_probs(art, r.X)
            for k, t in zip(r.keys, t3):
                pt3[(r.race_id, k)] = float(t)
            rows += 1
    tal = Tally("nar")
    for s in d["races"]:
        for x in s["runners"]:
            x["p_top3"] = pt3.get((s["rid"], x["hid"]))
        pay, starters, fin, odds = race_basics(s)
        of = p211.order_of(odds)
        if of is None:
            tal.why["few_or_overround"] += 1
            continue
        tal.add(s, of, odds, pay, starters, fin)
    if (tal.max_date or "") > p211.NAR_LIMIT or (d["loaded"]["races_max_date"] or "") > p211.NAR_LIMIT:
        raise SystemExit("地方: 上限より後の日付を読んだ")
    return {"period": list(p116.NAR_PERIOD), "model_window": list(NAR_MODEL_WIN), "loaded": d["loaded"], "hash": d["hash"],
            "nar_model_sha256": sha, "model_rows": rows, "races": len(d["races"]), "versions": {"final": tal.out()}}


def brief(res: dict) -> list[str]:
    lines = []
    for region in ("jra", "nar"):
        for ver, v in res[region]["versions"].items():
            g = v["groups"]
            for name in ("standout_model", "R>=2 yes", "R>=2 no", "H116 yes"):
                if name not in g:
                    continue
                fs = " ".join(f"{f} {x['roi']:.3f}[{x['lo']:.3f},{x['hi']:.3f}] n{x['races']}" for f, x in g[name]["forms"].items()
                              if x["roi"] is not None)
                lines.append(f"{region} {ver} [{name}] {fs} | 1番人気 3着内 {g[name]['fav_top3']}")
            md = v["model_diffs_same_races"]
            lines.append(f"{region} {ver} diffs " + " ".join(f"{k} {x['diff']:+.3f}[{x['lo']:+.3f},{x['hi']:+.3f}]"
                                                             for k, x in md.items() if x.get("diff") is not None)
                         + f" | 同じ組 {v['model_same_pair_as_w23']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase211 v1.1 案 c とモデルで選ぶ相手(記述)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("snapshot")
    a.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("run")
    b.add_argument("--snapshot", type=Path, required=True)
    b.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    if args.cmd == "snapshot":
        meta = build_snapshot(args.out)
        Path(str(args.out) + ".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(meta, ensure_ascii=False))
        return 0
    if args.out.exists():
        raise SystemExit(f"{args.out} がある(上書きしない)")
    snap_meta = json.loads(Path(str(args.snapshot) + ".meta.json").read_text(encoding="utf-8"))
    t0 = time.time()
    res = {"jra": run_jra(), "nar": run_nar(args.snapshot)}
    out = {"phase": "phase211 v1.1", "made_at": datetime.now(p211.JST).isoformat(timespec="seconds"), "head": p211.git_head(),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "snapshot": snap_meta, "standout": p211.STANDOUT,
           "forms": FORMS, "note": "記述(Stage 1、研究方針 15.3 A2・A6)。開発の期間の再使用で、確認と呼ばない。払戻は確定", **res,
           "seconds": round(time.time() - t0, 1)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(brief(res)))
    print("ok", args.out, out["seconds"], "秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
