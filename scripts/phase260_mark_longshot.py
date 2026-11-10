"""phase260 印が人気薄を拾ったレースの 3連単 と、その馬の単勝・複勝(中央 2021〜2024 の記述。仮説の検定ではない)。
設計 reports/phase260_mark_longshot_design.md。

- 読み込みは phase116 の load_jra(本命モデル A1 を過去走だけで作り直した 3着内率、確定の払戻)。印 = 3着内率の上位 4 頭(◎○▲△)。
- 人気の主は発走 10 分前の単勝(0B41。phase146・phase211 と同じ式)、副は確定の単勝(参考)。
- 買い目は結果のページと同じ 12 点(◎○▲ の BOX + ◎○△ の BOX、1 点 100 円)。印の馬の単勝・複勝は 1 頭 100 円。
- 読み取りだけ・ネットワークなし。JV-Link の lock があれば keiba_jv_odds.db を開かない(500 レースごとに見る)。
- --counts は件数と守りだけ(払戻の額は読まない。何度でも)。--run は 1 回だけ(出力があれば止まる。counts と件数・並び・道具が違えば止まる)。
使い方:
  uv run python scripts/phase260_mark_longshot.py --counts
  uv run python scripts/phase260_mark_longshot.py --run
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from itertools import permutations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
from jvodds import db as jdb  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402
from market_band_roi import MIN_OVERROUND, MIN_STARTERS  # noqa: E402

LOG = ROOT / "reports" / "phase260_logs"
OUT, COUNTS = LOG / "explore.json", LOG / "counts.json"
POSTS = ROOT / "reports" / "phase146_logs" / "post_times.json"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
PERIOD = p116.JRA_PERIOD  # 2021-01-01〜2024-12-31(開発の窓。取り置き・確認期間・2025 は読まない)
YEARS = ("2021", "2022", "2023", "2024")
JST = timezone(timedelta(hours=9))
T_MINUS, WINDOW_MIN = 10, 5
ALIVE_FLAGS = ("ok", "cap")
VERSIONS = ("t10", "final")  # 人気の時点: 発走 10 分前(主)・確定(参考)
TRI, STAKE, POINTS = "3連単", 100, 12
N_MARKS, LINE, LINES_SUB = 4, 8, (6, 10)  # 印は上位 4 頭、線は 8 番人気以下(副は 6・10)
BANDS = ((8, 9, "8-9"), (10, 12, "10-12"), (13, 99, "13+"))
EXPECT = {"races": 12113, "model_races": 12440, "beta": 6.054683345369547}  # phase211 の model_partner.json と同じ版
G_TRI_ROWS, G_TRI_KEY, G_T10 = 0.95, 0.99, 0.90
READ_A = {"roi": 1.00, "ex1": 0.90, "year": 0.85, "years": 3}
READ_C = {"roi": 0.85, "hi": 1.00}
SEED, N_BOOT = p116.SEED, p116.N_BOOT
MAINS = (("1 全レースの 12 点", "tri_all"), ("2 印が 8 番人気以下を拾ったレースの 12 点", "tri_pick8"),
         ("3 拾った 8 番人気以下の馬の単勝", "win:mark8"), ("4 同じ馬の複勝", "place:mark8"))
DIFFS = (("tri_all", "mkt_all"), ("tri_pick8", "mkt_pick8"), ("tri_pick8", "tri_nopick8"),
         ("win:mark8", "win:unmark8"), ("place:mark8", "place:unmark8"))
SAME_KEYS = ("races", "stages", "cells", "n_cells", "input_sha256", "code_sha256")  # counts と run で同じでなければ止まる


# ---- 決め(テストあり。着順と払戻の額は使わない) --------------------------------------------------

def model_order(runners: list[dict]) -> list[int] | None:
    """印の順 = モデルの 3着内率の高い順(同じなら馬番の小さい方)。4 頭未満・確率の無い馬がいれば None。"""
    if len(runners) < N_MARKS or any(x.get("p_top3") is None for x in runners):
        return None
    return [x["num"] for x in sorted(runners, key=lambda x: (-x["p_top3"], x["num"]))]


def bets12(order: list[int]) -> list[tuple[int, ...]]:
    """結果のページと同じ 12 点: ◎○▲ の BOX + ◎○△ の BOX(site_stats.make_bets の 3連単 と同じ並び)。"""
    a, b, c, d = order[:N_MARKS]
    return list(permutations((a, b, c))) + list(permutations((a, b, d)))


def order_of(odds: dict[int, float]) -> list[int] | None:
    """単勝オッズの低い順の馬番(同じなら馬番の小さい方)。5 頭未満・1/オッズの和が 1.05 未満は None(phase211 と同じ)。"""
    if len(odds) < MIN_STARTERS or sum(1.0 / o for o in odds.values()) < MIN_OVERROUND:
        return None
    return sorted(odds, key=lambda n: (odds[n], n))


def pop_of(order: list[int]) -> dict[int, int]:
    return {n: i for i, n in enumerate(order, 1)}


def band(k: int) -> str | None:
    for lo, hi, nm in BANDS:
        if lo <= k <= hi:
            return nm
    return None


def race_cells(marks: list[int], pop: dict[int, int], year: str) -> list[str]:
    """印の 12 点を入れるレース単位のセル。"""
    p = [pop[m] for m in marks]
    out = ["tri_all", f"tri_all@{year}"]
    out += ["tri_pick8", f"tri_pick8@{year}"] if any(k >= LINE for k in p) else ["tri_nopick8"]
    out += [f"tri_pick{ln}" for ln in LINES_SUB if any(k >= ln for k in p)]
    if any(k >= LINE for k in p[:2]):
        out.append("tri_top2_8")
    return out


def market_cells(marks: list[int], pop: dict[int, int]) -> list[str]:
    """人気順(1〜4 番人気)の同じ 12 点を入れるセル。"""
    return ["mkt_all"] + (["mkt_pick8"] if any(pop[m] >= LINE for m in marks) else [])


def horse_cells(marks: list[int], pop: dict[int, int], num: int, year: str) -> list[str]:
    """馬単位のセル(単勝・複勝に共通の名前)。印の馬は 6 番人気以下から、印の外の馬は 8 番人気以下だけ。"""
    k = pop[num]
    if num not in marks:
        return ["unmark8", f"unmark_{band(k)}"] if k >= LINE else []
    out = ["mark6"] if k >= LINES_SUB[0] else []
    if k >= LINE:
        out += ["mark8", f"mark8@{year}", f"m{marks.index(num) + 1}_8", f"mark_{band(k)}"]
    if k >= LINES_SUB[1]:
        out.append("mark10")
    return out


def cell_names() -> list[str]:
    race = ["tri_all", *[f"tri_all@{y}" for y in YEARS], "tri_pick8", *[f"tri_pick8@{y}" for y in YEARS], "tri_nopick8",
            *[f"tri_pick{ln}" for ln in LINES_SUB], "tri_top2_8", "mkt_all", "mkt_pick8"]
    horse = ["mark6", "mark8", *[f"mark8@{y}" for y in YEARS], *[f"m{i}_8" for i in range(1, N_MARKS + 1)],
             *[f"mark_{b}" for _lo, _hi, b in BANDS], "mark10", "unmark8", *[f"unmark_{b}" for _lo, _hi, b in BANDS]]
    return race + [f"{bt}:{h}" for h in horse for bt in ("win", "place")]


def base_reason(s: dict) -> str | None:
    """印が作れない・3連単 の払戻の行が無いレースの理由(どちらの版にも共通)。数えられるなら None。"""
    rs = s["runners"]
    if model_order(rs) is None:
        return "no_model"
    if abs(sum(x.get("p_win") or 0.0 for x in rs) - 1.0) > 1e-6:  # モデルの出走馬と、オッズのある馬がそろっていない
        return "model_field_mismatch"
    if TRI not in s["have"]:
        return "no_tri_rows"
    return None


def tri_key_check(s: dict) -> bool | None:
    """3連単 の払戻の組番が「1着-2着-3着の馬番」の書き方か(同着のあるレースは None。額は読まない)。"""
    by: dict[int, list[int]] = defaultdict(list)
    for x in s["runners"]:
        if x["fin"] in (1, 2, 3):
            by[x["fin"]].append(x["num"])
    if any(len(by[k]) != 1 for k in (1, 2, 3)):
        return None
    return (TRI, combination_key([by[1][0], by[2][0], by[3][0]], TRI)) in s["pays"]


def t10_odds(jv, rid: str, post: dict | None) -> tuple[dict[int, float] | None, str]:
    """発走 10 分前の生きている馬の単勝(phase146・phase211 と同じ式)。(オッズ, 理由)。"""
    if not post or not post.get("post"):
        return None, "no_post"
    if post.get("n", 0) != 1:
        return None, "post_ambiguous"
    t = datetime.fromisoformat(f"{post['date']}T{post['post']}:00").replace(tzinfo=JST) - timedelta(minutes=T_MINUS)
    snap = jdb.as_of(jv, rid, t.isoformat(timespec="seconds"))
    if snap is None or datetime.fromisoformat(snap[0]) < t - timedelta(minutes=WINDOW_MIN):
        return None, "no_t10"
    return {int(n): float(h["win"]) for n, h in snap[1].items()
            if h.get("win_flag") in ALIVE_FLAGS and h.get("win") is not None and h["win"] > 0}, "ok"


def version_order(ver: str, s: dict, post: dict | None, jv) -> tuple[list[int] | None, str]:
    """版ごとの人気の順(馬番)。取れなければ (None, 理由)。走った馬にその時点の単勝が無いレースも外す。"""
    if ver == "final":
        odds = {x["num"]: x["odds"] for x in s["runners"] if x["odds"] and x["odds"] > 0}
    else:
        odds, why = t10_odds(jv, s["rid"], post)
        if odds is None:
            return None, why
    order = order_of(odds)
    if order is None:
        return None, "few_or_overround"
    if {x["num"] for x in s["runners"]} - set(order):
        return None, "runner_without_odds"
    return order, "ok"


def decide(races: list[dict], posts: dict, jv) -> tuple[list[dict], dict]:
    """レースごとの決め(印の 4 頭・版ごとの人気の順)と段ごとの件数。払戻の額は読まない。"""
    rows: list[dict] = []
    st: Counter = Counter()
    for i, s in enumerate(races):
        if i % 500 == 0 and JV_LOCK.exists():
            raise SystemExit("読んでいる間に JV-Link の lock ができた。止める(結果は書かない)")
        row = {"rid": s["rid"], "date": s["date"], "marks": None, "order": {}}
        rows.append(row)
        st["races"] += 1
        why = base_reason(s)
        if why in ("no_model", "model_field_mismatch"):
            st[why] += 1
            continue
        st["model"] += 1
        if why:
            st[why] += 1
            continue
        st["tri"] += 1
        k = tri_key_check(s)
        if k is not None:
            st["key_checked"] += 1
            st["key_ok"] += int(k)
        row["marks"] = model_order(s["runners"])[:N_MARKS]
        nums = {x["num"] for x in s["runners"]}
        for ver in VERSIONS:
            order, w = version_order(ver, s, posts.get(s["rid"]), jv)
            if order is None:
                st[f"{ver}:{w}"] += 1
                continue
            st[f"pop:{ver}"] += 1
            st[f"{ver}:extra_horse"] += int(bool(set(order) - nums))  # その時点で生きていて走らなかった馬(人気はその馬も入れて数える)
            row["order"][ver] = order
    return rows, dict(st)


def input_hash(rows: list[dict]) -> str:
    body = json.dumps([[r["rid"], r["date"], r["marks"], [r["order"].get(v) for v in VERSIONS]] for r in rows], separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def reading(roi: float | None, hi: float | None, roi_ex1: float | None, year_rois: list[float | None]) -> str:
    """読み方(設計 2.3)。C を先に判定する。"""
    if roi is None or hi is None:
        return "数えられない"
    if roi < READ_C["roi"] or hi < READ_C["hi"]:
        return "C"
    ok_years = sum(1 for v in year_rois if v is not None and v >= READ_A["year"])
    if roi >= READ_A["roi"] and roi_ex1 is not None and roi_ex1 >= READ_A["ex1"] and ok_years >= READ_A["years"]:
        return "A"
    return "B"


# ---- 精算と集計 ------------------------------------------------------------------------------------

def settle_tri(order4: list[int], pay: dict[str, int], starters: set[int]) -> tuple[int, list[int], int]:
    """12 点の (払戻の円, 当たった点の払戻の一覧, 返還の点)。走らなかった馬を含む点は返還 100 円。"""
    yen, hits, refunds = 0, [], 0
    for hs in bets12(order4):
        if any(h not in starters for h in hs):
            yen += STAKE
            refunds += 1
            continue
        v = pay.get(combination_key(list(hs), TRI), 0) or 0
        yen += v
        if v > 0:
            hits.append(v)
    return yen, hits, refunds


class Cell:
    """開催日 → [購入, 払戻]、単位(レースか頭)の数、当たった点の払戻の一覧。"""

    def __init__(self):
        self.stake: dict[str, float] = defaultdict(float)
        self.ret: dict[str, float] = defaultdict(float)
        self.n = self.n_hit = self.excluded = self.refunds = 0
        self.hits: list[tuple[int, str, str]] = []

    def unit(self):
        self.n += 1

    def add(self, d: str, rid: str, stake: int, yen: int, hits: list[int], refunds: int = 0):
        self.n += 1
        self.stake[d] += stake
        self.ret[d] += yen
        self.n_hit += int(bool(hits))
        self.refunds += refunds
        self.hits.extend((v, d, rid) for v in hits)

    def out(self) -> dict:
        stake, ret = sum(self.stake.values()), sum(self.ret.values())
        res = {"n": self.n, "excluded": self.excluded, "stake": int(stake), "ret": int(ret), "hit_units": self.n_hit,
               "hit_tickets": len(self.hits), "refunds": self.refunds, "roi": None}
        if not stake:
            return res
        b = p116.boot_ratio(self.ret, self.stake, np.random.default_rng(SEED), N_BOOT)
        hs = sorted(self.hits, reverse=True)
        res.update({"roi": ret / stake, "lo": b["ci95"][0], "hi": b["ci95"][1], "n_days": b["n_days"], "hit_rate": self.n_hit / self.n,
                    "max_hit": hs[0][0] if hs else 0, "max_hit_share": (hs[0][0] / ret) if hs and ret else None,
                    "roi_ex1": (ret - sum(h[0] for h in hs[:1])) / stake, "roi_ex3": (ret - sum(h[0] for h in hs[:3])) / stake,
                    "hit_median": int(np.median([h[0] for h in hs])) if hs else None, "top3": [list(h) for h in hs[:3]]})
        return res


def tally(races: list[dict], rows: list[dict], ver: str, settle: bool) -> dict[str, Cell]:
    """セルに振り分ける。settle = False は単位の数だけ(払戻の額に触れない)。"""
    cells = {nm: Cell() for nm in cell_names()}
    for s, row in zip(races, rows):
        order = row["order"].get(ver)
        if row["marks"] is None or order is None:
            continue
        marks, pop, d, y, rid = row["marks"], pop_of(order), s["date"], s["year"], s["rid"]
        starters = {x["num"] for x in s["runners"]}
        pay = {comb: yen for (bt, comb), yen in s["pays"].items() if bt == TRI} if settle else None
        for names, o4 in ((race_cells(marks, pop, y), marks), (market_cells(marks, pop), order[:N_MARKS])):
            res = settle_tri(o4, pay, starters) if settle else None
            for nm in names:
                if res is None:
                    cells[nm].unit()
                else:
                    cells[nm].add(d, rid, STAKE * POINTS, *res)
        for x in s["runners"]:
            for nm in horse_cells(marks, pop, x["num"], y):
                for bt, key in (("win", "win_ret"), ("place", "place_ret")):
                    c = cells[f"{bt}:{nm}"]
                    if x[key] is None:  # その券種の払戻の行が無いレース
                        c.excluded += 1
                    elif settle:
                        yen = int(round(x[key] * 100))
                        c.add(d, rid, STAKE, yen, [yen] if yen > 0 else [])
                    else:
                        c.unit()
    return cells


def main_readings(outs: dict[str, dict]) -> dict:
    res = {}
    for label, nm in MAINS:
        c = outs[nm]
        years = {y: outs[f"{nm}@{y}"].get("roi") for y in YEARS}
        res[label] = {"cell": nm, "n": c["n"], "hit_units": c["hit_units"], "roi": c.get("roi"), "lo": c.get("lo"), "hi": c.get("hi"),
                      "roi_ex1": c.get("roi_ex1"), "roi_ex3": c.get("roi_ex3"), "max_hit": c.get("max_hit"), "years": years,
                      "reading": reading(c.get("roi"), c.get("hi"), c.get("roi_ex1"), list(years.values()))}
    return res


# ---- 守り・読み込み・実行 --------------------------------------------------------------------------

def shares(st: dict) -> dict:
    def sh(a: str, b: str) -> float:
        return st.get(a, 0) / st[b] if st.get(b) else 0.0
    return {"tri_rows": sh("tri", "model"), "tri_key": sh("key_ok", "key_checked"), "t10": sh("pop:t10", "tri"), "final": sh("pop:final", "tri")}


def guards(d: dict, st: dict) -> dict:
    dates = [s["date"] for s in d["races"]]
    sh = shares(st)
    return {"G1 母集団・作り直し・β・日付": bool(dates and len(d["races"]) == EXPECT["races"] and d["model"].get("model_races") == EXPECT["model_races"]
                                         and d["model"].get("beta") == EXPECT["beta"] and PERIOD[0] <= min(dates) and max(dates) <= PERIOD[1]),
            "G2 3連単 の払戻の行があるレース": sh["tri_rows"] >= G_TRI_ROWS,
            "G3 組番の書き方": sh["tri_key"] >= G_TRI_KEY,
            "G4 発走 10 分前の単勝が取れたレース": sh["t10"] >= G_T10}


def code_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def load() -> tuple[dict, list[dict], dict]:
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    d = p116.load_jra(with_model=True)
    posts = json.loads(POSTS.read_text(encoding="utf-8"))["races"]
    if JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    jv = jdb.connect_ro()
    try:
        rows, st = decide(d["races"], posts, jv)
    finally:
        jv.close()
    return d, rows, st


def counts_of(d: dict, rows: list[dict], st: dict) -> dict:
    sizes = {v: {nm: [c.n, c.excluded] for nm, c in tally(d["races"], rows, v, False).items()} for v in VERSIONS}
    dates = [s["date"] for s in d["races"]]
    return {"period": list(PERIOD), "races": len(d["races"]), "dates": [min(dates), max(dates)] if dates else None, "model": d["model"],
            "loaded": d["loaded"], "stages": st, "shares": shares(st), "guards": guards(d, st), "n_cells": len(cell_names()),
            "n_diffs": len(DIFFS), "cells": sizes, "input_sha256": input_hash(rows), "code_sha256": code_hash()}


def brief_counts(cnt: dict) -> list[str]:
    lines = [f"レース {cnt['races']}・日付 {cnt['dates']}・モデル {cnt['model']}", f"段 {cnt['stages']}",
             "割合 " + " ".join(f"{k} {v:.4f}" for k, v in cnt["shares"].items())]
    lines += [f"{'OK ' if ok else 'NG '}{k}" for k, ok in cnt["guards"].items()]
    for v in VERSIONS:
        c = cnt["cells"][v]
        lines.append(f"[{v}] 全レース {c['tri_all'][0]}・拾ったレース {c['tri_pick8'][0]}・拾った馬 {c['win:mark8'][0]}(複勝 {c['place:mark8'][0]})"
                     f"・印の外の 8 番人気以下 {c['win:unmark8'][0]}")
    lines.append(f"セル {cnt['n_cells']} + 差 {cnt['n_diffs']}(版ごと)・並び {cnt['input_sha256'][:12]}・道具 {cnt['code_sha256'][:12]}")
    return lines


def brief(res: dict) -> list[str]:
    def pct(v) -> str:
        return "—" if v is None else f"{v * 100:.1f}%"
    lines = []
    for v in VERSIONS:
        for label, m in res["versions"][v]["main"].items():
            ys = " ".join(f"{y} {pct(r)}" for y, r in m["years"].items())
            lines.append(f"[{v}] {label}: {pct(m['roi'])} [{pct(m['lo'])}, {pct(m['hi'])}] n {m['n']}・的中 {m['hit_units']}・最大 {m['max_hit']} 円"
                         f"・1 本除く {pct(m['roi_ex1'])}・3 本除く {pct(m['roi_ex3'])}・年 {ys} → 読み {m['reading']}")
        for k, x in res["versions"][v]["diffs"].items():
            if "point" in x:
                lines.append(f"[{v}] 差 {k}: {x['point'] * 100:+.1f}pt [{x['ci95'][0] * 100:+.1f}, {x['ci95'][1] * 100:+.1f}]")
    return lines


def run(counts_only: bool) -> int:
    LOG.mkdir(parents=True, exist_ok=True)
    prev = None
    if not counts_only:
        if OUT.exists():
            raise SystemExit(f"{OUT} があるので止める(1 回だけ)")
        if not COUNTS.exists():
            raise SystemExit("先に --counts を回す")
        prev = json.loads(COUNTS.read_text(encoding="utf-8"))
        if not all(prev["guards"].values()):
            raise SystemExit("counts の守りが外れている。--run はしない")
        if prev["code_sha256"] != code_hash():
            raise SystemExit("counts の後に道具が変わった。--counts からやり直す")
    d, rows, st = load()
    cnt = counts_of(d, rows, st)
    meta = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "git_head": ml.git_head()}
    if counts_only:
        COUNTS.write_text(json.dumps({**meta, **cnt}, ensure_ascii=False, indent=1), encoding="utf-8")
        for ln in brief_counts(cnt):
            print(ln)
        return 0 if all(cnt["guards"].values()) else 1
    differ = [k for k in SAME_KEYS if cnt[k] != prev[k]]
    if differ or not all(cnt["guards"].values()):
        raise SystemExit(f"counts と一致しない({differ})か守りが外れた。結果は書かない")
    versions = {}
    for v in VERSIONS:
        cells = tally(d["races"], rows, v, True)
        for nm, c in cells.items():
            if [c.n, c.excluded] != cnt["cells"][v][nm]:
                raise SystemExit(f"{v} {nm}: 精算の件数が counts と違う。結果は書かない")
        outs = {nm: c.out() for nm, c in cells.items()}
        diffs = {f"{a} - {b}": p116.boot_diff(cells[a].ret, cells[a].stake, cells[b].ret, cells[b].stake, np.random.default_rng(SEED), N_BOOT)
                 for a, b in DIFFS}
        versions[v] = {"main": main_readings(outs), "diffs": diffs, "cells": outs}
    res = {**meta, **cnt, "counts_made_at": prev["made_at"], "seed": SEED, "n_boot": N_BOOT,
           "note": "記述(仮説の検定ではない)。良さそうな値は、版ごとのセル n_cells + 差 n_diffs 本の中の 1 本。", "versions": versions}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for ln in brief(res):
        print(ln)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(errors="replace")
    if "--counts" in sys.argv:
        raise SystemExit(run(True))
    if "--run" in sys.argv:
        raise SystemExit(run(False))
    print(__doc__)
